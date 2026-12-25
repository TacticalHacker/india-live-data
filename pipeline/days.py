"""One file per feed per day: everything we saw that day, at an address you can guess.

    air-quality/days/2026-12-25.parquet

Each run adds its rows to the day's file. A row with the same ``natural_key`` as one
already there replaces it, so an hourly feed's file holds every reading once. The trend
stories read these files: the bucket can't be listed, and the dated copies of single
pulls have the time in their names, so nobody outside AWS could find them.

The day is the day we fetched the rows, in India.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

import duckdb

from .config import Feed
from .probe import _qi

if TYPE_CHECKING:
    from .publish import PublishResult, S3Target

IST = timezone(timedelta(hours=5, minutes=30))


def day_key(feed_name: str, day: date, prefix: str = "") -> str:
    base = f"{prefix}/{feed_name}" if prefix else feed_name
    return f"{base}/days/{day.isoformat()}.parquet"


class DayFiles:
    """Keeps the day files in one bucket up to date."""

    def __init__(self, s3_client: Any, target: S3Target, log: Callable[[str], None]):
        self._s3 = s3_client
        self._target = target
        self._log = log

    def add(self, result: PublishResult, feed: Feed, folder: Path) -> str | None:
        """Add this pull to its day's file; returns the key, or None if that failed.

        A failure is logged, not raised: the pull itself is already published. The old file
        is only replaced after it was read and merged, or when there wasn't one, so a
        network error can't wipe out a day.
        """
        folder.mkdir(parents=True, exist_ok=True)
        fetched = datetime.fromisoformat(result.fetched_at.replace("Z", "+00:00"))
        key = day_key(feed.name, fetched.astimezone(IST).date(), self._target.prefix)
        try:
            earlier = self._download(key, folder / "earlier.parquet")
            merged = folder / "merged.parquet"
            rows = self._merge(result.files["parquet"], earlier, feed, merged)
            self._s3.upload_file(str(merged), self._target.bucket, key, ExtraArgs={
                "ContentType": "application/vnd.apache.parquet",
                "CacheControl": "public, max-age=300"})
        except Exception as exc:  # noqa: BLE001 - boto3, DuckDB or file errors
            self._log(f"  [{feed.name}]: day file [{key}] not updated: "
                      f"[{type(exc).__name__}: {exc}]")
            return None
        self._log(f"  [{feed.name}]: day file [{key}] now has [{rows:,}] rows")
        return key

    def _download(self, key: str, path: Path) -> Path | None:
        """The day's file so far; None if there isn't one. Any other error is raised."""
        try:
            self._s3.download_file(self._target.bucket, key, str(path))
        except Exception as exc:  # noqa: BLE001 - botocore's ClientError, without importing it
            code = getattr(exc, "response", {}).get("Error", {}).get("Code")
            if code in ("404", "NoSuchKey"):
                return None
            raise
        return path

    @staticmethod
    def _merge(new: Path, earlier: Path | None, feed: Feed, out: Path) -> int:
        con = duckdb.connect(config={"home_directory": str(out.parent)})
        try:
            con.execute("CREATE TABLE seen AS SELECT * FROM read_parquet(?)", [str(new)])
            if earlier is not None:
                con.execute("CREATE TABLE before AS SELECT * FROM read_parquet(?)", [str(earlier)])
                con.execute("CREATE TABLE together AS SELECT * FROM seen "
                            "UNION ALL BY NAME SELECT * FROM before")
            else:
                con.execute("ALTER TABLE seen RENAME TO together")
            same_row = ", ".join(_qi(c) for c in feed.natural_key)
            con.execute(f"CREATE TABLE day AS SELECT * FROM together QUALIFY row_number() OVER "
                        f"(PARTITION BY {same_row} ORDER BY fetched_at DESC) = 1")
            path = str(out).replace("'", "''")
            con.execute(f"COPY (SELECT * FROM day ORDER BY {same_row}) TO '{path}' "
                        "(FORMAT parquet, COMPRESSION zstd)")
            return con.execute("SELECT count(*) FROM day").fetchone()[0]
        finally:
            con.close()
