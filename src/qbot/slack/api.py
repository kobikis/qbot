"""The part of Slack's Web API qbot's Slack app writes with, and how every message goes out as rich
text (ported from software-factory's slack-api.ts).

`HttpSlackApi` is the real one, over httpx; tests pass a fake `SlackApi` (or the real one on a
fake transport). The bot token goes in the Authorization header, never a URL or a log line.
"""

from dataclasses import dataclass, replace
from typing import Any, Protocol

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

    async def upload_image(self, image: SlackImage) -> None: ...


# Where Slack's upload addresses are: the bytes of a file go nowhere else.
UPLOAD_PREFIX = "https://files.slack.com/"


class SlackWeb(Protocol):
    """One Web API method called with a token: Slack's JSON answer, `ok` and the rest. `form`
    sends the parameters form-encoded, for the methods that take no JSON. `upload` sends a file's
    bytes to the address `files.getUploadURLExternal` gave, with no token: True if Slack took
    them."""

    async def call(
        self, method: str, token: str, params: dict[str, Any], *, form: bool = False
    ) -> dict[str, Any]: ...

    async def upload(self, url: str, data: bytes) -> bool: ...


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
        if not url.startswith(UPLOAD_PREFIX):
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
        if not url.startswith(UPLOAD_PREFIX):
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

    async def upload_image(self, image: SlackImage) -> None:
        await self._api.upload_image(image)


def with_rich_text(api: SlackApi) -> SlackApi:
    """Posts every message as rich text, as Slack's own composer does: a message with only text
    gets that text's rich text blocks (a Markdown table among them as a table block), keeping the
    text as its fallback. Should Slack refuse the blocks, a table is posted as monospace columns
    instead, and should it refuse those too, a message of words alone is posted as its text; a
    message with buttons is never posted without them."""
    return _RichText(api)
