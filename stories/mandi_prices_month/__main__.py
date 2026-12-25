"""python -m stories.mandi_prices_month --bucket <bucket>   (or --days-dir <folder>)"""
from __future__ import annotations

from pipeline.config import load_feeds
from stories.trends import TrendCommand

from .story import MandiPricesMonth

if __name__ == "__main__":
    raise SystemExit(TrendCommand(MandiPricesMonth(), load_feeds()["mandi-prices"]).run())
