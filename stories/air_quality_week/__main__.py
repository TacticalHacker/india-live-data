"""python -m stories.air_quality_week --bucket <bucket>   (or --days-dir <folder>)"""
from __future__ import annotations

from pipeline.config import load_feeds
from stories.trends import TrendCommand

from .story import AirQualityWeek

if __name__ == "__main__":
    raise SystemExit(TrendCommand(AirQualityWeek(), load_feeds()["air-quality"]).run())
