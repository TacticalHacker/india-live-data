"""The numbers and words behind "Which city's air got worse this week?".

Every hourly reading gets an AQI by the same rules as the "Air quality today" story. A
station's day is the middle of its hours, its week the middle of its days, and a city's
week the middle of its stations. Only stations with enough days in both weeks count, so
a station that went offline doesn't look like cleaner air.
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb

from stories.air_quality_today.analysis import (FULL_MIN_STATIONS, MIN_POLLUTANTS, PM_POLLUTANTS,
                                                band)
from stories.trends import LineChart, Trend, day_name, table

WEEK = 7
MIN_HOURS = 6     # hourly readings a station needs for a day to count
MIN_DAYS = 4      # days a station needs in each week
TOP = 10


def _city(rec: dict[str, Any]) -> str:
    return rec["city"] if rec["city"] == rec["state"] else f"{rec['city']} ({rec['state']})"


def _rounded(rec: dict[str, Any]) -> dict[str, Any]:
    """Whole AQI numbers, with the change taken from them so the page always adds up."""
    was, now = int(rec["was"] + 0.5), int(rec["now"] + 0.5)
    return {**rec, "was": was, "now": now, "change": now - was}


class AirQualityWeek:
    slug = "air-quality-week"
    title = "Which city's air got worse this week?"
    method = (
        "Each hourly reading gets an air quality index (AQI) by CPCB's rule: the highest "
        f"pollutant index, if a station reports at least {MIN_POLLUTANTS} pollutants including "
        "PM2.5 or PM10. A station's day is the middle of its hourly AQIs (at least "
        f"{MIN_HOURS} hours), its week is the middle of its days (at least {MIN_DAYS} days), and a "
        "city's week is the middle of its stations. Only stations with enough days in both weeks "
        "are used, so the two weeks compare the same places. These are not CPCB's official daily "
        "numbers. Weather moves air quality a lot, so one week's change isn't a trend.")

    def window(self, end: date) -> tuple[date, date]:
        # One extra day: readings from late on the last day are fetched after midnight.
        return end - timedelta(days=2 * WEEK - 1), end + timedelta(days=1)

    def analyse(self, files: list[Path], end: date, source: str) -> Trend:
        start, this_week = end - timedelta(days=2 * WEEK - 1), end - timedelta(days=WEEK - 1)
        trend = Trend(source=source, numbers={"start": start, "this_week": this_week, "end": end})
        need = (f"This story compares two weeks and needs at least {MIN_DAYS} days in each, with "
                f"{MIN_HOURS} or more hourly readings a day.")
        if not files:
            trend.waiting = f"{need} There are no days of readings yet."
            return trend
        con = duckdb.connect()
        try:
            self._load(con, files, start, end)
            before, after = con.execute(
                "SELECT count(DISTINCT day) FILTER (day < $1), count(DISTINCT day) "
                "FILTER (day >= $1) FROM station_days", [this_week]).fetchone()
            trend.numbers["days"] = {"last_week": before, "this_week": after}
            self._compare(con, this_week)
            stations = [_rounded(r) for r in self._records(con, "SELECT * FROM weeks")]
            if not stations:
                trend.waiting = (f"{need} So far the two weeks to {day_name(end)} have {before} "
                                 f"and {after} usable days.")
                return trend
            cities = [_rounded(r) for r in self._records(con, """
                SELECT city, state, median(was) AS was, median(now) AS now, count(*) AS stations
                FROM weeks WHERE city IS NOT NULL GROUP BY city, state""")]
            overall = _rounded(self._records(
                con, "SELECT median(was) AS was, median(now) AS now FROM weeks")[0])
            days = con.execute("SELECT day, median(aqi) FROM station_days "
                               "SEMI JOIN weeks USING (state, city, station) "
                               "GROUP BY day ORDER BY day").fetchall()
        finally:
            con.close()
        cities.sort(key=lambda r: (-r["change"], r["city"]))
        trend.numbers.update(
            stations=len(stations), cities=len(cities), overall=overall, daily=days,
            worse=[c for c in cities if c["change"] > 0][:TOP],
            better=[c for c in reversed(cities) if c["change"] < 0][:TOP],
            cities_worse=sum(c["change"] > 0 for c in cities),
            cities_better=sum(c["change"] < 0 for c in cities))
        trend.points = self._points(trend.numbers)
        if len(stations) < FULL_MIN_STATIONS:
            trend.checks.append(f"Only {len(stations)} stations had enough readings in both weeks. "
                                "CPCB's feed has several hundred, so many places are missing.")
        return trend

    @staticmethod
    def _load(con: duckdb.DuckDBPyConnection, files: list[Path], start: date, end: date) -> None:
        pm = ", ".join(f"'{p}'" for p in PM_POLLUTANTS)
        con.execute(f"""
            CREATE TABLE station_days AS
            WITH readings AS (
                SELECT state, city, station,
                       upper(replace(pollutant_id, ' ', '')) AS pollutant,
                       TRY_CAST(avg_value AS DOUBLE) AS value,
                       COALESCE(TRY_CAST(last_update AS TIMESTAMP),
                                TRY_STRPTIME(CAST(last_update AS VARCHAR), '%d-%m-%Y %H:%M:%S')) AS read_at
                FROM read_parquet(?, union_by_name = true)
                WHERE station IS NOT NULL
            ), hours AS (
                SELECT state, city, station, read_at, max(value) AS aqi
                FROM readings WHERE value IS NOT NULL AND read_at::DATE BETWEEN ? AND ?
                GROUP BY state, city, station, read_at
                HAVING count(DISTINCT pollutant) >= {MIN_POLLUTANTS} AND bool_or(pollutant IN ({pm}))
            )
            SELECT state, city, station, read_at::DATE AS day, median(aqi) AS aqi
            FROM hours GROUP BY state, city, station, day HAVING count(*) >= {MIN_HOURS}
        """, [[str(f) for f in files], start, end])

    @staticmethod
    def _compare(con: duckdb.DuckDBPyConnection, this_week: date) -> None:
        con.execute(f"""
            CREATE TABLE weeks AS
            SELECT state, city, station, median(aqi) FILTER (day < $1) AS was,
                   median(aqi) FILTER (day >= $1) AS now
            FROM station_days GROUP BY state, city, station
            HAVING count(*) FILTER (day < $1) >= {MIN_DAYS}
               AND count(*) FILTER (day >= $1) >= {MIN_DAYS}
        """, [this_week])

    @staticmethod
    def _records(con: duckdb.DuckDBPyConnection, sql: str) -> list[dict[str, Any]]:
        cur = con.execute(sql)
        names = [d[0] for d in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]

    @staticmethod
    def _points(n: dict[str, Any]) -> list[str]:
        out = []
        if n["worse"]:
            c = n["worse"][0]
            out.append(f"{_city(c)} got worse the most: its AQI went from {c['was']} "
                       f"({band(c['was'])}) to {c['now']} ({band(c['now'])}).")
        else:
            out.append("No city's air got worse this week.")
        if n["better"]:
            c = n["better"][0]
            out.append(f"{_city(c)} improved the most, from {c['was']} ({band(c['was'])}) to "
                       f"{c['now']} ({band(c['now'])}).")
        out.append(f"Of {n['cities']} cities we could compare, {n['cities_worse']} got worse and "
                   f"{n['cities_better']} got better.")
        o = n["overall"]
        out.append(f"The middle station in the country went from {o['was']} to {o['now']}. This "
                   f"week is {day_name(n['this_week'])} to {day_name(n['end'])}, compared with the "
                   f"{WEEK} days before.")
        return out

    def sections(self, trend: Trend) -> str:
        n = trend.numbers
        out = ("<h2>Both weeks, day by day</h2><div class='charts'>"
               + LineChart("The middle station in the country", n["daily"], "AQI, 0 to 500",
                           lambda v: f"{v:.0f}").render() + "</div>")
        for key, heading in (("worse", "Got worse"), ("better", "Got better")):
            if n[key]:
                out += f"<h2>{heading}</h2>" + table(
                    ["City", "This week's band", "Change", "Last week", "This week", "Stations"],
                    [[_city(c), band(c["now"]), f"{c['change']:+d}", c["was"], c["now"],
                      c["stations"]] for c in n[key]], text_columns=2)
        return out
