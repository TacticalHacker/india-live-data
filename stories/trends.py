"""What the trend stories share: reading the day files, a line chart, the page, the command.

A trend story compares days, so it reads ``<feed>/days/YYYY-MM-DD.parquet`` (see
``pipeline/days.py``). Until there are enough days, its page says how far along we are
instead of showing numbers that don't mean much yet.
"""
from __future__ import annotations

import argparse
import html
import json
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Protocol

import requests

from pipeline.config import REPO_ROOT, Feed
from pipeline.days import IST, day_key
from pipeline.publish import DEFAULT_REGION, S3Target, credit_line

HERE = Path(__file__).resolve().parent


class DaySource(Protocol):
    name: str

    def files(self, feed_name: str, first: date, last: date) -> list[Path]: ...


class BucketDays:
    """Day files from the public bucket, downloaded into a folder."""

    def __init__(self, base_url: str, folder: Path, session: Any):
        self.name = base_url
        self._folder = folder
        self._session = session

    def files(self, feed_name: str, first: date, last: date) -> list[Path]:
        found = []
        for n in range((last - first).days + 1):
            day = first + timedelta(days=n)
            resp = self._session.get(f"{self.name}/{day_key(feed_name, day)}", timeout=60)
            # S3 answers 403, not 404, for a missing file in a bucket that can't be listed.
            if resp.status_code in (403, 404):
                continue
            if resp.status_code != 200:
                raise SystemExit(f"Download of {feed_name} for {day} failed with "
                                 f"HTTP {resp.status_code}")
            path = self._folder / f"{day}.parquet"
            path.write_bytes(resp.content)
            found.append(path)
        return found


class FolderDays:
    """Day files already on this computer, named YYYY-MM-DD.parquet."""

    def __init__(self, folder: Path):
        self.name = str(folder)
        self._folder = folder

    def files(self, feed_name: str, first: date, last: date) -> list[Path]:
        days = (first + timedelta(days=n) for n in range((last - first).days + 1))
        return [p for p in (self._folder / f"{d}.parquet" for d in days) if p.is_file()]


@dataclass
class Trend:
    """A story's numbers. ``waiting`` says why there is no story yet; None when there is."""
    source: str
    waiting: str | None = None
    points: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    numbers: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"source": self.source, "ready": self.waiting is None, "waiting": self.waiting,
                "points": self.points, "checks": self.checks, **self.numbers}


def esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def day_name(day: date) -> str:
    return f"{day.day} {day:%b}"


class LineChart:
    """One line over days, as inline SVG, with a table of the same numbers under it."""

    WIDTH, HEIGHT, LEFT, RIGHT, TOP, BOTTOM = 560, 220, 46, 14, 14, 28

    def __init__(self, title: str, values: list[tuple[date, float]], unit: str,
                 show: Callable[[float], str]):
        self._title = title
        self._values = values
        self._unit = unit
        self._show = show

    @staticmethod
    def ticks(top: float) -> list[float]:
        """Round steps from 0 to at least ``top``, in at most five steps."""
        step = 1.0
        while top / step > 5:
            for factor in (2, 5, 10):
                if top / (step * factor) <= 5:
                    break
            step *= factor
        out = [0.0]
        while out[-1] < top:
            out.append(out[-1] + step)
        return out

    def render(self) -> str:
        first, last = self._values[0][0], self._values[-1][0]
        span = max(1, (last - first).days)
        ticks = self.ticks(max(v for _, v in self._values) or 1)
        right, floor = self.WIDTH - self.RIGHT, self.HEIGHT - self.BOTTOM

        def x(day: date) -> float:
            return self.LEFT + (right - self.LEFT) * (day - first).days / span

        def y(value: float) -> float:
            return floor - (floor - self.TOP) * value / ticks[-1]
        grid = "".join(
            f"<line class='grid' x1='{self.LEFT}' x2='{right}' y1='{y(t):.1f}' y2='{y(t):.1f}'/>"
            f"<text x='{self.LEFT - 8}' y='{y(t) + 4:.1f}' text-anchor='end'>{t:,.0f}</text>"
            for t in ticks)
        middle = first + timedelta(days=span // 2)
        days = "".join(
            f"<text x='{x(d):.1f}' y='{self.HEIGHT - 6}' text-anchor='{a}'>{day_name(d)}</text>"
            for d, a in ((first, "start"), (middle, "middle"), (last, "end")))
        path = "M" + "L".join(f"{x(d):.1f} {y(v):.1f}" for d, v in self._values)
        spots = "".join(
            f"<circle cx='{x(d):.1f}' cy='{y(v):.1f}' r='4' "
            f"data-label='{esc(day_name(d))}: {esc(self._show(v))}'/>" for d, v in self._values)
        rows = "".join(f"<tr><td>{day_name(d)}</td><td class='num'>{esc(self._show(v))}</td></tr>"
                       for d, v in self._values)
        return (f"<figure class='chart'><figcaption><b>{esc(self._title)}</b> "
                f"<span>{esc(self._unit)}</span></figcaption><div class='plot'>"
                f"<svg viewBox='0 0 {self.WIDTH} {self.HEIGHT}' role='img' aria-label='"
                f"{esc(self._title)}, {esc(self._unit)}: from {esc(self._show(self._values[0][1]))} "
                f"on {day_name(first)} to {esc(self._show(self._values[-1][1]))} on "
                f"{day_name(last)}'>{grid}{days}<path class='line' d='{path}'/>{spots}</svg></div>"
                f"<details><summary>Show the numbers</summary><table><tbody>{rows}</tbody></table>"
                "</details></figure>")


def table(headers: list[str], rows: list[list[Any]], text_columns: int = 1) -> str:
    """A table whose first ``text_columns`` columns are text and the rest numbers."""
    def cls(i: int) -> str:
        return "" if i < text_columns else " class='num'"
    head = "".join(f"<th scope='col'{cls(i)}>{esc(h)}</th>" for i, h in enumerate(headers))
    body = "".join("<tr>" + "".join(f"<td{cls(i)}>{esc(v)}</td>" for i, v in enumerate(r)) + "</tr>"
                   for r in rows)
    return f"<div class='scroll'><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


class TrendPage:
    """The HTML page around a story: one file that loads nothing else."""

    def __init__(self, title: str, method: str, credit: str):
        self._title = title
        self._method = method
        self._credit = credit

    def render(self, trend: Trend, sections: str) -> str:
        if trend.waiting:
            main = f"<p class='waiting'><b>Not enough history yet.</b> {esc(trend.waiting)}</p>"
        else:
            main = "<ul class='points'>" + "".join(f"<li>{esc(p)}</li>" for p in trend.points)
            main += "</ul>" + sections
        checks = "".join(f"<li>{esc(c)}</li>" for c in trend.checks)
        checks = f"<h2>Be careful about</h2><ul>{checks}</ul>" if checks else ""
        css = (HERE / "trends.css").read_text(encoding="utf-8")
        script = (HERE / "trends.js").read_text(encoding="utf-8")
        return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(self._title)}</title><style>{css}</style></head>
<body><main><h1>{esc(self._title)}</h1>
{main}
{checks}<h2>How these numbers are made</h2><p>{esc(self._method)}</p>
<footer><p>{esc(self._credit)}</p><p>Files read: {esc(trend.source)}</p>
<p>Made by india-live-data, a Tactical Hacker project.</p></footer>
</main><script>{script}</script></body></html>
"""


class TrendStory(Protocol):
    """One trend story: which days it needs, its sums and its page sections."""
    slug: str
    title: str
    method: str

    def window(self, end: date) -> tuple[date, date]: ...

    def analyse(self, files: list[Path], end: date, source: str) -> Trend: ...

    def sections(self, trend: Trend) -> str: ...


class TrendCommand:
    """The command line for one trend story."""

    def __init__(self, story: TrendStory, feed: Feed, session: Any = requests,
                 now: Callable[[], datetime] = lambda: datetime.now(IST)):
        self._story = story
        self._feed = feed
        self._session = session
        self._now = now

    def run(self, argv: list[str] | None = None) -> int:
        p = argparse.ArgumentParser(description=f"Build the '{self._story.title}' page.")
        src = p.add_mutually_exclusive_group(required=True)
        src.add_argument("--bucket", help="read the day files from this public S3 bucket")
        src.add_argument("--days-dir", help="or from a folder of YYYY-MM-DD.parquet files")
        p.add_argument("--region", default=DEFAULT_REGION, help="the bucket's AWS region")
        p.add_argument("--end", type=date.fromisoformat,
                       help="last day of the story, YYYY-MM-DD (default: yesterday in India)")
        p.add_argument("--out", help="output folder (default: publish-output/stories/<story>)")
        args = p.parse_args(argv)
        end = args.end or self._now().astimezone(IST).date() - timedelta(days=1)
        with tempfile.TemporaryDirectory() as tmp:
            source: DaySource = (
                BucketDays(S3Target(args.bucket, args.region).public_base_url, Path(tmp),
                           self._session) if args.bucket else FolderDays(Path(args.days_dir)))
            files = source.files(self._feed.name, *self._story.window(end))
            trend = self._story.analyse(files, end, source.name)
        page = TrendPage(self._story.title, self._story.method, credit_line(self._feed))
        sections = "" if trend.waiting else self._story.sections(trend)
        out = Path(args.out) if args.out else (
            REPO_ROOT / "publish-output" / "stories" / self._story.slug)
        out.mkdir(parents=True, exist_ok=True)
        (out / "index.html").write_text(page.render(trend, sections), encoding="utf-8")
        (out / "summary.json").write_text(
            json.dumps(trend.to_dict(), indent=2, ensure_ascii=False, default=str) + "\n",
            encoding="utf-8")
        for line in [trend.waiting] if trend.waiting else trend.points:
            print(f"[{line}]")
        print(f"Read [{len(files)}] day files. Wrote [{out / 'index.html'}] and summary.json")
        return 0
