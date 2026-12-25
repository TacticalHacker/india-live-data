"""M0 probe: measure each data.gov.in feed before building the pipeline.

For each feed it reports: whether the API answers, the total row count, the
declared fields and types, the types the values actually parse as, the
largest page size that works, response times, and duplicate natural keys in a
sample page. Raw sample pages are kept as gzipped JSON lines, the same format
the fetcher will upload later.
"""
from __future__ import annotations

import gzip
import json
import math
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import duckdb

from .api import ApiError, DataGovClient, redact
from .config import Feed

DEFAULT_PAGE_SIZES = (1000, 2000, 5000, 10000)
NULL_LIKE = ("", "na", "n/a", "-", "null", "none", "nan")

# Parsers tried in order; the first one every non-empty value passes wins.
TYPE_CANDIDATES: list[tuple[str, str]] = [
    ("BIGINT", "CASE WHEN regexp_full_match({v}, '[-+]?[0-9]+') THEN TRY_CAST({v} AS BIGINT) END"),
    ("DOUBLE", "TRY_CAST({v} AS DOUBLE)"),
    ("DATE (YYYY-MM-DD)", "TRY_CAST({v} AS DATE)"),
    ("DATE (DD/MM/YYYY)", "TRY_STRPTIME({v}, '%d/%m/%Y')"),
    ("DATE (DD-MM-YYYY)", "TRY_STRPTIME({v}, '%d-%m-%Y')"),
    ("TIMESTAMP (DD-MM-YYYY HH:MM:SS)", "TRY_STRPTIME({v}, '%d-%m-%Y %H:%M:%S')"),
    ("TIMESTAMP (ISO)", "TRY_CAST({v} AS TIMESTAMP)"),
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _err(e: ApiError) -> dict[str, Any]:
    return {"kind": e.kind, "message": redact(str(e.args[0]))[:300], "status": e.status,
            "attempts": e.attempts,
            "seconds": round(e.elapsed, 2) if e.elapsed is not None else None}


def write_jsonl_gz(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _qi(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def profile_sample(path: Path, natural_key: list[str],
                   declared: dict[str, str] | None = None,
                   keep_examples: bool = True) -> dict[str, Any]:
    """Use DuckDB to profile a saved sample page (jsonl.gz).

    ``keep_examples=False`` leaves out the one real value per column, for feeds that
    can hold personal data: the profile ends up in reports people share.
    """
    declared = declared or {}
    columns: list[str] = []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            for key in json.loads(line):
                if key not in columns:
                    columns.append(key)
    if not columns:
        return {"rows": 0, "columns": [], "duplicate_keys": None, "missing_key_fields": natural_key}

    con = duckdb.connect()
    col_types = "{" + ", ".join(f"'{c.replace(chr(39), chr(39) * 2)}': 'VARCHAR'"
                                for c in columns) + "}"
    con.execute(
        f"CREATE TABLE s AS SELECT * FROM read_json(?, format='newline_delimited', "
        f"columns={col_types})", [str(path)])
    rows = con.execute("SELECT count(*) FROM s").fetchone()[0]
    nulls_sql = ", ".join(f"'{v}'" for v in NULL_LIKE)

    profiles = []
    for col in columns:
        q = _qi(col)
        base = (f"SELECT {q} AS v FROM s WHERE {q} IS NOT NULL "
                f"AND lower(trim({q})) NOT IN ({nulls_sql})")
        filled, distinct = con.execute(
            f"SELECT count(*), count(DISTINCT v) FROM ({base})").fetchone()
        example = (con.execute(f"SELECT v FROM ({base}) LIMIT 1").fetchone()
                   if keep_examples else None)
        suggested = "VARCHAR"
        if filled:
            for type_name, expr in TYPE_CANDIDATES:
                ok = con.execute(
                    f"SELECT count(*) FROM ({base}) WHERE {expr.format(v='trim(v)')} IS NOT NULL"
                ).fetchone()[0]
                if ok == filled:
                    suggested = type_name
                    break
        profiles.append({
            "column": col,
            "declared_type": declared.get(col),
            "suggested_type": suggested if filled else "unknown (all empty)",
            "empty_or_na": rows - filled,
            "distinct": distinct,
            "example": (example[0][:60] if example and example[0] is not None else None),
        })

    key_cols = [k for k in natural_key if k in columns]
    missing = [k for k in natural_key if k not in columns]
    duplicates = None
    if key_cols and not missing:
        cols = ", ".join(_qi(k) for k in key_cols)
        duplicates = con.execute(
            f"SELECT count(*) - (SELECT count(*) FROM (SELECT DISTINCT {cols} FROM s)) FROM s"
        ).fetchone()[0]
    con.close()
    return {"rows": rows, "columns": profiles, "duplicate_keys": duplicates,
            "missing_key_fields": missing}


def probe_feed(client: DataGovClient, feed: Feed, out_dir: Path,
               page_sizes: tuple[int, ...] = DEFAULT_PAGE_SIZES, timing_pages: int = 3,
               log: Callable[[str], None] = print) -> dict[str, Any]:
    res: dict[str, Any] = {
        "feed": feed.name, "resource_id": feed.resource_id, "expected_title": feed.title,
        "probed_at": _now(), "reachable": False,
    }
    if not feed.configured:
        res["skipped"] = ("resource_id is not set in "
                          f"feeds/{feed.path.name if feed.path else feed.name + '.yaml'}; "
                          "find it with: python -m pipeline find <words from the title>")
        log(f"[{feed.name}] skipped: no resource id yet")
        return res

    # 1. Reachability and metadata (limit=0 returns metadata and total only).
    log(f"[{feed.name}] metadata ...")
    try:
        try:
            meta = client.resource(feed.resource_id, limit=0)
        except ApiError as e:
            if e.kind not in ("api_error", "http_400", "not_json"):
                raise
            meta = None  # some resources may not accept limit=0; ask for one row instead
        if meta is None or meta.total is None:
            meta = client.resource(feed.resource_id, limit=1)
    except ApiError as e:
        res["error"] = _err(e)
        log(f"[{feed.name}] FAILED: [{e.kind}] ([{res['error']['message'][:120]}])")
        return res
    res["reachable"] = True
    res["metadata_seconds"] = round(meta.elapsed, 2)
    res["metadata_attempts"] = meta.attempts
    res["title"] = meta.data.get("title")
    res["title_matches"] = (str(res["title"] or "").strip().lower()
                            == feed.title.strip().lower())
    res["updated_date"] = meta.data.get("updated_date")
    res["total"] = meta.total
    declared_fields = [
        {"id": f.get("id"), "name": f.get("name"), "type": f.get("type")}
        for f in (meta.data.get("field") or []) if isinstance(f, dict)
    ]
    res["declared_fields"] = declared_fields
    total = meta.total
    log(f"[{feed.name}] total rows: [{total}]; title: [{res['title']!r}]")

    # 2. Largest page size that returns full pages.
    attempts: list[dict[str, Any]] = []
    best_size, best_records = None, []
    for size in sorted(page_sizes):
        if best_size is not None and total is not None and best_size >= total:
            break
        log(f"[{feed.name}] page size [{size}] ...")
        try:
            # One retry only: a timeout at a big page size is itself the answer.
            r = client.resource(feed.resource_id, offset=0, limit=size, max_retries=1)
        except ApiError as e:
            attempts.append({"limit": size, "ok": False, "error": _err(e)})
            log(f"[{feed.name}]   failed: [{e.kind}]")
            break
        got = len(r.records)
        expected = min(size, total) if total is not None else size
        ok = got == expected
        attempts.append({"limit": size, "ok": ok, "rows": got, "count_field": r.data.get("count"),
                         "seconds": round(r.elapsed, 2), "bytes": r.size_bytes,
                         "attempts": r.attempts})
        log(f"[{feed.name}]   got [{got}] rows in [{r.elapsed:.2f}]s ([{r.size_bytes:,}] bytes)")
        if ok:
            best_size, best_records = size, r.records
        else:
            res["server_cap"] = got
            break
    res["page_size_attempts"] = attempts
    res["max_page_size"] = best_size

    # 3. Response time over a few consecutive pages at the plan's page size.
    step = min(page_sizes)
    timings = []
    for i in range(1, timing_pages + 1):
        offset = i * step
        if total is not None and offset >= total:
            break
        try:
            r = client.resource(feed.resource_id, offset=offset, limit=step)
        except ApiError as e:
            timings.append({"offset": offset, "error": _err(e)})
            break
        timings.append({"offset": offset, "rows": len(r.records), "seconds": round(r.elapsed, 2),
                        "attempts": r.attempts})
    ok_times = [t["seconds"] for t in timings if "seconds" in t]
    if ok_times:
        res["timing_page_size"] = step
        res["timing"] = timings
        res["mean_seconds_per_page"] = round(statistics.mean(ok_times), 2)
        res["max_seconds_per_page"] = round(max(ok_times), 2)
    pull_size = best_size or step
    if total and ok_times:
        pages = math.ceil(total / pull_size)
        per_page = statistics.mean(ok_times) + client.min_interval
        res["full_pull_estimate"] = {"page_size": pull_size, "pages": pages,
                                     "minutes": round(pages * per_page / 60, 1)}

    # 4. Save and profile the largest good page.
    if best_records:
        sample_path = out_dir / "raw" / feed.name / "sample.jsonl.gz"
        write_jsonl_gz(sample_path, best_records)
        res["sample_file"] = str(sample_path)
        declared = {f["id"]: f["type"] for f in declared_fields if f.get("id")}
        prof = profile_sample(sample_path, feed.natural_key, declared,
                              keep_examples=feed.public)
        res["examples_left_out"] = not feed.public
        res["sample_rows"] = prof["rows"]
        res["columns"] = prof["columns"]
        res["duplicate_keys_in_sample"] = prof["duplicate_keys"]
        res["missing_key_fields"] = prof["missing_key_fields"]
        record_cols = {c["column"] for c in prof["columns"]}
        declared_ids = set(declared)
        res["declared_not_in_records"] = sorted(declared_ids - record_cols)
        res["in_records_not_declared"] = sorted(record_cols - declared_ids)
    return res


def check_reachability(client: DataGovClient, feed: Feed | None) -> list[dict[str, Any]]:
    """One quick request per check, with a single retry: is the API reachable at all?"""
    out = []
    started = _now()
    try:
        r = client.lists(limit=0, needs_key=False, max_retries=1)
        out.append({"check": "catalogue (no key)", "ok": True, "seconds": round(r.elapsed, 2),
                    "detail": f"{r.total} resources listed" if r.total is not None else "answered"})
    except ApiError as e:
        out.append({"check": "catalogue (no key)", "ok": False, **_err(e)})
    if feed and feed.configured:
        if client.api_key:
            try:
                r = client.resource(feed.resource_id, limit=1, max_retries=1)
                out.append({"check": f"{feed.name} with your key", "ok": True,
                            "seconds": round(r.elapsed, 2), "detail": f"total {r.total}"})
            except ApiError as e:
                out.append({"check": f"{feed.name} with your key", "ok": False, **_err(e)})
        else:
            out.append({"check": f"{feed.name} with your key", "ok": None,
                        "detail": "skipped: DATAGOV_API_KEY is not set"})
    for row in out:
        row["at"] = started
    return out


def save_results(out_dir: Path, results: list[dict[str, Any]], run_id: str) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "report.json"
    json_path.write_text(json.dumps({"run_id": run_id, "feeds": results}, indent=2,
                                    ensure_ascii=False), encoding="utf-8")
    md_path = out_dir / "report.md"
    md_path.write_text(render_markdown(results, run_id), encoding="utf-8")

    db_path = out_dir.parent / "probe.duckdb"
    con = duckdb.connect(str(db_path))
    con.execute("CREATE TABLE IF NOT EXISTS probe_runs (run_id VARCHAR, feed VARCHAR, "
                "reachable BOOLEAN, total BIGINT, max_page_size INTEGER, "
                "mean_seconds_per_page DOUBLE, result JSON)")
    for r in results:
        con.execute("INSERT INTO probe_runs VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [run_id, r["feed"], r.get("reachable"), r.get("total"),
                     r.get("max_page_size"), r.get("mean_seconds_per_page"),
                     json.dumps(r, ensure_ascii=False)])
    con.close()
    return md_path, json_path


def render_markdown(results: list[dict[str, Any]], run_id: str) -> str:
    lines = [f"# India Live Data probe, run {run_id}", ""]
    lines += ["| Feed | Reachable | Total rows | Max page size | Mean s/page | Full pull est. |",
              "|---|---|---|---|---|---|"]
    for r in results:
        if r.get("skipped"):
            reach = "skipped (no id)"
        elif r.get("reachable"):
            reach = "yes"
        else:
            reach = f"no: {r.get('error', {}).get('kind', '?')}"
        est = r.get("full_pull_estimate")
        est_s = (f"{est['pages']} page{'s' if est['pages'] != 1 else ''}, ~{est['minutes']} min"
                 if est else "")
        cap = r.get("max_page_size")
        cap_s = str(cap) if cap else ""
        if r.get("server_cap") is not None:
            cap_s += f" (server capped at {r['server_cap']})"
        lines.append(f"| {r['feed']} | {reach} | {r.get('total', '')} | {cap_s} | "
                     f"{r.get('mean_seconds_per_page', '')} | {est_s} |")
    for r in results:
        lines += ["", f"## {r['feed']}", ""]
        lines.append(f"- Resource id: `{r['resource_id']}`")
        if r.get("skipped"):
            lines.append(f"- Skipped: {r['skipped']}")
            continue
        if not r.get("reachable"):
            e = r.get("error", {})
            lines.append(f"- Not reachable: {e.get('kind')} after {e.get('attempts')} tries: "
                         f"{e.get('message')}")
            continue
        flag = "" if r.get("title_matches") else "  (differs from feeds/*.yaml title, check the id)"
        lines.append(f"- Title from API: {r.get('title')}{flag}")
        lines.append(f"- Updated: {r.get('updated_date')}")
        lines.append(f"- Total rows: {r.get('total')}")
        if r.get("duplicate_keys_in_sample") is not None:
            lines.append(f"- Duplicate natural keys in sample of {r.get('sample_rows')}: "
                         f"{r['duplicate_keys_in_sample']}")
        if r.get("missing_key_fields"):
            lines.append(f"- Natural key fields missing from records: "
                         f"{', '.join(r['missing_key_fields'])}")
        if r.get("declared_not_in_records"):
            lines.append(f"- Declared but not in records: {', '.join(r['declared_not_in_records'])}")
        if r.get("in_records_not_declared"):
            lines.append(f"- In records but not declared: {', '.join(r['in_records_not_declared'])}")
        if r.get("examples_left_out"):
            lines.append("- Example values left out: this feed can hold personal data")
        if r.get("columns"):
            lines += ["", "| Field | Declared type | Values parse as | Empty/NA | Distinct | Example |",
                      "|---|---|---|---|---|---|"]
            for c in r["columns"]:
                ex = str(c.get("example") or "").replace("|", "/")
                lines.append(f"| {c['column']} | {c.get('declared_type') or ''} | "
                             f"{c['suggested_type']} | {c['empty_or_na']} | {c['distinct']} | {ex} |")
    lines.append("")
    return "\n".join(lines)
