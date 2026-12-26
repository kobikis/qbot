"""A fake Telegram Bot API for one bot (ported from software-factory's packages/telegram
`fakes.ts`), answering qbot's calls the way Telegram does, errors included: unknown tokens get
401; two long polls at once get 409; a bot can't message a chat that never wrote to it (403);
texts are 1-4096 characters, `callback_data` 1-64 bytes, a callback answer at most 200
characters, and each press is answered once.

Tests write as users, send files and press buttons with `message`, `reply`, `file`, `album` and
`press`, from the test's thread, while the app polls on its own event loop: everything is
behind one lock."""

import asyncio
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from qbot.telegram.api import DOWNLOAD_MAX_BYTES, Method, Result, TelegramUnreachable

TOKEN = "7000000001:AAfake-qbot-bot-token-0123456789abcdefgh"  # noqa: S105 (the fake's own)
REVOKED = "7000000002:AAfake-revoked-bot-token-0123456789abcd"
BOT: dict[str, Any] = {
    "id": 7000000001,
    "is_bot": True,
    "first_name": "qbot",
    "username": "kobi_qbot_bot",
}

OWNER: dict[str, Any] = {"id": 4242, "username": "kobi_owner", "first_name": "Kobi"}
STRANGER: dict[str, Any] = {"id": 9999, "username": "curious_cat", "first_name": "Cat"}
GROUP: dict[str, Any] = {"id": -1001234, "type": "supergroup", "title": "Family"}

_CONFLICT = (
    "Conflict: terminated by other getUpdates request; make sure that only one bot instance "
    "is running"
)


@dataclass
class Sent:
    """A message the bot sent, as it reads now (edits rewrite it in place)."""

    chat_id: int
    message_id: int
    text: str
    buttons: list[list[dict[str, str]]] | None = None
    # The address Telegram previews (qbot#90), None when previews are off.
    preview: str | None = None

    def data(self, label: str) -> str:
        """The callback data of the button with these words."""
        for row in self.buttons or []:
            for button in row:
                if button["text"] == label:
                    return button["callback_data"]
        raise AssertionError(f"No {label} button on: {self.text}")


@dataclass
class FakeFile:
    kind: Literal["photo", "document", "audio", "video", "voice"]
    data: bytes
    caption: str | None = None
    name: str | None = None
    mime_type: str | None = None
    size: int | None = None
    # Passed on from another chat, where someone else sent it.
    forwarded: bool = False


@dataclass
class _State:
    updates: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    messages: list[Sent] = field(default_factory=list[Sent])
    answers: list[tuple[str, str | None]] = field(default_factory=list[tuple[str, str | None]])
    chats: set[int] = field(default_factory=set[int])
    presses: set[str] = field(default_factory=set[str])
    files: dict[str, tuple[bytes, int]] = field(default_factory=dict[str, tuple[bytes, int]])
    calls: list[str] = field(default_factory=list[str])
    # Photos the bot sent (qbot#86): chat, caption and the PNG's bytes.
    photos: list[tuple[int, str, bytes]] = field(default_factory=list[tuple[int, str, bytes]])
    conflicts: int = 0
    unreachable_sends: list[Literal["network", "timeout"]] = field(
        default_factory=list[Literal["network", "timeout"]]
    )
    refused_sends: int = 0
    # Telegram can't be reached with any message or edit.
    down: bool = False
    # Words no message may hold: one that does is refused, the rest go through.
    refused_words: str | None = None
    # Done once a message starting with these words is sent.
    when_sent: tuple[str, Callable[[], None]] | None = None
    polls: int = 0
    next_update: int = 5000
    next_message: int = 100
    next_press: int = 1


class FakeTelegram:
    def __init__(self, *, max_hold: float = 0.2) -> None:
        self._lock = threading.Lock()
        self._s = _State()
        self._max_hold = max_hold

    # --- What users do ---

    def _user(self, sender: dict[str, Any]) -> dict[str, Any]:
        return {"is_bot": False, "first_name": "Someone", **sender}

    def _push(self, update: dict[str, Any]) -> int:
        update_id = self._s.next_update
        self._s.next_update += 1
        self._s.updates.append({"update_id": update_id, **update})
        return update_id

    def message(
        self, sender: dict[str, Any], text: str | None, chat: dict[str, Any] | None = None
    ) -> int:
        """A user writes `text` to the bot, in their private chat or in `chat`."""
        where: dict[str, Any] = (
            chat if chat is not None else {"id": sender["id"], "type": "private"}
        )
        with self._lock:
            self._s.chats.add(where["id"])
            message: dict[str, Any] = {
                "message_id": self._next_message(),
                "from": self._user(sender),
                "chat": where,
            }
            if text is not None:
                message["text"] = text
            return self._push({"message": message})

    def reply(self, sender: dict[str, Any], text: str, message_id: int) -> int:
        """A user replies to the bot's message `message_id` in their private chat."""
        with self._lock:
            self._s.chats.add(sender["id"])
            return self._push(
                {
                    "message": {
                        "message_id": self._next_message(),
                        "from": self._user(sender),
                        "chat": {"id": sender["id"], "type": "private"},
                        "text": text,
                        "reply_to_message": {"message_id": message_id},
                    }
                }
            )

    def file(self, sender: dict[str, Any], sent: FakeFile, album: str | None = None) -> int:
        """A user sends a file, captioned if given. A photo comes in three sizes, smallest
        first, the largest being `data`."""
        with self._lock:
            size = sent.size if sent.size is not None else len(sent.data)

            def ref(data: bytes, size: int) -> dict[str, Any]:
                file_id = f"file-{len(self._s.files) + 1}"
                self._s.files[file_id] = (data, size)
                found: dict[str, Any] = {"file_id": file_id, "file_size": size}
                if sent.name is not None:
                    found["file_name"] = sent.name
                if sent.mime_type is not None:
                    found["mime_type"] = sent.mime_type
                return found

            message: dict[str, Any] = {
                "message_id": self._next_message(),
                "from": self._user(sender),
                "chat": {"id": sender["id"], "type": "private"},
            }
            if sent.kind == "photo":
                message["photo"] = [
                    ref(sent.data[:1], 1),
                    ref(sent.data[:2], 2),
                    ref(sent.data, size),
                ]
            else:
                message[sent.kind] = ref(sent.data, size)
            if sent.forwarded:
                message["forward_origin"] = {"type": "hidden_user", "sender_user_name": "Dana"}
            if sent.caption is not None:
                message["caption"] = sent.caption
            if album is not None:
                message["media_group_id"] = album
            self._s.chats.add(sender["id"])
            return self._push({"message": message})

    def album(self, sender: dict[str, Any], files: list[FakeFile], caption: str) -> None:
        """Several files as one message, as Telegram sends an album: one update per file,
        sharing a `media_group_id`, the caption on the first only."""
        album = f"album-{self._s.next_message}"
        for index, sent in enumerate(files):
            sent.caption = caption if index == 0 else None
            self.file(sender, sent, album)

    def press(self, sender: dict[str, Any], message_id: int, data: str) -> str:
        """A user presses a button with `data` on the bot's message `message_id`."""
        with self._lock:
            found = next((m for m in self._s.messages if m.message_id == message_id), None)
            press_id = f"press-{self._s.next_press}"
            self._s.next_press += 1
            self._s.presses.add(press_id)
            press: dict[str, Any] = {"id": press_id, "from": self._user(sender), "data": data}
            if found is not None:
                press["message"] = {
                    "message_id": found.message_id,
                    "chat": {"id": found.chat_id, "type": "private"},
                    "text": found.text,
                }
            self._push({"callback_query": press})
            return press_id

    def conflict(self, count: int) -> None:
        with self._lock:
            self._s.conflicts += count

    def fail_sends(self, count: int, why: Literal["network", "timeout"] = "timeout") -> None:
        with self._lock:
            self._s.unreachable_sends.extend(why for _ in range(count))

    def refuse_sends(self, count: int) -> None:
        with self._lock:
            self._s.refused_sends += count

    def set_down(self, down: bool) -> None:
        with self._lock:
            self._s.down = down

    def refuse_words(self, words: str | None) -> None:
        with self._lock:
            self._s.refused_words = words

    def when_sent(self, starting: str, do: Callable[[], None]) -> None:
        """Calls `do` as Telegram takes the next message that starts so."""
        with self._lock:
            self._s.when_sent = (starting, do)

    # --- What tests read ---

    def messages(self, chat_id: int | None = None) -> list[Sent]:
        with self._lock:
            return [
                Sent(m.chat_id, m.message_id, m.text, m.buttons, m.preview)
                for m in self._s.messages
                if chat_id is None or m.chat_id == chat_id
            ]

    def texts(self, chat_id: int) -> list[str]:
        return [m.text for m in self.messages(chat_id)]

    def answers(self) -> list[tuple[str, str | None]]:
        with self._lock:
            return list(self._s.answers)

    def calls(self) -> list[str]:
        with self._lock:
            return list(self._s.calls)

    def photos(self) -> list[tuple[int, str, bytes]]:
        with self._lock:
            return list(self._s.photos)

    def pending_updates(self) -> int:
        with self._lock:
            return len(self._s.updates)

    def polling(self) -> int:
        with self._lock:
            return self._s.polls

    # --- The Bot API ---

    def _next_message(self) -> int:
        message_id = self._s.next_message
        self._s.next_message += 1
        return message_id

    async def call(
        self,
        token: str,
        method: Method,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 15.0,
    ) -> Result:
        params = params or {}
        with self._lock:
            self._s.calls.append(method)
        if token != TOKEN:
            return {"ok": False, "error_code": 401, "description": "Unauthorized"}
        if method == "getMe":
            return {"ok": True, "result": dict(BOT)}
        if method == "getUpdates":
            return await self._get_updates(params)
        with self._lock:
            if self._s.down:
                raise TelegramUnreachable("network")
            if method == "sendMessage":
                if self._s.refused_words and self._s.refused_words in params["text"]:
                    return _bad("message is not one Telegram takes")
                if self._s.unreachable_sends:
                    raise TelegramUnreachable(self._s.unreachable_sends.pop(0))
                if self._s.refused_sends:
                    self._s.refused_sends -= 1
                    return _bad("message is not one Telegram takes")
                if self._s.when_sent and params["text"].startswith(self._s.when_sent[0]):
                    (_, do), self._s.when_sent = self._s.when_sent, None
                    do()
                return self._send(params)
            if method == "editMessageText":
                return self._edit(params)
            if method == "answerCallbackQuery":
                return self._answer(params)
            found = self._s.files.get(str(params.get("file_id")))
            if found is None:
                return _bad("invalid file_id")
            if found[1] > DOWNLOAD_MAX_BYTES:
                return _bad("file is too big")
            return {
                "ok": True,
                "result": {
                    "file_id": params["file_id"],
                    "file_size": found[1],
                    "file_path": f"documents/{params['file_id']}",
                },
            }

    async def send_photo(self, token: str, chat_id: int, png: bytes, caption: str) -> Result:
        with self._lock:
            self._s.calls.append("sendPhoto")
            if token != TOKEN:
                return {"ok": False, "error_code": 401, "description": "Unauthorized"}
            if chat_id not in self._s.chats:
                return _bad("chat not found")
            if not png.startswith(b"\x89PNG") or len(caption) > 1024:
                return _bad("wrong photo")
            self._s.photos.append((chat_id, caption, png))
            message_id = self._next_message()
        return {"ok": True, "result": {"message_id": message_id, "chat": {"id": chat_id}}}

    async def download(self, token: str, file_path: str) -> bytes:
        with self._lock:
            found = self._s.files.get(file_path.removeprefix("documents/"))
        if token != TOKEN or found is None:
            raise ValueError("Telegram wouldn't hand over the file (HTTP 404).")
        return found[0]

    async def _get_updates(self, params: dict[str, Any]) -> Result:
        with self._lock:
            if self._s.conflicts > 0 or self._s.polls > 0:
                self._s.conflicts = max(0, self._s.conflicts - 1)
                return {"ok": False, "error_code": 409, "description": _CONFLICT}
            offset = params.get("offset")
            if isinstance(offset, int):
                self._s.updates = [u for u in self._s.updates if u["update_id"] >= offset]
            self._s.polls += 1
        try:
            hold = min(self._max_hold, float(params.get("timeout") or 0))
            loop = asyncio.get_running_loop()
            deadline = loop.time() + hold
            while True:
                with self._lock:
                    ready = list(self._s.updates)
                if ready or loop.time() >= deadline:
                    return {"ok": True, "result": ready[:100]}
                await asyncio.sleep(0.01)
        finally:
            with self._lock:
                self._s.polls -= 1

    def _send(self, params: dict[str, Any]) -> Result:
        chat_id = int(params["chat_id"])
        if chat_id not in self._s.chats:
            return {
                "ok": False,
                "error_code": 403,
                "description": "Forbidden: bot can't initiate conversation with a user",
            }
        problem = _text_problem(params.get("text")) or _keyboard_problem(params.get("reply_markup"))
        if problem is not None:
            return _bad(problem)
        markup = params.get("reply_markup")
        options: dict[str, Any] = params.get("link_preview_options") or {}
        # qbot says what Telegram may preview on every message: off, or one address.
        assert options, "A message without link_preview_options."
        sent = Sent(
            chat_id,
            self._next_message(),
            params["text"],
            None if markup is None else markup["inline_keyboard"],
            None if options.get("is_disabled") is True else str(options["url"]),
        )
        self._s.messages.append(sent)
        return {"ok": True, "result": {"message_id": sent.message_id, "chat": {"id": chat_id}}}

    def _edit(self, params: dict[str, Any]) -> Result:
        found = next(
            (
                m
                for m in self._s.messages
                if m.chat_id == params.get("chat_id") and m.message_id == params.get("message_id")
            ),
            None,
        )
        if found is None:
            return _bad("message to edit not found")
        problem = _text_problem(params.get("text")) or _keyboard_problem(params.get("reply_markup"))
        if problem is not None:
            return _bad(problem)
        markup = params.get("reply_markup")
        if found.text == params["text"] and markup is None and found.buttons is None:
            return _bad("message is not modified")
        assert params.get("link_preview_options") == {"is_disabled": True}, "An edit previews."
        found.text = params["text"]
        found.buttons = None if markup is None else markup["inline_keyboard"]
        return {"ok": True, "result": True}

    def _answer(self, params: dict[str, Any]) -> Result:
        press_id = params.get("callback_query_id")
        if not isinstance(press_id, str) or press_id not in self._s.presses:
            return _bad("query is too old and response timeout expired or query ID is invalid")
        text = params.get("text")
        if text is not None and (not isinstance(text, str) or len(text) > 200):
            return _bad("MESSAGE_TOO_LONG")
        self._s.presses.discard(press_id)
        self._s.answers.append((press_id, text))
        return {"ok": True, "result": True}


def _bad(description: str) -> Result:
    return {"ok": False, "error_code": 400, "description": f"Bad Request: {description}"}


def _text_problem(text: object) -> str | None:
    if not isinstance(text, str) or text == "":
        return "message text is empty"
    if len(text) > 4096:
        return "message is too long"
    return None


def _keyboard_problem(markup: object) -> str | None:
    if markup is None:
        return None
    rows = markup.get("inline_keyboard") if isinstance(markup, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if not isinstance(rows, list):
        return 'field "inline_keyboard" of the InlineKeyboardMarkup should be an Array'
    for row in rows:  # pyright: ignore[reportUnknownVariableType]
        for button in row:  # pyright: ignore[reportUnknownVariableType]
            size = len(str(button.get("callback_data", "")).encode())  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            if size < 1 or size > 64:
                return "BUTTON_DATA_INVALID"
    return None
