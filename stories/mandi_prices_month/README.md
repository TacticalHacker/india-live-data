# Story: how did mandi prices move this month?

Compares wholesale prices at the start and end of the last 30 days: onion, potato and
tomato day by day, then the biggest rises and falls among all commodities.

```bash
python -m stories.mandi_prices_month --bucket india-live-data   # the public day files
python -m stories.mandi_prices_month --days-dir <folder>        # or YYYY-MM-DD.parquet files you have
```

It writes `index.html` and `summary.json` to `publish-output/stories/mandi-prices-month/`.
`--end 2026-12-31` picks another last day; the default is yesterday in India.

## How the numbers are made

- Prices are Agmarknet's modal (most common) wholesale prices, in rupees per quintal. The
  page divides by 100 to show rupees per kg.
- **Like with like.** Only a market, variety and grade that reported in both the first 7
  and the last 7 days counts. We take the middle price at each end, work out the change,
  and show the middle of those changes for each commodity. So a market that starts or
  stops reporting doesn't look like a price change.
- A commodity is ranked only if at least 5 markets can be compared.

## Until there is enough history

It needs prices on at least 4 days in each of the two 7-day ends. Until then the page says
how many days there are. Day files start with the first deploy that has them, so the first
real page comes about four weeks later.

No personal data: prices are per market.
