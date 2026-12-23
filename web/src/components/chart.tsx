import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { allValues, formatValue, lastValue, linePath, scale, shownLabels, type Chart } from "@/lib/chart";
import { cn } from "@/lib/utils";

/**
 * A chart qbot draws itself (qbot#84), from the numbers a Task handed over: plain SVG, every word
 * as React text, nothing remote. Lines for change over time, grouped bars for comparing. Series
 * take `--series-1…4` in order; a legend names two or more, and the table under it has every
 * number, so neither colour nor hover is ever the only way to read it.
 */

const HEIGHT = 200;
const TOP = 12;
const BOTTOM = 24;
const BAR_MAX = 24;
const TICK_CHAR = 6.5;
const END_LABEL = 64;

function colour(index: number): string {
  return `var(--series-${index + 1})`;
}

/** A bar from the baseline `y0` to `y1`, its data end rounded and its baseline end square. */
function barPath(x: number, width: number, y0: number, y1: number): string {
  const up = y1 <= y0;
  const radius = Math.min(4, width / 2, Math.abs(y0 - y1));
  const end = up ? y1 + radius : y1 - radius;
  return [
    `M${x},${y0}`,
    `L${x},${end}`,
    `Q${x},${y1} ${x + radius},${y1}`,
    `L${x + width - radius},${y1}`,
    `Q${x + width},${y1} ${x + width},${end}`,
    `L${x + width},${y0}`,
    "Z",
  ].join("");
}

function useWidth(fallback: number) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const element = ref.current;
    if (element === null || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry !== undefined && entry.contentRect.width > 0) setWidth(Math.round(entry.contentRect.width));
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, width] as const;
}

export function ChartView({ chart, bare = false, className }: { chart: Chart; bare?: boolean; className?: string }) {
  const [wrapper, width] = useWidth(560);
  const [active, setActive] = useState<number | null>(null);
  const values = allValues(chart);
  if (values.length === 0) return null;

  const isLine = chart.kind === "line";
  const { lo, hi, ticks } = scale(values, !isLine);
  const tickTexts = ticks.map((tick) => formatValue(tick, chart.unit, true));
  const left = Math.max(...tickTexts.map((text) => text.length)) * TICK_CHAR + 10;
  const ends = isLine ? chart.series.map((series) => lastValue(series.values)) : [];
  const right = isLine ? END_LABEL : 4;
  const plot = Math.max(width - left - right, 80);
  const count = chart.labels.length;
  const band = plot / count;
  const step = count > 1 ? plot / (count - 1) : plot;
  const x = (index: number) => (isLine ? left + index * step : left + band * (index + 0.5));
  const y = (value: number) => TOP + (HEIGHT - TOP - BOTTOM) * (1 - (value - lo) / (hi - lo || 1));
  const baseline = y(Math.max(lo, Math.min(0, hi)));
  const shown = shownLabels(count, Math.max(2, Math.floor(plot / 72)));

  // End labels name the last values when they sit apart; otherwise the legend and the tooltip do.
  const endYs = ends.map((end) => (end === null ? null : y(end.value)));
  const placed = endYs.filter((value): value is number => value !== null).sort((a, b) => a - b);
  const endsApart = placed.every((value, index) => index === 0 || value - (placed[index - 1] ?? value) >= 14);

  const groupWidth = band * 0.72;
  const seriesCount = chart.series.length;
  const barWidth = Math.max(2, Math.min(BAR_MAX, (groupWidth - 2 * (seriesCount - 1)) / seriesCount));
  const groupSpan = barWidth * seriesCount + 2 * (seriesCount - 1);

  const at = (clientX: number, target: SVGSVGElement) => {
    const box = target.getBoundingClientRect();
    const scaleX = box.width > 0 ? width / box.width : 1;
    const px = (clientX - box.left) * scaleX - left;
    const index = isLine ? Math.round(px / step) : Math.floor(px / band);
    return Math.min(count - 1, Math.max(0, index));
  };
  const onPointer = (event: PointerEvent<SVGSVGElement>) => setActive(at(event.clientX, event.currentTarget));
  const onKey = (event: KeyboardEvent<SVGSVGElement>) => {
    const moves: Record<string, (from: number) => number> = {
      ArrowRight: (from) => Math.min(count - 1, from + 1),
      ArrowLeft: (from) => Math.max(0, from - 1),
      Home: () => 0,
      End: () => count - 1,
    };
    const move = moves[event.key];
    if (move === undefined) return;
    event.preventDefault();
    setActive((from) => move(from ?? 0));
  };

  const tipLeft = active === null ? 0 : Math.min(Math.max(x(active), 80), width - 80);

  return (
    <figure className={cn("m-0 flex min-w-0 flex-col gap-2", className)} data-testid="chart">
      {!bare && <figcaption className="text-sm font-medium">{chart.title}</figcaption>}
      {seriesCount > 1 && (
        <ul aria-label="Legend" className="m-0 flex list-none flex-wrap gap-x-4 gap-y-1 p-0 text-xs text-muted-foreground">
          {chart.series.map((series, index) => (
            <li key={series.name} className="flex items-center gap-1.5">
              <span
                aria-hidden
                className={isLine ? "h-0.5 w-3 rounded-full" : "size-2.5 rounded-sm"}
                style={{ background: colour(index) }}
              />
              {series.name}
            </li>
          ))}
        </ul>
      )}
      <div ref={wrapper} className="relative w-full">
        <svg
          role="img"
          aria-label={`${chart.title}: a ${isLine ? "line" : "bar"} chart. Its numbers are in the table below; arrow keys read them one by one.`}
          tabIndex={0}
          width="100%"
          height={HEIGHT}
          viewBox={`0 0 ${width} ${HEIGHT}`}
          className="block overflow-visible rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
          onPointerMove={onPointer}
          onPointerLeave={() => setActive(null)}
          onFocus={() => setActive((from) => from ?? count - 1)}
          onBlur={() => setActive(null)}
          onKeyDown={onKey}
        >
          {ticks.map((tick, index) => (
            <g key={tick}>
              <line x1={left} x2={left + plot} y1={y(tick)} y2={y(tick)} stroke="var(--border-subtle)" strokeWidth={1} />
              <text x={left - 8} y={y(tick)} dy="0.32em" textAnchor="end" className="fill-muted-foreground text-2xs tabular-nums">
                {tickTexts[index]}
              </text>
            </g>
          ))}
          {!isLine && <line x1={left} x2={left + plot} y1={baseline} y2={baseline} stroke="var(--border)" strokeWidth={1} />}
          {shown.map((index) => (
            <text
              key={index}
              x={x(index)}
              y={HEIGHT - 6}
              textAnchor={isLine && index === 0 ? "start" : isLine && index === count - 1 ? "end" : "middle"}
              className="fill-muted-foreground text-2xs"
            >
              {chart.labels[index]}
            </text>
          ))}
          {!isLine && active !== null && (
            <rect x={left + band * active} y={TOP} width={band} height={HEIGHT - TOP - BOTTOM} fill="var(--muted)" opacity={0.5} />
          )}
          {isLine && active !== null && (
            <line x1={x(active)} x2={x(active)} y1={TOP} y2={HEIGHT - BOTTOM} stroke="var(--muted-foreground)" strokeWidth={1} opacity={0.6} />
          )}
          {isLine
            ? chart.series.map((series, index) => (
                <path
                  key={series.name}
                  d={linePath(series.values, x, y)}
                  fill="none"
                  stroke={colour(index)}
                  strokeWidth={2}
                  strokeLinejoin="round"
                  strokeLinecap="round"
                />
              ))
            : chart.labels.map((label, labelIndex) =>
                chart.series.map((series, index) => {
                  const value = series.values[labelIndex];
                  if (value === null || value === undefined) return null;
                  const start = x(labelIndex) - groupSpan / 2 + index * (barWidth + 2);
                  return <path key={`${label}:${series.name}`} d={barPath(start, barWidth, baseline, y(value))} fill={colour(index)} />;
                }),
              )}
          {isLine &&
            chart.series.map((series, index) => {
              const end = ends[index];
              const point = active ?? end?.index;
              const value = point === undefined ? null : series.values[point];
              if (point === undefined || value === null || value === undefined) return null;
              return (
                <circle key={series.name} cx={x(point)} cy={y(value)} r={4} fill={colour(index)} stroke="var(--card)" strokeWidth={2} />
              );
            })}
          {isLine &&
            active === null &&
            endsApart &&
            ends.map((end, index) =>
              end === null ? null : (
                <text
                  key={chart.series[index]?.name ?? index}
                  x={x(end.index) + 8}
                  y={y(end.value)}
                  dy="0.32em"
                  className="fill-foreground text-2xs font-medium tabular-nums"
                >
                  {formatValue(end.value, chart.unit, true)}
                </text>
              ),
            )}
        </svg>
        {active !== null && (
          <div
            role="status"
            data-testid="chart-tooltip"
            className="pointer-events-none absolute top-0 z-10 flex -translate-x-1/2 flex-col gap-0.5 rounded-md border border-border bg-popover px-2.5 py-1.5 text-xs shadow-md"
            style={{ left: tipLeft }}
          >
            <span className="text-muted-foreground">{chart.labels[active]}</span>
            {chart.series.map((series, index) => {
              const value = series.values[active];
              return (
                <span key={series.name} className="flex items-center gap-1.5 whitespace-nowrap">
                  <span aria-hidden className="h-0.5 w-3 rounded-full" style={{ background: colour(index) }} />
                  <strong className="font-semibold tabular-nums">{value === null || value === undefined ? "—" : formatValue(value, chart.unit)}</strong>
                  {seriesCount > 1 && <span className="text-muted-foreground">{series.name}</span>}
                </span>
              );
            })}
          </div>
        )}
      </div>
      {!bare && (
        <>
          {chart.source !== "" && <p className="m-0 text-2xs text-muted-foreground">Source: {chart.source}</p>}
          <details className="text-xs">
            <summary className="cursor-pointer text-muted-foreground">Show the numbers</summary>
            <table className="mt-1 border-collapse tabular-nums">
              <caption className="sr-only">{chart.title}</caption>
              <thead>
                <tr className="text-left text-muted-foreground">
                  <th scope="col" className="pr-4 font-medium">
                    {isLine ? "When" : "What"}
                  </th>
                  {chart.series.map((series) => (
                    <th key={series.name} scope="col" className="pr-4 font-medium">
                      {series.name}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {chart.labels.map((label, index) => (
                  <tr key={`${index}:${label}`}>
                    <th scope="row" className="pr-4 text-left font-normal">
                      {label}
                    </th>
                    {chart.series.map((series) => {
                      const value = series.values[index];
                      return (
                        <td key={series.name} className="pr-4">
                          {value === null || value === undefined ? "—" : formatValue(value, chart.unit)}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </>
      )}
    </figure>
  );
}
