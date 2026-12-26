"""A fake Slack for qbot's Slack app: the Web API calls it makes (posts and edits, recorded), the
token checks Settings → Slack makes, and Socket Mode. No test reaches real Slack."""

import asyncio
import itertools
import json
import threading
from dataclasses import dataclass, field
from typing import Any

import httpx

from qbot.slack.api import Posted, SlackApiError, SlackImage, SlackMessage
from qbot.slack.rich_text import rich_text_plain

BOT_TOKEN = "xoxb-fake-bot-token"  # noqa: S105 (a fake)
APP_TOKEN = "xapp-1-A0FAKEAPP-1-fake-app-token"  # noqa: S105 (a fake)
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
    # Whether Slack would preview its link (qbot#90): only a video's address qbot wrote.
    previews: bool = False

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
            said = block["text"]["text"]
            # As Slack's web client shows it: a section's plain text loses its line breaks.
            plain = block["text"]["type"] == "plain_text"
            parts.append(" ".join(said.split("\n")) if plain else said)
        elif block["type"] == "context":
            texts = [element["text"] for element in block["elements"]]
            parts.extend(text if isinstance(text, str) else text["text"] for text in texts)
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
        self.refused: list[str] = []
        # Words no message may hold: one that does is refused, the rest go through.
        self.refuse_words: str | None = None
        self.refuse_tables = False
        # Messages the bot deleted, and Slack's error for deleting one.
        self.deleted: list[Sent] = []
        self.refuse_deletes: str | None = None
        # Slack's own line in a thread: each one shown ((channel, thread), words), the empty one
        # clearing it, and Slack's error for it.
        self.statuses: list[tuple[tuple[str, str], str]] = []
        self.refuse_status: str | None = None
        # Pictures shared (qbot#86), and Slack's error for an upload, as without files:write.
        self.images: list[SlackImage] = []
        self.refuse_uploads: str | None = None
        self._uploads: dict[str, tuple[str, int]] = {}
        self._file_ids = itertools.count(1)
        self._bytes: dict[str, bytes] = {}
        # Files people sent (qbot#100): each one's bytes by its address, what files.info says of
        # it, every download made, and Slack's error for both, as without files:read.
        self.sent_files: dict[str, bytes] = {}
        self.file_infos: dict[str, dict[str, Any]] = {}
        self.downloads: list[str] = []
        self.refuse_files: str | None = None

    def file(
        self, name: str, mime_type: str, data: bytes, *, size: int | None = None, **more: Any
    ) -> dict[str, Any]:
        """A file someone uploaded, as Slack puts it on their message's event."""
        file_id = f"F{next(self._file_ids):04d}"
        url = f"https://files.slack.com/files-pri/T0-{file_id}/{name}"
        self.sent_files[url] = data
        self.file_infos[file_id] = {
            "id": file_id,
            "name": name,
            "mimetype": mime_type,
            "size": len(data) if size is None else size,
            "mode": "hosted",
            "is_external": False,
            "url_private": url,
            **more,
        }
        return dict(self.file_infos[file_id])

    async def file_info(self, file_id: str) -> dict[str, Any]:
        if self.refuse_files is not None:
            raise SlackApiError(self.refuse_files)
        if file_id not in self.file_infos:
            raise SlackApiError("file_not_found")
        return self.file_infos[file_id]

    async def download(self, url: str, limit: int) -> bytes:
        self.downloads.append(url)
        if self.refuse_files is not None:
            raise SlackApiError("http_302")
        if url not in self.sent_files:
            raise SlackApiError("http_404")
        if len(self.sent_files[url]) > limit:
            raise SlackApiError("too_large")
        return self.sent_files[url]

    async def post_message(self, message: SlackMessage) -> Posted:
        return self.post(message)

    def post(self, message: SlackMessage) -> Posted:
        if self.refuse is not None:
            self.refused.append(message.text)
            raise SlackApiError(self.refuse)
        if self.refuse_words is not None and self.refuse_words in message.text:
            self.refused.append(message.text)
            raise SlackApiError("invalid_blocks")
        if self.refuse_tables and any(b["type"] == "table" for b in message.blocks or []):
            raise SlackApiError("invalid_blocks")
        channel = f"D{message.channel}" if message.channel.startswith("U") else message.channel
        ts = f"{next(self._ts)}.000100"
        self.messages.append(
            Sent(
                channel=channel,
                ts=ts,
                thread_ts=message.thread_ts,
                text=message.text,
                blocks=message.blocks,
                previews=message.previews,
            )
        )
        return Posted(channel=channel, ts=ts)

    async def update_message(self, message: SlackMessage) -> None:
        self.update(message)

    def update(self, message: SlackMessage) -> None:
        sent = self.find(message.channel, message.ts or "")
        sent.edits.append(shown(message.text, message.blocks))
        sent.text, sent.blocks = message.text, message.blocks

    async def delete_message(self, posted: Posted) -> None:
        if self.refuse_deletes is not None:
            raise SlackApiError(self.refuse_deletes)
        sent = self.find(posted.channel, posted.ts)
        self.messages.remove(sent)
        self.deleted.append(sent)

    async def set_status(self, channel: str, thread_ts: str, status: str) -> None:
        if self.refuse_status is not None:
            raise SlackApiError(self.refuse_status)
        self.statuses.append(((channel, thread_ts), status))

    async def upload_image(self, image: SlackImage) -> None:
        if self.refuse_uploads is not None:
            raise SlackApiError(self.refuse_uploads)
        self.images.append(image)

    def upload_ticket(self, filename: str, length: int) -> dict[str, Any]:
        if self.refuse_uploads is not None:
            return {"ok": False, "error": self.refuse_uploads}
        file_id = f"F{next(self._file_ids):04d}"
        self._uploads[file_id] = (filename, length)
        return {
            "ok": True,
            "file_id": file_id,
            "upload_url": f"https://files.slack.com/upload/v1/{file_id}",
        }

    def uploaded(self, file_id: str, data: bytes) -> bool:
        if file_id not in self._uploads or len(data) != self._uploads[file_id][1]:
            return False
        self._uploads[file_id] = (self._uploads[file_id][0], -1)
        self._bytes[file_id] = data
        return True

    def complete(self, body: dict[str, Any]) -> dict[str, Any]:
        [entry] = body["files"]
        data = self._bytes.pop(entry["id"], None)
        if data is None:
            return {"ok": False, "error": "file_not_found"}
        self.images.append(
            SlackImage(
                channel=body["channel_id"],
                png=data,
                title=entry["title"],
                alt="",
                thread_ts=body.get("thread_ts"),
            )
        )
        return {"ok": True, "files": [{"id": entry["id"], "title": entry["title"]}]}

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


def with_files(event: dict[str, Any], *files: dict[str, Any]) -> dict[str, Any]:
    """The event of a message that carries files."""
    shared = {"subtype": "file_share"} if event["type"] == "message" else {}
    return {**event, **shared, "files": list(files), "upload": True}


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


def pick(sent: Sent, place: int, label: str, *, user: str = OWNER) -> dict[str, Any]:
    """A choice in the "…" menu beside a message's `place`th line, as Slack sends it: what was
    picked is in `selected_option`, and the action has no `value`."""
    menus = [b["accessory"] for b in sent.blocks or [] if "accessory" in b]
    menu = menus[place]
    [option] = [o for o in menu["options"] if o["text"]["text"] == label]
    return {
        "type": "block_actions",
        "user": {"id": user},
        "channel": {"id": sent.channel},
        "message": {"ts": sent.ts},
        "actions": [
            {"type": menu["type"], "action_id": menu["action_id"], "selected_option": option}
        ],
    }


def web_transport(
    *,
    bot: str = "ok",
    app: str = "ok",
    calls: list[tuple[str, str]] | None = None,
    slack: FakeSlack | None = None,
    socket_url: str = "wss://fake.slack.test/link",
) -> httpx.MockTransport:
    """Slack's Web API: `auth.test` answers for the bot token and `apps.connections.open` for
    the app token, each `ok` or the error code given; `chat.postMessage` and `chat.update` land
    in `slack`. `calls` records each (method, token)."""

    def handle(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if calls is not None:
            calls.append((method, token))
        if request.url.host == "files.slack.com" and slack is not None:
            # The upload address takes the bytes alone: a token sent here would be a leak.
            assert token == "", "A token went to Slack's upload address."
            return httpx.Response(200 if slack.uploaded(method, request.content) else 400)
        if method == "files.getUploadURLExternal" and slack is not None:
            form = dict(httpx.QueryParams(request.content.decode()))
            return httpx.Response(
                200, json=slack.upload_ticket(form["filename"], int(form["length"]))
            )
        if method == "files.completeUploadExternal" and slack is not None:
            return httpx.Response(200, json=slack.complete(json.loads(request.content)))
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
        if method == "chat.delete" and slack is not None:
            body = json.loads(request.content)
            try:
                sent = slack.find(body["channel"], body["ts"])
            except SlackApiError as refused:
                return httpx.Response(200, json={"ok": False, "error": refused.code})
            slack.messages.remove(sent)
            slack.deleted.append(sent)
            return httpx.Response(200, json={"ok": True})
        if method == "assistant.threads.setStatus" and slack is not None:
            body = json.loads(request.content)
            slack.statuses.append(((body["channel_id"], body["thread_ts"]), body["status"]))
            return httpx.Response(200, json={"ok": True})
        if method in ("chat.postMessage", "chat.update") and slack is not None:
            if not token.startswith("xoxb-"):
                return httpx.Response(200, json={"ok": False, "error": "not_allowed_token_type"})
            body = json.loads(request.content)
            message = SlackMessage(
                channel=body["channel"],
                text=body["text"],
                blocks=body.get("blocks"),
                thread_ts=body.get("thread_ts"),
                ts=body.get("ts"),
                previews=body.get("unfurl_links") is True and body.get("unfurl_media") is True,
            )
            try:
                if method == "chat.update":
                    slack.update(message)
                    return httpx.Response(200, json={"ok": True})
                posted = slack.post(message)
            except SlackApiError as refused:
                return httpx.Response(200, json={"ok": False, "error": refused.code})
            return httpx.Response(
                200, json={"ok": True, "channel": posted.channel, "ts": posted.ts}
            )
        return httpx.Response(200, json={"ok": False, "error": "unknown_method"})

    return httpx.MockTransport(handle)


class FakeSocket:
    """One Socket Mode connection: Slack's hello first, then each envelope `push`ed."""

    def __init__(self) -> None:
        self.incoming: asyncio.Queue[str | None] = asyncio.Queue()
        self.acks: list[str] = []
        self.closed = False
        self.incoming.put_nowait(json.dumps({"type": "hello"}))

    async def recv(self) -> str:
        raw = await self.incoming.get()
        if raw is None:
            raise ConnectionError("closed by Slack")
        return raw

    async def send(self, message: str) -> None:
        self.acks.append(json.loads(message)["envelope_id"])

    async def close(self) -> None:
        self.closed = True


class FakeSocketMode:
    """Slack's Socket Mode end: `connect` (for `create_app(slack_connect=)`) opens a FakeSocket;
    a test, on any thread, `push`es events and clicks down the latest one."""

    def __init__(self) -> None:
        self.sockets: list[FakeSocket] = []
        self.urls: list[str] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ids = itertools.count(1)
        self.connected = threading.Event()

    async def connect(self, url: str) -> FakeSocket:
        self._loop = asyncio.get_running_loop()
        self.urls.append(url)
        socket = FakeSocket()
        self.sockets.append(socket)
        self.connected.set()
        return socket

    def _put(self, raw: str | None) -> None:
        assert self._loop is not None, "Not connected to Slack"
        assert self.sockets, "Not connected to Slack"
        self._loop.call_soon_threadsafe(self.sockets[-1].incoming.put_nowait, raw)

    def push(self, kind: str, payload: dict[str, Any]) -> str:
        envelope_id = f"env-{next(self._ids)}"
        self._put(json.dumps({"envelope_id": envelope_id, "type": kind, "payload": payload}))
        return envelope_id

    def event(self, event: dict[str, Any]) -> str:
        return self.push("events_api", {"type": "event_callback", "event": event})

    def click(self, payload: dict[str, Any]) -> str:
        return self.push("interactive", payload)

    def drop(self) -> None:
        """The connection breaks, as a network blip does."""
        self._put(None)
