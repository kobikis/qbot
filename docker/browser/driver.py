"""`python /app/driver.py <proxy URL>`: the Browser's container's one job (ADR-0007).

One Chromium, one context, one tab, for one Task. The app writes one JSON request a line on
stdin and reads one JSON answer a line on stdout (qbot.browser.container):

    {"op": "goto", "url": "https://…", "timeout_ms": 20000}
    {"op": "snapshot"}
    {"op": "click", "n": 7, "timeout_ms": 20000}
    {"op": "fill", "n": 3, "text": "Haifa", "timeout_ms": 20000}
    {"op": "select", "n": 6, "option": "3", "timeout_ms": 20000}
    → {"ok": true, "page": {"url", "title", "nodes": [{"role", "name", "depth", "n"?, …}]},
       "blocked": ["download" | "form" | "popup" | "upload"…]}
    → {"ok": false, "error": "timeout" | "unreachable" | "failed" | "no_element" | "refused" |
       "download" | "bad_value" | "no_option" | "not_actionable"}

`click`, `fill` and `select` act on an element the last snapshot numbered; each answers with the
page as it then is, and what the page tried that the Browser didn't let it (`blocked`).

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
from collections.abc import Awaitable, Callable
from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Locator, Page, Request, Route, async_playwright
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
  const KINDS = new Set(["date", "datetime-local", "month", "week", "time", "number", "email",
    "tel", "url", "password"]);
  const BUTTON_ROLES = new Set(["button", "menuitem", "tab", "option", "switch"]);
  const nodes = [];
  let chars = 0, n = 0, depth = 0, text = [];
  const words = (s) => (s || "").replace(/\s+/g, " ").trim();
  // Cut by whole characters: never half of an emoji's surrogate pair.
  const cut = (s, limit) => (s.length <= limit ? s : Array.from(s).slice(0, limit).join(""));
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
      // A box with no width or no height that clips what overflows it shows nothing. Not the
      // body: its overflow is the page's own scrolling, never a clip.
      if ((box.width === 0 || box.height === 0) && style.overflow !== "visible" &&
          el !== document.body) return true;
      if ((box.width <= 1 && box.height <= 1) && style.overflow === "hidden") return true;
      // Moved off the page, where no one sees it. Only a box with a size: an empty one (a body
      // 0px tall, its page all positioned, as YouTube's) shows its children wherever they are,
      // and each of them is judged on its own (qbot#88).
      const left = box.right + window.scrollX, top = box.bottom + window.scrollY;
      if (box.width > 0 && box.height > 0 && (left <= 0 || top <= 0)) return true;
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
      // A heading that is a link (a video's or an article's title): its address, and a number
      // to click it by, on the heading's line (qbot#94).
      const link = el.querySelector("a[href]");
      if (name && link && !hidden(link)) {
        add(number(link, { role, name, href: cut(String(link.href), MAX_URL) }));
      } else if (name) add({ role, name });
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
      const node = { role, name, value: cut(value, MAX_VALUE) };
      // What a field takes, when it isn't any text: "date" takes 2027-01-10.
      const type = el.tagName === "INPUT" ? (el.getAttribute("type") || "").toLowerCase() : "";
      if (KINDS.has(type)) node.kind = type;
      add(number(el, node));
      return;
    }
    const list = el.tagName === "UL" || el.tagName === "OL";
    if (list) depth += 1;
    const shadow = el.shadowRoot ? [...el.shadowRoot.childNodes] : [];
    const children = [...shadow, ...el.childNodes];
    // A label's words are its field's name, read out there: not twice.
    const named = el.tagName === "LABEL" && el.control && !hidden(el.control);
    for (const child of children) {
      if (child.nodeType === Node.TEXT_NODE) { if (!named) text.push(child.textContent); }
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

# In every page, before its own scripts: pop-ups and new windows never open (the Task keeps its
# one tab), and a form that would be posted isn't (the Browser never submits). Each says so
# through `__qbotBlocked`. A page that undoes this still meets the browser's own guards (`main`).
INIT_JS = r"""
(() => {
  const blocked = (what) => { try { window.__qbotBlocked(what); } catch (e) {} };
  window.open = () => { blocked("popup"); return null; };
  const posts = (form, submitter) => {
    const own = submitter && submitter.getAttribute("formmethod");
    const method = (own || form.getAttribute("method") || "get").toLowerCase();
    return method !== "get" && method !== "dialog";
  };
  document.addEventListener("submit", (event) => {
    if (posts(event.target, event.submitter)) {
      event.preventDefault();
      event.stopImmediatePropagation();
      blocked("form");
    }
  }, true);
  const submit = HTMLFormElement.prototype.submit;
  HTMLFormElement.prototype.submit = function () {
    if (posts(this, null)) { blocked("form"); return; }
    return submit.call(this);
  };
})();
"""
BLOCKED = {"download", "form", "popup", "upload"}

# What an element is, before it is acted on. A link or a form is kept in the one tab.
ELEMENT_JS = r"""
(el) => {
  if (el.tagName === "A" || el.tagName === "AREA") el.removeAttribute("target");
  if (el.form) el.form.removeAttribute("target");
  return {
    tag: el.tagName,
    type: (el.getAttribute("type") || "").toLowerCase(),
    href: el.tagName === "A" && el.hasAttribute("href") ? String(el.href) : null,
    editable: !!el.isContentEditable,
  };
}
"""
OPTIONS_JS = (
    "(el) => Array.from(el.options).map((o) => (o.label || o.text).replace(/\\s+/g, ' ').trim())"
)
TEXT_TYPES = {
    "", "text", "search", "date", "datetime-local", "month", "week", "time", "number", "email",
    "tel", "url", "password",
}  # fmt: skip
# How long an element may take to be ready to click or type into.
ACT_MS = 5000
# How long after a click qbot waits for a navigation to start, if it is going to.
NAVIGATION_START_S = 0.5


# Answers only: everything else that writes to stdout is sent to stderr (`main`).
_ANSWERS = sys.stdout.buffer


def _say(answer: dict[str, Any]) -> None:
    # A page's own lone surrogates can't be UTF-8: they are replaced, never fatal.
    _ANSWERS.write(json.dumps(answer, ensure_ascii=False).encode(errors="replace") + b"\n")
    _ANSWERS.flush()


def _error(error: BaseException) -> str:
    if isinstance(error, PlaywrightTimeout):
        return "timeout"
    if isinstance(error, PlaywrightError) and "Download is starting" in str(error):
        return "download"
    if isinstance(error, PlaywrightError) and "net::ERR_" in str(error):
        return "unreachable"
    return "failed"


class Refused(Exception):
    """A request answered with one of the protocol's words."""

    def __init__(self, error: str) -> None:
        super().__init__(error)
        self.error = error


class Tab:
    def __init__(self, page: Page) -> None:
        self.page = page
        # What the page tried during this request and didn't get: "form", "download", "popup",
        # "upload".
        self.blocked: set[str] = set()
        # When this request's time is up (`timeout_ms`): every wait in it fits before then, so
        # the app's own limit (its load time and a grace) is never passed by a slow but live step.
        self.deadline = 0.0

    def left_ms(self, cap: int | None = None) -> int:
        left = int((self.deadline - asyncio.get_running_loop().time()) * 1000)
        return max(1, left if cap is None else min(cap, left))

    async def snapshot(self) -> dict[str, Any]:
        found = await self.page.evaluate(SNAPSHOT_JS)
        return {"url": self.page.url[:4000], "title": found["title"], "nodes": found["nodes"]}

    async def settle(self) -> None:
        with contextlib.suppress(PlaywrightError):
            await self.page.wait_for_load_state("networkidle", timeout=self.left_ms(SETTLE_MS))

    async def only_gets(self, route: Route, request: Request) -> None:
        # A navigation that isn't a GET is a form being submitted: the Browser never submits.
        if request.is_navigation_request() and request.method != "GET":
            self.blocked.add("form")
            await route.abort("blockedbyclient")
        else:
            await route.continue_()

    async def goto(self, request: dict[str, Any], timeout_ms: int) -> None:
        url = request.get("url")
        if not isinstance(url, str) or not url.startswith("https://"):
            raise Refused("refused")
        await self.page.goto(url, wait_until="load", timeout=self.left_ms())

    async def element(self, request: dict[str, Any]) -> tuple[Locator, dict[str, Any]]:
        n = request.get("n")
        if not isinstance(n, int) or isinstance(n, bool) or not 0 < n <= 100_000:
            raise Refused("no_element")
        found = self.page.locator(f'[data-qbot-n="{n}"]')
        if await found.count() != 1:
            raise Refused("no_element")
        return found, await found.evaluate(ELEMENT_JS)

    async def acted(self, act: Callable[[], Awaitable[None]], timeout_ms: int) -> None:
        """Runs `act` (a click, a fill…), then waits for any navigation it started to load."""
        page = self.page
        navigations: list[Request] = []
        ended = asyncio.Event()

        def on_request(request: Request) -> None:
            if request.is_navigation_request() and request.frame == page.main_frame:
                navigations.append(request)

        def on_failed(request: Request) -> None:
            if request in navigations:
                ended.set()

        def on_download(_download: object) -> None:
            self.blocked.add("download")
            ended.set()

        listeners: list[tuple[str, Callable[..., None]]] = [
            ("request", on_request),
            ("requestfailed", on_failed),
            ("load", lambda _page: ended.set()),
            ("download", on_download),
        ]
        for event, listener in listeners:
            page.on(event, listener)
        try:
            try:
                await act()
            except PlaywrightTimeout:
                raise Refused("not_actionable") from None
            for _ in range(int(NAVIGATION_START_S / 0.1)):
                if navigations:
                    break
                await asyncio.sleep(0.1)
            if navigations:
                try:
                    await asyncio.wait_for(ended.wait(), self.left_ms() / 1000)
                except TimeoutError:
                    raise Refused("timeout") from None
        finally:
            for event, listener in listeners:
                page.remove_listener(event, listener)

    async def click(self, request: dict[str, Any], timeout_ms: int) -> None:
        element, found = await self.element(request)
        if found["type"] == "file":
            raise Refused("refused")  # Nothing is ever uploaded.
        href = found["href"]
        if href is not None and not href.startswith(("https://", "javascript:")):
            raise Refused("refused")
        await self.acted(lambda: element.click(timeout=self.left_ms(ACT_MS)), timeout_ms)

    async def fill(self, request: dict[str, Any], timeout_ms: int) -> None:
        text = request.get("text")
        if not isinstance(text, str) or len(text) > 500:
            raise Refused("bad_value")
        element, found = await self.element(request)
        typed = found["tag"] == "INPUT" and found["type"] in TEXT_TYPES
        if not (typed or found["tag"] == "TEXTAREA" or found["editable"]):
            raise Refused("refused")

        async def fill() -> None:
            try:
                await element.fill(text, timeout=self.left_ms(ACT_MS))
            except PlaywrightTimeout:
                raise
            except PlaywrightError as error:
                if "Malformed value" in str(error) or "Cannot type" in str(error):
                    raise Refused("bad_value") from None
                raise

        await self.acted(fill, timeout_ms)

    async def select(self, request: dict[str, Any], timeout_ms: int) -> None:
        option = request.get("option")
        if not isinstance(option, str) or len(option) > 500:
            raise Refused("no_option")
        element, found = await self.element(request)
        if found["tag"] != "SELECT":
            raise Refused("refused")
        labels: list[str] = await element.evaluate(OPTIONS_JS)
        if option.strip() not in labels:
            raise Refused("no_option")
        # By its place: its real label may hold spaces the snapshot's words don't.
        index = labels.index(option.strip())
        await self.acted(
            lambda: element.select_option(index=index, timeout=self.left_ms(ACT_MS)), timeout_ms
        )

    async def answer(self, request: dict[str, Any]) -> dict[str, Any]:
        op = request.get("op")
        timeout_ms = request.get("timeout_ms", 20_000)
        self.blocked = set()
        if not isinstance(timeout_ms, int) or not 0 < timeout_ms <= 60_000:
            return {"ok": False, "error": "failed"}
        self.deadline = asyncio.get_running_loop().time() + timeout_ms / 1000
        steps = {"goto": self.goto, "click": self.click, "fill": self.fill, "select": self.select}
        try:
            if op in steps:
                await steps[op](request, timeout_ms)
                await self.settle()
                if self.page.url.startswith("chrome-error:") and self.left_ms() > 1:
                    # A navigation the browser aborted (a form posted past the page's guard)
                    # leaves an error page: back to the page it left.
                    with contextlib.suppress(PlaywrightError):
                        await self.page.go_back(wait_until="load", timeout=self.left_ms())
            elif op != "snapshot":
                return {"ok": False, "error": "failed"}
            return {"ok": True, "page": await self.snapshot(), "blocked": sorted(self.blocked)}
        except Refused as refused:
            return {"ok": False, "error": refused.error}
        except Exception as error:
            traceback.print_exc()  # To stderr, which the app never reads: for `docker run` by hand.
            return {"ok": False, "error": _error(error)}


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
        tabs: list[Tab] = []

        def page_blocked(_source: object, what: object) -> None:
            if tabs and isinstance(what, str) and what in BLOCKED:
                tabs[0].blocked.add(what)

        await context.expose_binding("__qbotBlocked", page_blocked)
        await context.add_init_script(INIT_JS)
        page = await context.new_page()
        tab = Tab(page)
        tabs.append(tab)
        await context.route("**/*", tab.only_gets)

        async def no_more_pages(extra: Page) -> None:
            if extra is not page:
                tab.blocked.add("popup")
                with contextlib.suppress(PlaywrightError):
                    await extra.close()

        def no_file(_chooser: object) -> None:
            tab.blocked.add("upload")  # Chosen by no one: nothing is uploaded.

        context.on("page", no_more_pages)
        page.on("filechooser", no_file)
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
