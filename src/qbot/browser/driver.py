"""The Browser's seam (ADR-0007): what the app asks of one Task's browser, wherever it runs.

The real one is a locked-down container of its own, driven over its stdin and stdout
(`qbot.browser.container`). Tests pass a fake that serves fixture pages
(`tests/support/fake_browser.py`) as `create_app(browser=...)`.

A `BrowserDriver` starts one fresh browser (`BrowserSession`) per Task: one tab, nothing kept from
any other Task. Each call answers with the page as it then is (`Page`): its accessibility tree,
flattened to `Node`s, the ones the agent may act on numbered. Everything in a `Page` came from a
hostile page through a browser that may have been exploited: the app caps it and shows it as the
site's own words (`qbot.browser.snapshot`).
"""

from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Node:
    """One thing on the page as its accessibility tree names it: a `role` ("heading", "link",
    "textbox", "text"…), its `name` (or text), how deep it sits, and for an element the agent may
    act on, its number `n` in this snapshot. A link has its `href`; a field its `value`, and its
    `kind` when it takes something other than any text ("date", "number", "password"…); a
    combobox (a select) its `options`."""

    role: str
    name: str
    depth: int = 0
    n: int | None = None
    href: str | None = None
    value: str | None = None
    options: tuple[str, ...] = ()
    kind: str | None = None


# What a page tried during a call that the Browser didn't let it do.
type Blocked = Literal["download", "form", "popup", "upload"]


@dataclass(frozen=True)
class Page:
    """The page as it is after a call: where it is (after any redirect), its title, its nodes,
    and what it tried during the call and didn't get (`blocked`: a form posted, a download, a
    pop-up, a file chooser)."""

    url: str
    title: str
    nodes: tuple[Node, ...]
    blocked: tuple[Blocked, ...] = ()


class PageTimedOut(Exception):
    """The page didn't load in the time it was given."""


class PageLost(Exception):
    """The Task's browser is gone (its container stopped, or the app restarted)."""


class PageFailed(Exception):
    """The browser couldn't do it: the page couldn't be reached (the proxy refused it, the name
    wasn't found…). `words` say why, for the model."""

    def __init__(self, words: str) -> None:
        super().__init__(words)
        self.words = words


class BrowserSession(Protocol):
    """One Task's browser: one tab."""

    async def goto(self, url: str, *, timeout: float) -> Page:
        """Loads `url` in the tab, waiting at most `timeout` seconds (`PageTimedOut`)."""
        ...

    async def snapshot(self) -> Page:
        """The tab's page as it is now, freshly numbered."""
        ...

    async def click(self, n: int, *, timeout: float) -> Page:
        """Clicks the element numbered `n` in the last snapshot; waits at most `timeout` for a
        page it opens to load."""
        ...

    async def fill(self, n: int, text: str, *, timeout: float) -> Page:
        """Types `text` into the field numbered `n`, in place of what it held."""
        ...

    async def select(self, n: int, option: str, *, timeout: float) -> Page:
        """Picks `option` (by its words) in the select numbered `n`."""
        ...

    async def close(self) -> None:
        """Discards the browser and everything in it."""
        ...


class BrowserDriver(Protocol):
    async def start(self, task_id: str) -> BrowserSession:
        """A fresh browser for the Task, sharing nothing with any other. Raises `PageFailed` if
        none can start (Docker isn't running, the image is missing…)."""
        ...

    async def aclose(self) -> None:
        """As the app stops: every browser it started is discarded."""
        ...
