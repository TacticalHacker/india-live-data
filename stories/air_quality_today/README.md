# Story: air quality today

**Who is breathing the worst air right now, and what is causing it?**

This story reads one snapshot of CPCB's real-time air quality feed (the file the
hourly job publishes) and builds a one-page report that answers, in plain words:

1. How many monitoring stations are in each AQI band, from Good to Severe, and what
   share are Poor or worse.
2. Which stations have the worst air, and which cities and states.
3. Which cities have the cleanest air.
4. Which pollutant is driving the AQI at most stations (PM2.5, PM10, ozone and so on).
5. What to be careful about in that day's data (stations with too few readings,
   stale stations, values that don't look like index values).

The findings are written by the script from the data, not by hand, so the page
always says what that day's file says. A local run publishes nothing: the page
lands in `publish-output/stories/air-quality-today/`, which git ignores. The Story workflow builds it every
morning and uploads it to the public bucket.

## How to run it

You need the repo's Python setup (README, "Setup"). From the repo root:

### Option A: from the deployed hourly job (S3)

After you deploy (README, "Deploy the scheduled jobs") and the job has run once, the
newest file is at `https://<bucket>.s3.ap-south-1.amazonaws.com/air-quality/latest.parquet`.
The bucket is public, so no AWS login is needed to read it:

```bash
python -m stories.air_quality_today --bucket <bucket output of sst deploy>
```

### Option B: from your laptop, without deploying

On an Indian network, with your data.gov.in key in `.env`:

```bash
python -m pipeline publish air-quality       # writes publish-output/air-quality.parquet (no upload)
python -m stories.air_quality_today          # reads that file by default
```

### Option C: any file you already have

```bash
python -m stories.air_quality_today --input publish-output/air-quality.csv
python -m stories.air_quality_today --input probe-output/csv/air-quality.csv   # from `run export`
```

Then open `publish-output/stories/air-quality-today/index.html` in a browser.
The same folder has `story.md` (the story as Markdown) and `summary.json` (every
number on the page).

On Windows (cmd), put `.venv\Scripts\python.exe` in place of `python`.

## How the numbers are made

Each row of the feed is one pollutant at one station, with a min, max and
average value. We read the average as that pollutant's **sub-index** on CPCB's
0-500 scale, and follow CPCB's National AQI rules:

- A station's **AQI** is its highest sub-index. That pollutant is its **main
  (prominent) pollutant**.
- A station gets an AQI only if it reports **at least 3 pollutants**, and one of them
  is **PM2.5 or PM10**. Other stations are counted but not ranked.
- A **city's** or **state's** number is the **median** (middle) of its stations, so
  one busy junction doesn't speak for a whole city. Cities are grouped by city and
  state, because some city names exist in two states.
- If a station sent the same pollutant twice, the newest reading wins.
- A station whose last update is more than 3 hours older than the newest is
  counted as **stale**. The published file can hold readings from the last few hours for
  stations missing from the newest pull (`docs/design/infra.md`, "Short pulls").

Bands (CPCB): Good 0-50, Satisfactory 51-100, Moderate 101-200, Poor 201-300,
Very Poor 301-400, Severe 401-500.

### What we're not sure of

data.gov.in doesn't document the units of `avg_value`. The feed is called an
"Air Quality Index", so we treat the values as sub-indices. The script checks
this every run and prints a warning on the page if it looks wrong, for example
readings above 500, or CO values that look like a concentration in mg/m3. If
your first real run shows those warnings, tell us and we'll switch the method.

This is a **snapshot**, not CPCB's 24-hour average, so it can differ from CPCB's
daily AQI bulletin. One day's snapshot can't show trends; once the job has
run for a few weeks, the dated copies in the bucket make a "this week vs last
week" story possible.

## Personal data

None. The feed is station-level air quality (station names, cities, readings),
with no information about people. The page and `summary.json` only hold
station, city and state level numbers.

## Source and licence

Data: Central Pollution Control Board (CPCB), "Real-time Air Quality Index from
various locations", Open Government Data Platform India (data.gov.in), under the
Government Open Data License - India (GODL). The page prints the full credit
line from `pipeline.publish.credit_line`.

## Code

- `analysis.py`: the DuckDB queries (load, clean, station AQI, rankings, checks)
- `page.py`: the plain-language sentences, the HTML page and the Markdown
- `page.css`, `page.js`: the page's look (light and dark) and its interaction: picking a
  station, searching, sorting and filtering. `page.py` puts both inside `index.html`, so
  the page stays one file that loads nothing else, and it still reads without JavaScript
- `__main__.py`: the command line
- Tests: `tests/test_story_air_quality.py`, with made-up towns and values only
