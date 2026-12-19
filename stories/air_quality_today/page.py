"""Turn the story's numbers into words, a Markdown file and a one-page HTML file.

Every sentence here is built from the numbers in ``Story``: nothing is written by
hand ahead of the data, so the page always says what that day's file says.
"""
from __future__ import annotations

import html
import json
import math
from pathlib import Path
from typing import Any

from .analysis import BANDS, Story, band

TITLE = "Air quality today: who is breathing the worst air?"
HERE = Path(__file__).resolve().parent
_POLLUTANTS = {"OZONE": "Ozone", "NO2": "NO\u2082", "SO2": "SO\u2082", "NH3": "NH\u2083"}


def _n(value: float | int | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:,.0f}"


def _count(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def _pollutant(code: str | None) -> str:
    """The feed's pollutant code as people write it: OZONE -> Ozone, NO2 -> NO\u2082."""
    return _POLLUTANTS.get(code or "", code or "")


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
    states = _count(story.states, "state", "states")
    if story.states == 1 and story.states_table:
        states += f" ({story.states_table[0]['state']})"
    points.append(
        f"{_count(story.stations_with_aqi, 'monitoring station', 'monitoring stations')} in "
        f"{_count(story.cities, 'city', 'cities')} across {states} "
        f"sent enough readings for an air quality index (AQI). "
        f"{story.poor_or_worse:,} of them ({pct}%) were in CPCB's Poor band or worse.")
    w = story.worst_stations[0]
    points.append(f"The worst station was {w['station']} in {_place(w)}, at an AQI of "
                  f"{_n(w['aqi'])} ({w['band']}), driven mostly by {_pollutant(w['prominent'])}.")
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
        points.append(f"{_pollutant(p['pollutant'])} was the main pollutant at "
                      f"{_count(p['stations'], 'station', 'stations')} "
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
                      [[r["station"], _place(r), _n(r["aqi"]), r["band"],
                        _pollutant(r["prominent"])] for r in story.worst_stations])]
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
                      [[_pollutant(r["pollutant"]), r["stations"], f"{_n(r['share'])}%"]
                       for r in story.prominent])]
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
#
# The page is one file with nothing to download: page.css and page.js are put inside it.
# Everything readable (sentences, tables, the scale) is written here, so the page works
# without JavaScript. page.js adds the window of air, picking, sorting and filtering.

SCALE_MAX = 500  # the top of CPCB's index
_ARROW = ("<svg viewBox='0 0 10 10' aria-hidden='true'><path d='M1.5 3l3.5 4 3.5-4' fill='none' "
          "stroke='currentColor' stroke-width='1.8' stroke-linecap='round' "
          "stroke-linejoin='round'/></svg>")


def _e(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _bar_top(story: Story) -> int:
    """Where every bar on the page ends: the next full 100 above the highest reading."""
    highest = max((r["value"] for s in story.all_stations for r in s["readings"]), default=0)
    return min(SCALE_MAX, max(200, math.ceil(highest / 100) * 100))


def _bar(value: float | None, top: float, band_name: str | None = None) -> str:
    """One bar, coloured by its CPCB band when it has one."""
    width = min(100.0, 100 * (value or 0) / top) if top else 0
    colour = f" data-band='{_e(band_name)}'" if band_name else ""
    return f"<span class='bar'{colour} style='width:{width:.1f}%'></span>"


def _band_cell(name: str | None) -> str:
    return (f"<td class='band-cell' data-band='{_e(name)}'><span class='dot'></span>"
            f"{_e(name or 'No AQI')}</td>")


def _where(rec: dict[str, Any], story: Story) -> str:
    """The place under a name; the state is left out when the whole page is one state."""
    return rec.get("city") or "" if story.states == 1 else _place(rec)


def _air_window(rec: dict[str, Any], story: Story, top: int) -> str:
    """The panel for one station. page.js refills the same elements when another is picked."""
    meaning = {b["band"]: b["meaning"] for b in story.bands}
    rows = "".join(
        f"<tr{' class=main' if i == 0 else ''}><th scope='row'>{_e(_pollutant(r['pollutant']))}</th>"
        f"<td class='num'>{_n(r['value'])}</td>"
        f"<td class='bar-cell'>{_bar(r['value'], top, band(r['value']))}</td></tr>"
        for i, r in enumerate(rec["readings"]))
    return f"""<aside class="window" id="window" data-band="{_e(rec['band'])}" aria-label="Chosen station">
<header><h2 id="w-name">{_e(rec['station'])}</h2>
<p id="w-place">{_e(_place(rec))}</p></header>
<div class="air"><canvas id="w-air" aria-hidden="true"></canvas>
<div class="aqi" id="w-aqi">{_n(rec['aqi'])}</div></div>
<div class="verdict"><div class="aqi-band" id="w-band">{_e(rec['band'])}</div>
<p class="meaning" id="w-meaning">{_e(meaning.get(rec['band']))}</p></div>
<div class="mix"><h3>Index by pollutant</h3><table><tbody id="w-mix">{rows}</tbody></table>
<p class="mix-note" id="w-note">The highest one sets the AQI. Bars run from 0 to {top}.
<span class="js-only">Each speck above is one AQI point.</span></p></div>
<button type="button" class="plain back" id="w-back">Back to the list</button>
</aside>"""


def _key(story: Story) -> str:
    """The band colours with their counts. With JavaScript each one filters the stations."""
    chips = [(b["band"], b["band"], b["stations"]) for b in story.bands]
    without = story.stations - story.stations_with_aqi
    if without:
        chips.append(("", "No AQI", without))
    return "<div class='key' role='group' aria-label='Show only one band'>" + "".join(
        f"<button type='button' class='chip' data-band='{_e(code)}' aria-pressed='false'"
        f"{'' if n else ' disabled'}><span class='dot'></span>{_e(label)} <b>{n:,}</b></button>"
        for code, label, n in chips) + "</div>"


def _scale(story: Story) -> str:
    """Every station as a dot on CPCB's 0-500 scale. page.js stacks dots that overlap."""
    pos = lambda v: f"{100 * min(v, SCALE_MAX) / SCALE_MAX:g}%"  # noqa: E731
    edges = [0.0] + [min(b[0], SCALE_MAX) for b in BANDS]
    zones = "".join(f"<rect class='zone' data-band='{_e(name)}' x='{pos(lo)}' y='0' "
                    f"width='{pos(hi - lo)}' height='8'/>"
                    for lo, hi, (_, name, _m) in zip(edges, edges[1:], BANDS))
    gaps = "".join(f"<line x1='{pos(v)}' x2='{pos(v)}' y1='0' y2='8' stroke='var(--page)' "
                   "stroke-width='2'/>" for v in edges[1:-1])
    ticks = "".join(
        f"<text class='tick' x='{pos(v)}' y='26' text-anchor="
        f"'{'start' if v == 0 else 'end' if v == SCALE_MAX else 'middle'}'>{v:g}</text>"
        for v in edges)
    dots = "".join(f"<circle data-i='{i}' data-band='{_e(s['band'])}' cx='{pos(s['aqi'])}' "
                   f"cy='100' r='6'/>" for i, s in enumerate(story.all_stations)
                   if s["aqi"] is not None)
    return (f"<div class='scale' id='scale'><svg role='img' aria-label='{story.stations_with_aqi:,} "
            f"stations on a scale from 0 to {SCALE_MAX}. The table below lists them.'>"
            f"<g class='axis' transform='translate(0 112)'>{zones}{gaps}{ticks}</g>"
            f"<g class='dots'>{dots}</g></svg></div>")


def _station_table(story: Story, top: int) -> str:
    times = len({s["updated"] for s in story.all_stations}) > 1  # one shared time says nothing
    today = (story.newest_update or "")[:10]

    def clock(updated: str | None) -> str:  # just the time, unless it is from another day
        return (updated or "")[:16].removeprefix(today).strip()

    def head(key: str, label: str, extra: str = "") -> str:
        return (f"<th scope='col'{extra}><button type='button' class='sort' data-key='{key}'>"
                f"{label}{_ARROW}</button></th>")
    rows = "".join(
        f"<tr data-i='{i}'><th scope='row'><button type='button' class='pick'>{_e(s['station'])}"
        f"</button><span class='where'>{_e(_where(s, story))}</span></th>"
        f"<td class='num'>{_n(s['aqi']) if s['aqi'] is not None else '–'}</td>"
        f"<td class='bar-cell wide'>{_bar(s['aqi'], top, s['band']) if s['aqi'] is not None else ''}</td>"
        f"{_band_cell(s['band'])}<td class='wide'>{_e(_pollutant(s['prominent']))}</td>"
        + (f"<td class='wide num'>{_e(clock(s['updated']))}</td>" if times else "") + "</tr>"
        for i, s in enumerate(story.all_stations))
    return (f"<div class='scroll'><table id='stations'><thead><tr>{head('name', 'Station')}"
            + head("aqi", "AQI", " aria-sort='descending'") + "<td class='wide'></td>"
            "<th scope='col'>Band</th>"
            "<th scope='col' class='wide'>Main pollutant</th>"
            + ("<th scope='col' class='wide num'>Updated</th>" if times else "")
            + f"</tr></thead><tbody>{rows}</tbody></table></div>")


def _explorer(story: Story, top: int) -> str:
    states = sorted({s["state"] for s in story.all_stations if s["state"]})
    picker = ("<select id='f-state' aria-label='State'><option value=''>All states</option>"
              + "".join(f"<option>{_e(s)}</option>" for s in states) + "</select>"
              if len(states) > 1 else "")
    return f"""<h2>Every station, from 0 to 500</h2>
<p class="lede">CPCB sorts AQI into six bands, from Good (0-50) to Severe (401-500).
<span class="js-only">Pick a dot or a name to see that station's air.</span></p>
{_key(story)}{_scale(story)}
<div class="find js-only"><input type="search" id="f-text" placeholder="Find a station or city"
aria-label="Find a station or city" autocomplete="off">{picker}</div>
<p class="count js-only" id="count" role="status"></p>
{_station_table(story, top)}
<div class="empty" id="empty" hidden><p>No station matches.</p>
<button type="button" class="plain" id="clear">Clear the filters</button></div>
<button type="button" class="plain js-only" id="more" hidden></button>
{_details("What the six bands mean", _table(["Band", "AQI", "Stations", "Share", "What CPCB says it means"],
          [[b["band"], _band_range(i), b["stations"], f"{_n(b['share'])}%", b["meaning"]]
           for i, b in enumerate(story.bands)]))}"""


def _ranking(title: str, lede: str, first: str, rows: list[dict[str, Any]], name_key: str,
             top: int, more: list[tuple[str, str]], story: Story) -> str:
    """Cities or states as a table whose AQI column is also a bar chart."""
    body = "".join(
        f"<tr><th scope='row'>{_e(r[name_key])}"
        + (f"<span class='where'>{_e(r['state'])}</span>"
           if name_key == "city" and story.states > 1 and r["state"] != r["city"] else "")
        + f"</th><td class='num'>{_n(r['aqi'])}</td>"
        f"<td class='bar-cell'>{_bar(r['aqi'], top, r['band'])}</td>{_band_cell(r['band'])}"
        + "".join(f"<td class='num wide'>{_n(r[k])}</td>" for _, k in more) + "</tr>"
        for r in rows)
    heads = "".join(f"<th scope='col' class='num wide'>{_e(label)}</th>" for label, _ in more)
    return (f"<h2>{_e(title)}</h2><p class='lede'>{_e(lede)}</p><div class='scroll'><table class='rank'><thead>"
            f"<tr><th scope='col'>{_e(first)}</th><th scope='col' colspan='2'>AQI</th>"
            f"<th scope='col'>Band</th>{heads}</tr></thead><tbody>{body}</tbody></table></div>")


def _drivers(story: Story) -> str:
    body = "".join(
        f"<tr><th scope='row'>{_e(_pollutant(r['pollutant']))}</th>"
        f"<td class='num'>{r['stations']:,}</td>"
        f"<td class='bar-cell'>{_bar(r['stations'], story.stations_with_aqi)}</td>"
        f"<td class='num'>{_n(r['share'])}%</td></tr>" for r in story.prominent)
    return ("<h2>What is driving it</h2><p class='lede'>The pollutant with the highest index at "
            "each station.</p><div class='scroll'><table><thead><tr><th scope='col'>Main pollutant"
            "</th><th scope='col' colspan='2'>Stations</th><th scope='col' class='num'>Share</th>"
            f"</tr></thead><tbody>{body}</tbody></table></div>")


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    head = "".join(f"<th scope='col'>{_e(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{_e(v)}</td>" for v in row) + "</tr>" for row in rows)
    return f"<div class='scroll'><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def _details(summary: str, table: str) -> str:
    return f"<details><summary>{_e(summary)}</summary>{table}</details>"


def _page_data(story: Story, top: int) -> str:
    """What page.js needs, as JSON that is safe inside a <script> element."""
    data = {
        "top": top,
        "edges": [min(b[0], SCALE_MAX) for b in BANDS],
        "meaning": {b["band"]: b["meaning"] for b in story.bands},
        "stations": [{"name": s["station"], "place": _place(s), "state": s["state"] or "",
                      "aqi": s["aqi"], "band": s["band"] or "",
                      "mix": [[_pollutant(r["pollutant"]), r["value"], band(r["value"])]
                              for r in s["readings"]]} for s in story.all_stations],
    }
    text = json.dumps(data, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render_html(story: Story, credit: str) -> str:
    points = "".join(f"<li>{_e(p)}</li>" for p in headline(story))
    partial = (f"<p class='warn'><b>Partial data.</b> {_e(story.checks[0])}</p>"
               if story.partial else "")
    intro = (f"<div class='intro'><h1>{_e(TITLE)}</h1><p class='muted'>A snapshot of CPCB's "
             f"real-time air quality feed. Newest reading: {_e(_when(story))}.</p>"
             f"{partial}<ul class='points'>{points}</ul></div>")
    content, script = intro, ""
    if story.stations_with_aqi:
        top = _bar_top(story)
        counts = [("Stations", "stations"), ("Worst station", "worst_station_aqi")]
        parts = [
            _explorer(story, top),
            _ranking("Worst cities", "Each city's number is its middle station, so one busy "
                     "junction doesn't speak for the whole city.", "City", story.worst_cities,
                     "city", top, counts, story),
            _ranking("Cleanest cities", "The cities whose middle station had the lowest AQI.",
                     "City", story.cleanest_cities, "city", top, counts, story),
        ]
        if len(story.states_table) > 1:
            parts.append(_ranking(
                "States", "Every state with at least one station that has an AQI, worst first. "
                "Each number is the state's middle station.", "State", story.states_table, "state",
                top, [("Stations", "stations"), ("Poor or worse", "poor_or_worse")], story))
        parts.append(_drivers(story))
        content = (f"<div class='layout'>{intro}{_air_window(story.all_stations[0], story, top)}"
                   f"<div class='rest'>{''.join(parts)}</div></div>")
        script = (f"<script type='application/json' id='data'>{_page_data(story, top)}</script>"
                  f"<script>{(HERE / 'page.js').read_text(encoding='utf-8')}</script>")
    checks = "".join(f"<li>{_e(c)}</li>" for c in story.checks) or "<li>Nothing unusual found.</li>"
    css = (HERE / "page.css").read_text(encoding="utf-8")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(TITLE)}</title><style>{css}</style>
<script>document.documentElement.className = "js"</script></head>
<body><main>
{content}
<div class="notes"><h2>Checks on this snapshot</h2><ul>{checks}</ul>
<h2>How these numbers are made</h2><p>{_e(METHOD)}</p>
<footer><p>{_e(credit)}</p><p>File read: {_e(story.source)}</p>
<p>Made by india-live-data, a Tactical Hacker project.</p></footer></div>
</main>{script}</body></html>
"""
