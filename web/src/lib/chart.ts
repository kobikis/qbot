/**
 * A chart qbot draws itself (qbot#84): only numbers and short words, as the app checked them
 * (`qbot.charts`), drawn as SVG of the UI's own by `components/chart.tsx`. Pure helpers here.
 */

export interface ChartSeries {
  readonly name: string;
  /** One per label; null where there is none (a gap). */
  readonly values: readonly (number | null)[];
}

export interface Chart {
  readonly title: string;
  readonly kind: "line" | "bar";
  readonly unit: string;
  readonly labels: readonly string[];
  readonly series: readonly ChartSeries[];
  readonly source: string;
}

const PLAIN = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
const COMPACT = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });

/** A value with its unit, as qbot writes tracked values: `$612`, `4.5%`, `1,049.5 USD`. */
export function formatValue(value: number, unit: string, compact = false): string {
  const number = (compact && Math.abs(value) >= 10_000 ? COMPACT : PLAIN).format(Math.abs(value));
  const sign = value < 0 ? "−" : "";
  if (unit === "") return `${sign}${number}`;
  if (unit === "%") return `${sign}${number}%`;
  if (/^\p{L}/u.test(unit)) return `${sign}${number} ${unit}`;
  return `${sign}${unit}${number}`;
}

export interface Scale {
  readonly lo: number;
  readonly hi: number;
  readonly ticks: readonly number[];
}

function niceStep(span: number, count: number): number {
  const raw = span / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const fraction = raw / power;
  const nice = fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 2.5 ? 2.5 : fraction <= 5 ? 5 : 10;
  return nice * power;
}

/**
 * Round ticks around the values. A bar chart starts at zero (its length is the value); a line's
 * axis fits the values, since its job is the change.
 */
export function scale(values: readonly number[], fromZero: boolean, count = 4): Scale {
  let min = Math.min(...values);
  let max = Math.max(...values);
  if (fromZero) {
    min = Math.min(0, min);
    max = Math.max(0, max);
  }
  if (min === max) {
    const pad = min === 0 ? 1 : Math.abs(min) * 0.1;
    min -= fromZero && min >= 0 ? 0 : pad;
    max += pad;
  }
  const step = niceStep(max - min, count);
  const lo = Math.floor(min / step) * step;
  const hi = Math.ceil(max / step) * step;
  const ticks: number[] = [];
  for (let tick = lo; tick <= hi + step / 2; tick += step) ticks.push(Number(tick.toPrecision(12)));
  return { lo, hi, ticks };
}

/** Which labels fit along the bottom: at most `room`, evenly spaced, the first and last always. */
export function shownLabels(count: number, room: number): readonly number[] {
  if (count <= room) return Array.from({ length: count }, (_, index) => index);
  const every = Math.ceil((count - 1) / (room - 1));
  const shown: number[] = [];
  for (let index = 0; index < count - 1; index += every) shown.push(index);
  if (count - 1 - (shown.at(-1) ?? 0) < every / 2) shown.pop();
  shown.push(count - 1);
  return shown;
}

/** The values a chart draws: every number of every series. */
export function allValues(chart: Chart): number[] {
  return chart.series.flatMap((series) => series.values.filter((value): value is number => value !== null));
}

/**
 * A line's path, broken at gaps: one `M…L…` run per stretch of values. `x` and `y` place a point.
 */
export function linePath(values: readonly (number | null)[], x: (index: number) => number, y: (value: number) => number): string {
  let path = "";
  let drawing = false;
  values.forEach((value, index) => {
    if (value === null) {
      drawing = false;
      return;
    }
    path += `${drawing ? "L" : "M"}${x(index).toFixed(1)},${y(value).toFixed(1)}`;
    drawing = true;
  });
  return path;
}

/** The last value a series has, and where: what its end label says. */
export function lastValue(values: readonly (number | null)[]): { index: number; value: number } | null {
  for (let index = values.length - 1; index >= 0; index -= 1) {
    const value = values[index];
    if (value !== null && value !== undefined) return { index, value };
  }
  return null;
}
