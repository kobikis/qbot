"""A fake Slack for qbot's Slack app: the Web API calls it makes (posts and edits, recorded), the
token checks Settings → Slack makes, and Socket Mode. No test reaches real Slack."""

import itertools
import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import httpx

from qbot.slack.api import Posted, SlackApiError, SlackMessage
from qbot.slack.rich_text import rich_text_plain

BOT_TOKEN = "xoxb-fake-bot-token"
APP_TOKEN = "xapp-1-A0FAKEAPP-1-fake-app-token"
BOT_USER = "UQBOT"
OWNER = "UOWNER"
STRANGER = "USTRANGER"


@dataclass
class Sent:
    """A message the bot posted, with every edit since."""

    channel: str
    ts: str
    thread_ts: str | None
    text: str
    blocks: list[dict[str, Any]] | None
    edits: list[str] = field(default_factory=list[str])

    @property
    def words(self) -> str:
        """What the message shows now, as plain words."""
        return shown(self.text, self.blocks)

    def buttons(self) -> list[dict[str, Any]]:
        return [
            element
            for block in self.blocks or []
            if block["type"] == "actions"
            for element in block["elements"]
        ]

    def button(self, label: str) -> dict[str, Any]:
        found = [b for b in self.buttons() if b["text"]["text"] == label]
        assert found, f"No button {label!r} on {self.words!r}: {self.buttons()}"
        return found[0]


def shown(text: str, blocks: list[dict[str, Any]] | None) -> str:
    if not blocks:
        return text
    parts: list[str] = []
    for block in blocks:
        if block["type"] == "rich_text":
            parts.append(rich_text_plain(block))
        elif block["type"] == "section":
            parts.append(block["text"]["text"])
        elif block["type"] == "context":
            parts.extend(element["text"] for element in block["elements"])
        elif block["type"] == "table":
            parts.append(json.dumps(block["rows"]))
    return "\n".join(parts)


class FakeSlack:
    """Slack's chat.postMessage and chat.update, kept in memory. A post to a user id lands in
    the DM with them, `D<user id>`."""

    def __init__(self) -> None:
        self.messages: list[Sent] = []
        self._ts = itertools.count(1)
        self.refuse: str | None = None

    async def post_message(self, message: SlackMessage) -> Posted:
        if self.refuse is not None:
            raise SlackApiError(self.refuse)
        channel = f"D{message.channel}" if message.channel.startswith("U") else message.channel
        ts = f"{next(self._ts)}.000100"
        self.messages.append(
            Sent(
                channel=channel,
                ts=ts,
                thread_ts=message.thread_ts,
                text=message.text,
                blocks=message.blocks,
            )
        )
        return Posted(channel=channel, ts=ts)

    async def update_message(self, message: SlackMessage) -> None:
        sent = self.find(message.channel, message.ts or "")
        sent.edits.append(shown(message.text, message.blocks))
        sent.text, sent.blocks = message.text, message.blocks

    def find(self, channel: str, ts: str) -> Sent:
        for sent in self.messages:
            if sent.channel == channel and sent.ts == ts:
                return sent
        raise SlackApiError("message_not_found")

    def in_thread(self, channel: str, thread_ts: str) -> list[Sent]:
        return [m for m in self.messages if m.channel == channel and m.thread_ts == thread_ts]

    def words(self) -> list[str]:
        return [m.words for m in self.messages]


def dm(text: str, ts: str, *, user: str = OWNER, thread_ts: str | None = None) -> dict[str, Any]:
    """A message to the bot in a DM, as Slack's Events API sends it."""
    event: dict[str, Any] = {
        "type": "message",
        "channel": f"D{user}",
        "channel_type": "im",
        "user": user,
        "text": text,
        "ts": ts,
    }
    if thread_ts is not None:
        event["thread_ts"] = thread_ts
    return event


def mention(
    text: str, ts: str, *, user: str = OWNER, channel: str = "CTEAM", thread_ts: str | None = None
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "type": "app_mention",
        "channel": channel,
        "user": user,
        "text": f"<@{BOT_USER}> {text}",
        "ts": ts,
    }
    if thread_ts is not None:
        event["thread_ts"] = thread_ts
    return event


def click(sent: Sent, label: str, *, user: str = OWNER) -> dict[str, Any]:
    """A click on one of a message's buttons, as an interactive `block_actions` payload."""
    button = sent.button(label)
    return {
        "type": "block_actions",
        "user": {"id": user},
        "channel": {"id": sent.channel},
        "message": {"ts": sent.ts, **({"thread_ts": sent.thread_ts} if sent.thread_ts else {})},
        "actions": [{"action_id": button["action_id"], "value": button["value"]}],
    }


def web_transport(
    *,
    bot: str = "ok",
    app: str = "ok",
    calls: list[tuple[str, str]] | None = None,
    socket_url: str = "wss://fake.slack.test/link",
) -> httpx.MockTransport:
    """Slack's Web API for Settings → Slack: `auth.test` answers for the bot token,
    `apps.connections.open` for the app token, each `ok` or the error code given."""

    def handle(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if calls is not None:
            calls.append((method, token))
        if method == "auth.test":
            if bot != "ok" or not token.startswith("xoxb-"):
                return httpx.Response(200, json={"ok": False, "error": bot})
            return httpx.Response(
                200, json={"ok": True, "team": "Kobi's", "user": "qbot", "user_id": BOT_USER}
            )
        if method == "apps.connections.open":
            if app != "ok" or not token.startswith("xapp-"):
                return httpx.Response(200, json={"ok": False, "error": app})
            return httpx.Response(200, json={"ok": True, "url": socket_url})
        return httpx.Response(200, json={"ok": True, "channel": "D1", "ts": "1.0"})

    return httpx.MockTransport(handle)


def replace_text(sent: Sent, text: str) -> Sent:
    return replace(sent, text=text)


Clicker = Callable[[Sent, str], dict[str, Any]]
