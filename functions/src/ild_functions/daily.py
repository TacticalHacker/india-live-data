"""Daily Lambda: publish one feed to the public S3 bucket.

SST's Cron starts this with an event like ``{"feed": "air-quality"}``. All the
work happens in ``pipeline.publish``, so the same job runs on a laptop with
``python -m pipeline publish air-quality --upload``.

Settings come from environment variables that sst.config.ts sets:

* ``DATAGOV_API_KEY``: from the SST secret ``DatagovApiKey``
* ``DATA_BUCKET``: the bucket SST created. The Lambda writes to it with its own
  IAM role (SST's ``link`` grants that), so there are no storage keys.

The key is never printed: the client redacts it from every error message.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from pipeline.api import DataGovClient
from pipeline.config import load_feeds
from pipeline.publish import S3Target, publish_feed


def handler(event: dict[str, Any] | None, context: Any = None) -> dict[str, Any]:
    feed_name = (event or {}).get("feed") or os.environ.get("FEED", "")
    feeds = load_feeds()
    if feed_name not in feeds:
        raise ValueError(f"Unknown feed {feed_name!r}. Known: {', '.join(feeds)}")
    key = os.environ.get("DATAGOV_API_KEY", "").strip()
    if not key:
        raise RuntimeError("DATAGOV_API_KEY is not set (SST secret DatagovApiKey)")

    client = DataGovClient(key, log=print)
    # /tmp is the only writable place in Lambda, and it survives between warm runs,
    # so use a fresh folder each time and remove it afterwards.
    out_dir = Path(tempfile.mkdtemp(prefix=f"{feed_name}-", dir=os.environ.get("TMPDIR", "/tmp")))
    try:
        result = publish_feed(client, feeds[feed_name], out_dir, target=S3Target.from_env(),
                              log=print)
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)
    summary = {"feed": result.feed, "rows": result.rows, "fetched_at": result.fetched_at,
               "requests": result.requests, "uploaded": result.uploaded}
    print(summary)
    return summary
