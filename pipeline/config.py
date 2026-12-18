"""Load feed configs from feeds/*.yaml."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
REPO_ROOT = Path(__file__).resolve().parent.parent
FEEDS_DIR = REPO_ROOT / "feeds"


@dataclass
class Feed:
    name: str
    title: str
    resource_id: str
    provider: str = ""
    schedule: str = "daily"
    stale_after: str = ""
    natural_key: list[str] = field(default_factory=list)
    path: Path | None = None

    @property
    def configured(self) -> bool:
        return bool(UUID_RE.match(self.resource_id or ""))


def load_feed(path: Path) -> Feed:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    missing = [k for k in ("name", "title", "resource_id") if k not in raw]
    if missing:
        raise ValueError(f"{path.name}: missing {', '.join(missing)}")
    rid = str(raw["resource_id"]).strip()
    if rid.upper() != "TODO" and not UUID_RE.match(rid):
        raise ValueError(f"{path.name}: resource_id {rid!r} is not a UUID (or TODO)")
    return Feed(
        name=str(raw["name"]),
        title=str(raw["title"]),
        resource_id=rid,
        provider=str(raw.get("provider", "")),
        schedule=str(raw.get("schedule", "daily")),
        stale_after=str(raw.get("stale_after", "")),
        natural_key=[str(k) for k in (raw.get("natural_key") or [])],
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
