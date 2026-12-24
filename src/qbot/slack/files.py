"""The files on a Slack message (qbot#100): what Slack says of each, and its bytes.

Called only for a message known to be the Owner's. What Slack says is not trusted: a name is made
plain, a size is only a reason to refuse early (the bytes are counted as they come), and a file
kept outside Slack is refused, since its address is anyone's.
"""

import re
from dataclasses import dataclass
from typing import Any, cast

from qbot.notes.files import MAX_BYTES, plain_name
from qbot.slack.api import SlackApi, SlackApiError
from qbot.tasks.files import MAX_FILES, TOO_LARGE, TOO_MANY

NO_SCOPE_HERE = (
    "I can't read files on Slack yet: qbot's app lacks the files:read scope. qbot's Settings → "
    "Slack says how to add it."
)
FILES_NEED_SCOPE = (
    "Slack refused a file you sent: qbot's app lacks the files:read scope. In the app's "
    "settings, under OAuth & Permissions, add files:read to the Bot Token Scopes and reinstall "
    "the app. Then send the file again."
)


_TYPE = re.compile(r"[a-z]+/[A-Za-z0-9.+-]{1,100}")
_WORD = re.compile(r"[a-z0-9_]{1,60}")


class FileRefused(Exception):
    """Why a message's files can't be read, in the Owner's words. `code` is Slack's error, if it
    was Slack that refused."""

    def __init__(self, words: str, code: str | None = None) -> None:
        super().__init__(words)
        self.code = code


@dataclass(frozen=True)
class SlackFile:
    """A file on a message, as Slack describes it."""

    id: str
    name: str
    mime_type: str
    size: int
    url: str | None
    # Kept outside Slack (Google Drive, say): `url` is not Slack's.
    external: bool
    # Slack's own word for a kind of file: a clip recorded in Slack is `slack_audio`.
    subtype: str
    # Whose file it is, as Slack's user id.
    user: str

    def recorded_by(self, owner: str | None) -> bool:
        """Whether it is a clip the Owner recorded in Slack. Slack marks an uploaded audio file
        otherwise, and anyone else's voice isn't the Owner's words."""
        return self.subtype == "slack_audio" and self.user != "" and self.user == owner


def on_event(event: dict[str, Any]) -> list[dict[str, Any]]:
    """The files on a `message` or `app_mention` event, as Slack sent them. A message Slack calls
    a file's, but with none on it, has one that can't be read: it is answered, never dropped."""
    sent = event.get("files")
    entries = cast(list[Any], sent) if isinstance(sent, list) else []
    files = [cast(dict[str, Any], entry) for entry in entries if isinstance(entry, dict)]
    return files or ([{}] if event.get("subtype") == "file_share" else [])


def _described(raw: dict[str, Any]) -> SlackFile:
    def text(key: str) -> str:
        value = raw.get(key)
        return value if isinstance(value, str) else ""

    size = raw.get("size")
    return SlackFile(
        id=text("id"),
        name=plain_name(text("name")) or plain_name(text("title")) or "your file",
        mime_type=text("mimetype") if _TYPE.fullmatch(text("mimetype")) else "",
        size=size if isinstance(size, int) and not isinstance(size, bool) else 0,
        url=text("url_private") or None,
        external=raw.get("is_external") is True or text("mode") == "external",
        subtype=text("subtype") if _WORD.fullmatch(text("subtype")) else "",
        user=text("user"),
    )


async def described(api: SlackApi, sent: list[dict[str, Any]]) -> list[SlackFile]:
    """What the message's files are, before any is downloaded. Raises `FileRefused` when they
    can't all go: too many, too large together, or one that isn't in Slack."""
    if len(sent) > MAX_FILES:
        raise FileRefused(TOO_MANY)
    files: list[SlackFile] = []
    for raw in sent:
        file = _described(raw)
        if file.url is None and not file.external:
            # A Slack Connect file comes with its id alone: Slack is asked for the rest.
            try:
                file = _described(await api.file_info(file.id))
            except SlackApiError as error:
                raise _unread(file, error.code) from None
        if file.external:
            raise FileRefused(
                f"{file.name} is kept outside Slack, so I can't read it. Upload the file itself."
            )
        files.append(file)
    if sum(file.size for file in files) > MAX_BYTES:
        raise FileRefused(TOO_LARGE)
    return files


async def download(api: SlackApi, files: list[SlackFile]) -> list[tuple[SlackFile, bytes]]:
    """The files' bytes, at most 25 MB together. Raises `FileRefused` if any can't be read."""
    read: list[tuple[SlackFile, bytes]] = []
    left = MAX_BYTES
    for file in files:
        try:
            data = await api.download(file.url or "", left)
        except SlackApiError as error:
            if error.code == "too_large":
                raise FileRefused(TOO_LARGE) from None
            raise _unread(file, await _why(api, file, error.code)) from None
        left -= len(data)
        read.append((file, data))
    return read


async def _why(api: SlackApi, file: SlackFile, code: str) -> str:
    """Why a download failed. Slack's file addresses don't say a scope is missing (its docs don't
    say what they answer), but `files.info`, which needs the same one, does."""
    try:
        await api.file_info(file.id)
    except SlackApiError as error:
        if error.code == "missing_scope":
            return error.code
    return code


def _unread(file: SlackFile, code: str) -> FileRefused:
    if code == "missing_scope":
        return FileRefused(NO_SCOPE_HERE, code)
    why = f" ({code})" if _WORD.fullmatch(code) else ""
    return FileRefused(
        f"Couldn't read {file.name} from Slack{why}. Send it again, or add it to a Note in "
        "qbot's Notes.",
        code,
    )
