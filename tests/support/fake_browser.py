"""A fake Browser driver (`qbot.browser.driver`) for the app's tests: it serves fixture pages
(tests/fixtures/browser/*.html, or HTML given by address) instead of running a container.

It reads each page's HTML into nodes as the real driver's script reads the accessibility tree
(docker/browser/driver.py): headings, links (with their address), buttons, fields with their
label and value, selects with their options, and the text between, numbering what can be acted
on. Hidden elements are left out. Each Task gets a session of its own, with its own cookies: a
page with `<meta name="set-cookie" content="k=v">` sets one, and `{cookies}` in a page shows them.

Its calls are recorded (`calls`), so a test sees what reached the browser. `slow` pages take 60
seconds to load (past any timeout given, so `goto` raises `PageTimedOut` at once); `hang` pages
never answer; `lose()` stops every browser started so far, as containers that die.
"""

import asyncio
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

from qbot.browser.container import UNREACHABLE
from qbot.browser.driver import Node, Page, PageFailed, PageLost, PageTimedOut

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "browser"
SLOW_SECONDS = 60.0

_TEXT_FIELDS = {"text", "search", "date", "number", "email", "tel", "url", "password", ""}
_BLOCKS = {
    "p", "div", "li", "td", "th", "tr", "section", "article", "main", "header", "footer", "nav",
    "form", "ul", "ol", "table", "label", "body", "dl", "dt", "dd", "br",
}  # fmt: skip
_SKIPPED = {"script", "style", "template", "noscript", "head"}
_VOID = {"input", "meta", "br", "img", "hr", "link"}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text()


@dataclass
class _Raw:
    """A node as the fake reads it, before it is numbered."""

    role: str
    name: str = ""
    depth: int = 0
    href: str | None = None
    value: str | None = None
    options: list[str] = field(default_factory=list[str])
    picked: bool = False
    placeholder: str = ""


@dataclass
class _Field:
    """An element the agent may act on, as the fake keeps it."""

    node: int  # Its index in the page's nodes.
    tag: str
    kind: str = ""
    name: str = ""
    id: str = ""
    form: int | None = None


@dataclass
class _Form:
    action: str
    method: str


def _words(parts: list[str]) -> str:
    return " ".join("".join(parts).split())


class _Reader(HTMLParser):
    def __init__(self, url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.url = url
        self.title = ""
        self.nodes: list[_Raw] = []
        self.fields: list[_Field] = []
        self.forms: list[_Form] = []
        self.cookies: list[str] = []
        self._labels: dict[str, str] = {}
        self._skip = 0
        self._in_title = False
        self._text: list[str] = []
        self._open: _Raw | None = None  # A heading, link, button or select.
        self._open_tag = ""
        self._option: list[str] | None = None
        self._option_picked = False
        self._label_for: str | None = None
        self._label_text: list[str] = []
        self._form: int | None = None
        self._depth = 0

    def _flush(self) -> None:
        text = _words(self._text)
        self._text = []
        if text:
            self.nodes.append(_Raw(role="text", name=text, depth=self._depth))

    def _act(self, node: _Raw, tag: str, attrs: dict[str, str], kind: str = "") -> None:
        self.nodes.append(node)
        self.fields.append(
            _Field(
                node=len(self.nodes) - 1,
                tag=tag,
                kind=kind or attrs.get("type", "").lower(),
                name=attrs.get("name", ""),
                id=attrs.get("id", ""),
                form=self._form,
            )
        )

    def _input(self, attrs: dict[str, str]) -> _Raw | None:
        kind = attrs.get("type", "").lower()
        label = attrs.get("aria-label", "")
        if kind in ("submit", "button", "reset"):
            return _Raw(role="button", name=attrs.get("value", "Submit"), depth=self._depth)
        if kind in ("file", "checkbox", "radio"):
            return _Raw(role=kind, name=label, depth=self._depth)
        if kind in _TEXT_FIELDS:
            return _Raw(
                role="searchbox" if kind == "search" else "textbox",
                name=label,
                value=attrs.get("value", ""),
                placeholder=attrs.get("placeholder", ""),
                depth=self._depth,
            )
        return None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = {k: v or "" for k, v in attrs}
        if tag == "title":
            self._in_title = True
            return
        if tag == "meta" and found.get("name") == "set-cookie":
            self.cookies.append(found.get("content", ""))
        hidden = tag in _SKIPPED or "hidden" in found or found.get("aria-hidden") == "true"
        if hidden or self._skip:
            if tag not in _VOID:
                self._skip += 1
            return
        if tag in ("ul", "ol"):
            self._depth += 1
        if tag in _BLOCKS or tag in _HEADINGS or tag in ("a", "button", "select"):
            self._flush()
        label = found.get("aria-label", "")
        if tag == "form":
            action = urljoin(self.url, found.get("action", "")) or self.url
            self.forms.append(_Form(action=action, method=found.get("method", "get").lower()))
            self._form = len(self.forms) - 1
        elif tag == "label":
            self._label_for = found.get("for")
            self._label_text = []
        elif tag in _HEADINGS:
            self._open, self._open_tag = _Raw(role="heading", depth=self._depth), tag
            self.nodes.append(self._open)
        elif tag == "a" and "href" in found:
            href = urljoin(self.url, found["href"])
            node = _Raw(role="link", name=label, href=href, depth=self._depth)
            self._act(node, tag, found)
            self._open, self._open_tag = node, tag
        elif tag == "button":
            node = _Raw(role="button", name=label, depth=self._depth)
            self._act(node, tag, found, kind=found.get("type", "submit").lower())
            self._open, self._open_tag = node, tag
        elif tag == "input":
            node = self._input(found)
            if node is not None:
                self._act(node, tag, found)
        elif tag == "textarea":
            self._act(_Raw(role="textbox", name=label, value="", depth=self._depth), tag, found)
        elif tag == "select":
            node = _Raw(role="combobox", name=label, depth=self._depth)
            self._act(node, tag, found)
            self._open, self._open_tag = node, tag
        elif tag == "option" and self._open_tag == "select":
            self._option = []
            self._option_picked = "selected" in found

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
            return
        if self._skip:
            if tag not in _VOID:
                self._skip -= 1
            return
        if tag == "option" and self._option is not None and self._open is not None:
            text = _words(self._option)
            self._open.options.append(text)
            if self._option_picked or not self._open.picked:
                self._open.value = text
                self._open.picked = self._option_picked
            self._option = None
            return
        if self._open is not None and tag == self._open_tag:
            if tag != "select" and not self._open.name:
                self._open.name = _words(self._text)
            self._text = []
            self._open, self._open_tag = None, ""
            return
        if tag == "label":
            if self._label_for:
                self._labels[self._label_for] = _words(self._label_text)
            self._label_for = None
        if tag == "form":
            self._form = None
        if tag in ("ul", "ol"):
            self._depth = max(0, self._depth - 1)
        if tag in _BLOCKS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._skip:
            return
        if self._option is not None:
            self._option.append(data)
            return
        if self._label_for is not None:
            self._label_text.append(data)
        self._text.append(data)

    def close(self) -> None:
        super().close()
        self._flush()
        for f in self.fields:
            node = self.nodes[f.node]
            if not node.name:
                node.name = self._labels.get(f.id, "") or node.placeholder


@dataclass
class FakeTab:
    """What one fake browser holds: its page and the values typed in it, and its cookies."""

    url: str = "about:blank"
    reader: _Reader | None = None
    values: dict[int, str] = field(default_factory=dict[int, str])
    cookies: dict[str, str] = field(default_factory=dict[str, str])


class FakeSession:
    def __init__(self, browser: FakeBrowser, task_id: str) -> None:
        self.browser = browser
        self.task_id = task_id
        self.tab = FakeTab()
        self.closed = False
        self.dead = False

    def _alive(self) -> None:
        if self.closed or self.dead:
            raise PageLost

    def _page(self) -> Page:
        reader = self.tab.reader
        if reader is None:
            return Page(url=self.tab.url, title="", nodes=())
        numbers = {f.node: i + 1 for i, f in enumerate(reader.fields)}
        nodes: list[Node] = []
        for index, raw in enumerate(reader.nodes):
            n = numbers.get(index)
            value = self.tab.values.get(n, raw.value) if n is not None else raw.value
            nodes.append(
                Node(
                    role=raw.role,
                    name=raw.name,
                    depth=raw.depth,
                    n=n,
                    href=raw.href,
                    value=value,
                    options=tuple(raw.options),
                )
            )
        return Page(url=self.tab.url, title=" ".join(reader.title.split()), nodes=tuple(nodes))

    async def _load(self, url: str, timeout: float) -> Page:
        self.browser.timeouts.append(timeout)
        if url in self.browser.hang:
            await asyncio.Event().wait()
        if url in self.browser.slow and timeout < SLOW_SECONDS:
            raise PageTimedOut
        html = self.browser.html(url)
        if html is None:
            raise PageFailed(UNREACHABLE)
        cookies = "; ".join(f"{k}={v}" for k, v in sorted(self.tab.cookies.items())) or "none"
        reader = _Reader(url)
        reader.feed(html.replace("{cookies}", cookies))
        reader.close()
        for cookie in reader.cookies:
            key, _, value = cookie.partition("=")
            self.tab.cookies[key.strip()] = value.strip()
        self.tab = FakeTab(url=url, reader=reader, cookies=self.tab.cookies)
        return self._page()

    async def goto(self, url: str, *, timeout: float) -> Page:
        self._alive()
        self.browser.calls.append((self.task_id, "goto", url))
        return await self._load(url, timeout)

    async def snapshot(self) -> Page:
        self._alive()
        self.browser.calls.append((self.task_id, "snapshot", self.tab.url))
        return self._page()

    async def close(self) -> None:
        self.closed = True
        self.browser.calls.append((self.task_id, "close", ""))


class FakeBrowser:
    """The fake driver: `pages` maps an address to its HTML, or to a fixture's file name."""

    def __init__(
        self,
        pages: dict[str, str] | None = None,
        *,
        slow: set[str] | None = None,
        hang: set[str] | None = None,
    ) -> None:
        self.pages = dict(pages or {})
        self.slow = slow or set()
        self.hang = hang or set()
        self.sessions: list[FakeSession] = []
        self.calls: list[tuple[str, str, str]] = []
        self.timeouts: list[float] = []
        self.closed = False

    def html(self, url: str) -> str | None:
        found = self.pages.get(url)
        if found is None and url in self.slow:
            return "<title>Slow</title><p>At last.</p>"
        if found is not None and found.endswith(".html") and "<" not in found:
            return fixture(found)
        return found

    async def start(self, task_id: str) -> FakeSession:
        session = FakeSession(self, task_id)
        self.sessions.append(session)
        return session

    def lose(self) -> None:
        """Every browser started so far stops, as when their containers die."""
        for session in self.sessions:
            session.dead = True

    async def aclose(self) -> None:
        self.closed = True
