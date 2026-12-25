# Story: which city's air got worse this week?

Compares the last 7 days with the 7 before: the cities whose air got worse and better, and
the middle station in the country day by day.

```bash
python -m stories.air_quality_week --bucket india-live-data   # the public day files
python -m stories.air_quality_week --days-dir <folder>        # or YYYY-MM-DD.parquet files you have
```

It writes `index.html` and `summary.json` to `publish-output/stories/air-quality-week/`.
`--end 2026-12-31` picks another last day; the default is yesterday in India.

## How the numbers are made

- Each hourly reading gets an AQI by the same rule as
  [Air quality today](../air_quality_today/README.md): the highest pollutant index, if the
  station reports at least 3 pollutants including PM2.5 or PM10.
- A station's day is the middle of its hours (at least 6), its week the middle of its days
  (at least 4), and a city's week the middle of its stations.
- **Like with like.** Only stations with enough days in both weeks count, so a station that
  goes offline doesn't look like cleaner air.
- These are not CPCB's official daily numbers, and weather moves them a lot from week to week.

## Until there is enough history

Until two weeks have at least 4 usable days each, the page says how far along we are. Day
files start with the first deploy that has them, so expect about 11 days or more.

No personal data: readings are per station.
