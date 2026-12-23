"""A fake Browser driver (`qbot.browser.driver`) for the app's tests: it serves fixture pages
(tests/fixtures/browser/*.html, or HTML given by address) instead of running a container.

It reads each page's HTML into nodes as the real driver's script reads the accessibility tree
(docker/browser/driver.py): headings, links (with their address), buttons, fields with their
label and value, selects with their options, and the text between, numbering what can be acted
on. Hidden elements are left out. Each Task gets a session of its own, with its own cookies: a
page with `<meta name="set-cookie" content="k=v">` sets one, and `{cookies}` in a page shows them.

It clicks, fills and selects as the real one does: a link opens in the same tab, a GET form's
submit button goes to its action with the fields as its query (a page reads its query as
`{q:name}`), a posted form, a `download` link, a `data-popup` button (a script's window.open) and
a file input get nothing (`Page.blocked`), and a date field takes 2027-01-10 only.

Its calls are recorded (`calls`), so a test sees what reached the browser. `slow` pages take 60
seconds to load (past any timeout given, so `goto` raises `PageTimedOut` at once); `hang` pages
never answer; `lose()` stops every browser started so far, as containers that die; `hooks`
run as a call reaches the browser (a test stops the agent mid-click).
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from qbot.browser.container import ACT_REFUSED, BAD_VALUE, NO_ELEMENT, NO_OPTION, UNREACHABLE
from qbot.browser.driver import Blocked, Node, Page, PageFailed, PageLost, PageTimedOut

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "browser"
SLOW_SECONDS = 60.0

_TEXT_FIELDS = {"text", "search", "date", "number", "email", "tel", "url", "password", ""}
_KINDS = {"date", "number", "email", "tel", "url", "password"}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_QUERY = re.compile(r"\{q:([a-z]+)\}")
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
    kind: str | None = None


@dataclass
class _Field:
    """An element the agent may act on, as the fake keeps it."""

    node: int  # Its index in the page's nodes.
    tag: str
    kind: str = ""
    name: str = ""
    id: str = ""
    form: int | None = None
    attrs: dict[str, str] = field(default_factory=dict[str, str])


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
                attrs=attrs,
            )
        )

    def _input(self, attrs: dict[str, str]) -> _Raw | None:
        kind = attrs.get("type", "").lower()
        label = attrs.get("aria-label", "")
        if kind in ("submit", "button", "reset"):
            return _Raw(role="button", name=attrs.get("value", "Submit"), depth=self._depth)
        if kind == "file":
            return _Raw(role=kind, name=label, depth=self._depth)
        if kind in ("checkbox", "radio"):
            value = "checked" if "checked" in attrs else "not checked"
            return _Raw(role=kind, name=label, value=value, depth=self._depth)
        if kind in _TEXT_FIELDS:
            return _Raw(
                role="searchbox" if kind == "search" else "textbox",
                name=label,
                value=attrs.get("value", ""),
                placeholder=attrs.get("placeholder", ""),
                depth=self._depth,
                kind=kind if kind in _KINDS else None,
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
        in_heading = self._open is not None and self._open.role == "heading"
        starts = tag in _BLOCKS or tag in _HEADINGS or tag in ("a", "button", "select")
        if starts and not (in_heading and tag == "a"):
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
        elif tag == "a" and "href" in found and in_heading and self._open is not None:
            # A heading that is a link: its address and number on the heading's line.
            if self._open.href is None:
                self._open.href = urljoin(self.url, found["href"])
                self.fields.append(
                    _Field(
                        node=self.nodes.index(self._open),
                        tag=tag,
                        kind="",
                        name=found.get("name", ""),
                        id=found.get("id", ""),
                        form=self._form,
                        attrs=found,
                    )
                )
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
            self._label_text.append(data)  # Its field's name, read out there: not twice.
            return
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

    def _page(self, blocked: tuple[Blocked, ...] = ()) -> Page:
        reader = self.tab.reader
        if reader is None:
            return Page(url=self.tab.url, title="", nodes=(), blocked=blocked)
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
                    kind=raw.kind,
                )
            )
        title = " ".join(reader.title.split())
        return Page(url=self.tab.url, title=title, nodes=tuple(nodes), blocked=blocked)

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
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        html = _QUERY.sub(lambda m: escape(query.get(m.group(1), "")), html)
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

    def _field(self, n: int) -> _Field:
        reader = self.tab.reader
        if reader is None or not 0 < n <= len(reader.fields):
            raise PageFailed(NO_ELEMENT)
        return reader.fields[n - 1]

    def _value(self, n: int) -> str:
        reader = self.tab.reader
        assert reader is not None
        raw = reader.nodes[reader.fields[n - 1].node]
        return self.tab.values.get(n, raw.value or "")

    def _submitted(self, form: int) -> str:
        """The address a GET form goes to, carrying its fields."""
        reader = self.tab.reader
        assert reader is not None
        pairs = [
            (f.name, self._value(i + 1))
            for i, f in enumerate(reader.fields)
            if f.form == form and f.name and f.tag in ("input", "select", "textarea")
            and f.kind not in ("submit", "button", "reset", "file")
        ]  # fmt: skip
        return reader.forms[form].action.split("?")[0] + "?" + urlencode(pairs)

    async def click(self, n: int, *, timeout: float) -> Page:
        self._alive()
        self.browser.calls.append((self.task_id, "click", str(n)))
        await self.browser.hook("click")
        found = self._field(n)
        reader = self.tab.reader
        assert reader is not None
        raw = reader.nodes[found.node]
        if found.kind == "file":
            raise PageFailed(ACT_REFUSED)
        if "data-popup" in found.attrs:
            return self._page(blocked=("popup",))  # Its script's window.open gave nothing.
        if found.tag == "a" and raw.href is not None:
            if "download" in found.attrs:
                return self._page(blocked=("download",))
            if not raw.href.startswith("https://"):
                raise PageFailed(ACT_REFUSED)
            return await self._load(raw.href, timeout)  # In this tab, whatever its target.
        if found.kind in ("checkbox", "radio"):
            self.tab.values[n] = "not checked" if self._value(n) == "checked" else "checked"
            return self._page()
        submits = found.tag == "button" and found.kind == "submit"
        submits = submits or (found.tag == "input" and found.kind == "submit")
        if submits and found.form is not None:
            if reader.forms[found.form].method != "get":
                return self._page(blocked=("form",))  # The Browser never submits.
            return await self._load(self._submitted(found.form), timeout)
        return self._page()

    async def fill(self, n: int, text: str, *, timeout: float) -> Page:
        self._alive()
        self.browser.calls.append((self.task_id, "fill", f"{n} {text}"))
        found = self._field(n)
        text_field = found.tag == "textarea" or (
            found.tag == "input" and found.kind in _TEXT_FIELDS
        )
        if not text_field:
            raise PageFailed(ACT_REFUSED)
        if found.kind == "date" and not _DATE.match(text):
            raise PageFailed(BAD_VALUE)
        self.tab.values[n] = text
        return self._page()

    async def select(self, n: int, option: str, *, timeout: float) -> Page:
        self._alive()
        self.browser.calls.append((self.task_id, "select", f"{n} {option}"))
        found = self._field(n)
        reader = self.tab.reader
        assert reader is not None
        if found.tag != "select":
            raise PageFailed(ACT_REFUSED)
        if option not in reader.nodes[found.node].options:
            raise PageFailed(NO_OPTION)
        self.tab.values[n] = option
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
        # Run as a call of that kind ("click"…) reaches the browser, before it acts.
        self.hooks: dict[str, Callable[[], Awaitable[None]]] = {}

    async def hook(self, op: str) -> None:
        run = self.hooks.get(op)
        if run is not None:
            await run()

    def html(self, url: str) -> str | None:
        found = self.pages.get(url)
        if found is None and "?" in url:
            found = self.pages.get(url.split("?")[0])  # A page that reads its query.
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
