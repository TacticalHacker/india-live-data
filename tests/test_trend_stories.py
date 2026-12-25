"""Tests for the trend stories. All towns, markets, crops' prices and readings are made up."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import duckdb
import pytest

from pipeline.config import load_feeds
from pipeline.publish import write_outputs
from stories.air_quality_week.story import AirQualityWeek
from stories.mandi_prices_month.story import MandiPricesMonth
from stories.trends import BucketDays, LineChart, TrendCommand

END = date(2026, 12, 30)


class DayWriter:
    """Writes day files through the real publish code, so types match the real ones."""

    def __init__(self, folder, feed_name):
        self.folder, self.feed = folder, load_feeds()[feed_name]

    def write(self, day, rows):
        at = datetime(day.year, day.month, day.day, 6, tzinfo=timezone.utc)
        result = write_outputs(rows, self.feed, self.folder / "work", at)
        path = self.folder / f"{day}.parquet"
        result.files["parquet"].rename(path)
        return path


def price(day, market, commodity, value, state="Testland"):
    return {"state": state, "district": "Testpur", "market": market, "commodity": commodity,
            "variety": "Local", "grade": "FAQ", "arrival_date": day.strftime("%d/%m/%Y"),
            "min_price": "1", "max_price": "9", "modal_price": str(value)}


def mandi_files(tmp_path, days=30):
    w = DayWriter(tmp_path, "mandi-prices")
    files = []
    for n in range(30 - days, 30):
        day = END - timedelta(days=29 - n)
        late = n >= 23
        rows = [price(day, f"M{i}", "Onion", 1000 * (i + 1) * (1.2 if late else 1))
                for i in range(6)]
        rows += [price(day, f"M{i}", "Tomato", 500 if late else 1000) for i in range(5)]
        rows += [price(day, f"M{i}", "Rice", 3000) for i in range(5)]
        rows += [price(day, "M1", "Saffron", 100 if late else 10)]        # one market only
        # A very expensive market that only reports at the end must not look like a rise.
        rows += [price(day, "Newcomer", "Rice", 90000)] if late else []
        files.append(w.write(day, rows))
    return files


@pytest.fixture(scope="session")
def mandi_month(tmp_path_factory):
    return mandi_files(tmp_path_factory.mktemp("mandi"))


@pytest.fixture(scope="session")
def air_fortnight(tmp_path_factory):
    return air_files(tmp_path_factory.mktemp("air"))


def test_mandi_compares_the_same_markets(mandi_month):
    t = MandiPricesMonth().analyse(mandi_month, END, "x")
    assert t.waiting is None
    n = t.numbers
    assert [(s["commodity"], round(s["change"])) for s in n["staples"]] == [
        ("Onion", 20), ("Tomato", -50)]
    assert [r["commodity"] for r in n["risers"]] == ["Onion"]       # no Rice, no Saffron
    assert [r["commodity"] for r in n["fallers"]] == ["Tomato"]
    assert (n["commodities"], n["up"], n["down"]) == (3, 1, 1)
    assert "Onion rose 20%" in t.points[0] and "Tomato fell 50%" in t.points[1]
    assert len(n["staples"][0]["days"]) == 30


def test_mandi_waits_for_enough_days(tmp_path):
    story = MandiPricesMonth()
    assert "no days of prices yet" in story.analyse([], END, "x").waiting
    t = story.analyse(mandi_files(tmp_path, days=10), END, "x")
    assert "10 of the 30 days" in t.waiting and t.points == []


def readings(day, station, city, aqi, hours=8, pollutants=("PM2.5", "NO2", "CO")):
    return [{"country": "India", "state": "State A", "city": city, "station": station,
             "last_update": f"{day:%d-%m-%Y} {h:02}:00:00", "latitude": "1", "longitude": "1",
             "pollutant_id": p, "min_value": "1", "max_value": "2",
             "avg_value": str(aqi if p == "PM2.5" else 5)} for h in range(hours) for p in pollutants]


def air_files(tmp_path, days=14):
    w = DayWriter(tmp_path, "air-quality")
    files = []
    for n in range(14 - days, 14):
        day, this = END - timedelta(days=13 - n), n >= 7
        rows = readings(day, "T1", "Testpur", 250 if this else 150)
        rows += readings(day, "S1", "Samplegarh", 80 if this else 120)
        rows += readings(day, "S2", "Samplegarh", 60 if this else 100)
        rows += readings(day, "Short", "Fewhours", 400 if this else 10, hours=3)
        rows += readings(day, "NoPM", "Nopmabad", 1, pollutants=("NO2", "SO2", "CO"))
        rows += readings(day, "Gone", "Offline", 50) if not this else []
        files.append(w.write(day, rows))
    return files


def test_air_week_ranks_cities_with_the_same_stations_in_both_weeks(air_fortnight):
    t = AirQualityWeek().analyse(air_fortnight, END, "x")
    n = t.numbers
    assert t.waiting is None and n["stations"] == 3 and n["cities"] == 2
    assert [(c["city"], c["was"], c["now"], c["change"]) for c in n["worse"]] == [
        ("Testpur", 150, 250, 100)]
    assert [(c["city"], c["was"], c["now"]) for c in n["better"]] == [("Samplegarh", 110, 70)]
    assert "Testpur (State A) got worse the most" in t.points[0] and "(Poor)" in t.points[0]
    assert len(n["daily"]) == 14
    assert "Only 3 stations" in t.checks[0]


def test_air_week_waits_for_two_weeks(tmp_path):
    t = AirQualityWeek().analyse(air_files(tmp_path, days=7), END, "x")
    assert "0 and 7 usable days" in t.waiting


@pytest.mark.parametrize("story,feed,days", [
    (MandiPricesMonth(), "mandi-prices", "mandi_month"),
    (AirQualityWeek(), "air-quality", "air_fortnight")])
def test_command_writes_a_page_and_a_summary(tmp_path, request, story, feed, days):
    folder = request.getfixturevalue(days)[0].parent
    cmd = TrendCommand(story, load_feeds()[feed],
                       now=lambda: datetime(2026, 12, 30, 19, tzinfo=timezone.utc))  # 31 Dec in India
    assert cmd.run(["--days-dir", str(folder), "--out", str(tmp_path / "out")]) == 0
    page = (tmp_path / "out" / "index.html").read_text(encoding="utf-8")
    assert "<svg" in page and "Government Open Data License" in page
    summary = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert summary["ready"] is True and summary["end"] == "2026-12-30"

    empty = tmp_path / "empty"
    empty.mkdir()
    assert cmd.run(["--days-dir", str(empty), "--out", str(tmp_path / "out2")]) == 0
    page = (tmp_path / "out2" / "index.html").read_text(encoding="utf-8")
    assert "Not enough history yet" in page and "<svg" not in page


def test_page_escapes_names_from_the_feed(tmp_path):
    story = AirQualityWeek()
    w = DayWriter(tmp_path, "air-quality")
    for n in range(14):
        day = END - timedelta(days=n)
        w.write(day, readings(day, "S", "<script>x</script>", 100 + n))
    TrendCommand(story, load_feeds()["air-quality"]).run(
        ["--days-dir", str(tmp_path), "--end", "2026-12-30", "--out", str(tmp_path / "o")])
    assert "<script>x" not in (tmp_path / "o" / "index.html").read_text(encoding="utf-8")


class Web:
    def __init__(self, answers):
        self.answers, self.urls = answers, []

    def get(self, url, timeout=None):
        self.urls.append(url)
        status = self.answers.get(url[-18:-8], 403)
        return type("R", (), {"status_code": status, "content": b"data"})()


def test_bucket_days_skips_missing_days_but_not_errors(tmp_path):
    web = Web({"2026-12-29": 200})
    found = BucketDays("https://b", tmp_path, web).files("air-quality", END - timedelta(days=2), END)
    assert [p.name for p in found] == ["2026-12-29.parquet"]
    assert web.urls[0] == "https://b/air-quality/days/2026-12-28.parquet"
    with pytest.raises(SystemExit, match="HTTP 500"):
        BucketDays("https://b", tmp_path, Web({"2026-12-30": 500})).files("air-quality", END, END)


@pytest.mark.parametrize("top", [0.4, 1, 7, 23, 50, 480, 12345])
def test_axis_ticks_cover_the_data_in_a_few_steps(top):
    ticks = LineChart.ticks(top)
    assert ticks[0] == 0 and top <= ticks[-1] and 2 <= len(ticks) <= 6


def test_day_files_read_back_as_typed_columns(tmp_path):
    path = mandi_files(tmp_path, days=1)[0]
    types = dict(duckdb.connect().execute(
        "SELECT column_name, column_type FROM (DESCRIBE SELECT * FROM read_parquet(?))",
        [str(path)]).fetchall())
    assert types["arrival_date"] == "DATE"
