"""The numbers behind the "Air quality today" story.

Input: one snapshot of the CPCB real-time air quality feed, as published by
``python -m pipeline publish air-quality`` (Parquet or CSV) or exported by
``python -m pipeline export`` (CSV). There is one row per station and pollutant:

    station, city, state, last_update, pollutant_id, min_value, max_value, avg_value

How we turn those rows into one number per station
---------------------------------------------------
The feed is titled "Real-time Air Quality Index", and we read ``avg_value`` as each
pollutant's **sub-index** on CPCB's 0-500 scale. CPCB's National AQI is then:

* the station's AQI is the **highest** sub-index among its pollutants, and that
  pollutant is the station's **prominent pollutant**;
* a station only gets an AQI when it reports at least **3 pollutants**, and one of
  them is **PM2.5 or PM10**.

data.gov.in doesn't document the units of ``avg_value``, so ``unit_checks()``
looks for signs that the values are raw concentrations instead (values above 500,
or CO values that look like mg/m3). The page prints those checks, so a reader can
see if the assumption looks wrong for that day's data.

Everything here runs in DuckDB, the same engine the pipeline uses.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb

# CPCB National AQI bands (upper bound inclusive, name, what CPCB says it means).
BANDS: list[tuple[float, str, str]] = [
    (50, "Good", "Minimal impact"),
    (100, "Satisfactory", "Minor breathing discomfort for sensitive people"),
    (200, "Moderate", "Breathing discomfort for people with lung or heart disease, children and older adults"),
    (300, "Poor", "Breathing discomfort for most people on long exposure"),
    (400, "Very Poor", "Respiratory illness on long exposure"),
    (float("inf"), "Severe", "Affects healthy people; serious for those with existing disease"),
]
BAND_NAMES = [b[1] for b in BANDS]
POOR_OR_WORSE = ("Poor", "Very Poor", "Severe")

# A station needs this many pollutants, including PM2.5 or PM10, to get an AQI.
MIN_POLLUTANTS = 3
PM_POLLUTANTS = ("PM2.5", "PM10")
# A station whose last update is this many hours older than the newest one is "stale".
STALE_HOURS = 3
# A full snapshot has several hundred stations across most states (each row is one
# pollutant at one station, so ~4,000 rows). Fewer than these means a partial file.
FULL_MIN_STATIONS = 200
FULL_MIN_STATES = 10
# Cities need this many stations with an AQI to be ranked on their own.
MIN_CITY_STATIONS = 1

_NULL_LIKE = ("", "na", "n/a", "-", "null", "none", "nan")


def band(aqi: float | None) -> str | None:
    """The CPCB band name for an AQI value."""
    if aqi is None:
        return None
    for upper, name, _ in BANDS:
        if aqi <= upper:
            return name
    return BANDS[-1][1]  # pragma: no cover - the last bound is infinity


def _band_sql(col: str) -> str:
    cases = " ".join(f"WHEN {col} <= {upper} THEN '{name}'" for upper, name, _ in BANDS[:-1])
    return f"CASE WHEN {col} IS NULL THEN NULL {cases} ELSE '{BANDS[-1][1]}' END"


def _sql_str(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _text(col: str) -> str:
    """A column as trimmed text, with NA-style values turned into NULL."""
    nulls = ", ".join(_sql_str(v) for v in _NULL_LIKE)
    return (f"CASE WHEN lower(trim(CAST({col} AS VARCHAR))) IN ({nulls}) THEN NULL "
            f"ELSE trim(CAST({col} AS VARCHAR)) END")


@dataclass
class Story:
    """Everything the page needs, as plain Python values (also saved as summary.json)."""
    source: str
    rows: int
    stations: int
    stations_with_aqi: int
    cities: int
    states: int
    newest_update: str | None
    oldest_update: str | None
    stale_stations: int
    bands: list[dict[str, Any]] = field(default_factory=list)
    worst_stations: list[dict[str, Any]] = field(default_factory=list)
    cleanest_stations: list[dict[str, Any]] = field(default_factory=list)
    worst_cities: list[dict[str, Any]] = field(default_factory=list)
    cleanest_cities: list[dict[str, Any]] = field(default_factory=list)
    states_table: list[dict[str, Any]] = field(default_factory=list)
    prominent: list[dict[str, Any]] = field(default_factory=list)
    pollutant_coverage: list[dict[str, Any]] = field(default_factory=list)
    # Every station, worst first, then those without an AQI; each with its own readings.
    all_stations: list[dict[str, Any]] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    # True when the file covers far fewer stations or states than a full snapshot.
    partial: bool = False

    @property
    def poor_or_worse(self) -> int:
        return sum(b["stations"] for b in self.bands if b["band"] in POOR_OR_WORSE)

    def to_dict(self) -> dict[str, Any]:
        out = dict(self.__dict__)
        out["poor_or_worse"] = self.poor_or_worse
        return out


def load(con: duckdb.DuckDBPyConnection, path: Path) -> None:
    """Load a Parquet or CSV snapshot into a table called ``rows``, all columns as text."""
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        con.execute("CREATE TABLE rows AS SELECT * FROM read_parquet(?)", [str(path)])
    elif suffix == ".csv":
        # all_varchar: the raw export keeps "NA" strings, so let us parse values ourselves.
        con.execute("CREATE TABLE rows AS SELECT * FROM read_csv(?, header=true, all_varchar=true)",
                    [str(path)])
    else:
        raise ValueError(f"{path.name}: expected a .parquet or .csv file")
    columns = {r[0] for r in con.execute("DESCRIBE rows").fetchall()}
    needed = {"station", "city", "state", "pollutant_id", "avg_value", "last_update"}
    missing = needed - columns
    if missing:
        raise ValueError(f"{path.name} is missing columns {', '.join(sorted(missing))}. "
                         "Is this the air-quality feed?")


def prepare(con: duckdb.DuckDBPyConnection) -> None:
    """Clean rows into ``readings`` (one per station and pollutant) and ``stations``."""
    ts_text = _text("last_update")
    con.execute(f"""
        CREATE TABLE cleaned AS
        SELECT {_text('state')} AS state,
               {_text('city')} AS city,
               {_text('station')} AS station,
               upper(replace({_text('pollutant_id')}, ' ', '')) AS pollutant,
               TRY_CAST({_text('avg_value')} AS DOUBLE) AS value,
               COALESCE(TRY_CAST({ts_text} AS TIMESTAMP),
                        try_strptime({ts_text}, '%d-%m-%Y %H:%M:%S'),
                        try_strptime({ts_text}, '%d/%m/%Y %H:%M:%S')) AS updated
        FROM rows
    """)
    # PM2.5 sometimes arrives as "PM2.5", sometimes with spaces; the upper/replace above
    # makes "pm 2.5" and "PM2.5" the same. Keep one reading per station and pollutant:
    # the newest, and the highest value if two rows share a time.
    con.execute("""
        CREATE TABLE readings AS
        SELECT state, city, station, pollutant, value, updated
        FROM (
            SELECT *, row_number() OVER (PARTITION BY station, pollutant
                                         ORDER BY updated DESC NULLS LAST, value DESC NULLS LAST) AS n
            FROM cleaned
            WHERE station IS NOT NULL AND pollutant IS NOT NULL
        ) WHERE n = 1
    """)
    pm = ", ".join(_sql_str(p) for p in PM_POLLUTANTS)
    con.execute(f"""
        CREATE TABLE stations AS
        WITH ranked AS (
            SELECT *, row_number() OVER (PARTITION BY station
                                         ORDER BY value DESC, pollutant) AS n
            FROM readings WHERE value IS NOT NULL
        ),
        per_station AS (
            SELECT station,
                   any_value(state) AS state, any_value(city) AS city,
                   max(updated) AS updated,
                   count(value) AS pollutants,
                   bool_or(pollutant IN ({pm}) AND value IS NOT NULL) AS has_pm
            FROM readings GROUP BY station
        )
        SELECT p.*,
               CASE WHEN p.pollutants >= {MIN_POLLUTANTS} AND p.has_pm THEN r.value END AS aqi,
               CASE WHEN p.pollutants >= {MIN_POLLUTANTS} AND p.has_pm THEN r.pollutant END AS prominent
        FROM per_station p LEFT JOIN ranked r ON r.station = p.station AND r.n = 1
    """)
    con.execute(f"ALTER TABLE stations ADD COLUMN band VARCHAR")
    con.execute(f"UPDATE stations SET band = {_band_sql('aqi')}")


def _records(con: duckdb.DuckDBPyConnection, sql: str, params: list[Any] | None = None
             ) -> list[dict[str, Any]]:
    cur = con.execute(sql, params or [])
    names = [d[0] for d in cur.description]
    out = []
    for row in cur.fetchall():
        rec = {}
        for name, value in zip(names, row):
            if isinstance(value, float):
                value = round(value, 1)
            elif hasattr(value, "isoformat"):
                value = value.isoformat(sep=" ")
            rec[name] = value
        out.append(rec)
    return out


def unit_checks(con: duckdb.DuckDBPyConnection) -> list[str]:
    """Plain-language warnings if the values don't look like 0-500 sub-indices."""
    notes = []
    over = con.execute("SELECT count(*), max(value) FROM readings WHERE value > 500").fetchone()
    if over[0]:
        notes.append(f"{over[0]} readings are above 500, the top of CPCB's index scale "
                     f"(highest {over[1]:g}). Those may be concentrations rather than index "
                     "values, so treat the AQI numbers on this page with care.")
    co = con.execute("SELECT count(value), max(value) FROM readings WHERE pollutant = 'CO'").fetchone()
    if co[0] >= 5 and co[1] is not None and co[1] < 10:
        notes.append(f"Every CO reading is below 10 (highest {co[1]:g}). That looks like a "
                     "concentration in mg/m3, not an index value, so CO's share as the main "
                     "pollutant may be understated.")
    return notes


def analyse(path: Path, *, source: str | None = None, top: int = 10) -> Story:
    """Run every query and return the story's numbers."""
    con = duckdb.connect()
    try:
        load(con, path)
        prepare(con)
        q = lambda sql, *p: con.execute(sql, list(p)).fetchone()  # noqa: E731
        rows = q("SELECT count(*) FROM rows")[0]
        stations, with_aqi, cities, states = q("""
            SELECT count(*), count(aqi), count(DISTINCT city) FILTER (WHERE aqi IS NOT NULL),
                   count(DISTINCT state) FILTER (WHERE aqi IS NOT NULL) FROM stations""")
        newest, oldest = q("SELECT max(updated), min(updated) FROM stations")
        stale = q(f"""SELECT count(*) FROM stations
                      WHERE updated < (SELECT max(updated) FROM stations)
                                      - INTERVAL {STALE_HOURS} HOUR""")[0]

        band_counts = dict(con.execute(
            "SELECT band, count(*) FROM stations WHERE aqi IS NOT NULL GROUP BY band").fetchall())
        bands = [{"band": name, "meaning": meaning, "stations": band_counts.get(name, 0),
                  "share": round(100 * band_counts.get(name, 0) / with_aqi, 1) if with_aqi else 0.0}
                 for _, name, meaning in BANDS]

        station_cols = "station, city, state, aqi, band, prominent, pollutants, updated"
        worst = _records(con, f"SELECT {station_cols} FROM stations WHERE aqi IS NOT NULL "
                              f"ORDER BY aqi DESC, station LIMIT ?", [top])
        cleanest = _records(con, f"SELECT {station_cols} FROM stations WHERE aqi IS NOT NULL "
                                 f"ORDER BY aqi, station LIMIT ?", [min(top, 5)])

        everyone = _records(con, f"SELECT {station_cols} FROM stations "
                                 "ORDER BY aqi DESC NULLS LAST, station")
        readings: dict[str, list[dict[str, Any]]] = {}
        for rec in _records(con, "SELECT station, pollutant, value FROM readings "
                                 "WHERE value IS NOT NULL ORDER BY station, value DESC, pollutant"):
            readings.setdefault(rec.pop("station"), []).append(rec)
        for rec in everyone:
            rec["readings"] = readings.get(rec["station"], [])

        # A city's number is the median of its stations, so one bad junction doesn't
        # stand for the whole city, and big cities with many stations aren't favoured.
        # Group by state too: some city names (Aurangabad, for one) exist in two states.
        city_sql = f"""
            SELECT city, state, median(aqi) AS aqi, max(aqi) AS worst_station_aqi,
                   count(*) AS stations, mode(prominent) AS prominent
            FROM stations WHERE aqi IS NOT NULL AND city IS NOT NULL
            GROUP BY state, city HAVING count(*) >= {MIN_CITY_STATIONS}"""
        worst_cities = _records(con, f"SELECT * FROM ({city_sql}) ORDER BY aqi DESC, city LIMIT ?",
                                [top])
        cleanest_cities = _records(con, f"SELECT * FROM ({city_sql}) ORDER BY aqi, city LIMIT ?",
                                   [min(top, 5)])
        for rec in worst_cities + cleanest_cities:
            rec["band"] = band(rec["aqi"])

        states_table = _records(con, """
            SELECT state, median(aqi) AS aqi, count(*) AS stations, count(DISTINCT city) AS cities,
                   count(*) FILTER (WHERE band IN ('Poor', 'Very Poor', 'Severe')) AS poor_or_worse
            FROM stations WHERE aqi IS NOT NULL AND state IS NOT NULL
            GROUP BY state ORDER BY aqi DESC, state""")
        for rec in states_table:
            rec["band"] = band(rec["aqi"])

        prominent = _records(con, """
            SELECT prominent AS pollutant, count(*) AS stations,
                   round(100.0 * count(*) / sum(count(*)) OVER (), 1) AS share
            FROM stations WHERE aqi IS NOT NULL GROUP BY prominent
            ORDER BY stations DESC, pollutant""")
        coverage = _records(con, """
            SELECT pollutant, count(value) AS stations_reporting,
                   count(*) - count(value) AS stations_missing
            FROM readings GROUP BY pollutant ORDER BY stations_reporting DESC, pollutant""")

        checks = []
        all_states = q("SELECT count(DISTINCT state) FROM stations")[0]
        partial = stations < FULL_MIN_STATIONS or all_states < FULL_MIN_STATES
        if partial:
            checks.append(
                f"This file has only {stations:,} stations in {all_states:,} "
                f"{'state' if all_states == 1 else 'states'}. A full snapshot has several hundred "
                "stations across most of India (each row is one pollutant at one station, so "
                "about 4,000 rows), so this file is probably a partial pull and the rankings "
                "below cover only part of the country.")
        checks += unit_checks(con)
        no_aqi = stations - with_aqi
        if no_aqi:
            checks.append(f"{no_aqi} of {stations} stations sent too few readings for an AQI "
                          f"(CPCB needs {MIN_POLLUTANTS} pollutants including PM2.5 or PM10), "
                          "so they are left out of the rankings.")
        if stale:
            checks.append(f"{stale} stations last updated more than {STALE_HOURS} hours before "
                          "the newest one, so their numbers are older than the rest.")

        fmt = lambda v: v.isoformat(sep=" ") if v is not None else None  # noqa: E731
        return Story(source=source or str(path), rows=rows, stations=stations,
                     stations_with_aqi=with_aqi, cities=cities, states=states,
                     newest_update=fmt(newest), oldest_update=fmt(oldest), stale_stations=stale,
                     bands=bands, worst_stations=worst, cleanest_stations=cleanest,
                     worst_cities=worst_cities, cleanest_cities=cleanest_cities,
                     states_table=states_table, prominent=prominent,
                     pollutant_coverage=coverage, all_stations=everyone, checks=checks,
                     partial=partial)
    finally:
        con.close()
