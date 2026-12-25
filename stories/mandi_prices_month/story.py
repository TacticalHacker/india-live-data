"""The numbers and words behind "How did mandi prices move this month?".

A plain average over all markets moves when different markets report, even if no price
changed. So we compare like with like: the same market, variety and grade in the first
and in the last 7 of the 30 days, and take the middle of those changes.
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb

from stories.trends import LineChart, Trend, day_name, table

DAYS = 30
EDGE = 7               # days at each end of the window that are compared
MIN_EDGE_DAYS = 4      # days with prices needed at each end (markets close on Sundays)
MIN_MARKETS = 5        # markets a commodity needs to be ranked
STAPLES = ("Onion", "Potato", "Tomato")
TOP = 10


def _kg(per_quintal: float) -> str:
    return f"₹{per_quintal / 100:,.1f}"


def _pct(change: float) -> str:
    return f"{change:+.0f}%" if round(change) else "0%"


class MandiPricesMonth:
    slug = "mandi-prices-month"
    title = "How did mandi prices move this month?"
    method = (
        "Prices are the modal (most common) wholesale prices that mandis report to Agmarknet, in "
        "rupees per quintal; we divide by 100 to show rupees per kg. Shop prices are higher. For "
        f"each commodity we take every market, variety and grade that reported in both the first "
        f"and the last {EDGE} days of the {DAYS}-day window, work out how much each one's middle "
        "price changed, and show the middle of those changes. That way a market that starts or "
        f"stops reporting doesn't look like a price change. A commodity is ranked only if at least "
        f"{MIN_MARKETS} markets can be compared. The charts show each day's middle price over the "
        "same markets.")

    def window(self, end: date) -> tuple[date, date]:
        return end - timedelta(days=DAYS - 1), end

    def analyse(self, files: list[Path], end: date, source: str) -> Trend:
        start, _ = self.window(end)
        early_end, late_start = start + timedelta(days=EDGE - 1), end - timedelta(days=EDGE - 1)
        trend = Trend(source=source, numbers={"start": start, "end": end})
        need = (f"This story compares the first and last {EDGE} days of {DAYS} days, and needs "
                f"prices on at least {MIN_EDGE_DAYS} days in each.")
        if not files:
            trend.waiting = f"{need} There are no days of prices yet."
            return trend
        con = duckdb.connect()
        try:
            self._load(con, files, start, end)
            total, early, late = con.execute(
                "SELECT count(DISTINCT day), count(DISTINCT day) FILTER (day <= $1), "
                "count(DISTINCT day) FILTER (day >= $2) FROM prices",
                [early_end, late_start]).fetchone()
            trend.numbers["days_with_prices"] = total
            if early < MIN_EDGE_DAYS or late < MIN_EDGE_DAYS:
                trend.waiting = (f"{need} So far there are prices for {total} of the {DAYS} days "
                                 f"up to {day_name(end)}: {early} in the first {EDGE} and "
                                 f"{late} in the last {EDGE}.")
                return trend
            self._compare(con, early_end, late_start)
            ranked = self._records(con, f"SELECT * FROM changes WHERE markets >= {MIN_MARKETS} "
                                        "ORDER BY change DESC, commodity")
            if not ranked:
                trend.waiting = (f"No commodity had {MIN_MARKETS} markets reporting in both the "
                                 f"first and last {EDGE} days.")
                return trend
            staples = [s for name in STAPLES
                       for s in self._records(con, "SELECT * FROM changes WHERE "
                                                   "lower(commodity) = lower(?)", [name])]
            for s in staples:
                s["days"] = con.execute(
                    "SELECT day, median(price) FROM matched WHERE commodity = ? "
                    "GROUP BY day ORDER BY day", [s["commodity"]]).fetchall()
        finally:
            con.close()
        trend.numbers.update(
            commodities=len(ranked), staples=staples,
            risers=[r for r in ranked if r["change"] > 0][:TOP],
            fallers=[r for r in reversed(ranked) if r["change"] < 0][:TOP],
            up=sum(r["change"] > 0 for r in ranked), down=sum(r["change"] < 0 for r in ranked))
        trend.points = self._points(trend.numbers)
        if total < DAYS * 0.7:
            trend.checks.append(f"Only {total} of the {DAYS} days have prices.")
        few = [s["commodity"] for s in staples if s["markets"] < MIN_MARKETS]
        if few:
            trend.checks.append(f"Fewer than {MIN_MARKETS} markets could be compared for "
                                f"{' and '.join(few)}, so one market can swing the number.")
        return trend

    @staticmethod
    def _load(con: duckdb.DuckDBPyConnection, files: list[Path], start: date, end: date) -> None:
        # arrival_date is a DATE unless some value that day didn't parse; then it's text.
        # The same price can be in two day files, so keep the newest copy of each.
        con.execute("""
            CREATE TABLE prices AS
            SELECT * EXCLUDE (fetched_at) FROM (
                SELECT state, district, market, commodity, variety, grade,
                       COALESCE(TRY_CAST(arrival_date AS DATE),
                                TRY_STRPTIME(CAST(arrival_date AS VARCHAR), '%d/%m/%Y')::DATE) AS day,
                       TRY_CAST(modal_price AS DOUBLE) AS price, fetched_at
                FROM read_parquet(?, union_by_name = true))
            WHERE price > 0 AND commodity IS NOT NULL AND day BETWEEN ? AND ?
            QUALIFY row_number() OVER (PARTITION BY state, district, market, commodity, variety,
                                       grade, day ORDER BY fetched_at DESC) = 1
        """, [[str(f) for f in files], start, end])

    @staticmethod
    def _compare(con: duckdb.DuckDBPyConnection, early_end: date, late_start: date) -> None:
        """``matched``: prices that can be compared. ``changes``: one row per commodity."""
        con.execute("""
            CREATE TABLE matched AS
            SELECT *, median(price) FILTER (day <= $1) OVER same AS was,
                      median(price) FILTER (day >= $2) OVER same AS now
            FROM prices
            WINDOW same AS (PARTITION BY state, district, market, commodity, variety, grade)
            QUALIFY was IS NOT NULL AND now IS NOT NULL
        """, [early_end, late_start])
        con.execute("""
            CREATE TABLE changes AS
            SELECT commodity, median(100 * (now / was - 1)) AS change,
                   median(was) AS was, median(now) AS now,
                   count(DISTINCT (state, district, market)) AS markets
            FROM (SELECT DISTINCT state, district, market, commodity, variety, grade, was, now
                  FROM matched)
            GROUP BY commodity
        """)

    @staticmethod
    def _records(con: duckdb.DuckDBPyConnection, sql: str,
                 params: list[Any] | None = None) -> list[dict[str, Any]]:
        cur = con.execute(sql, params or [])
        names = [d[0] for d in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]

    @staticmethod
    def _points(n: dict[str, Any]) -> list[str]:
        out = []
        for s in n["staples"]:
            verb = "rose" if s["change"] >= 1 else "fell" if s["change"] <= -1 else "barely moved"
            by = "" if verb == "barely moved" else f" {abs(s['change']):.0f}%"
            out.append(f"{s['commodity']} {verb}{by} at the middle market, comparing the first and "
                       f"last {EDGE} days of the {DAYS} days to {day_name(n['end'])} "
                       f"({s['markets']} markets).")
        out.append(f"Of {n['commodities']} commodities we could compare, {n['up']} went up and "
                   f"{n['down']} went down.")
        for key, words in (("risers", "biggest rise"), ("fallers", "biggest fall")):
            if n[key]:
                r = n[key][0]
                out.append(f"The {words} was {r['commodity']}, {_pct(r['change'])} across "
                           f"{r['markets']} markets.")
        return out

    def sections(self, trend: Trend) -> str:
        n = trend.numbers
        out = ""
        if n["staples"]:
            out += ("<h2>Onion, potato and tomato, day by day</h2><div class='charts'>"
                    + "".join(LineChart(s["commodity"], [(d, p / 100) for d, p in s["days"]],
                                        "₹ per kg, middle market", lambda v: f"₹{v:,.1f}").render()
                              for s in n["staples"]) + "</div>")
        for key, heading in (("risers", "Biggest rises"), ("fallers", "Biggest falls")):
            if n[key]:
                out += (f"<h2>{heading}</h2><p class='lede'>Prices are per kg at the middle market. "
                        "The change is the middle of each market's own change, so it can differ "
                        "from the two prices next to it.</p>"
                        + table(["Commodity", "Change", f"First {EDGE} days", f"Last {EDGE} days",
                                 "Markets"],
                                [[r["commodity"], _pct(r["change"]), _kg(r["was"]), _kg(r["now"]),
                                  r["markets"]] for r in n[key]]))
        return out
