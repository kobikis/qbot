import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";

// The Browser's snapshot script (docker/browser/driver.py's SNAPSHOT_JS), run as it runs in the
// Browser's container, in a real Chromium: what qbot reads of a page. No server is needed; each
// test sets the page's HTML itself.

const DRIVER = fileURLToPath(new URL("../../docker/browser/driver.py", import.meta.url));
const SNAPSHOT_JS = /SNAPSHOT_JS = r"""\n([\s\S]*?)\n"""/.exec(readFileSync(DRIVER, "utf8"))?.[1];

interface SnapshotNode {
  readonly role: string;
  readonly name: string;
  readonly href?: string;
}

async function snapshot(page: Page, html: string): Promise<SnapshotNode[]> {
  if (SNAPSHOT_JS === undefined) throw new Error("No SNAPSHOT_JS in driver.py.");
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.setContent(html);
  const found = (await page.evaluate(`(${SNAPSHOT_JS})()`)) as { nodes: SnapshotNode[] };
  return found.nodes.map(({ role, name, href }) => (href === undefined ? { role, name } : { role, name, href }));
}

test("a page whose body is 0px tall, everything in it positioned (as YouTube's), is read whole", async ({ page }) => {
  const nodes = await snapshot(
    page,
    `<style>body { margin: 0; height: 0; overflow: auto scroll; } #app { position: absolute; top: 0; left: 0; width: 100%; }</style>
     <body><div id="app">
       <h1>Matt Pocock</h1>
       <p>482K subscribers</p>
       <a href="https://www.youtube.com/watch?v=one">A video</a>
     </div></body>`,
  );

  expect(nodes).toEqual([
    { role: "heading", name: "Matt Pocock" },
    { role: "text", name: "482K subscribers" },
    { role: "link", name: "A video", href: "https://www.youtube.com/watch?v=one" },
  ]);
});

test("what no one sees is still left out", async ({ page }) => {
  const nodes = await snapshot(
    page,
    `<body>
       <p>Seen</p>
       <p style="position: absolute; left: -9999px; width: 200px">Moved off the page</p>
       <p style="position: absolute; top: -500px; height: 40px">Above the page</p>
       <p style="opacity: 0">Transparent</p>
       <p style="display: none">Not shown</p>
       <p aria-hidden="true">Hidden from readers</p>
       <div style="height: 0; overflow: hidden"><p>Clipped away</p></div>
       <div style="position: absolute; left: -9999px; height: 0"><p style="width: 100px">Off the page, in an empty box</p></div>
     </body>`,
  );

  expect(nodes).toEqual([{ role: "text", name: "Seen" }]);
});

test("a heading that is a link (a video's title) carries its address and a number", async ({ page }) => {
  const nodes = await snapshot(
    page,
    `<body>
       <h3><a href="https://www.youtube.com/watch?v=jVBlkOF8sHk">Watch me ship a feature</a></h3>
       <p>538K views</p>
       <h3>Not a link</h3>
       <h3><a href="https://example.com/hidden" style="display: none">x</a>Its link hidden</h3>
     </body>`,
  );

  expect(nodes).toEqual([
    { role: "heading", name: "Watch me ship a feature", href: "https://www.youtube.com/watch?v=jVBlkOF8sHk" },
    { role: "text", name: "538K views" },
    { role: "heading", name: "Not a link" },
    { role: "heading", name: "Its link hidden" },
  ]);
  expect(await page.locator("h3 a").first().getAttribute("data-qbot-n")).toBe("1");
});
