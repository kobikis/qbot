"""The part of Slack's Web API qbot's Slack app writes with, and how every message goes out as rich
text (ported from software-factory's slack-api.ts).

`HttpSlackApi` is the real one, over httpx; tests pass a fake `SlackApi` (or the real one on a
fake transport). The bot token goes in the Authorization header, never a URL or a log line.
"""

import asyncio
from dataclasses import dataclass, replace
from typing import Any, Protocol, cast

import httpx

from qbot.slack.rich_text import (
    TABLE_MAX_CHARACTERS,
    rich_text_blocks,
    table_as_monospace,
    table_characters,
)

type Block = dict[str, Any]

SLACK_API_URL = "https://slack.com/api/"


class SlackApiError(Exception):
    """Slack answered `ok: false` (its error code is the message), or couldn't be reached."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# Slack's errors that say nothing about the message: it couldn't be reached or answer, there were
# too many at once, or it takes nothing from qbot's app now (its token is no longer good).
_NOT_THE_MESSAGE = {
    "timeout",
    "unreachable",
    "ratelimited",
    "not_json",
    "internal_error",
    "fatal_error",
    "request_timeout",
    "service_unavailable",
    "invalid_auth",
    "not_authed",
    "token_expired",
    "token_revoked",
    "account_inactive",
}


def not_the_message(code: str) -> bool:
    """Whether the same message may get through later."""
    return code in _NOT_THE_MESSAGE or code.startswith("http_5")


@dataclass(frozen=True)
class SlackMessage:
    """A message to post (in a thread when `thread_ts` is set), or, with `ts`, the new text and
    blocks of one the bot posted. `text` is Slack mrkdwn: with blocks, it is the notification and
    accessibility fallback."""

    channel: str
    text: str
    blocks: list[Block] | None = None
    thread_ts: str | None = None
    ts: str | None = None
    # Slack's preview of the link in `text`, as plain text with no blocks: only for an address
    # qbot wrote itself, a video's (`qbot.surfaces.videos`, qbot#90). Off for everything else.
    previews: bool = False


@dataclass(frozen=True)
class SlackImage:
    """A picture to post where a message went (in its thread when `thread_ts` is set): a chart
    qbot drew (qbot#86). `channel` is the one `chat.postMessage` answered, a `D…` id for a DM."""

    channel: str
    png: bytes
    title: str
    alt: str
    thread_ts: str | None = None


@dataclass(frozen=True)
class Posted:
    """Where a posted message is: a post to a user id lands in the DM with them (a `D…` id)."""

    channel: str
    ts: str


class SlackApi(Protocol):
    async def post_message(self, message: SlackMessage) -> Posted: ...

    async def update_message(self, message: SlackMessage) -> None: ...

    async def delete_message(self, posted: Posted) -> None:
        """Deletes a message the bot posted."""
        ...

    async def set_status(self, channel: str, thread_ts: str, status: str) -> None:
        """Slack's own line in a thread, "qbot is working on it…" (`status` follows the app's
        name; empty clears it). Slack clears it when the bot posts there, or after 2 minutes."""
        ...

    async def upload_image(self, image: SlackImage) -> None: ...

    async def file_info(self, file_id: str) -> dict[str, Any]:
        """What Slack says of a file someone sent. Raises `SlackApiError`."""
        ...

    async def download(self, url: str, limit: int) -> bytes:
        """A sent file's bytes, from the address Slack gave for it. Raises `SlackApiError`:
        `too_large` once there are more than `limit`."""
        ...


# Where Slack keeps files: a file's bytes go nowhere else, and the bot token goes with a
# download from nowhere else.
FILES_PREFIX = "https://files.slack.com/"
# The longest one file's download may take.
DOWNLOAD_SECONDS = 120.0


class SlackWeb(Protocol):
    """One Web API method called with a token: Slack's JSON answer, `ok` and the rest. `form`
    sends the parameters form-encoded, for the methods that take no JSON. `upload` sends a file's
    bytes to the address `files.getUploadURLExternal` gave, with no token: True if Slack took
    them. `download` reads a sent file with the token, from `files.slack.com` only."""

    async def call(
        self, method: str, token: str, params: dict[str, Any], *, form: bool = False
    ) -> dict[str, Any]: ...

    async def upload(self, url: str, data: bytes) -> bool: ...

    async def download(self, url: str, token: str, limit: int) -> bytes: ...


class HttpSlackWeb:
    """Slack's Web API over HTTPS (a fake transport in tests)."""

    def __init__(
        self, transport: httpx.AsyncBaseTransport | None = None, base_url: str = SLACK_API_URL
    ) -> None:
        self._client = httpx.AsyncClient(base_url=base_url, transport=transport, timeout=15.0)

    async def call(
        self, method: str, token: str, params: dict[str, Any], *, form: bool = False
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {token}"}
        try:
            if form:
                fields = {key: str(value) for key, value in params.items()}
                response = await self._client.post(method, headers=headers, data=fields)
            else:
                response = await self._client.post(method, headers=headers, json=params)
        except httpx.TimeoutException:
            return {"ok": False, "error": "timeout"}
        except httpx.HTTPError:
            return {"ok": False, "error": "unreachable"}
        if response.status_code == 429:
            return {"ok": False, "error": "ratelimited"}
        if response.status_code >= 400:
            return {"ok": False, "error": f"http_{response.status_code}"}
        try:
            answer = response.json()
        except ValueError:
            return {"ok": False, "error": "not_json"}
        return answer if isinstance(answer, dict) else {"ok": False, "error": "not_json"}  # pyright: ignore[reportUnknownVariableType]

    async def upload(self, url: str, data: bytes) -> bool:
        if not url.startswith(FILES_PREFIX):
            return False
        try:
            response = await self._client.post(
                url,
                content=data,
                headers={"Content-Type": "application/octet-stream"},
                timeout=60.0,
            )
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    async def download(self, url: str, token: str, limit: int) -> bytes:
        """No redirect is followed, so the token reaches no other host; and a page (Slack's
        sign-in, say) is never taken for the file."""
        if not url.startswith(FILES_PREFIX):
            raise SlackApiError("file_url_not_slack")
        data = bytearray()
        try:
            async with (
                asyncio.timeout(DOWNLOAD_SECONDS),
                self._client.stream(
                    "GET",
                    url,
                    headers={"Authorization": f"Bearer {token}"},
                    follow_redirects=False,
                ) as response,
            ):
                if response.status_code != 200:
                    raise SlackApiError(f"http_{response.status_code}")
                if response.headers.get("Content-Type", "").startswith("text/html"):
                    raise SlackApiError("not_a_file")
                async for chunk in response.aiter_bytes():
                    data += chunk
                    if len(data) > limit:
                        raise SlackApiError("too_large")
        except TimeoutError, httpx.TimeoutException:
            raise SlackApiError("timeout") from None
        except httpx.HTTPError:
            raise SlackApiError("unreachable") from None
        return bytes(data)

    async def aclose(self) -> None:
        await self._client.aclose()


# No link or media previews under qbot's messages: its links are references, not things to show.
_NO_PREVIEWS = {"unfurl_links": False, "unfurl_media": False}


class WebSlackApi:
    """The bot's messages through the Web API, with its token."""

    def __init__(self, web: SlackWeb, token: str) -> None:
        self._web = web
        self._token = token

    def _params(self, message: SlackMessage) -> dict[str, Any]:
        params: dict[str, Any] = {"channel": message.channel, "text": message.text, **_NO_PREVIEWS}
        if message.previews:
            params.update(unfurl_links=True, unfurl_media=True)
        if message.blocks is not None:
            params["blocks"] = message.blocks
        if message.thread_ts is not None:
            params["thread_ts"] = message.thread_ts
        if message.ts is not None:
            params["ts"] = message.ts
        return params

    async def post_message(self, message: SlackMessage) -> Posted:
        answer = await self._web.call("chat.postMessage", self._token, self._params(message))
        if not answer.get("ok") or not isinstance(answer.get("ts"), str):
            raise SlackApiError(str(answer.get("error") or "no_ts"))
        return Posted(channel=str(answer.get("channel") or message.channel), ts=answer["ts"])

    async def update_message(self, message: SlackMessage) -> None:
        answer = await self._web.call("chat.update", self._token, self._params(message))
        if not answer.get("ok"):
            raise SlackApiError(str(answer.get("error") or "unknown"))

    async def delete_message(self, posted: Posted) -> None:
        params = {"channel": posted.channel, "ts": posted.ts}
        answer = await self._web.call("chat.delete", self._token, params)
        if not answer.get("ok"):
            raise SlackApiError(str(answer.get("error") or "unknown"))

    async def set_status(self, channel: str, thread_ts: str, status: str) -> None:
        params = {"channel_id": channel, "thread_ts": thread_ts, "status": status}
        answer = await self._web.call("assistant.threads.setStatus", self._token, params)
        if not answer.get("ok"):
            raise SlackApiError(str(answer.get("error") or "unknown"))

    async def upload_image(self, image: SlackImage) -> None:
        """Slack's three steps: an upload address for the file, its bytes to that address (a
        `files.slack.com` one only, with no token), then the file shared where `image` says.
        Needs the `files:write` scope: without it Slack answers `missing_scope`."""
        ticket = await self._web.call(
            "files.getUploadURLExternal",
            self._token,
            {"filename": "chart.png", "length": len(image.png), "alt_txt": image.alt[:1000]},
            form=True,
        )
        url, file_id = ticket.get("upload_url"), ticket.get("file_id")
        if not ticket.get("ok") or not isinstance(url, str) or not isinstance(file_id, str):
            raise SlackApiError(str(ticket.get("error") or "no_upload_url"))
        if not url.startswith(FILES_PREFIX):
            raise SlackApiError("upload_url_not_slack")
        if not await self._web.upload(url, image.png):
            raise SlackApiError("upload_failed")
        params: dict[str, Any] = {
            "files": [{"id": file_id, "title": image.title}],
            "channel_id": image.channel,
        }
        if image.thread_ts is not None:
            params["thread_ts"] = image.thread_ts
        shared = await self._web.call("files.completeUploadExternal", self._token, params)
        if not shared.get("ok"):
            raise SlackApiError(str(shared.get("error") or "unknown"))

    async def file_info(self, file_id: str) -> dict[str, Any]:
        answer = await self._web.call("files.info", self._token, {"file": file_id}, form=True)
        file = answer.get("file")
        if not answer.get("ok") or not isinstance(file, dict):
            raise SlackApiError(str(answer.get("error") or "no_file"))
        return cast(dict[str, Any], file)

    async def download(self, url: str, limit: int) -> bytes:
        return await self._web.download(url, self._token, limit)


# Slack's errors for blocks it won't take; the text alone still posts.
_REFUSED_BLOCKS = {"invalid_blocks", "invalid_blocks_format", "msg_blocks_too_long"}


def _only_words(blocks: list[Block]) -> bool:
    """Blocks that are only words, so the text alone says all they do: no buttons lost."""
    return all(block["type"] in ("rich_text", "table") for block in blocks)


def _fit_tables(blocks: list[Block], tables: bool) -> list[Block]:
    """The first table a table block while it fits in 10,000 characters; the rest (or all, when
    `tables` is False) as monospace columns."""
    tabled = not tables
    fitted: list[Block] = []
    for block in blocks:
        if block["type"] != "table":
            fitted.append(block)
        elif not tabled and table_characters(block) <= TABLE_MAX_CHARACTERS:
            tabled = True
            fitted.append(block)
        else:
            fitted.append(table_as_monospace(block))
    return fitted


class _RichText:
    def __init__(self, api: SlackApi) -> None:
        self._api = api

    async def _send(self, message: SlackMessage, *, update: bool) -> Posted | None:
        async def write(sent: SlackMessage) -> Posted | None:
            if update:
                await self._api.update_message(sent)
                return None
            return await self._api.post_message(sent)

        if message.previews:
            # A video's address alone, as plain text, for Slack to preview.
            return await write(replace(message, blocks=None))
        blocks = _fit_tables(
            message.blocks if message.blocks is not None else rich_text_blocks(message.text), True
        )
        try:
            return await write(replace(message, blocks=blocks))
        except SlackApiError as error:
            if error.code not in _REFUSED_BLOCKS:
                raise
            refusal = error
        if any(block["type"] == "table" for block in blocks):
            try:
                return await write(replace(message, blocks=_fit_tables(blocks, False)))
            except SlackApiError as again:
                if again.code not in _REFUSED_BLOCKS:
                    raise
                refusal = again
        if not _only_words(blocks):
            raise refusal
        return await write(replace(message, blocks=None))

    async def post_message(self, message: SlackMessage) -> Posted:
        posted = await self._send(message, update=False)
        if posted is None:
            raise SlackApiError("no_message")
        return posted

    async def update_message(self, message: SlackMessage) -> None:
        await self._send(message, update=True)

    async def delete_message(self, posted: Posted) -> None:
        await self._api.delete_message(posted)

    async def set_status(self, channel: str, thread_ts: str, status: str) -> None:
        await self._api.set_status(channel, thread_ts, status)

    async def upload_image(self, image: SlackImage) -> None:
        await self._api.upload_image(image)

    async def file_info(self, file_id: str) -> dict[str, Any]:
        return await self._api.file_info(file_id)

    async def download(self, url: str, limit: int) -> bytes:
        return await self._api.download(url, limit)


def with_rich_text(api: SlackApi) -> SlackApi:
    """Posts every message as rich text, as Slack's own composer does: a message with only text
    gets that text's rich text blocks (a Markdown table among them as a table block), keeping the
    text as its fallback. Should Slack refuse the blocks, a table is posted as monospace columns
    instead, and should it refuse those too, a message of words alone is posted as its text; a
    message with buttons is never posted without them."""
    return _RichText(api)
