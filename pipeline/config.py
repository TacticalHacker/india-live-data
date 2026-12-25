"""Load feed configs from feeds/*.yaml."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import yaml

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_AGE_RE = re.compile(r"^(\d+)([hd])$")
REPO_ROOT = Path(__file__).resolve().parent.parent


def _feeds_dir() -> Path:
    """feeds/ in the repo; in Lambda, the copy packed into the wheel as pipeline/feeds."""
    repo = REPO_ROOT / "feeds"
    return repo if repo.is_dir() else Path(__file__).resolve().parent / "feeds"


FEEDS_DIR = _feeds_dir()


@dataclass
class Feed:
    name: str
    title: str
    resource_id: str
    provider: str = ""
    schedule: str = "daily"
    stale_after: str = ""
    natural_key: list[str] = field(default_factory=list)
    # Columns that say which place a row is about. When set, latest.* is topped up with
    # recent rows for places missing from a short pull (publish.fill_latest).
    fill_by: list[str] = field(default_factory=list)
    # False for feeds that can hold personal data; the scheduled job never publishes them.
    public: bool = True
    path: Path | None = None

    @property
    def configured(self) -> bool:
        return bool(UUID_RE.match(self.resource_id or ""))

    @property
    def max_age(self) -> timedelta | None:
        """stale_after ("3h", "2d") as a timedelta; None if it isn't set."""
        m = _AGE_RE.match(self.stale_after)
        if not m:
            return None
        return timedelta(**{{"h": "hours", "d": "days"}[m[2]]: int(m[1])})


def load_feed(path: Path) -> Feed:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    missing = [k for k in ("name", "title", "resource_id") if k not in raw]
    if missing:
        raise ValueError(f"{path.name}: missing {', '.join(missing)}")
    rid = str(raw["resource_id"]).strip()
    if rid.upper() != "TODO" and not UUID_RE.match(rid):
        raise ValueError(f"{path.name}: resource_id {rid!r} is not a UUID (or TODO)")
    stale_after = str(raw.get("stale_after", ""))
    if stale_after and not _AGE_RE.match(stale_after):
        raise ValueError(f"{path.name}: stale_after {stale_after!r} should look like 3h or 2d")
    fill_by = [str(k) for k in (raw.get("fill_by") or [])]
    if fill_by and not stale_after:
        raise ValueError(f"{path.name}: fill_by needs stale_after, the age limit for filled rows")
    return Feed(
        name=str(raw["name"]),
        title=str(raw["title"]),
        resource_id=rid,
        provider=str(raw.get("provider", "")),
        schedule=str(raw.get("schedule", "daily")),
        stale_after=stale_after,
        natural_key=[str(k) for k in (raw.get("natural_key") or [])],
        fill_by=fill_by,
        public=bool(raw.get("public", True)),
        path=path,
    )


def load_feeds(feeds_dir: Path = FEEDS_DIR) -> dict[str, Feed]:
    feeds = {}
    for path in sorted(feeds_dir.glob("*.yaml")):
        feed = load_feed(path)
        if feed.name in feeds:
            raise ValueError(f"duplicate feed name {feed.name}")
        feeds[feed.name] = feed
    return feeds
