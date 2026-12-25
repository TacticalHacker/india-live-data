"""Scheduled Lambda: publish one feed to the public S3 bucket.

SST's Cron starts this with an event like ``{"feed": "air-quality"}``. All the
work happens in ``pipeline.publish``, so the same job runs on a laptop with
``python -m pipeline publish air-quality --upload``.

Settings come from environment variables that sst.config.ts sets:

* ``DATAGOV_API_KEY_PARAM``: the name of the SSM Parameter Store SecureString
  that holds the data.gov.in key, for example
  ``/india-live/prod/data-gov-in-api-key``. The Lambda reads it at run time with
  its own IAM role (allowed to read that one parameter only) and keeps it in
  memory for as long as the container lives. The key itself is never in the
  code, the SST state or the Lambda's settings.
* ``DATA_BUCKET``: the bucket SST created. The Lambda writes to it with its own
  IAM role (SST's ``link`` grants that), so there are no storage keys.

``DATAGOV_API_KEY``, if set, wins over the parameter. That's only for running the
handler locally; the deployed Lambda doesn't set it.

The key is never printed: the client redacts it from every error message.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Mapping

from pipeline.api import DataGovClient
from pipeline.config import load_feeds
from pipeline.publish import S3Target, publish_feed

# One read of Parameter Store per container, not per run: warm Lambda runs reuse it.
_cached_key: dict[str, str] = {}


def get_api_key(env: Mapping[str, str] | None = None, ssm_client: Any = None) -> str:
    """The data.gov.in key: DATAGOV_API_KEY if set, else the SecureString parameter."""
    env = os.environ if env is None else env
    direct = (env.get("DATAGOV_API_KEY") or "").strip()
    if direct:
        return direct
    name = (env.get("DATAGOV_API_KEY_PARAM") or "").strip()
    if not name:
        raise RuntimeError("Set DATAGOV_API_KEY_PARAM to the Parameter Store name of the "
                           "data.gov.in key (see README.md, 'Deploy the scheduled jobs')")
    if name in _cached_key:
        return _cached_key[name]
    if ssm_client is None:
        import boto3  # in the Lambda runtime and in requirements.txt
        ssm_client = boto3.client("ssm")
    try:
        resp = ssm_client.get_parameter(Name=name, WithDecryption=True)
    except Exception as exc:  # noqa: BLE001 - name the parameter, never the value
        raise RuntimeError(f"Couldn't read the data.gov.in key from Parameter Store "
                           f"parameter {name}: {type(exc).__name__}") from exc
    value = str(resp["Parameter"]["Value"]).strip()
    if not value:
        raise RuntimeError(f"Parameter Store parameter {name} is empty")
    _cached_key[name] = value
    return value


def handler(event: dict[str, Any] | None, context: Any = None) -> dict[str, Any]:
    feed_name = (event or {}).get("feed") or os.environ.get("FEED", "")
    feeds = load_feeds()
    if feed_name not in feeds:
        raise ValueError(f"Unknown feed {feed_name!r}. Known: {', '.join(feeds)}")
    key = get_api_key()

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
    print(", ".join(f"{name}: [{value}]" for name, value in summary.items()))
    return summary
