import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

// Charts qbot draws itself (qbot#84): the e2e app's fake model answers "Chart: <title>" with
// `show_chart`, a year of a share's price. The UI draws it under the answer as its own SVG, with
// a tooltip on hover and every number in a table; nothing remote loads.

test("a chart the Task drew shows under its answer, with its numbers", async ({ page }) => {
  const title = `NVDA ${randomUUID().slice(0, 8)}`;
  const remote: string[] = [];
  page.on("request", (request) => {
    if (!new URL(request.url()).hostname.match(/^(127\.0\.0\.1|localhost)$/)) remote.push(request.url());
  });
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(`Chart: ${title}`);
  await page.getByRole("button", { name: "Ask", exact: true }).click();

  const task = page.getByRole("listitem", { name: `Chart: ${title}` });
  const chart = task.getByRole("img", { name: new RegExp(`^${title}: a line chart`) });
  await expect(chart).toBeVisible({ timeout: 30_000 });
  await expect(task.getByRole("list", { name: "What qbot did" })).toHaveText(`Chart: ${title}`);
  await expect(task.getByText("Source: Yahoo Finance")).toBeVisible();

  const box = await chart.boundingBox();
  if (box === null) throw new Error("The chart has no box.");
  await page.mouse.move(box.x + box.width * 0.02, box.y + box.height / 2);
  await expect(task.getByTestId("chart-tooltip")).toHaveText("Jan$189.21");

  await task.getByText("Show the numbers").click();
  await expect(task.getByRole("table", { name: title }).getByRole("row")).toHaveCount(8);
  expect(remote).toEqual([]);
});
