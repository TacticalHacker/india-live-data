"""Tests for the "Air quality today" story (stories/air_quality_today).

All data here is SYNTHETIC: made-up towns ("Testpur", "Samplegarh") in made-up
states, with values chosen to exercise the rules. None of it is a real reading,
and none of it appears in the real story page, which is built from the file the
hourly job publishes.
"""
from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from pipeline.config import load_feeds
from pipeline.publish import write_outputs
from stories.air_quality_today.__main__ import bucket_url, main
from stories.air_quality_today.analysis import analyse, band
from stories.air_quality_today.page import headline, render_html, render_markdown

ROOT = Path(__file__).resolve().parent
FIELDS = ["country", "state", "city", "station", "last_update", "latitude", "longitude",
          "pollutant_id", "min_value", "max_value", "avg_value"]
NOW = "19-12-2026 10:00:00"
OLD = "19-12-2026 04:00:00"


def row(station, city, state, pollutant, avg, when=NOW):
    return {"country": "India", "state": state, "city": city, "station": station,
            "last_update": when, "latitude": "NA", "longitude": "NA", "pollutant_id": pollutant,
            "min_value": "NA", "max_value": "NA", "avg_value": avg}


def synthetic_rows():
    rows = []
    # Testpur (State A): two stations; Station 1 is Severe from PM10, Station 2 Poor from PM2.5.
    rows += [row("Testpur Station 1", "Testpur", "State A", p, v)
             for p, v in [("PM2.5", "320"), ("PM10", "450"), ("NO2", "60"), ("OZONE", "40")]]
    rows += [row("Testpur Station 2", "Testpur", "State A", p, v)
             for p, v in [("PM2.5", "250"), ("PM10", "180"), ("CO", "30")]]
    # Samplegarh (State B): one Satisfactory station, driven by ozone.
    rows += [row("Samplegarh Station", "Samplegarh", "State B", p, v)
             for p, v in [("PM2.5", "45"), ("PM10", "60"), ("OZONE", "88"), ("SO2", "NA")]]
    # Demonagar (State B): Good, but last updated 6 hours before the others (stale).
    rows += [row("Demonagar Station", "Demonagar", "State B", p, v, OLD)
             for p, v in [("PM2.5", "30"), ("PM10", "42"), ("NO2", "12")]]
    # Too few pollutants: only 2 readings.
    rows += [row("Fewpur Station", "Fewpur", "State C", p, v)
             for p, v in [("PM2.5", "400"), ("NO2", "20")]]
    # Three pollutants but no PM2.5 or PM10: no AQI either.
    rows += [row("NoPM Station", "Nopmabad", "State C", p, v)
             for p, v in [("NO2", "90"), ("SO2", "10"), ("CO", "70")]]
    return rows


def write_csv(path: Path, rows: list[dict]) -> Path:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    return path


def story_from(tmp_path, rows=None):
    return analyse(write_csv(tmp_path / "air-quality.csv", rows or synthetic_rows()))


def test_band_boundaries_follow_cpcb():
    assert [band(v) for v in (0, 50, 51, 100, 101, 200, 201, 300, 301, 400, 401, 500)] == [
        "Good", "Good", "Satisfactory", "Satisfactory", "Moderate", "Moderate",
        "Poor", "Poor", "Very Poor", "Very Poor", "Severe", "Severe"]
    assert band(None) is None


def test_station_aqi_is_the_highest_sub_index_and_names_its_pollutant(tmp_path):
    story = story_from(tmp_path)
    worst = story.worst_stations[0]
    assert worst["station"] == "Testpur Station 1"
    assert worst["aqi"] == 450
    assert worst["prominent"] == "PM10"
    assert worst["band"] == "Severe"
    samplegarh = next(s for s in story.worst_stations if s["station"] == "Samplegarh Station")
    assert samplegarh["aqi"] == 88 and samplegarh["prominent"] == "OZONE"


def test_stations_without_enough_readings_get_no_aqi(tmp_path):
    story = story_from(tmp_path)
    ranked = {s["station"] for s in story.worst_stations}
    assert "Fewpur Station" not in ranked        # only 2 pollutants
    assert "NoPM Station" not in ranked          # no PM2.5 or PM10
    assert story.stations == 6 and story.stations_with_aqi == 4
    assert any("too few readings" in c for c in story.checks)


def test_city_number_is_the_median_of_its_stations(tmp_path):
    story = story_from(tmp_path)
    testpur = story.worst_cities[0]
    assert testpur["city"] == "Testpur"
    assert testpur["aqi"] == (450 + 250) / 2
    assert testpur["stations"] == 2 and testpur["worst_station_aqi"] == 450
    assert story.cleanest_cities[0]["city"] == "Demonagar"


def test_bands_states_and_prominent_pollutants(tmp_path):
    story = story_from(tmp_path)
    counts = {b["band"]: b["stations"] for b in story.bands}
    assert counts == {"Good": 1, "Satisfactory": 1, "Moderate": 0, "Poor": 1,
                      "Very Poor": 0, "Severe": 1}
    assert story.poor_or_worse == 2
    assert [s["state"] for s in story.states_table] == ["State A", "State B"]
    assert story.states_table[0]["poor_or_worse"] == 2
    shares = {p["pollutant"]: p["stations"] for p in story.prominent}
    assert shares == {"PM10": 2, "PM2.5": 1, "OZONE": 1}


def test_stale_stations_are_counted(tmp_path):
    story = story_from(tmp_path)
    assert story.stale_stations == 1
    assert story.newest_update.startswith("2026-12-19 10:00")


def test_unit_check_flags_values_above_the_index_scale(tmp_path):
    rows = synthetic_rows() + [row("Bigpur Station", "Bigpur", "State D", p, v)
                               for p, v in [("PM2.5", "180"), ("PM10", "612"), ("NO2", "40")]]
    story = story_from(tmp_path, rows)
    assert any("above 500" in c for c in story.checks)
    assert not any("above 500" in c for c in story_from(tmp_path).checks)


def test_duplicate_rows_keep_the_newest_reading(tmp_path):
    rows = synthetic_rows() + [row("Testpur Station 1", "Testpur", "State A", "PM10", "300", OLD)]
    story = story_from(tmp_path, rows)
    assert story.worst_stations[0]["aqi"] == 450


def test_headline_and_pages_are_built_from_the_numbers(tmp_path):
    story = story_from(tmp_path)
    points = headline(story)
    assert points[0].startswith("4 monitoring stations in 3 cities across 2 states")
    assert "2 of them (50%) were in CPCB's Poor band or worse" in points[0]
    assert "Testpur Station 1 in Testpur, State A, at an AQI of 450 (Severe)" in points[1]
    credit = "Source: test credit line"
    md = render_markdown(story, credit)
    assert credit in md and "| Testpur Station 1 |" in md
    page = render_html(story, credit)
    assert page.startswith("<!DOCTYPE html>") and "<svg" in page and credit in page


def test_html_escapes_names(tmp_path):
    rows = synthetic_rows() + [row("<b>Odd</b> Station", "Odd & Co", "State E", p, v)
                               for p, v in [("PM2.5", "499"), ("PM10", "100"), ("NO2", "5")]]
    page = render_html(story_from(tmp_path, rows), "credit")
    assert "<b>Odd</b>" not in page and "&lt;b&gt;Odd&lt;/b&gt;" in page


def page_data(page: str) -> dict:
    """The JSON that page.js reads."""
    return json.loads(re.search(r"<script type='application/json' id='data'>(.*?)</script>",
                                page, re.S).group(1))


def test_every_station_carries_its_own_readings_highest_first(tmp_path):
    story = story_from(tmp_path)
    assert len(story.all_stations) == story.stations == 6
    assert story.all_stations[0]["station"] == "Testpur Station 1"
    assert story.all_stations[0]["readings"][0] == {"pollutant": "PM10", "value": 450.0}
    assert [s["aqi"] for s in story.all_stations[-2:]] == [None, None]  # no AQI: listed last
    samplegarh = next(s for s in story.all_stations if s["station"] == "Samplegarh Station")
    assert "SO2" not in {r["pollutant"] for r in samplegarh["readings"]}  # its value was NA


def test_page_lists_every_station_and_loads_nothing_from_elsewhere(tmp_path):
    page = render_html(story_from(tmp_path), "credit")
    data = page_data(page)
    assert [s["name"] for s in data["stations"]][0] == "Testpur Station 1"
    assert page.count("class='pick'") == len(data["stations"]) == 6
    assert not re.search(r"""(src|href)\s*=|@import|url\(""", page)


def test_a_name_cannot_close_the_data_script(tmp_path):
    name = "</script><script>alert(1)</script>"
    rows = synthetic_rows() + [row(name, "Odd", "State E", p, v)
                               for p, v in [("PM2.5", "499"), ("PM10", "100"), ("NO2", "5")]]
    page = render_html(story_from(tmp_path, rows), "credit")
    assert name not in page
    assert page_data(page)["stations"][0]["name"] == name


def test_a_one_state_snapshot_names_the_state_and_skips_the_states_table(tmp_path):
    rows = [r for r in synthetic_rows() if r["state"] == "State A"]
    story = story_from(tmp_path, rows)
    assert "in 1 city across 1 state (State A) sent" in headline(story)[0]
    assert "<h2>States</h2>" not in render_html(story, "credit")
    assert "<h2>States</h2>" in render_html(story_from(tmp_path), "credit")


def test_a_snapshot_with_no_aqi_still_builds_a_page(tmp_path):
    story = story_from(tmp_path, [row("Fewpur Station", "Fewpur", "State C", "PM2.5", "100")])
    assert story.stations_with_aqi == 0
    assert "no story to tell" in headline(story)[0]
    assert "<!DOCTYPE html>" in render_html(story, "credit")


def test_reads_the_files_the_daily_job_publishes(tmp_path):
    """End to end: synthetic rows -> pipeline.publish.write_outputs -> Parquet and CSV -> story."""
    feed = load_feeds()["air-quality"]
    fetched = datetime(2026, 12, 19, 4, 30, tzinfo=timezone.utc)
    result = write_outputs(synthetic_rows(), feed, tmp_path / "pub", fetched)
    for kind in ("parquet", "csv"):
        story = analyse(result.files[kind])
        assert story.stations_with_aqi == 4, kind
        assert story.worst_stations[0]["station"] == "Testpur Station 1", kind
        assert story.newest_update.startswith("2026-12-19 10:00"), kind


def test_cli_writes_the_page_markdown_and_summary(tmp_path, capsys):
    src = write_csv(tmp_path / "air-quality.csv", synthetic_rows())
    out = tmp_path / "out"
    assert main(["--input", str(src), "--out", str(out)]) == 0
    assert (out / "index.html").is_file() and (out / "story.md").is_file()
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["stations_with_aqi"] == 4 and summary["poor_or_worse"] == 2
    assert "data.gov.in" in (out / "story.md").read_text(encoding="utf-8")
    assert "Poor or worse" in capsys.readouterr().out


def test_bucket_url_points_at_latest_parquet():
    assert bucket_url("ild-data") == \
        "https://ild-data.s3.ap-south-1.amazonaws.com/air-quality/latest.parquet"


def test_a_file_with_few_stations_is_marked_partial(tmp_path):
    # Like 19 Dec 2026: a handful of stations from one state instead of several hundred.
    story = story_from(tmp_path)
    assert story.partial
    assert story.checks[0].startswith("This file has only 6 stations in 3 states")
    page = render_html(story, "credit")
    assert "Partial data." in page
    assert "> **Partial data.**" in render_markdown(story, "credit")


def test_a_full_looking_file_is_not_marked_partial(tmp_path):
    rows = []
    for i in range(210):
        rows += [row(f"Synthetic Station {i}", f"Testcity {i % 40}", f"State {i % 12}", p, v)
                 for p, v in [("PM2.5", "120"), ("PM10", "90"), ("NO2", "30")]]
    story = story_from(tmp_path, rows)
    assert not story.partial
    assert "Partial data." not in render_html(story, "credit")
