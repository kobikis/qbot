import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import type { Chart } from "@/lib/chart";
import { ChartView } from "./chart";

const NVDA: Chart = {
  title: "NVDA over the past year",
  kind: "line",
  unit: "$",
  labels: ["Jan", "Apr", "Jul", "Oct", "Dec"],
  series: [{ name: "NVDA", values: [189.21, 160.5, null, 150, 139.06] }],
  source: "Yahoo Finance",
};

const FARES: Chart = {
  title: "TLV ⇄ BKK fares",
  kind: "bar",
  unit: "$",
  labels: ["El Al", "Etihad"],
  series: [
    { name: "Economy", values: [1041, 845] },
    { name: "Business", values: [3900, null] },
  ],
  source: "airline sites",
};

test("a chart is named, says where its numbers came from, and has them all in a table", () => {
  render(<ChartView chart={NVDA} />);

  const chart = screen.getByRole("img", { name: /NVDA over the past year: a line chart/ });
  expect(chart.tagName.toLowerCase()).toBe("svg");
  expect(screen.getByText("Source: Yahoo Finance")).toBeTruthy();
  const table = screen.getByRole("table", { name: "NVDA over the past year" });
  const rows = within(table).getAllByRole("row");
  expect(rows.map((row) => row.textContent)).toEqual(["WhenNVDA", "Jan$189.21", "Apr$160.5", "Jul—", "Oct$150", "Dec$139.06"]);
  // One series: no legend; its last value is labelled at its end.
  expect(screen.queryByRole("list", { name: "Legend" })).toBeNull();
  expect(chart.textContent).toContain("$139.06");
});

test("the arrow keys read the values one by one", () => {
  render(<ChartView chart={NVDA} />);
  const chart = screen.getByRole("img");

  fireEvent.focus(chart);
  expect(screen.getByTestId("chart-tooltip").textContent).toBe("Dec$139.06");
  fireEvent.keyDown(chart, { key: "Home" });
  expect(screen.getByTestId("chart-tooltip").textContent).toBe("Jan$189.21");
  fireEvent.keyDown(chart, { key: "ArrowRight" });
  fireEvent.keyDown(chart, { key: "ArrowRight" });
  expect(screen.getByTestId("chart-tooltip").textContent).toBe("Jul—");
  fireEvent.blur(chart);
  expect(screen.queryByTestId("chart-tooltip")).toBeNull();
});

test("two series get a legend and a bar each, and the tooltip names them", () => {
  const { container } = render(<ChartView chart={FARES} />);

  const legend = screen.getByRole("list", { name: "Legend" });
  expect(within(legend).getAllByRole("listitem").map((item) => item.textContent)).toEqual(["Economy", "Business"]);
  // Three numbers, three bars: the gap draws nothing.
  expect(container.querySelectorAll("svg path")).toHaveLength(3);
  fireEvent.focus(screen.getByRole("img"));
  expect(screen.getByTestId("chart-tooltip").textContent).toBe("Etihad$845Economy—Business");
});

test("words from the model stay text, never markup", () => {
  const sneaky: Chart = { ...NVDA, title: "<img src=x onerror=alert(1)>", labels: ["<b>a</b>", "b", "c", "d", "e"] };
  const { container } = render(<ChartView chart={sneaky} />);

  expect(container.querySelector("img")).toBeNull();
  expect(container.querySelector("b")).toBeNull();
  expect(screen.getAllByText("<img src=x onerror=alert(1)>")).toHaveLength(2);
});

test("bare, for a tracked value, it draws only the chart", () => {
  render(<ChartView chart={NVDA} bare />);

  expect(screen.getByRole("img")).toBeTruthy();
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.queryByText(/Source:/)).toBeNull();
});
