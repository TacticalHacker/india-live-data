# Data stories

A data story turns one of our published feeds into a short page that a person can
read in a couple of minutes: what the data says today, in plain words, with a few
charts and the numbers behind them.

Each story is a small Python package here. It reads a file the pipeline publishes
(Parquet or CSV, from the public bucket or a local run), does its sums in DuckDB,
and writes `index.html`, `story.md` and `summary.json` under
`publish-output/stories/<story>/` (git-ignored). The sentences are built from the
numbers, never written ahead of the data.

| Story | Question | Feed | Run |
|---|---|---|---|
| [Air quality today](air_quality_today/README.md) | Who is breathing the worst air right now, and what is causing it? | air-quality | `python -m stories.air_quality_today` |
| [Air quality this week](air_quality_week/README.md) | Which city's air got worse this week? | air-quality, day files | `python -m stories.air_quality_week --bucket <bucket>` |
| [Mandi prices this month](mandi_prices_month/README.md) | How did mandi prices move this month? | mandi-prices, day files | `python -m stories.mandi_prices_month --bucket <bucket>` |

A story that compares days reads the day files, `<feed>/days/YYYY-MM-DD.parquet`. Give it
`slug`, `title`, `method`, `window`, `analyse` and `sections` (the `TrendStory` class in
`trends.py`), and `trends.py` does the downloading, the page and the command line. Then
add it to `.github/workflows/story.yml`.

## Rules for a new story

- Read published files only (the ones `python -m pipeline publish` writes). Never
  read a feed marked `public: false`.
- Credit the source with `pipeline.publish.credit_line(feed)` on the page.
- Say what the numbers can't tell you (one snapshot, gaps, unclear units).
- Compare like with like: the same stations or markets at both ends.
- Tests use made-up data only, like `tests/test_story_air_quality.py`.
