"""Turn the story's numbers into words, a Markdown file and a one-page HTML file.

Every sentence here is built from the numbers in ``Story``: nothing is written by
hand ahead of the data, so the page always says what that day's file says.
"""
from __future__ import annotations

import html
from typing import Any

from .analysis import BANDS, POOR_OR_WORSE, Story

TITLE = "Air quality today: who is breathing the worst air?"


def _n(value: float | int | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:,.0f}"


def _city(rec: dict[str, Any]) -> str:
    """'Pune (Maharashtra)', or just 'Delhi' when the city and state share a name."""
    city, state = rec.get("city"), rec.get("state")
    return city if not state or state == city else f"{city} ({state})"


def _place(rec: dict[str, Any]) -> str:
    bits = [b for b in (rec.get("city"), rec.get("state")) if b]
    return ", ".join(dict.fromkeys(bits))  # Delhi, Delhi -> Delhi


def headline(story: Story) -> list[str]:
    """The story's main points, as short plain sentences."""
    if not story.stations_with_aqi:
        return [f"The file has {story.rows:,} rows from {story.stations:,} stations, but none "
                "sent enough readings for an air quality index, so there is no story to tell "
                "from this snapshot."]
    points = []
    pct = round(100 * story.poor_or_worse / story.stations_with_aqi)
    points.append(
        f"{story.stations_with_aqi:,} monitoring stations in {story.cities:,} cities across "
        f"{story.states:,} states sent enough readings for an air quality index (AQI). "
        f"{story.poor_or_worse:,} of them ({pct}%) were in CPCB's Poor band or worse.")
    w = story.worst_stations[0]
    points.append(f"The worst station was {w['station']} in {_place(w)}, at an AQI of "
                  f"{_n(w['aqi'])} ({w['band']}), driven mostly by {w['prominent']}.")
    if story.worst_cities:
        c = story.worst_cities[0]
        many = f"the middle of its {c['stations']} stations" if c["stations"] > 1 else "its one station"
        points.append(f"Of all cities, {_city(c)} had the worst air, with "
                      f"{many} at {_n(c['aqi'])} ({c['band']}).")
    if story.cleanest_cities:
        c = story.cleanest_cities[0]
        points.append(f"The cleanest city was {_city(c)}, at {_n(c['aqi'])} "
                      f"({c['band']}).")
    if story.prominent:
        p = story.prominent[0]
        points.append(f"{p['pollutant']} was the main pollutant at {p['stations']:,} stations "
                      f"({_n(p['share'])}%), more than any other.")
    if story.states_table and len(story.states_table) > 1:
        s = story.states_table[0]
        points.append(f"By state, {s['state']} was worst: its middle station read {_n(s['aqi'])}, "
                      f"and {s['poor_or_worse']} of its {s['stations']} stations were Poor or worse.")
    return points


def _when(story: Story) -> str:
    if story.newest_update is None:
        return "an unknown time"
    return f"{story.newest_update[:16]} (as the feed reports it, which is India time)"


# -- Markdown ------------------------------------------------------------------------

def _md_table(headers: list[str], rows: list[list[Any]]) -> str:
    def cell(v: Any) -> str:
        return str(v if v is not None else "").replace("|", "\\|")
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def render_markdown(story: Story, credit: str) -> str:
    out = [f"# {TITLE}", "",
           f"Snapshot of CPCB's real-time air quality feed, newest reading at {_when(story)}.", ""]
    if story.partial:
        out += [f"> **Partial data.** {story.checks[0]}", ""]
    out += [f"- {p}" for p in headline(story)]
    out += ["", "## How many stations are in each band", "",
            _md_table(["Band", "AQI", "Stations", "Share", "What CPCB says it means"],
                      [[b["band"], _band_range(i), b["stations"], f"{_n(b['share'])}%", b["meaning"]]
                       for i, b in enumerate(story.bands)])]
    out += ["", "## Worst stations", "",
            _md_table(["Station", "Place", "AQI", "Band", "Main pollutant"],
                      [[r["station"], _place(r), _n(r["aqi"]), r["band"], r["prominent"]]
                       for r in story.worst_stations])]
    out += ["", "## Worst cities (middle station's AQI)", "",
            _md_table(["City", "State", "AQI", "Band", "Stations", "Worst station"],
                      [[r["city"], r["state"], _n(r["aqi"]), r["band"], r["stations"],
                        _n(r["worst_station_aqi"])] for r in story.worst_cities])]
    out += ["", "## Cleanest cities", "",
            _md_table(["City", "State", "AQI", "Band", "Stations"],
                      [[r["city"], r["state"], _n(r["aqi"]), r["band"], r["stations"]]
                       for r in story.cleanest_cities])]
    out += ["", "## States", "",
            _md_table(["State", "AQI (middle station)", "Band", "Stations", "Poor or worse"],
                      [[r["state"], _n(r["aqi"]), r["band"], r["stations"], r["poor_or_worse"]]
                       for r in story.states_table])]
    out += ["", "## What is driving it", "",
            _md_table(["Main pollutant", "Stations", "Share"],
                      [[r["pollutant"], r["stations"], f"{_n(r['share'])}%"] for r in story.prominent])]
    out += ["", "## Checks on this snapshot", ""]
    out += [f"- {c}" for c in story.checks] or ["- Nothing unusual found."]
    out += ["", "## How these numbers are made", "", METHOD, "", "## Source", "", credit, "",
            f"File read: `{story.source}`", ""]
    return "\n".join(out)


def _band_range(i: int) -> str:
    low = 0 if i == 0 else int(BANDS[i - 1][0]) + 1
    high = BANDS[i][0]
    return f"{low}+" if high == float("inf") else f"{low}-{int(high)}"


METHOD = (
    "Each row of the feed is one pollutant at one station, so a full snapshot of about 4,000 "
    "rows covers several hundred stations. We read each row's average value as "
    "that pollutant's sub-index on CPCB's 0-500 scale. Following CPCB's National AQI, a "
    "station's AQI is its highest sub-index, and that pollutant is its main (prominent) "
    "pollutant. A station gets an AQI only if it reports at least 3 pollutants, including "
    "PM2.5 or PM10. A city's or state's number is the median (middle) of its stations, so one "
    "busy junction doesn't speak for the whole city. This is one snapshot, not a 24-hour "
    "average, so it can differ from CPCB's daily bulletin.")


# -- HTML ------------------------------------------------------------------------------

def _bars(rows: list[dict[str, Any]], label_key: str, value_key: str, *, max_value: float = 500,
          sub_key: str | None = None, unit: str = "") -> str:
    """A horizontal bar chart as inline SVG: one series, value at each bar's end."""
    if not rows:
        return "<p class='muted'>No data.</p>"
    bar_h, gap, label_w, width = 22, 8, 230, 720
    plot_w = width - label_w - 95  # room for the value after the longest bar
    height = len(rows) * (bar_h + gap) + gap
    top = max(max_value, max(float(r[value_key] or 0) for r in rows))
    parts = [f"<svg class='chart' viewBox='0 0 {width} {height}' role='img' "
             f"aria-label='Bar chart'>"]
    for i, r in enumerate(rows):
        y = gap + i * (bar_h + gap)
        value = float(r[value_key] or 0)
        w = max(2.0, plot_w * value / top)
        label = str(r[label_key])
        if sub_key and r.get(sub_key):
            label = f"{label} · {r[sub_key]}"
        if len(label) > 34:
            label = label[:33] + "…"
        tip = html.escape(f"{r[label_key]}: {value:,.0f}{unit}"
                          + (f" ({r['band']})" if r.get("band") else ""))
        parts.append(
            f"<g><title>{tip}</title>"
            f"<text class='lbl' x='{label_w - 8}' y='{y + bar_h * 0.7:.1f}' text-anchor='end'>"
            f"{html.escape(label)}</text>"
            f"<rect class='bar' x='{label_w}' y='{y}' width='{w:.1f}' height='{bar_h}' rx='4'/>"
            f"<text class='val' x='{label_w + w + 6:.1f}' y='{y + bar_h * 0.7:.1f}'>"
            f"{value:,.0f}{html.escape(unit)}</text></g>")
    parts.append("</svg>")
    return "".join(parts)


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    head = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(str(v if v is not None else ''))}</td>"
                                    for v in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _details(summary: str, table: str) -> str:
    return f"<details><summary>{html.escape(summary)}</summary>{table}</details>"


CSS = """
:root{--surface:#ffffff;--page:#f9f9f9;--ink:#191919;--ink2:#666666;--bar:#257de0;--line:#e5e5e5}
@media (prefers-color-scheme: dark){:root{--surface:#191919;--page:#0b0b0b;--ink:#efefef;
--ink2:#9c9c9c;--bar:#338ced;--line:#333333}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:16px/1.55 system-ui,-apple-system,
"Segoe UI",Roboto,sans-serif}
main{max-width:800px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:1.9rem;line-height:1.2;margin:0 0 8px}
h2{font-size:1.2rem;margin:40px 0 8px}
.muted,.lede{color:var(--ink2)}
.points{padding-left:20px}.points li{margin:6px 0}
.card{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:16px;
margin:12px 0}
.stats{display:flex;flex-wrap:wrap;gap:12px;margin:20px 0}
.stat{flex:1 1 150px;background:var(--surface);border:1px solid var(--line);border-radius:10px;
padding:12px 14px}.stat b{display:block;font-size:1.6rem}.stat span{color:var(--ink2);font-size:.9rem}
svg.chart{width:100%;height:auto;display:block}
.bar{fill:var(--bar)}.lbl{fill:var(--ink);font-size:13px}.val{fill:var(--ink2);font-size:12px}
table{border-collapse:collapse;width:100%;font-size:.92rem;margin-top:8px}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line)}
th{color:var(--ink2);font-weight:600}
details{margin-top:8px}summary{cursor:pointer;color:var(--ink2)}
.warn{border:1px solid #f0b400;background:rgba(240,180,0,.12);border-radius:10px;padding:12px 14px}
footer{margin-top:48px;font-size:.88rem;color:var(--ink2)}
"""


def render_html(story: Story, credit: str) -> str:
    e = html.escape
    pct = (round(100 * story.poor_or_worse / story.stations_with_aqi)
           if story.stations_with_aqi else 0)
    stats = "".join(f"<div class='stat'><b>{e(v)}</b><span>{e(k)}</span></div>" for k, v in [
        ("stations with an AQI", f"{story.stations_with_aqi:,}"),
        ("cities", f"{story.cities:,}"),
        ("Poor or worse", f"{pct}%"),
        ("worst station AQI", _n(story.worst_stations[0]["aqi"]) if story.worst_stations else "n/a"),
    ])
    band_rows = [{"band": b["band"], "stations": b["stations"]} for b in story.bands]
    sections = [
        ("How many stations are in each band",
         "CPCB sorts AQI into six bands, from Good (0-50) to Severe (401-500).",
         _bars(band_rows, "band", "stations",
               max_value=max([b["stations"] for b in story.bands] + [1])),
         _table(["Band", "AQI", "Stations", "Share", "What CPCB says it means"],
                [[b["band"], _band_range(i), b["stations"], f"{_n(b['share'])}%", b["meaning"]]
                 for i, b in enumerate(story.bands)])),
        ("Worst stations", "The ten single stations with the highest AQI right now.",
         _bars(story.worst_stations, "station", "aqi"),
         _table(["Station", "Place", "AQI", "Band", "Main pollutant", "Updated"],
                [[r["station"], _place(r), _n(r["aqi"]), r["band"], r["prominent"],
                  (r["updated"] or "")[:16]] for r in story.worst_stations])),
        ("Worst cities", "Each city's number is its middle station, so one busy junction "
         "doesn't speak for the whole city.",
         _bars(story.worst_cities, "city", "aqi", sub_key="state"),
         _table(["City", "State", "AQI", "Band", "Stations", "Worst station"],
                [[r["city"], r["state"], _n(r["aqi"]), r["band"], r["stations"],
                  _n(r["worst_station_aqi"])] for r in story.worst_cities])),
        ("Cleanest cities", "The cities whose middle station had the lowest AQI.",
         _bars(story.cleanest_cities, "city", "aqi", sub_key="state"),
         _table(["City", "State", "AQI", "Band", "Stations"],
                [[r["city"], r["state"], _n(r["aqi"]), r["band"], r["stations"]]
                 for r in story.cleanest_cities])),
        ("States", "Every state with at least one station that has an AQI, worst first.",
         _bars(story.states_table, "state", "aqi"),
         _table(["State", "AQI (middle station)", "Band", "Stations", "Poor or worse"],
                [[r["state"], _n(r["aqi"]), r["band"], r["stations"], r["poor_or_worse"]]
                 for r in story.states_table])),
        ("What is driving it", "The pollutant with the highest sub-index at each station.",
         _bars(story.prominent, "pollutant", "stations",
               max_value=max([p["stations"] for p in story.prominent] + [1]), unit=" stations"),
         _table(["Main pollutant", "Stations", "Share"],
                [[r["pollutant"], r["stations"], f"{_n(r['share'])}%"] for r in story.prominent])),
    ]
    body = []
    for title, lede, chart, table in sections:
        body.append(f"<h2>{e(title)}</h2><p class='lede'>{e(lede)}</p>"
                    f"<div class='card'>{chart}{_details('Show the numbers', table)}</div>")
    checks = "".join(f"<li>{e(c)}</li>" for c in story.checks) or "<li>Nothing unusual found.</li>"
    points = "".join(f"<li>{e(p)}</li>" for p in headline(story))
    partial = (f"<p class='warn'><b>Partial data.</b> {e(story.checks[0])}</p>"
               if story.partial else "")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(TITLE)}</title><style>{CSS}</style></head>
<body><main>
<h1>{e(TITLE)}</h1>
<p class="muted">A snapshot of CPCB's real-time air quality feed. Newest reading: {e(_when(story))}.</p>
{partial}<div class="stats">{stats}</div>
<ul class="points">{points}</ul>
{''.join(body)}
<h2>Checks on this snapshot</h2><ul>{checks}</ul>
<h2>How these numbers are made</h2><p>{e(METHOD)}</p>
<footer><p>{e(credit)}</p><p>File read: {e(story.source)}</p>
<p>Made by india-live-data, a Tactical Hacker project.</p></footer>
</main></body></html>
"""
