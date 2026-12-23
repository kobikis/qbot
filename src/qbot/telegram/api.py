"""Telegram's Bot API, as much of it as qbot uses (https://core.telegram.org/bots/api), ported from
software-factory's packages/telegram `bot-api.ts`: `getMe` to check a token, `getUpdates` long
polling (never a webhook, so qbot needs no public address), `sendMessage` and `editMessageText`
with inline keyboards, `answerCallbackQuery` for button presses, `getFile` with the download
for what the Owner sends, and `sendPhoto` for a chart qbot drew (qbot#86).

The token is a separate argument of every call, so only `HttpBotApi` ever builds Telegram's
`bot<token>` address: only for a value shaped like a bot token, never logged, never in an error.
"""

import re
from typing import Any, Literal, Protocol

import httpx

type Method = Literal[
    "getMe", "getUpdates", "sendMessage", "editMessageText", "answerCallbackQuery", "getFile"
]
type Result = dict[str, Any]
"""Telegram's answer: `{"ok": True, "result": …}`, or `{"ok": False, "error_code",
"description", "parameters": {"retry_after"}}`, checked by `result_from`."""

type Button = tuple[str, str]
"""An inline keyboard button: its words, and the `callback_data` it sends back (1-64 bytes)."""
type Keyboard = list[list[Button]]

# Telegram takes 1-4096 characters of text in a message, and 0-1024 in a photo's caption.
MAX_MESSAGE_LENGTH = 4096
MAX_CAPTION_LENGTH = 1024
# The largest file the Bot API lets a bot download.
DOWNLOAD_MAX_BYTES = 20 * 1024 * 1024
DEFAULT_BASE = "https://api.telegram.org"

_TOKEN = re.compile(r"\d{5,20}:[A-Za-z0-9_-]{30,80}")
_FILE_PATH = re.compile(r"[\w-]+(?:/[\w.-]+)*")


def is_bot_token(value: object) -> bool:
    """A bot token as @BotFather hands it out: the bot's id, a colon, then 30-80 letters, digits,
    `_` and `-`. Only a value of this shape is ever put into a Bot API address."""
    return isinstance(value, str) and _TOKEN.fullmatch(value) is not None


def without_tokens(text: str) -> str:
    """Text from Telegram (or an error) with anything shaped like a bot token cut out."""
    return _TOKEN.sub("[token]", text)


class TelegramUnreachable(Exception):
    """Telegram couldn't be reached at all. Its message never holds the address."""

    def __init__(self, why: Literal["network", "timeout"]) -> None:
        self.why = why
        super().__init__(
            "Couldn't reach Telegram: "
            + ("it didn't answer in time." if why == "timeout" else "the network failed.")
        )


class BotApi(Protocol):
    """The transport to the Bot API: the real one (`HttpBotApi`), or a fake in tests."""

    async def call(
        self,
        token: str,
        method: Method,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 15.0,
    ) -> Result: ...

    async def download(self, token: str, file_path: str) -> bytes:
        """A file's bytes from the path `getFile` gave. Raises `TelegramUnreachable`, or an
        Exception saying why Telegram wouldn't."""
        ...

    async def send_photo(self, token: str, chat_id: int, png: bytes, caption: str) -> Result:
        """`sendPhoto` with a PNG qbot drew, uploaded as a file; plain-text caption."""
        ...


def result_from(body: object, status: int) -> Result:
    """Telegram's answer, checked: nothing about its shape is trusted."""
    answer: dict[str, Any] = body if isinstance(body, dict) else {}  # pyright: ignore[reportUnknownVariableType]
    if answer.get("ok") is True:
        return {"ok": True, "result": answer.get("result")}
    code = answer.get("error_code")
    checked: Result = {"ok": False, "error_code": code if isinstance(code, int) else status}
    description = answer.get("description")
    if isinstance(description, str):
        checked["description"] = without_tokens(description[:200])
    parameters = answer.get("parameters")
    retry_after = parameters.get("retry_after") if isinstance(parameters, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if isinstance(retry_after, int):
        checked["parameters"] = {"retry_after": retry_after}
    return checked


class HttpBotApi:
    """The real Bot API over HTTPS. Parameters go as JSON in the body; no redirect is followed."""

    def __init__(
        self, base: str = DEFAULT_BASE, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._base = base.rstrip("/")
        self._client = httpx.AsyncClient(transport=transport, follow_redirects=False)

    async def call(
        self,
        token: str,
        method: Method,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 15.0,
    ) -> Result:
        if not is_bot_token(token):
            return {"ok": False, "error_code": 401, "description": "Unauthorized"}
        try:
            response = await self._client.post(
                f"{self._base}/bot{token}/{method}", json=params or {}, timeout=timeout
            )
        except httpx.TimeoutException:
            raise TelegramUnreachable("timeout") from None
        except httpx.HTTPError:
            # Whatever httpx raised may name the address: none of it goes on.
            raise TelegramUnreachable("network") from None
        try:
            body = response.json()
        except ValueError:
            return {"ok": False, "error_code": response.status_code}
        return result_from(body, response.status_code)

    async def send_photo(self, token: str, chat_id: int, png: bytes, caption: str) -> Result:
        if not is_bot_token(token):
            return {"ok": False, "error_code": 401, "description": "Unauthorized"}
        try:
            response = await self._client.post(
                f"{self._base}/bot{token}/sendPhoto",
                data={"chat_id": str(chat_id), "caption": caption[:MAX_CAPTION_LENGTH]},
                files={"photo": ("chart.png", png, "image/png")},
                timeout=60.0,
            )
        except httpx.TimeoutException:
            raise TelegramUnreachable("timeout") from None
        except httpx.HTTPError:
            raise TelegramUnreachable("network") from None
        try:
            body = response.json()
        except ValueError:
            return {"ok": False, "error_code": response.status_code}
        return result_from(body, response.status_code)

    async def download(self, token: str, file_path: str) -> bytes:
        # A path is Telegram's own (`photos/file_3.jpg`): nothing else reaches the address.
        if not is_bot_token(token) or _FILE_PATH.fullmatch(file_path) is None or ".." in file_path:
            raise ValueError("Telegram gave no file to download.")
        url = f"{self._base}/file/bot{token}/{file_path}"
        try:
            async with self._client.stream("GET", url, timeout=60.0) as response:
                if response.status_code != 200:
                    raise ValueError(
                        f"Telegram wouldn't hand over the file (HTTP {response.status_code})."
                    )
                declared = int(response.headers.get("content-length") or 0)
                if declared > DOWNLOAD_MAX_BYTES:
                    raise ValueError("The file is over 20 MB.")
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > DOWNLOAD_MAX_BYTES:
                        raise ValueError("The file is over 20 MB.")
                    chunks.append(chunk)
                return b"".join(chunks)
        except httpx.TimeoutException:
            raise TelegramUnreachable("timeout") from None
        except httpx.HTTPError:
            raise TelegramUnreachable("network") from None

    async def aclose(self) -> None:
        await self._client.aclose()


def fitted(text: str) -> str:
    """Text Telegram takes: 1-4096 characters, the end cut with "…" past that."""
    if text == "":
        return "…"
    return text if len(text) <= MAX_MESSAGE_LENGTH else text[: MAX_MESSAGE_LENGTH - 1] + "…"


# No link previews: every link in qbot's words may come from the model, and a preview makes
# Telegram's servers open it as soon as the message arrives (qbot#90).
_NO_PREVIEW: dict[str, Any] = {"is_disabled": True}


def _markup(keyboard: Keyboard) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [{"text": text, "callback_data": data} for text, data in row] for row in keyboard
        ]
    }


class BotClient:
    """One bot: the Bot API calls qbot makes, with its token held here and handed only to the
    transport. Messages are plain text (no parse mode), so nothing in them is read as
    formatting or links."""

    def __init__(self, api: BotApi, token: str) -> None:
        self._api = api
        self._token = token

    async def call(
        self, method: Method, params: dict[str, Any] | None = None, *, timeout: float = 15.0
    ) -> Result:
        return await self._api.call(self._token, method, params, timeout=timeout)

    async def send_message(
        self,
        chat_id: int,
        text: str,
        keyboard: Keyboard | None = None,
        *,
        preview: str | None = None,
    ) -> Result:
        """Sends a message with no link preview, unless `preview` is an address qbot wrote itself
        (a video's, `qbot.surfaces.videos`, qbot#90): a preview makes Telegram's servers open the
        link as the message arrives."""
        params: dict[str, Any] = {
            "chat_id": chat_id,
            "text": fitted(text),
            "link_preview_options": _NO_PREVIEW if preview is None else {"url": preview},
        }
        if keyboard is not None:
            params["reply_markup"] = _markup(keyboard)
        return await self.call("sendMessage", params)

    async def edit_message_text(
        self, chat_id: int, message_id: int, text: str, keyboard: Keyboard | None = None
    ) -> Result:
        """Rewrites one of the bot's messages; without a keyboard its buttons go."""
        params: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": fitted(text),
            "link_preview_options": _NO_PREVIEW,
        }
        if keyboard is not None:
            params["reply_markup"] = _markup(keyboard)
        return await self.call("editMessageText", params)

    async def answer_callback_query(self, query_id: str, text: str | None = None) -> Result:
        """Ends the button's progress bar, with a short notice (at most 200 characters)."""
        params: dict[str, Any] = {"callback_query_id": query_id}
        if text is not None:
            params["text"] = text[:200]
        return await self.call("answerCallbackQuery", params)

    async def get_file(self, file_id: str) -> Result:
        return await self.call("getFile", {"file_id": file_id})

    async def download(self, file_path: str) -> bytes:
        return await self._api.download(self._token, file_path)

    async def send_photo(self, chat_id: int, png: bytes, caption: str) -> Result:
        return await self._api.send_photo(self._token, chat_id, png, caption)
