"""Fetch one feed in full and publish it as Parquet and CSV.

This is the daily job. It runs the same way on a laptop and in AWS Lambda:

    python -m pipeline publish air-quality            # files under publish-output/
    python -m pipeline publish air-quality --upload   # and copy them to S3

Steps:

1. Page through the whole feed with the polite client (1 s between requests).
2. Load the rows into DuckDB. Every column arrives as text; each one gets the
   first type that parses all its non-empty values (the same parsers the probe
   uses), and "NA"-style values become NULL. A ``fetched_at`` column records
   when we pulled the data.
3. Write ``<feed>.parquet``, ``<feed>.csv`` and ``<feed>.json`` (a manifest with
   row count, columns and the credit line data.gov.in's licence asks for).
4. Optionally upload them to S3 twice: a dated copy that is never overwritten,
   and ``latest.*`` that always points at the newest pull.

Feeds that can hold personal data (``public: false`` in their YAML) are refused
here, so they never reach the public bucket.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import duckdb

from .api import DataGovClient
from .config import Feed
from .probe import NULL_LIKE, TYPE_CANDIDATES, _qi, write_jsonl_gz

DEFAULT_PAGE_SIZE = 1000
# A safety stop: the biggest public feed today (mandi prices) has about 18,000 rows.
# Udyam has 47 million and must never be pulled by the daily job.
DEFAULT_MAX_ROWS = 200_000

LICENCE = "Government Open Data License - India (GODL)"
LICENCE_URL = "https://data.gov.in/government-open-data-license-india"

# The DuckDB type for each of the probe's parsers. A column whose values all pass
# a parser is stored with that type; anything else stays text.
_SQL_TYPES = {
    "BIGINT": "BIGINT",
    "DOUBLE": "DOUBLE",
    "DATE (YYYY-MM-DD)": "DATE",
    "DATE (DD/MM/YYYY)": "DATE",
    "DATE (DD-MM-YYYY)": "DATE",
    "TIMESTAMP (DD-MM-YYYY HH:MM:SS)": "TIMESTAMP",
    "TIMESTAMP (ISO)": "TIMESTAMP",
}


class PublishError(Exception):
    """The feed can't be published (not configured, not public, too big, empty)."""


class PartialFeedError(PublishError):
    """The pull came back short: fewer rows than the API's total or the feed's min_rows.

    This usually means data.gov.in was refreshing the feed while we read it, so a
    later try can succeed. A short pull is never written or uploaded.
    """


# A pull may come back this much short of the API's own total before we call it partial.
# data.gov.in sometimes ends with an empty page a few rows early; more than this is a gap.
TOTAL_TOLERANCE = 0.01
# Tries for a full pull, and the wait between them. Three tries with a minute between
# them fit in the Lambda's 5-minute limit with room to spare.
DEFAULT_ATTEMPTS = 3
DEFAULT_RETRY_WAIT = 60.0


@dataclass
class PublishResult:
    feed: str
    rows: int
    fetched_at: str
    files: dict[str, Path]                     # "parquet" | "csv" | "manifest" -> path
    columns: list[dict[str, str]] = field(default_factory=list)
    requests: int = 0
    uploaded: list[str] = field(default_factory=list)


def credit_line(feed: Feed) -> str:
    """The attribution GODL asks for: provider, source, licence and the data's URL."""
    provider = feed.provider or "Government of India"
    return (f"Source: {provider}, \"{feed.title}\", Open Government Data Platform India "
            f"(data.gov.in), https://api.data.gov.in/resource/{feed.resource_id}. "
            f"Licence: {LICENCE}, {LICENCE_URL}. Republished by india-live-data; "
            f"values are as published, with types parsed.")


# -- fetch -----------------------------------------------------------------------------

def fetch_all(client: DataGovClient, feed: Feed, *, page_size: int = DEFAULT_PAGE_SIZE,
              max_rows: int = DEFAULT_MAX_ROWS,
              log: Callable[[str], None] = lambda _m: None
              ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Every row of the feed, plus the response metadata (title, fields, total).

    Raises PartialFeedError if the API's total changes between pages (the feed was
    refreshed while we read it) or if we end up short of that total.
    """
    rows: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    first_total: int | None = None
    offset = 0
    while True:
        resp = client.resource(feed.resource_id, offset=offset, limit=page_size)
        total = resp.total
        if not meta:
            meta = {k: v for k, v in resp.data.items() if k != "records"}
            first_total = total
            if total is not None and total > max_rows:
                raise PublishError(f"{feed.name} has {total:,} rows, over the {max_rows:,} "
                                   "limit for the daily job. Backfill it on a laptop instead.")
        elif total is not None and first_total is not None and total != first_total:
            raise PartialFeedError(f"{feed.name}: the API's total changed from {first_total:,} "
                                   f"to {total:,} while paging, so the feed was being refreshed")
        page = resp.records
        rows.extend(page)
        # Log what the API says about each page, so a short pull can be traced in the logs.
        log(f"  [{feed.name}]: page at offset [{offset:,}] gave [{len(page):,}] rows "
            f"(API count [{resp.data.get('count', '?')}], total [{total if total is not None else '?'}]); "
            f"[{len(rows):,}] so far")
        if not page:
            break
        if total is not None:
            # The server may cap a page below page_size, so trust the total, not the
            # page length, to know when we're done.
            if len(rows) >= total:
                break
        elif len(page) < page_size:
            break
        if len(rows) > max_rows:
            raise PublishError(f"{feed.name} returned more than {max_rows:,} rows")
        offset += len(page)
    if first_total is not None and len(rows) < first_total * (1 - TOTAL_TOLERANCE):
        raise PartialFeedError(f"{feed.name}: got {len(rows):,} rows but the API's total is "
                               f"{first_total:,}")
    return rows, meta


def check_complete(rows: list[dict[str, Any]], feed: Feed) -> None:
    """Refuse a pull smaller than the feed's min_rows (feeds/<feed>.yaml)."""
    if feed.min_rows and len(rows) < feed.min_rows:
        raise PartialFeedError(f"{feed.name}: got {len(rows):,} rows, fewer than the {feed.min_rows:,} "
                               "a full snapshot has (min_rows in its YAML). The feed is probably "
                               "being refreshed")


def fetch_complete(client: DataGovClient, feed: Feed, *, page_size: int = DEFAULT_PAGE_SIZE,
                   max_rows: int = DEFAULT_MAX_ROWS, attempts: int = DEFAULT_ATTEMPTS,
                   retry_wait: float = DEFAULT_RETRY_WAIT,
                   sleep: Callable[[float], None] = time.sleep,
                   log: Callable[[str], None] = lambda _m: None
                   ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """fetch_all, tried again after a wait while the pull comes back partial."""
    attempts = max(1, attempts)
    for attempt in range(1, attempts + 1):
        try:
            rows, meta = fetch_all(client, feed, page_size=page_size, max_rows=max_rows, log=log)
            check_complete(rows, feed)
            return rows, meta
        except PartialFeedError as e:
            if attempt == attempts:
                raise PartialFeedError(f"{e} (still partial after {attempts} tries; "
                                       "nothing was written or uploaded)") from e
            log(f"  partial pull, try [{attempt}] of [{attempts}]: [{e}]. Waiting [{retry_wait:.0f}]s")
            sleep(retry_wait)
    raise AssertionError("unreachable")  # pragma: no cover


# -- write -----------------------------------------------------------------------------

def _columns(rows: list[dict[str, Any]]) -> list[str]:
    columns: list[str] = []
    for row in rows:
        columns += [k for k in row if k not in columns]
    return columns


def _sql_str(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def write_outputs(rows: list[dict[str, Any]], feed: Feed, out_dir: Path, fetched_at: datetime,
                  meta: dict[str, Any] | None = None) -> PublishResult:
    """Write <feed>.parquet, <feed>.csv and <feed>.json into out_dir."""
    if not rows:
        raise PublishError(f"{feed.name}: the API returned no rows")
    meta = meta or {}
    out_dir.mkdir(parents=True, exist_ok=True)
    columns = _columns(rows)
    stamp = fetched_at.astimezone(timezone.utc).replace(microsecond=0)
    fetched_iso = stamp.isoformat().replace("+00:00", "Z")

    raw = out_dir / f"{feed.name}.raw.jsonl.gz"
    write_jsonl_gz(raw, rows)

    # DuckDB keeps its temp files and extension cache under home; Lambda only lets us write /tmp.
    con = duckdb.connect(config={"home_directory": str(out_dir)})
    col_types = "{" + ", ".join(f"{_sql_str(c)}: 'VARCHAR'" for c in columns) + "}"
    con.execute(f"CREATE TABLE raw AS SELECT * FROM read_json(?, format='newline_delimited', "
                f"columns={col_types})", [str(raw)])

    # Step 1: trim every value and turn "NA", "-", "" and the like into NULL.
    nulls_sql = ", ".join(_sql_str(v) for v in NULL_LIKE)
    cleaned = ", ".join(
        f"CASE WHEN lower(trim({_qi(c)})) IN ({nulls_sql}) THEN NULL ELSE trim({_qi(c)}) END "
        f"AS {_qi(c)}" for c in columns)
    con.execute(f"CREATE TABLE clean AS SELECT {cleaned} FROM raw")

    # Step 2: give each column the first type whose parser accepts every non-empty value.
    selects, described = [], []
    for col in columns:
        q = _qi(col)
        filled = con.execute(f"SELECT count({q}) FROM clean").fetchone()[0]
        chosen = f"{q}"
        chosen_type = "VARCHAR"
        if filled:
            for name, expr in TYPE_CANDIDATES:
                parsed = expr.format(v=q)
                ok = con.execute(f"SELECT count(*) FROM clean "
                                 f"WHERE {q} IS NOT NULL AND ({parsed}) IS NOT NULL").fetchone()[0]
                if ok == filled:
                    chosen, chosen_type = parsed, _SQL_TYPES[name]
                    break
        selects.append(f"CAST({chosen} AS {chosen_type}) AS {q}")
        described.append({"name": col, "type": chosen_type})
    selects.append(f"TIMESTAMP {_sql_str(stamp.strftime('%Y-%m-%d %H:%M:%S'))} AS fetched_at")
    described.append({"name": "fetched_at", "type": "TIMESTAMP (UTC)"})
    con.execute(f"CREATE TABLE out AS SELECT {', '.join(selects)} FROM clean")
    count = con.execute("SELECT count(*) FROM out").fetchone()[0]

    credit = credit_line(feed)
    parquet = out_dir / f"{feed.name}.parquet"
    kv = "{" + ", ".join(f"{k}: {_sql_str(v)}" for k, v in {
        "source": credit, "licence": LICENCE, "feed": feed.name,
        "resource_id": feed.resource_id, "fetched_at": fetched_iso}.items()) + "}"
    con.execute(f"COPY out TO {_sql_str(str(parquet))} "
                f"(FORMAT parquet, COMPRESSION zstd, KV_METADATA {kv})")

    # CSV with a UTF-8 byte order mark, so Excel shows Indian scripts correctly
    # (the same choice as `run export`). The credit line is in the manifest, not
    # the CSV, so the CSV stays a plain table any tool can read.
    plain = out_dir / f"{feed.name}.nobom.csv"
    con.execute(f"COPY out TO {_sql_str(str(plain))} (FORMAT csv, HEADER true)")
    con.close()
    csv_path = out_dir / f"{feed.name}.csv"
    with open(csv_path, "wb") as dst, open(plain, "rb") as src:
        dst.write(b"\xef\xbb\xbf")
        while chunk := src.read(1 << 20):
            dst.write(chunk)
    plain.unlink()
    raw.unlink()

    manifest = {
        "feed": feed.name,
        "title": feed.title,
        "provider": feed.provider,
        "resource_id": feed.resource_id,
        "source_url": f"https://api.data.gov.in/resource/{feed.resource_id}",
        "source_updated": meta.get("updated_date"),
        "fetched_at": fetched_iso,
        "rows": count,
        "columns": described,
        "licence": LICENCE,
        "licence_url": LICENCE_URL,
        "credit": credit,
        "files": {"parquet": parquet.name, "csv": csv_path.name},
    }
    manifest_path = out_dir / f"{feed.name}.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")
    return PublishResult(feed=feed.name, rows=count, fetched_at=fetched_iso,
                         files={"parquet": parquet, "csv": csv_path, "manifest": manifest_path},
                         columns=described)


# -- upload ----------------------------------------------------------------------------

DEFAULT_REGION = "ap-south-1"


@dataclass
class S3Target:
    """Where to upload: an S3 bucket.

    Credentials come from boto3's usual chain: the Lambda's own IAM role in AWS,
    or your AWS profile (AWS_PROFILE) on a laptop. No keys are passed around.
    ``endpoint_url`` is only for an S3-compatible store such as Cloudflare R2,
    the fallback if download costs ever grow (docs/design/infra.md).
    """
    bucket: str
    region: str = DEFAULT_REGION
    prefix: str = ""
    endpoint_url: str | None = None

    @property
    def public_base_url(self) -> str:
        return f"https://{self.bucket}.s3.{self.region}.amazonaws.com"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "S3Target":
        env = dict(os.environ if env is None else env)
        if not env.get("DATA_BUCKET"):
            raise PublishError("Can't upload: set DATA_BUCKET to the bucket name "
                               "(the `bucket` output of `sst deploy`; see README.md).")
        return cls(bucket=env["DATA_BUCKET"],
                   region=env.get("DATA_BUCKET_REGION") or env.get("AWS_REGION") or DEFAULT_REGION,
                   prefix=env.get("DATA_PREFIX", "").strip("/"),
                   endpoint_url=env.get("S3_ENDPOINT_URL") or None)


CONTENT_TYPES = {
    "parquet": "application/vnd.apache.parquet",
    "csv": "text/csv; charset=utf-8",
    "manifest": "application/json; charset=utf-8",
}
SUFFIXES = {"parquet": ".parquet", "csv": ".csv", "manifest": ".json"}


def object_keys(result: PublishResult, prefix: str = "") -> dict[str, list[str]]:
    """Bucket keys per file: a dated copy kept for good, and latest.* overwritten each run.

    air-quality/2026/12/18/air-quality-20261218T013000Z.parquet
    air-quality/latest.parquet
    """
    stamp = datetime.fromisoformat(result.fetched_at.replace("Z", "+00:00"))
    day = stamp.strftime("%Y/%m/%d")
    name = f"{result.feed}-{stamp.strftime('%Y%m%dT%H%M%SZ')}"
    base = f"{prefix}/{result.feed}" if prefix else result.feed
    return {kind: [f"{base}/{day}/{name}{SUFFIXES[kind]}", f"{base}/latest{SUFFIXES[kind]}"]
            for kind in result.files}


def upload(result: PublishResult, target: S3Target, s3_client: Any = None) -> list[str]:
    """Upload the files. Dated copies go first, latest.* last, so latest never points at
    a run that only half uploaded."""
    if s3_client is None:
        import boto3  # only needed when uploading
        s3_client = boto3.client("s3", region_name=target.region,
                                 endpoint_url=target.endpoint_url)
    keys = object_keys(result, target.prefix)
    done: list[str] = []
    for position in (0, 1):
        for kind, path in result.files.items():
            key = keys[kind][position]
            extra = {"ContentType": CONTENT_TYPES[kind]}
            if position == 1:
                # latest.* changes every run; tell caches not to hold it for long.
                extra["CacheControl"] = "public, max-age=300"
            s3_client.upload_file(str(path), target.bucket, key, ExtraArgs=extra)
            done.append(key)
    result.uploaded = done
    return done


# -- the whole job ---------------------------------------------------------------------

def publish_feed(client: DataGovClient, feed: Feed, out_dir: Path, *,
                 target: S3Target | None = None, page_size: int = DEFAULT_PAGE_SIZE,
                 max_rows: int = DEFAULT_MAX_ROWS, s3_client: Any = None,
                 attempts: int = DEFAULT_ATTEMPTS, retry_wait: float = DEFAULT_RETRY_WAIT,
                 sleep: Callable[[float], None] = time.sleep,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 log: Callable[[str], None] = lambda _m: None) -> PublishResult:
    if not feed.configured:
        raise PublishError(f"{feed.name} has no resource id")
    if not feed.public:
        raise PublishError(f"{feed.name} is marked public: false (it can hold personal data), "
                           "so it is never published")
    rows, meta = fetch_complete(client, feed, page_size=page_size, max_rows=max_rows,
                                attempts=attempts, retry_wait=retry_wait, sleep=sleep, log=log)
    fetched_at = now()
    result = write_outputs(rows, feed, out_dir, fetched_at, meta)
    result.requests = client.requests_made
    log(f"  wrote [{result.rows:,}] rows to [{out_dir}]")
    if target is not None:
        keys = upload(result, target, s3_client=s3_client)
        log(f"  uploaded [{len(keys)}] files to [s3://{target.bucket}]")
    return result
