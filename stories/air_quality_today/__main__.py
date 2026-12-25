"""Build the "Air quality today" story page.

    python -m stories.air_quality_today                        # reads publish-output/air-quality.parquet
    python -m stories.air_quality_today --bucket <bucket>      # reads latest.parquet from the public bucket
    python -m stories.air_quality_today --input <file or URL>  # any published .parquet/.csv, or a run export CSV

It writes index.html (the page), story.md (the same story as Markdown) and
summary.json (every number on the page) to publish-output/stories/air-quality-today/,
which git ignores. See stories/air_quality_today/README.md.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import requests

from pipeline.config import REPO_ROOT, load_feeds
from pipeline.publish import DEFAULT_REGION, credit_line

from .analysis import analyse
from .page import render_html, render_markdown

FEED = "air-quality"
DEFAULT_INPUT = REPO_ROOT / "publish-output" / f"{FEED}.parquet"
DEFAULT_OUT = REPO_ROOT / "publish-output" / "stories" / "air-quality-today"


def bucket_url(bucket: str, region: str = DEFAULT_REGION) -> str:
    """The newest air-quality Parquet file in the public bucket the hourly job writes to."""
    return f"https://{bucket}.s3.{region}.amazonaws.com/{FEED}/latest.parquet"


def fetch(url: str, folder: Path) -> Path:
    """Download a published file (a public https URL) into folder."""
    if not url.startswith("https://"):
        raise SystemExit(f"Only https URLs are supported: {url}")
    name = url.split("?")[0].rstrip("/").rsplit("/", 1)[-1] or "download"
    if not name.endswith((".parquet", ".csv")):
        raise SystemExit(f"Expected a .parquet or .csv URL: {url}")
    resp = requests.get(url, timeout=60)
    if resp.status_code != 200:
        raise SystemExit(f"Download failed with HTTP {resp.status_code}: {url}")
    path = folder / name
    path.write_bytes(resp.content)
    return path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m stories.air_quality_today",
                                description="Build the 'Air quality today' story page.")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--input", help="a .parquet or .csv file, or an https URL to one "
                                     f"(default: {DEFAULT_INPUT.relative_to(REPO_ROOT)})")
    src.add_argument("--bucket", help="read latest.parquet from this public S3 bucket "
                                      "(the `bucket` output of sst deploy)")
    p.add_argument("--region", default=DEFAULT_REGION, help="the bucket's AWS region")
    p.add_argument("--out", default=str(DEFAULT_OUT), help="folder for index.html, story.md "
                                                          "and summary.json")
    p.add_argument("--top", type=int, default=10, help="how many stations and cities to rank")
    args = p.parse_args(argv)

    feed = load_feeds()[FEED]
    credit = credit_line(feed)
    with tempfile.TemporaryDirectory() as tmp:
        if args.bucket:
            source = bucket_url(args.bucket, args.region)
        else:
            source = args.input or str(DEFAULT_INPUT)
        if source.startswith(("http://", "https://")):
            print(f"Downloading [{source}]")
            path = fetch(source, Path(tmp))
        else:
            path = Path(source)
            if not path.is_file():
                sys.exit(f"{path} not found. Run `python -m pipeline publish {FEED}` first, "
                         "or pass --bucket or --input (see stories/air_quality_today/README.md).")
        story = analyse(path, source=source, top=args.top)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(render_html(story, credit), encoding="utf-8")
    (out / "story.md").write_text(render_markdown(story, credit), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(story.to_dict(), indent=2, ensure_ascii=False)
                                      + "\n", encoding="utf-8")
    print(f"[{story.stations_with_aqi:,}] of [{story.stations:,}] stations have an AQI; "
          f"[{story.poor_or_worse:,}] are Poor or worse.")
    for check in story.checks:
        print(f"Check: [{check}]")
    print(f"Wrote [{out / 'index.html'}] (open it in a browser), story.md and summary.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
