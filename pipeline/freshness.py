"""Check that the published files are recent: python -m pipeline freshness air-quality ...

Reads each feed's public latest.json and compares its fetched_at with the feed's
``stale_after``. It needs no key, no AWS login and no Indian network, so GitHub can
run it on a schedule (.github/workflows/freshness.yml).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import requests

from .config import Feed


def check_feed(feed: Feed, base_url: str, *, session: Any = requests,
               now: datetime | None = None) -> tuple[bool, str]:
    """(is it recent?, one line saying why)."""
    now = now or datetime.now(timezone.utc)
    limit = feed.max_age
    if limit is None:
        return False, "no stale_after in its feed file"
    try:
        resp = session.get(f"{base_url.rstrip('/')}/{feed.name}/latest.json", timeout=30)
        if resp.status_code != 200:
            return False, f"latest.json answered HTTP {resp.status_code}"
        manifest = resp.json()
        fetched = datetime.fromisoformat(manifest["fetched_at"].replace("Z", "+00:00"))
        rows = manifest["rows"]
    except (requests.RequestException, ValueError, KeyError) as exc:
        return False, f"couldn't read latest.json: {type(exc).__name__}"
    age = (now - fetched).total_seconds() / 3600
    return now - fetched <= limit, (f"{rows} rows, fetched {age:.1f} hours ago "
                                    f"(limit {limit.total_seconds() / 3600:.0f})")
