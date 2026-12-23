import { expect, test } from "vitest";
import { formatValue, lastValue, linePath, scale, shownLabels } from "./chart";

test("a value reads with its unit as qbot writes tracked values", () => {
  expect(formatValue(612, "$")).toBe("$612");
  expect(formatValue(4.5, "%")).toBe("4.5%");
  expect(formatValue(1049.5, "USD")).toBe("1,049.5 USD");
  expect(formatValue(-3, "")).toBe("−3");
  expect(formatValue(25_000, "₪", true)).toBe("₪25K");
  expect(formatValue(9_999, "₪", true)).toBe("₪9,999");
});

test("a bar axis starts at zero and a line axis fits its values, on round ticks", () => {
  expect(scale([120, 243], true)).toEqual({ lo: 0, hi: 300, ticks: [0, 100, 200, 300] });
  const line = scale([118.25, 243.37], false);
  expect([line.lo, line.hi]).toEqual([100, 250]);
  expect(line.ticks).toEqual([100, 150, 200, 250]);
  expect(scale([5, 5], false).ticks.length).toBeGreaterThan(1);
});

test("only the labels that fit are shown, the first and last always", () => {
  expect(shownLabels(4, 7)).toEqual([0, 1, 2, 3]);
  const many = shownLabels(60, 7);
  expect(many[0]).toBe(0);
  expect(many.at(-1)).toBe(59);
  expect(many.length).toBeLessThanOrEqual(7);
});

test("a line breaks at a gap, and its end is its last value", () => {
  const x = (index: number) => index * 10;
  const y = (value: number) => value;
  expect(linePath([1, 2, null, 4, 5], x, y)).toBe("M0.0,1.0L10.0,2.0M30.0,4.0L40.0,5.0");
  expect(lastValue([1, 2, null])).toEqual({ index: 1, value: 2 });
  expect(lastValue([null, null])).toBeNull();
});
