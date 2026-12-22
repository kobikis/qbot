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
from typing import Protocol


@dataclass(frozen=True)
class Node:
    """One thing on the page as its accessibility tree names it: a `role` ("heading", "link",
    "textbox", "text"…), its `name` (or text), how deep it sits, and for an element the agent may
    act on, its number `n` in this snapshot. A link has its `href`; a field its `value`; a
    combobox (a select) its `options`."""

    role: str
    name: str
    depth: int = 0
    n: int | None = None
    href: str | None = None
    value: str | None = None
    options: tuple[str, ...] = ()


@dataclass(frozen=True)
class Page:
    """The page as it is after a call: where it is (after any redirect), its title, its nodes."""

    url: str
    title: str
    nodes: tuple[Node, ...]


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
