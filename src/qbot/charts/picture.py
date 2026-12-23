"""A chart as a PNG (qbot#86), for the Surfaces that can't draw one: Slack and Telegram get it as a
picture under the answer.

Drawn with Pillow from the chart's checked numbers and words, as the web UI draws it
(`web/src/components/chart.tsx`): the same series colours, round ticks, a legend for two or more
series, the last value named at a line's end, and the source. Light, which reads in either theme
of either app. It is drawn at twice the size and scaled down, so lines and text come out smooth.
Nothing is fetched; words are only ever drawn as text.
"""

import io
import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from qbot.charts.store import Chart
from qbot.schedules.tracked import tracked_value_text

WIDTH = 1200
HEIGHT = 640
_S = 2  # drawn at twice the size, then scaled down

_BACKGROUND = "#ffffff"
_TEXT = "#18181b"
_MUTED = "#5c5c66"
_GRID = "#ebebef"
_BASELINE = "#c9c9d1"
# `--series-1…4` of the web UI's light theme (web/src/index.css), in this order, never cycled.
SERIES = ("#257de0", "#f47230", "#00b894", "#f2a600")

_PAD = 32
_TITLE = 28
_BODY = 20
_SMALL = 18
_LINE = 4
_DOT = 6
_BAR_MAX = 40


type Font = ImageFont.FreeTypeFont | ImageFont.ImageFont

# The Mac's own fonts, widest coverage first (dashes, arrows, accented and Hebrew letters); else
# Pillow's built-in one, which has Latin letters only.
FONTS = (
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
)


@cache
def _font(size: int) -> Font:
    for path in FONTS:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size * _S)
            except OSError:
                continue
    return ImageFont.load_default(size=size * _S)


def _width(draw: ImageDraw.ImageDraw, text: str, font: Font) -> float:
    return draw.textlength(text, font=font) / _S


def value_text(value: float, unit: str, compact: bool = False) -> str:
    """As the web chart and tracked values say it: `$612`, `4.5%`, `1,049.5 USD`; on an axis,
    10,000 and over as `25K`, `1.2M`."""
    if compact and abs(value) >= 10_000:
        for size, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
            if abs(value) >= size:
                number = f"{abs(value) / size:.1f}".removesuffix(".0") + suffix
                sign = "−" if value < 0 else ""
                if unit == "":
                    return sign + number
                if unit == "%":
                    return f"{sign}{number}%"
                if unit[:1].isalpha():
                    return f"{sign}{number} {unit}"
                return f"{sign}{unit}{number}"
    text = tracked_value_text(abs(value), unit or None)
    return f"−{text}" if value < 0 else text


@dataclass(frozen=True)
class Scale:
    lo: float
    hi: float
    ticks: tuple[float, ...]


def scale(values: Sequence[float], from_zero: bool, count: int = 4) -> Scale:
    """Round ticks around the values: a bar's axis starts at zero, a line's fits its values."""
    low, high = min(values), max(values)
    if from_zero:
        low, high = min(0.0, low), max(0.0, high)
    if low == high:
        pad = 1.0 if low == 0 else abs(low) * 0.1
        low -= 0 if from_zero and low >= 0 else pad
        high += pad
    raw = (high - low) / count
    power = 10 ** math.floor(math.log10(raw))
    fraction = raw / power
    nice = next(n for n in (1, 2, 2.5, 5, 10) if fraction <= n)
    step = nice * power
    lo, hi = math.floor(low / step) * step, math.ceil(high / step) * step
    ticks: list[float] = []
    tick = lo
    while tick <= hi + step / 2:
        ticks.append(float(f"{tick:.12g}"))
        tick += step
    return Scale(lo=lo, hi=hi, ticks=tuple(ticks))


def shown_labels(count: int, room: int) -> list[int]:
    """Which labels fit along the bottom: at most `room`, evenly spaced, first and last always."""
    room = max(room, 2)
    if count <= room:
        return list(range(count))
    every = math.ceil((count - 1) / (room - 1))
    shown = list(range(0, count - 1, every))
    if count - 1 - shown[-1] < every / 2:
        shown.pop()
    return [*shown, count - 1]


def describe(chart: Chart) -> str:
    """The chart in words, for a screen reader: what each series did from its first value to its
    last."""
    parts: list[str] = []
    for series in chart.series:
        points = [
            (label, v)
            for label, v in zip(chart.labels, series.values, strict=True)
            if v is not None
        ]
        (first_label, first), (last_label, last) = points[0], points[-1]
        parts.append(
            f"{series.name} from {value_text(first, chart.unit)} ({first_label}) to "
            f"{value_text(last, chart.unit)} ({last_label})"
        )
    kind = "Line chart" if chart.kind == "line" else "Bar chart"
    return f"{kind}, {chart.title}: " + "; ".join(parts) + "."


def png(chart: Chart) -> bytes:
    """The chart, as PNG bytes, `WIDTH` by `HEIGHT`."""
    image = Image.new("RGB", (WIDTH * _S, HEIGHT * _S), _BACKGROUND)
    draw = ImageDraw.Draw(image)
    title, body, small = _font(_TITLE), _font(_BODY), _font(_SMALL)

    def text(x: float, y: float, words: str, font: Font, fill: str, anchor: str = "la") -> None:
        draw.text((x * _S, y * _S), words, font=font, fill=fill, anchor=anchor)

    y = _PAD
    text(_PAD, y, _fit(draw, chart.title, title, WIDTH - 2 * _PAD), title, _TEXT)
    y += _TITLE + 16
    is_line = chart.kind == "line"
    if len(chart.series) > 1:
        x = float(_PAD)
        for index, series in enumerate(chart.series):
            colour = SERIES[index]
            middle = y + _BODY / 2
            if is_line:
                _rect(draw, x, middle - 2, x + 22, middle + 2, colour, radius=2)
            else:
                _rect(draw, x + 4, middle - 8, x + 20, middle + 8, colour, radius=3)
            name = _fit(draw, series.name, body, 260)
            text(x + 30, middle, name, body, _MUTED, "lm")
            x += 30 + _width(draw, name, body) + 28
        y += _BODY + 16

    values = [v for series in chart.series for v in series.values if v is not None]
    bottom = HEIGHT - _PAD - (_SMALL + 14 if chart.source else 0) - (_SMALL + 14)
    top = y + 8
    axis = scale(values, from_zero=not is_line)
    tick_texts = [value_text(tick, chart.unit, compact=True) for tick in axis.ticks]
    left = _PAD + max(_width(draw, t, small) for t in tick_texts) + 14
    ends = [_last(series.values) for series in chart.series] if is_line else []
    end_room = (
        max((_width(draw, value_text(e[1], chart.unit, True), small) for e in ends if e), default=0)
        + 22
        if is_line
        else 0
    )
    right = WIDTH - _PAD - end_room
    plot = right - left
    count = len(chart.labels)
    band = plot / count
    step = plot / (count - 1) if count > 1 else plot

    def x_of(index: int) -> float:
        return left + index * step if is_line else left + band * (index + 0.5)

    def y_of(value: float) -> float:
        return top + (bottom - top) * (1 - (value - axis.lo) / ((axis.hi - axis.lo) or 1))

    for tick, words in zip(axis.ticks, tick_texts, strict=True):
        _line(draw, [(left, y_of(tick)), (right, y_of(tick))], _GRID, 1)
        text(left - 12, y_of(tick), words, small, _MUTED, "rm")
    baseline = y_of(max(axis.lo, min(0.0, axis.hi)))
    if not is_line:
        _line(draw, [(left, baseline), (right, baseline)], _BASELINE, 1.5)

    widest = max(_width(draw, label, small) for label in chart.labels)
    for index in shown_labels(count, int(plot // (widest + 20))):
        anchor = "ma"
        if is_line and index == 0:
            anchor = "la"
        elif is_line and index == count - 1:
            anchor = "ra"
        text(x_of(index), bottom + 12, chart.labels[index], small, _MUTED, anchor)

    if is_line:
        for index, series in enumerate(chart.series):
            stretch: list[tuple[float, float]] = []
            for at, value in enumerate([*series.values, None]):
                if value is None:
                    if len(stretch) > 1:
                        _line(draw, stretch, SERIES[index], _LINE)
                    elif len(stretch) == 1:
                        _dot(draw, *stretch[0], SERIES[index], _DOT - 2)
                    stretch = []
                else:
                    stretch.append((x_of(at), y_of(value)))
        placed = sorted(y_of(e[1]) for e in ends if e)
        apart = all(b - a >= 24 for a, b in itertools.pairwise(placed))
        for index, end in enumerate(ends):
            if end is None:
                continue
            _dot(draw, x_of(end[0]), y_of(end[1]), SERIES[index], _DOT)
            if apart:
                words = value_text(end[1], chart.unit, compact=True)
                text(x_of(end[0]) + 14, y_of(end[1]), words, small, _TEXT, "lm")
    else:
        kinds = len(chart.series)
        bar = max(4.0, min(_BAR_MAX, (band * 0.72 - 4 * (kinds - 1)) / kinds))
        span = bar * kinds + 4 * (kinds - 1)
        for at in range(count):
            for index, series in enumerate(chart.series):
                value = series.values[at]
                if value is None:
                    continue
                x0 = x_of(at) - span / 2 + index * (bar + 4)
                y1 = y_of(value)
                up = y1 <= baseline
                radius = min(6.0, bar / 2, abs(baseline - y1))
                _rect(
                    draw,
                    x0,
                    min(y1, baseline),
                    x0 + bar,
                    max(y1, baseline),
                    SERIES[index],
                    radius=radius,
                    corners=(up, up, not up, not up),
                )

    if chart.source:
        source = _fit(draw, f"Source: {chart.source}", small, WIDTH - 2 * _PAD)
        text(_PAD, HEIGHT - _PAD - _SMALL, source, small, _MUTED)

    out = io.BytesIO()
    # Pillow's own annotation of `resize` leaves a type unknown.
    small = image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)  # pyright: ignore[reportUnknownMemberType]
    small.save(out, "PNG", optimize=True)
    return out.getvalue()


def _fit(draw: ImageDraw.ImageDraw, words: str, font: Font, room: float) -> str:
    if _width(draw, words, font) <= room:
        return words
    while words and _width(draw, words + "…", font) > room:
        words = words[:-1]
    return words + "…"


def _last(values: Sequence[float | None]) -> tuple[int, float] | None:
    for index in range(len(values) - 1, -1, -1):
        value = values[index]
        if value is not None:
            return index, value
    return None


def _line(
    draw: ImageDraw.ImageDraw, points: list[tuple[float, float]], fill: str, width: float
) -> None:
    scaled = [(x * _S, y * _S) for x, y in points]
    draw.line(scaled, fill=fill, width=max(1, round(width * _S)), joint="curve")
    if width > 1:
        for x, y in scaled[:: max(1, len(scaled) - 1)]:
            half = width * _S / 2
            draw.ellipse((x - half, y - half, x + half, y + half), fill=fill)


def _dot(draw: ImageDraw.ImageDraw, x: float, y: float, fill: str, radius: float) -> None:
    ring = radius + 3
    draw.ellipse(((x - ring) * _S, (y - ring) * _S, (x + ring) * _S, (y + ring) * _S), _BACKGROUND)
    draw.ellipse(((x - radius) * _S, (y - radius) * _S, (x + radius) * _S, (y + radius) * _S), fill)


def _rect(
    draw: ImageDraw.ImageDraw,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    fill: str,
    *,
    radius: float = 0,
    corners: tuple[bool, bool, bool, bool] | None = None,
) -> None:
    draw.rounded_rectangle(
        (x0 * _S, y0 * _S, x1 * _S, y1 * _S),
        radius=round(radius * _S),
        fill=fill,
        corners=corners,
    )
