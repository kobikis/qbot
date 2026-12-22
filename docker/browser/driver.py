"""`python /app/driver.py <proxy URL>`: the Browser's container's one job (ADR-0007).

One Chromium, one context, one tab, for one Task. The app writes one JSON request a line on
stdin and reads one JSON answer a line on stdout (qbot.browser.container):

    {"op": "goto", "url": "https://…", "timeout_ms": 20000}
    {"op": "snapshot"}
    → {"ok": true, "page": {"url", "title", "nodes": [{"role", "name", "depth", "n"?, …}]}}
    → {"ok": false, "error": "timeout" | "unreachable" | "failed" | "no_element" | "refused"}

The app parses every answer strictly and never passes this script's own words to the model: an
error is one of those words, nothing more.

- Every connection goes through the proxy named on the command line, loopback ones too; the
  container's network has no other way out, and the proxy allows public addresses on 443 only.
- Nothing is kept: the profile is a fresh one in the tmpfs /tmp, gone with the container. No
  downloads, no service workers, no pop-ups (`window.open` gives nothing, a new page is closed),
  no file is ever chosen for an upload, and a navigation that isn't a GET (a form posted) is
  aborted, so the Browser never submits anything on the Owner's behalf.
- The snapshot is the page's accessibility tree as text nodes: headings, links with where they
  go, buttons, fields with their label and value, selects with their options, and the text
  between. Hidden elements are left out. What may be acted on is numbered (`data-qbot-n`).

Only the standard library and Playwright: this file runs in the image, not in the app.
"""

import asyncio
import contextlib
import json
import sys
import traceback
from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page, Request, Route, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeout

MAX_LINE = 64 * 1024
SETTLE_MS = 2000
VIEWPORT = {"width": 1280, "height": 900}

# What qbot reads of a page: the caps sit under the app's own (qbot.browser.container).
SNAPSHOT_JS = r"""
() => {
  const MAX_NODES = 3000, MAX_CHARS = 600000, MAX_NAME = 1000, MAX_URL = 2000;
  const MAX_VALUE = 1000, MAX_OPTIONS = 100, MAX_OPTION = 200, MAX_DEPTH = 8;
  const SKIPPED = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "IFRAME", "OBJECT",
    "EMBED", "CANVAS", "SVG", "svg", "VIDEO", "AUDIO", "MAP", "DATALIST"]);
  const BLOCKS = new Set(["P", "DIV", "LI", "TD", "TH", "TR", "SECTION", "ARTICLE", "MAIN",
    "HEADER", "FOOTER", "NAV", "ASIDE", "FORM", "UL", "OL", "TABLE", "LABEL", "BODY", "DL", "DT",
    "DD", "BR", "FIELDSET", "LEGEND", "FIGURE", "FIGCAPTION", "BLOCKQUOTE", "PRE", "HR",
    "DETAILS", "SUMMARY", "DIALOG"]);
  const TEXT_INPUTS = new Set(["", "text", "date", "datetime-local", "month", "week", "time",
    "number", "email", "tel", "url"]);
  const BUTTON_ROLES = new Set(["button", "menuitem", "tab", "option", "switch"]);
  const nodes = [];
  let chars = 0, n = 0, depth = 0, text = [];
  const words = (s) => (s || "").replace(/\s+/g, " ").trim();
  const cut = (s, limit) => (s.length <= limit ? s : s.slice(0, limit));
  const add = (node) => {
    if (nodes.length >= MAX_NODES || chars >= MAX_CHARS) return false;
    node.depth = Math.min(depth, MAX_DEPTH);
    chars += (node.name || "").length + (node.href || "").length + (node.value || "").length;
    nodes.push(node);
    return true;
  };
  const flush = () => {
    const found = words(text.join(""));
    text = [];
    if (found) add({ role: "text", name: cut(found, MAX_NAME) });
  };
  const CONTROLS = new Set(["INPUT", "SELECT", "TEXTAREA", "BUTTON"]);
  const hidden = (el) => {
    if (el.hidden || el.getAttribute("aria-hidden") === "true" || el.inert) return true;
    const style = getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" ||
        style.visibility === "collapse" || style.contentVisibility === "hidden") return true;
    // A field drawn over by a styled one is still the field: only text is held to the rest.
    if (CONTROLS.has(el.tagName)) return false;
    if (parseFloat(style.opacity) === 0 || parseFloat(style.fontSize) < 1) return true;
    if (style.clip === "rect(0px, 0px, 0px, 0px)" || style.clipPath === "inset(50%)") return true;
    if (style.display !== "contents") {
      const box = el.getBoundingClientRect();
      if (box.width === 0 && box.height === 0 && style.overflow !== "visible") return true;
      if ((box.width <= 1 && box.height <= 1) && style.overflow === "hidden") return true;
      const left = box.right + window.scrollX, top = box.bottom + window.scrollY;
      if (left <= 0 || top <= 0) return true;  // Moved off the page, where no one sees it.
    }
    return false;
  };
  const byIds = (ids) => words((ids || "").split(/\s+/).map((id) => {
    const found = id && document.getElementById(id);
    return found ? found.innerText || found.textContent : "";
  }).join(" "));
  const nameOf = (el, own) => {
    const label = words(el.getAttribute("aria-label")) || byIds(el.getAttribute("aria-labelledby"));
    if (label) return label;
    if (el.labels && el.labels.length) {
      const labels = words(Array.from(el.labels).map((l) => l.innerText).join(" "));
      if (labels) return labels;
    }
    if (own) {
      const inner = words(el.innerText);
      if (inner) return inner;
    }
    return words(el.getAttribute("placeholder")) || words(el.getAttribute("title")) ||
      words(el.getAttribute("alt")) || words(el.getAttribute("value"));
  };
  const number = (el, node) => {
    n += 1;
    el.setAttribute("data-qbot-n", String(n));
    node.n = n;
    return node;
  };
  const roleOf = (el) => {
    const tag = el.tagName, role = (el.getAttribute("role") || "").toLowerCase();
    const type = (el.getAttribute("type") || "").toLowerCase();
    if (tag === "A" && el.hasAttribute("href")) return "link";
    if (tag === "BUTTON" || BUTTON_ROLES.has(role)) return "button";
    if (tag === "INPUT") {
      if (type === "hidden") return null;
      if (["submit", "button", "reset", "image"].includes(type)) return "button";
      if (type === "search") return "searchbox";
      if (type === "checkbox" || type === "radio" || type === "file") return type;
      if (type === "password" || TEXT_INPUTS.has(type)) return "textbox";
      return "textbox";
    }
    if (tag === "TEXTAREA" || role === "textbox" || el.isContentEditable) return "textbox";
    if (tag === "SELECT") return "combobox";
    if (role === "link") return "link";
    if (role === "checkbox" || role === "radio") return role;
    if (role === "combobox" || role === "searchbox") return role;
    if (/^H[1-6]$/.test(tag) || role === "heading") return "heading";
    if (tag === "IMG") return "img";
    return null;
  };
  const visit = (el) => {
    if (nodes.length >= MAX_NODES || chars >= MAX_CHARS) return;
    if (SKIPPED.has(el.tagName) || hidden(el)) return;
    const role = roleOf(el);
    const block = BLOCKS.has(el.tagName);
    if (role !== null || block) flush();
    if (role === "heading") {
      const name = cut(words(el.innerText), MAX_NAME);
      if (name) add({ role, name });
      return;
    }
    if (role === "img") {
      const name = cut(words(el.getAttribute("alt")), MAX_NAME);
      if (name) add({ role, name });
      return;
    }
    if (role === "link") {
      const href = el.href ? cut(String(el.href), MAX_URL) : null;
      add(number(el, { role, name: cut(nameOf(el, true), MAX_NAME), href }));
      return;
    }
    if (role === "button") {
      add(number(el, { role, name: cut(nameOf(el, true), MAX_NAME) }));
      return;
    }
    if (role === "combobox" && el.tagName === "SELECT") {
      const options = Array.from(el.options).slice(0, MAX_OPTIONS)
        .map((o) => cut(words(o.label || o.text), MAX_OPTION));
      const picked = el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
      const value = picked ? cut(words(picked.label || picked.text), MAX_VALUE) : "";
      add(number(el, { role, name: cut(nameOf(el, false), MAX_NAME), value, options }));
      return;
    }
    if (role === "checkbox" || role === "radio") {
      const on = el.tagName === "INPUT" ? el.checked : el.getAttribute("aria-checked") === "true";
      add(number(el, { role, name: cut(nameOf(el, false), MAX_NAME),
        value: on ? "checked" : "not checked" }));
      return;
    }
    if (role === "file") {
      add(number(el, { role, name: cut(nameOf(el, false), MAX_NAME) }));
      return;
    }
    if (role !== null) {  // textbox, searchbox, combobox (not a select)
      const value = "value" in el ? String(el.value) : words(el.innerText);
      const name = cut(nameOf(el, false), MAX_NAME);
      add(number(el, { role, name, value: cut(value, MAX_VALUE) }));
      return;
    }
    const list = el.tagName === "UL" || el.tagName === "OL";
    if (list) depth += 1;
    const shadow = el.shadowRoot ? [...el.shadowRoot.childNodes] : [];
    const children = [...shadow, ...el.childNodes];
    for (const child of children) {
      if (child.nodeType === Node.TEXT_NODE) text.push(child.textContent);
      else if (child.nodeType === Node.ELEMENT_NODE) visit(child);
    }
    if (list) depth -= 1;
    if (block) flush();
  };
  for (const old of document.querySelectorAll("[data-qbot-n]")) old.removeAttribute("data-qbot-n");
  if (document.body) visit(document.body);
  flush();
  return { title: cut(words(document.title), 1000), nodes };
}
"""

# Pop-ups and new windows never open: the Task keeps its one tab.
INIT_JS = "window.open = () => null;"


# Answers only: everything else that writes to stdout is sent to stderr (`main`).
_ANSWERS = sys.stdout.buffer


def _say(answer: dict[str, Any]) -> None:
    _ANSWERS.write(json.dumps(answer, ensure_ascii=False).encode() + b"\n")
    _ANSWERS.flush()


def _error(error: BaseException) -> str:
    if isinstance(error, PlaywrightTimeout):
        return "timeout"
    if isinstance(error, PlaywrightError) and "net::ERR_" in str(error):
        return "unreachable"
    return "failed"


class Tab:
    def __init__(self, page: Page) -> None:
        self.page = page

    async def snapshot(self) -> dict[str, Any]:
        found = await self.page.evaluate(SNAPSHOT_JS)
        return {"url": self.page.url[:4000], "title": found["title"], "nodes": found["nodes"]}

    async def settle(self) -> None:
        with contextlib.suppress(PlaywrightError):
            await self.page.wait_for_load_state("networkidle", timeout=SETTLE_MS)

    async def goto(self, request: dict[str, Any]) -> dict[str, Any]:
        url, timeout_ms = request.get("url"), request.get("timeout_ms")
        if not isinstance(url, str) or not url.startswith("https://"):
            return {"ok": False, "error": "refused"}
        if not isinstance(timeout_ms, int) or not 0 < timeout_ms <= 60_000:
            return {"ok": False, "error": "failed"}
        await self.page.goto(url, wait_until="load", timeout=timeout_ms)
        await self.settle()
        return {"ok": True, "page": await self.snapshot()}

    async def answer(self, request: dict[str, Any]) -> dict[str, Any]:
        op = request.get("op")
        try:
            if op == "goto":
                return await self.goto(request)
            if op == "snapshot":
                return {"ok": True, "page": await self.snapshot()}
            return {"ok": False, "error": "failed"}
        except Exception as error:
            traceback.print_exc()  # To stderr, which the app never reads: for `docker run` by hand.
            return {"ok": False, "error": _error(error)}


async def _only_gets(route: Route, request: Request) -> None:
    # A navigation that isn't a GET is a form being submitted: the Browser never submits.
    if request.is_navigation_request() and request.method != "GET":
        await route.abort("blockedbyclient")
    else:
        await route.continue_()


async def main(proxy: str) -> None:
    sys.stdout = sys.stderr  # Nothing but answers is ever written to stdout.
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=True,
            proxy={"server": proxy},
            args=[
                "--disable-background-networking",
                "--disable-component-update",
                "--disable-sync",
                "--no-first-run",
                "--disable-features=WebRtcHideLocalIpsWithMdns",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            ],
        )
        context = await browser.new_context(
            accept_downloads=False,
            service_workers="block",
            viewport=VIEWPORT,
            locale="en-US",
        )
        await context.add_init_script(INIT_JS)
        await context.route("**/*", _only_gets)
        page = await context.new_page()

        async def no_more_pages(extra: Page) -> None:
            if extra is not page:
                with contextlib.suppress(PlaywrightError):
                    await extra.close()

        context.on("page", no_more_pages)
        page.on("filechooser", lambda _chooser: None)  # Chosen by no one: nothing is uploaded.
        tab = Tab(page)
        while True:
            line = await asyncio.to_thread(sys.stdin.buffer.readline, MAX_LINE)
            if not line:
                break
            try:
                request = json.loads(line)
            except ValueError:
                request = None
            if not isinstance(request, dict):
                _say({"ok": False, "error": "failed"})
                continue
            _say(await tab.answer(request))
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
