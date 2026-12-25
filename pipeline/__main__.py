"""Command line: python -m pipeline {check,probe,find,export,publish,freshness} ..."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from .api import DEFAULT_BASE_URL, ApiError, DataGovClient
from .config import FEEDS_DIR, UUID_RE, Feed, load_feeds
from .envfile import PLACEHOLDER_VALUES, load_env_file
from .freshness import check_feed
from .probe import DEFAULT_PAGE_SIZES, check_reachability, probe_feed, save_results
from .publish import (DEFAULT_MAX_ROWS, DEFAULT_PAGE_SIZE, DEFAULT_REGION, PublishError, S3Target,
                      publish_feed)

KEY_ENV = "DATAGOV_API_KEY"


def _client(args, need_key: bool) -> DataGovClient:
    key = os.environ.get(KEY_ENV, "").strip()
    if key.lower() in PLACEHOLDER_VALUES:
        key = ""
    if need_key and not key:
        sys.exit(f"{KEY_ENV} is not set. Copy .env.example to .env and put your key in it "
                 "(see README.md, 'Get an API key').")
    base = os.environ.get("DATAGOV_BASE_URL", DEFAULT_BASE_URL)
    return DataGovClient(key or None, base_url=base, min_interval=args.interval,
                         log=lambda m: print(m, flush=True))


def cmd_check(args) -> int:
    feeds = load_feeds(Path(args.feeds_dir))
    client = _client(args, need_key=False)
    rows = check_reachability(client, feeds.get("air-quality"))
    good = True
    for r in rows:
        mark = {True: "[OK]  ", False: "[FAIL]", None: "[SKIP]"}[r["ok"]]
        detail = r.get("detail") or f"{r.get('kind')}: {r.get('message', '')[:120]}"
        secs = f" ([{r['seconds']}]s)" if r.get("seconds") is not None else ""
        print(f"{mark} [{r['check']}]{secs}: [{detail}]")
        good = good and r["ok"] is not False
    if not good:
        print("\nThe API did not answer from this machine. If this is a timeout or a refused "
              "connection, check that you are on an Indian network without a VPN.")
    return 0 if good else 1


def cmd_probe(args) -> int:
    feeds = load_feeds(Path(args.feeds_dir))
    selected: list[Feed] = []
    for name in args.feeds or []:
        if UUID_RE.match(name):
            # We don't know what an unlisted resource holds, so treat it as not public:
            # its report leaves out example values.
            selected.append(Feed(name=f"adhoc-{name[:8]}", title="", resource_id=name,
                                 public=False))
        elif name in feeds:
            selected.append(feeds[name])
        else:
            sys.exit(f"Unknown feed {name!r}. Known: {', '.join(feeds)} (or pass a resource id)")
    if not selected:
        selected = list(feeds.values())
    sizes = tuple(int(s) for s in args.page_sizes.split(","))
    client = _client(args, need_key=True)
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out) / run_id
    results = []
    for feed in selected:
        results.append(probe_feed(client, feed, out_dir, page_sizes=sizes,
                                  timing_pages=args.timing_pages))
    md, js = save_results(out_dir, results, run_id)
    print(f"\n[{client.requests_made}] requests made. Report: [{md}]\nDetails: [{js}]")
    print(md.read_text(encoding="utf-8").split("\n## ")[0])
    return 0 if all(r.get("reachable") or r.get("skipped") for r in results) else 1


def cmd_find(args) -> int:
    client = _client(args, need_key=True)
    words = [w.lower() for w in args.words]
    found = 0
    for page in range(args.pages):
        try:
            r = client.lists(offset=page * args.page_size, limit=args.page_size)
        except ApiError as e:
            print(f"Catalogue request failed: [{e.kind}]: [{e.args[0][:150]}]")
            return 1
        recs = r.records
        if not recs:
            break
        for rec in recs:
            title = str(rec.get("title") or "")
            if all(w in title.lower() for w in words):
                found += 1
                fields = ", ".join(str(f.get("id")) for f in rec.get("field") or []
                                   if isinstance(f, dict))
                print(f"[{rec.get('index_name')}]  [{title}]\n    updated [{rec.get('updated_date')}]; "
                      f"fields: [{fields[:200]}]")
                if found >= args.max_matches:
                    return 0
        print(f"(searched [{(page + 1) * args.page_size}] of [{r.total}] resources, newest updates first)",
              flush=True)
    if not found:
        print("No title matched. Try fewer words, or more pages with --pages.")
    return 0


def _excel_safe(value):
    """Stop Excel running a feed value as a formula: put ' before text starting = + - @.

    Plain numbers such as -5 or +91 stay as they are.
    """
    if not isinstance(value, str) or len(value) < 2 or value[0] not in "=+-@\t\r":
        return value
    try:
        float(value)
        return value
    except ValueError:
        return "'" + value


def cmd_export(args) -> int:
    """Write the newest saved sample of each feed as a CSV that Excel opens."""
    root = Path(args.out)
    newest: dict[str, Path] = {}
    # Run folders are named by time, so sorting them puts the newest last.
    for path in sorted(root.glob("*/raw/*/sample.jsonl.gz")):
        newest[path.parent.name] = path
    if not newest:
        print(f"No samples under [{root}]. Run 'run probe' first.")
        return 1
    out_dir = root / "csv"
    out_dir.mkdir(parents=True, exist_ok=True)
    for feed, path in sorted(newest.items()):
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
        columns: list[str] = []
        for row in rows:
            columns += [k for k in row if k not in columns]
        target = out_dir / f"{feed}.csv"
        # utf-8-sig so Excel shows Hindi and other scripts correctly.
        with open(target, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns)
            writer.writeheader()
            writer.writerows({k: _excel_safe(v) for k, v in row.items()} for row in rows)
        print(f"[{target}]  [{len(rows)}] rows, from run [{path.parents[2].name}]")
    if "udyam-registrations" in newest:
        print("\nudyam-registrations.csv holds enterprise names and addresses: keep it private.")
    print(f"\nOpen the files in Excel, or open the folder with: start [{out_dir}]")
    return 0


def cmd_publish(args) -> int:
    """Fetch whole feeds and write Parquet + CSV; with --upload, copy them to S3."""
    feeds = load_feeds(Path(args.feeds_dir))
    unknown = [n for n in args.feeds if n not in feeds]
    if unknown:
        sys.exit(f"Unknown feed {', '.join(unknown)}. Known: {', '.join(feeds)}")
    target = None
    if args.upload:
        try:
            target = S3Target.from_env()
        except PublishError as e:
            sys.exit(str(e))
    client = _client(args, need_key=True)
    failed = 0
    for name in args.feeds:
        print(f"[{name}]:", flush=True)
        try:
            result = publish_feed(client, feeds[name], Path(args.out) / name, target=target,
                                  page_size=args.page_size, max_rows=args.max_rows,
                                  log=lambda m: print(m, flush=True))
        except (PublishError, ApiError) as e:
            print(f"  FAILED: [{e}]")
            failed += 1
            continue
        for kind, path in result.files.items():
            print(f"  [{kind}]: [{path}]")
    return 1 if failed else 0


def cmd_freshness(args) -> int:
    """Are the published files recent? Exit 1 if any feed's latest.json is missing or old."""
    feeds = load_feeds(Path(args.feeds_dir))
    unknown = [n for n in args.feeds if n not in feeds]
    if unknown:
        sys.exit(f"Unknown feed {', '.join(unknown)}. Known: {', '.join(feeds)}")
    base = S3Target(bucket=args.bucket, region=args.region).public_base_url
    good = True
    for name in args.feeds:
        ok, detail = check_feed(feeds[name], base)
        print(f"{'[OK]   ' if ok else '[STALE]'} [{name}]: [{detail}]")
        good = good and ok
    return 0 if good else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m pipeline", description=__doc__)
    p.add_argument("--feeds-dir", default=str(FEEDS_DIR))
    p.add_argument("--interval", type=float, default=1.0,
                   help="seconds between requests (default 1.0, please keep it polite)")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="one quick request: can this machine reach the API?")
    c.set_defaults(func=cmd_check)

    pr = sub.add_parser("probe", help="measure feeds (all configured feeds if none named)")
    pr.add_argument("feeds", nargs="*", help="feed names from feeds/, or a resource id")
    pr.add_argument("--page-sizes", default=",".join(map(str, DEFAULT_PAGE_SIZES)))
    pr.add_argument("--timing-pages", type=int, default=3)
    pr.add_argument("--out", default="probe-output")
    pr.set_defaults(func=cmd_probe)

    f = sub.add_parser("find", help="search the data.gov.in catalogue by title words")
    f.add_argument("words", nargs="+")
    f.add_argument("--pages", type=int, default=10)
    f.add_argument("--page-size", type=int, default=500)
    f.add_argument("--max-matches", type=int, default=20)
    f.set_defaults(func=cmd_find)

    e = sub.add_parser("export", help="write the newest sample of each feed as CSV for Excel")
    e.add_argument("--out", default="probe-output", help="the probe's output folder")
    e.set_defaults(func=cmd_export)

    pu = sub.add_parser("publish", help="fetch whole feeds, write Parquet + CSV, optionally upload")
    pu.add_argument("feeds", nargs="+", help="feed names from feeds/")
    pu.add_argument("--out", default="publish-output")
    pu.add_argument("--page-size", type=int, default=DEFAULT_PAGE_SIZE)
    pu.add_argument("--max-rows", type=int, default=DEFAULT_MAX_ROWS,
                    help="stop if a feed is bigger than this (default %(default)s)")
    pu.add_argument("--upload", action="store_true",
                    help="also upload to S3 (needs DATA_BUCKET and AWS credentials)")
    pu.set_defaults(func=cmd_publish)

    fr = sub.add_parser("freshness", help="check that the published files are recent")
    fr.add_argument("feeds", nargs="+", help="feed names from feeds/")
    fr.add_argument("--bucket", default="india-live-data")
    fr.add_argument("--region", default=DEFAULT_REGION)
    fr.set_defaults(func=cmd_freshness)

    args = p.parse_args(argv)
    # A Windows console may not be able to show every character in a dataset title.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    load_env_file()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
