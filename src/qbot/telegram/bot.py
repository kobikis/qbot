"""qbot's Telegram bot (ported from software-factory's packages/telegram `telegram-bot.ts`): a
Surface on long polling. In the paired Owner's private chat a message is a Task (or a chat
command the app answers itself); its "working on it" message is edited as it works, and its
answer comes back there. So do Proposals waiting in the Inbox, with Approve and Reject, and Skill
offers under an answer. Anyone else, and any group, gets a neutral refusal and starts nothing.

The bot holds no rules of its own beyond who may talk to it: commands are `qbot.chat_commands`,
to-dos `qbot.todos`, lists `qbot.lists.chat`, decisions `qbot.inbox.store.decide` with
`TaskService.after_decision`, Save as skill and offers `qbot.skills.proposals`.

It runs on the app's event loop; database work runs in worker threads. What it must remember
across a restart (which of its messages is about which Task, which Tasks still need an answer,
what it posted with buttons) is in the database (`qbot.telegram.store`)."""

import asyncio
import base64
import logging
import re
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Concatenate

from fastapi import HTTPException

from qbot.charts import picture
from qbot.charts.store import Chart
from qbot.chat_commands import ChatCommandRefused, run_chat_command
from qbot.conversations import store as conversations
from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.hearing.hearing import CantHear, Ears
from qbot.inbox import store as inbox
from qbot.lists import chat as list_chat
from qbot.lists import store as lists
from qbot.lists.items import (
    ListRefused,
    PlainItem,
    ShowList,
    Toggle,
    list_lines,
    parse_list_command,
)
from qbot.questions.answers import answer_message
from qbot.skills import proposals as skills
from qbot.skills.drafts import parse_save_as_skill
from qbot.surfaces import actions, videos
from qbot.surfaces.words import (
    FILES_ONLY,
    LISTENING,
    STATUS_EDIT_EVERY,
    audio_only,
    heard_words,
    parse_chat_note,
    spoken_message,
    status_line,
)
from qbot.tasks.files import SentFile, message_files
from qbot.tasks.service import QUEUED, TaskService, TaskView, UnknownConversation
from qbot.telegram import store, words
from qbot.telegram.api import (
    DOWNLOAD_MAX_BYTES,
    BotClient,
    Keyboard,
    TelegramUnreachable,
    without_tokens,
)
from qbot.todos import store as todos
from qbot.todos.words import is_todo_list

log = logging.getLogger("qbot.telegram")

# How long the bot waits after an album's last part for the next one.
ALBUM_WAIT = 1.5
# How long the bot waits before sending a message again when Telegram couldn't be reached.
RETRY_DELAY = 2.0

_PAIR = re.compile(r"/pair(?:@\w+)?(?:\s+(.*))?", re.I | re.S)
_NEW = re.compile(r"\s*(?:/new(?:@\w+)?(?:\s+(.*))?|new\s*)", re.I | re.S)
_COMMAND = re.compile(r"/([A-Za-z]\w*)(?:@\w+)?")


def as_words(text: str) -> str:
    """`/todos@qbot_bot`, as Telegram sends a command picked from the menu, read as `todos`."""
    match = _COMMAND.match(text)
    return text if match is None else match[1] + text[match.end() :]


def place(chat_id: int) -> str:
    """Where a Schedule asked for in this chat answers (`schedules.thread`)."""
    return f"telegram:{chat_id}"


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}  # pyright: ignore[reportUnknownVariableType]


def _list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []  # pyright: ignore[reportUnknownVariableType]


def _sender_label(user: dict[str, Any]) -> str:
    name = user.get("username")
    ok = isinstance(name, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", name)
    return f"Telegram user {_int(user.get('id'))}" + (f" (@{name})" if ok else "")


class SentFileRef:
    """A file on the Owner's message, with the name and type qbot gets it by."""

    def __init__(
        self, ref: dict[str, Any], name: str, mime_type: str, *, recorded: bool = False
    ) -> None:
        self.file_id = str(ref.get("file_id", ""))
        size = _int(ref.get("file_size"))
        self.size = size or 0
        file_name = ref.get("file_name")
        self.name = file_name if isinstance(file_name, str) and file_name else name
        mime = ref.get("mime_type")
        self.mime_type = mime if isinstance(mime, str) and mime else mime_type
        # A voice message its sender recorded, not one they passed on: its words are theirs.
        self.recorded = recorded


def sent_file(message: dict[str, Any]) -> SentFileRef | None:
    """The file on a message, if any: a photo's largest size, a document, audio, a video or a
    voice message (Telegram sends one per message)."""
    photos = _list(message.get("photo"))
    if photos:
        return SentFileRef(_dict(photos[-1]), "photo.jpg", "image/jpeg")
    for field, name, mime in (
        ("document", "document", "application/octet-stream"),
        ("audio", "audio.mp3", "audio/mpeg"),
        ("video", "video.mp4", "video/mp4"),
        ("voice", "voice.ogg", "audio/ogg"),
    ):
        if isinstance(message.get(field), dict):
            recorded = field == "voice" and not any(key.startswith("forward_") for key in message)
            return SentFileRef(_dict(message.get(field)), name, mime, recorded=recorded)
    return None


class TelegramBot:
    def __init__(
        self,
        *,
        client: BotClient,
        database: Database,
        clock: Clock,
        tasks: TaskService,
        data_dir: Path,
        owner: Callable[[], int | None],
        pair: Callable[[str, int], Awaitable[bool]],
        origin: str,
        hearing: Ears,
        album_wait: float = ALBUM_WAIT,
        retry_delay: float = RETRY_DELAY,
    ) -> None:
        self._client = client
        self._database = database
        self._clock = clock
        self._tasks = tasks
        self._data_dir = data_dir
        self._owner = owner
        self._pair = pair
        # Where the web UI is (`Settings.origin`), for a link to a page of it.
        self._origin = origin
        self._hearing = hearing
        self._album_wait = album_wait
        self._retry_delay = retry_delay
        self._stopped = False
        self._jobs: set[asyncio.Task[Any]] = set()
        self._following: set[str] = set()
        # Each followed Task's status message as last edited: its words, status, and when.
        self._shown: dict[str, tuple[str, str, datetime]] = {}
        self._albums: dict[str, tuple[list[dict[str, Any]], asyncio.TimerHandle]] = {}
        self._sweeping = asyncio.Lock()

    # --- Plumbing ---

    def _in_db[**P, T](
        self,
        work: Callable[Concatenate[sqlite3.Connection, P], T],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        with self._database.connect() as db:
            return work(db, *args, **kwargs)

    async def _db[**P, T](
        self,
        work: Callable[Concatenate[sqlite3.Connection, P], T],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        """Database work in a worker thread (`work(db, *args)`), so a write waiting on SQLite's
        lock never holds up the event loop."""
        return await asyncio.to_thread(self._in_db, work, *args, **kwargs)

    def _spawn(self, work: Awaitable[Any]) -> None:
        async def run() -> None:
            try:
                await work
            except Exception:
                log.exception("The Telegram bot's work failed")

        job = asyncio.get_running_loop().create_task(run())
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    async def send(
        self,
        chat_id: int,
        text: str,
        what: str,
        keyboard: Keyboard | None = None,
        *,
        preview: str | None = None,
    ) -> int | None:
        """Sends a message; `what` names it in the log (never its text). When Telegram can't be
        reached it tries once more, a moment later: a message that timed out may have arrived
        after all, so the Owner may rarely see it twice, which beats never seeing the answer."""
        for attempt in (1, 2):
            if self._stopped:
                return None
            try:
                sent = await self._client.send_message(chat_id, text, keyboard, preview=preview)
            except TelegramUnreachable as unreachable:
                if attempt == 2:
                    log.warning(
                        "The Telegram bot couldn't send %s, after trying twice: %s",
                        what,
                        unreachable,
                    )
                    return None
                await asyncio.sleep(self._retry_delay)
                continue
            if sent.get("ok"):
                return _int(_dict(sent.get("result")).get("message_id"))
            log.warning(
                "Telegram didn't take %s (%s): %s",
                what,
                sent.get("error_code"),
                without_tokens(str(sent.get("description") or "no reason given")),
            )
            return None
        return None

    async def edit(
        self, chat_id: int, message_id: int, text: str, keyboard: Keyboard | None = None
    ) -> None:
        if self._stopped:
            return
        try:
            edited = await self._client.edit_message_text(chat_id, message_id, text, keyboard)
        except TelegramUnreachable as unreachable:
            log.warning("Telegram didn't update a message: %s", unreachable)
            return
        description = str(edited.get("description") or "")
        if not edited.get("ok") and "not modified" not in description:
            log.warning(
                "Telegram didn't update a message (%s): %s",
                edited.get("error_code"),
                without_tokens(description),
            )

    # --- Updates ---

    async def handle(self, update: dict[str, Any]) -> None:
        if isinstance(update.get("message"), dict):
            await self._message(_dict(update["message"]))
        elif isinstance(update.get("callback_query"), dict):
            await self._press(_dict(update["callback_query"]))

    async def _message(self, message: dict[str, Any]) -> None:
        sender = _dict(message.get("from"))
        chat = _dict(message.get("chat"))
        user_id, chat_id = _int(sender.get("id")), _int(chat.get("id"))
        if user_id is None or chat_id is None or sender.get("is_bot") is True:
            return
        if chat.get("type") != "private":
            await self.send(chat_id, words.GROUPS, "the refusal to a group")
            log.warning("Telegram group %s wrote to the bot: refused.", chat_id)
            return
        said = message.get("text") or message.get("caption")
        text = said.strip() if isinstance(said, str) else ""
        pairing = _PAIR.fullmatch(text)
        if pairing is not None:
            code = (pairing[1] or "").strip()[:64]
            if code and await self._pair(code, user_id):
                await self.send(chat_id, words.PAIRED, "the pairing confirmation")
                return
            await self.send(chat_id, words.PAIR_REFUSED, "the pairing refusal")
            if user_id != self._owner():
                log.warning("%s tried a pairing code: refused.", _sender_label(sender))
            return
        owner = self._owner()
        if owner is None:
            await self.send(chat_id, words.NOT_PAIRED, "the not-paired reply")
            return
        if user_id != owner:
            await self.send(chat_id, words.OWNER_ONLY, "the owner-only refusal")
            log.warning("%s wrote to the bot: refused.", _sender_label(sender))
            return
        album = message.get("media_group_id")
        if isinstance(album, str):
            self._gather(album, message)
            return
        await self._owner_message(chat_id, text, [message])

    def _gather(self, album: str, message: dict[str, Any]) -> None:
        """Holds an album's part until the album seems whole: Telegram sends each file of one
        message as its own update, sharing a `media_group_id`, the caption on one of them."""
        no_parts: list[dict[str, Any]] = []
        parts, timer = self._albums.get(album, (no_parts, None))
        if timer is not None:
            timer.cancel()
        parts.append(message)
        handle = asyncio.get_running_loop().call_later(self._album_wait, self._album_done, album)
        self._albums[album] = (parts, handle)

    def _album_done(self, album: str) -> None:
        found = self._albums.pop(album, None)
        if found is None:
            return
        parts, timer = found
        timer.cancel()
        captions = [p.get("text") or p.get("caption") for p in parts]
        text = next((c.strip() for c in captions if isinstance(c, str) and c.strip()), "")
        chat_id = _int(_dict(parts[0].get("chat")).get("id"))
        if chat_id is not None:
            self._spawn(self._owner_message(chat_id, text, parts))

    async def _owner_message(self, chat_id: int, said: str, parts: list[dict[str, Any]]) -> None:
        """The Owner's message, alone or an album gathered into one: its words, its files."""
        files = [found for part in parts if (found := sent_file(part)) is not None]
        reply_to = next(
            (
                _int(_dict(part.get("reply_to_message")).get("message_id"))
                for part in parts
                if isinstance(part.get("reply_to_message"), dict)
            ),
            None,
        )
        if not said and not files:
            await self.send(chat_id, words.TEXT_ONLY, "the text-only reply")
            return
        fresh = _NEW.fullmatch(said)
        text = said if fresh is None else (fresh[1] or "").strip()
        if fresh is not None:
            await self._db(lambda db: store.set_fresh(db, chat_id, True))
            if not text and not files:
                await self.send(chat_id, words.NEW_CONVERSATION, "the new-conversation reply")
                return
        text = as_words(text)
        if text.strip().lower() in ("start", "help"):
            await self.send(chat_id, words.HELP, "the help reply")
            return
        note = parse_chat_note(text, "Telegram", self._clock())
        if note is not None:
            await self._save_note(chat_id, note, files)
            return
        recorded = any(f.recorded for f in files)
        cant = None if recorded else audio_only(text, [f.mime_type for f in files])
        if cant is not None:
            await self.send(chat_id, cant, "the can't-listen reply")
            return
        if await self._commands(chat_id, text, reply_to):
            return
        if said.startswith("/"):
            await self.send(chat_id, words.HELP, "the help reply")
            return
        if recorded:
            heard = await self._listen(chat_id, [f for f in files if f.recorded])
            if heard is None:
                return
            text = spoken_message(text, heard)
            files = [f for f in files if not f.recorded]
        await self._ask(chat_id, text or FILES_ONLY, files, reply_to)

    async def _listen(self, chat_id: int, recordings: list[SentFileRef]) -> list[str] | None:
        """What the Owner's voice messages say (`qbot.hearing`, qbot#96), shown in the chat: they
        are the question, never a command, since a word heard wrong mustn't change anything by
        itself. None when one can't be heard, which is said instead."""
        message_id = await self.send(chat_id, LISTENING, '"listening"')

        async def say(text: str) -> None:
            if message_id is None:
                await self.send(chat_id, text, "what qbot heard")
            else:
                await self.edit(chat_id, message_id, text)

        heard: list[str] = []
        for recording in recordings:
            data = await self._download(recording)
            if isinstance(data, str):
                await say(data)
                return None
            try:
                heard.append((await self._hearing.hear(data)).text)
            except CantHear as why:
                await say(str(why))
                return None
        await say(heard_words("\n\n".join(heard)))
        return heard

    async def _commands(self, chat_id: int, text: str, reply_to: int | None) -> bool:
        """Answers the words when they are a chat command, with buttons where it has them."""
        if parse_save_as_skill(text) is not None:
            await self._save_as_skill(chat_id, text, reply_to)
            return True
        now = self._clock()
        if is_todo_list(text):
            listing = await self._db(lambda db: todos.listing(db, now).open)
            shown, keyboard = words.todos(listing)
            await self.send(chat_id, shown, "the list of to-dos", keyboard)
            return True
        listed = await self._db(lambda db: list_chat.reply(db, now, text))
        if listed is not None:
            await self._list_reply(chat_id, text, listed)
            return True
        try:
            command = await asyncio.to_thread(
                run_chat_command, self._database, self._clock, text, "telegram", place(chat_id)
            )
        except ChatCommandRefused as refused:
            await self.send(chat_id, str(refused), "why a command couldn't be done")
            return True
        if command is None:
            return False
        await self.send(chat_id, command.text, "a command's reply")
        return True

    async def _list_reply(self, chat_id: int, text: str, reply: list_chat.ListReply) -> None:
        if reply.confirm_delete is not None:
            keyboard = words.delete_buttons(reply.confirm_delete.list_id, list_chat.DELETE_BUTTONS)
            await self.send(chat_id, reply.text, "a list's delete question", keyboard)
            return
        shown = reply.shown
        whole = (
            shown is not None
            and isinstance(parse_list_command(text), ShowList)
            and reply.text == "\n".join(list_lines(shown.title, shown.items or ()))
        )
        if whole and shown is not None:
            listed, keyboard = words.shown_list(shown)
            await self.send(chat_id, listed, "a list", keyboard)
            return
        await self.send(chat_id, reply.text, "a reply about a list")

    async def _save_note(
        self, chat_id: int, note: tuple[str, str], files: list[SentFileRef]
    ) -> None:
        """`note …` saves a Note with the message's files, and starts no Task. A file that
        can't be read stops the whole message."""
        read: list[tuple[str, str, bytes]] = []
        for file in files:
            got = await self._download(file)
            if isinstance(got, str):
                await self.send(chat_id, got, "why a file couldn't be read")
                return
            read.append((file.name, file.mime_type, got))
        reply = await actions.save_note(self._database, self._data_dir, self._clock, note, read)
        await self.send(chat_id, reply, "how a note was saved")

    async def _download(self, file: SentFileRef) -> bytes | str:
        """A file's bytes, or what to tell the Owner instead."""
        if file.size > DOWNLOAD_MAX_BYTES:
            return words.FILE_TOO_BIG
        try:
            found = await self._client.get_file(file.file_id)
        except TelegramUnreachable as unreachable:
            return f"Couldn't read {file.name} from Telegram: {unreachable}"
        if not found.get("ok"):
            description = str(found.get("description") or "no reason given")
            if "too big" in description.lower():
                return words.FILE_TOO_BIG
            return f"Couldn't read {file.name} from Telegram: {without_tokens(description)}"
        result = _dict(found.get("result"))
        if (_int(result.get("file_size")) or 0) > DOWNLOAD_MAX_BYTES:
            return words.FILE_TOO_BIG
        path = result.get("file_path")
        if not isinstance(path, str):
            return f"Couldn't read {file.name} from Telegram: it gave no file to download."
        try:
            return await self._client.download(path)
        except Exception as error:
            return f"Couldn't read {file.name} from Telegram: {without_tokens(str(error))}"

    async def _ask(
        self, chat_id: int, text: str, files: list[SentFileRef], reply_to: int | None
    ) -> None:
        """Starts a Task: in the Conversation of the bot's message it replies to; else, unless
        `/new` came before it, in the last one asked here within 30 minutes; else a new one. When
        that Conversation's Task waits on a Question, a message with no files answers it."""
        sent: list[SentFile] = []
        for file in files:
            got = await self._download(file)
            if isinstance(got, str):
                await self.send(chat_id, got, "why a file couldn't be read")
                return
            sent.append(
                SentFile(
                    name=file.name, mimeType=file.mime_type, data=base64.b64encode(got).decode()
                )
            )
        try:
            checked = message_files(sent)
        except HTTPException as refused:
            await self.send(
                chat_id, words.couldnt_ask(str(refused.detail)), "why files couldn't go"
            )
            return
        now = self._clock()

        def conversation(db: sqlite3.Connection) -> str | None:
            replied = None if reply_to is None else store.task_of_message(db, chat_id, reply_to)
            fresh = store.fresh(db, chat_id)
            store.set_fresh(db, chat_id, False)
            if replied is not None:
                return conversations.of_task(db, replied)
            return None if fresh else store.continued(db, chat_id, now)

        conversation_id = await self._db(conversation)
        if not checked and await self._answer(chat_id, conversation_id, text, reply_to):
            return

        def followed(db: sqlite3.Connection, task_id: str) -> None:
            store.add_task(db, task_id, chat_id, "asked", now)

        try:
            view = await self._tasks.start(
                text, checked, conversation_id=conversation_id, then=followed
            )
        except UnknownConversation:
            view = await self._tasks.start(text, checked, then=followed)
        await self._status_message(chat_id, view)

    async def _answer(
        self, chat_id: int, conversation_id: str | None, text: str, reply_to: int | None
    ) -> bool:
        """The message as the answer to the Question its Conversation waits on: the one it
        replies to, else the oldest. False when none waits."""

        def replied(db: sqlite3.Connection) -> str | None:
            posted = store.posted(db, "proposal").items()
            return next(
                (
                    ref
                    for ref, (chat, message, _) in posted
                    if (chat, message) == (chat_id, reply_to)
                ),
                None,
            )

        question_id = None if reply_to is None else await self._db(replied)
        try:
            answered = await answer_message(
                self._database,
                self._tasks,
                self._clock,
                conversation_id,
                text,
                question_id=question_id,
            )
        except inbox.DecisionRefused as refused:
            await self.send(chat_id, str(refused), "why an answer couldn't be taken")
            return True
        if answered is None:
            return False
        self._spawn(self.sweep())  # The question's message says how it was answered.
        self.follow(answered.task_id)
        return True

    async def _status_message(self, chat_id: int, view: TaskView) -> None:
        """The Task's "working on it" message (or "Queued: …"), then followed until it ends."""
        said = QUEUED if view.status == "queued" and view.notice == QUEUED else words.WORKING
        message_id = await self.send(chat_id, said, '"working on it"')
        if message_id is not None:
            await self._db(lambda db: store.set_status_message(db, view.id, chat_id, message_id))
            self._shown[view.id] = (said, view.status, self._clock())
        self.follow(view.id)

    async def _save_as_skill(self, chat_id: int, text: str, reply_to: int | None) -> None:
        """`save as skill [name]`: a Task drafts a Skill from the answer replied to, or else the
        latest one here; the draft then waits for the Owner's approval."""
        parsed = parse_save_as_skill(text)
        if parsed is not None and parsed.error is not None:
            await self.send(chat_id, words.save_refused(parsed.error), "why it couldn't be saved")
            return

        def source(db: sqlite3.Connection) -> str | None:
            replied = None if reply_to is None else store.task_of_message(db, chat_id, reply_to)
            return replied if replied is not None else store.latest_answered(db, chat_id)

        task_id = await self._db(source)
        if task_id is None:
            await self.send(chat_id, words.NO_ANSWER_TO_SAVE, "that there's nothing to save")
            return
        try:
            draft = await skills.save_as_skill(
                self._database, self._tasks, task_id=task_id, name=parsed.name if parsed else None
            )
        except skills.SaveRefused as refused:
            await self.send(chat_id, words.save_refused(str(refused)), "why it couldn't be saved")
            return
        await self._started_draft(chat_id, draft)

    async def _started_draft(self, chat_id: int, draft: TaskView) -> None:
        now = self._clock()
        await self._db(lambda db: store.add_task(db, draft.id, chat_id, "draft", now))
        await self._status_message(chat_id, draft)

    # --- Buttons ---

    async def _press(self, press: dict[str, Any]) -> None:
        query_id = press.get("id")
        if not isinstance(query_id, str):
            return
        sender = _dict(press.get("from"))
        data = press.get("data")
        data = data if isinstance(data, str) else ""
        message = _dict(press.get("message"))
        chat_id = _int(_dict(message.get("chat")).get("id"))
        message_id = _int(message.get("message_id"))

        async def answer(text: str) -> None:
            try:
                await self._client.answer_callback_query(query_id, text)
            except TelegramUnreachable as unreachable:
                log.warning("Telegram didn't take a button's answer: %s", unreachable)

        async def edit(text: str, keyboard: Keyboard | None = None) -> None:
            if chat_id is not None and message_id is not None:
                await self.edit(chat_id, message_id, text, keyboard)

        owner = self._owner()
        if owner is None or _int(sender.get("id")) != owner:
            await answer(words.OWNER_ONLY_BUTTON)
            log.warning("%s pressed a button: refused.", _sender_label(sender))
            return
        now = self._clock()
        if (decision := words.proposal_press(data)) is not None:
            await self._decide(decision, answer, edit)
        elif (editing := words.edit_press(data)) is not None:
            await answer(words.EDIT_ANSWER)
            if chat_id is not None:
                link = words.edit_link(f"{self._origin}{inbox.inbox_path(editing)}")
                await self.send(chat_id, link, "a Proposal's Edit… link")
        elif (change := words.todo_press(data)) is not None:
            what, todo_id = change
            try:
                todo = await self._db(lambda db: todos.change(db, now, todo_id, what))  # pyright: ignore[reportArgumentType]
                await answer(words.todo_changed(todo))
            except todos.NoSuchTodo:
                await answer(todos.NO_SUCH_TODO)
            except todos.TodoRefused as refused:
                await answer(str(refused))
        elif (item_id := words.tick_press(data)) is not None:
            await self._tick(item_id, answer, edit)
        elif (deleting := words.delete_press(data)) is not None:
            await self._delete_list(deleting, answer, edit)
        elif (offered := words.offer_press(data)) is not None:
            accept, offer_id = offered
            try:
                decided = await skills.decide_offer(
                    self._database, self._tasks, now, offer_id, accept=accept
                )
            except skills.OfferRefused as refused:
                await answer(str(refused))
                return
            await answer(decided.offer.line)
            await edit(decided.offer.line)
            await self._db(lambda db: store.settle(db, "offer", offer_id))
            if decided.task is not None:
                await self._started_draft(owner, decided.task)
        else:
            await answer(words.NOT_OURS)

    async def _decide(
        self,
        press: words.ProposalPress,
        answer: Callable[[str], Awaitable[None]],
        edit: Callable[[str], Awaitable[None]],
    ) -> None:
        proposal_id = press.proposal_id
        stamp = timestamp(self._clock())
        try:
            view = await self._db(
                lambda db: inbox.decide(
                    db,
                    proposal_id,
                    approve=press.approve,
                    now=stamp,
                    choice=press.choice,
                    text=None
                    if press.answer is None
                    else inbox.suggested(db, proposal_id, press.answer),
                )
            )
        except LookupError:
            await answer(inbox.NO_SUCH_PROPOSAL)
            return
        except (inbox.AlreadyDecided, inbox.DecisionRefused) as refused:
            await answer(str(refused))
            return
        if view.taskId is not None:
            await self._tasks.after_decision(view.taskId)
        await answer(words.pressed(view))
        await edit(words.proposal_decided(view))
        await self._db(lambda db: store.settle(db, "proposal", proposal_id))
        if view.taskId is not None:
            self.follow(view.taskId)

    async def _tick(
        self,
        item_id: str,
        answer: Callable[[str], Awaitable[None]],
        edit: Callable[[str, Keyboard | None], Awaitable[None]],
    ) -> None:
        now = self._clock()

        def toggle(db: sqlite3.Connection):
            list_id = store.list_of_item(db, item_id)
            if list_id is None:
                raise ListRefused(lists.GONE)
            return lists.change(db, now, list_id, Toggle(item_id))

        try:
            after = await self._db(toggle)
        except ListRefused as refused:
            await answer(refused.words)
            return
        item = next((i for i in after.items or () if i.id == item_id), None)
        if isinstance(item, PlainItem):
            await answer(f"{'Ticked' if item.done else 'Unticked'} {item.text}.")
        else:
            await answer("Done.")
        shown, keyboard = words.shown_list(after)
        await edit(shown, keyboard)

    async def _delete_list(
        self,
        deleting: tuple[bool, str],
        answer: Callable[[str], Awaitable[None]],
        edit: Callable[[str], Awaitable[None]],
    ) -> None:
        remove, list_id = deleting

        def decide(db: sqlite3.Connection) -> str:
            if remove:
                return list_chat.delete_list(db, list_id)
            return list_chat.kept_words(lists.get(db, list_id).title)

        try:
            said = await self._db(decide)
        except ListRefused:
            said = "That list is gone already."
        await answer(said)
        await edit(said)

    # --- Following Tasks ---

    def follow(self, task_id: str) -> None:
        """Follows a Telegram Task until it ends or waits for the Owner: its status message
        edited as it works, then its answer sent."""
        if self._stopped or task_id in self._following:
            return
        self._following.add(task_id)
        self._spawn(self._follow(task_id))

    async def _follow(self, task_id: str) -> None:
        try:
            async for view in self._tasks.watch(task_id):
                await self._progress(view)
        finally:
            self._following.discard(task_id)

    async def _progress(self, view: TaskView) -> None:
        followed = await self._db(lambda db: store.task(db, view.id))
        if followed is None:
            return
        if view.status in ("done", "failed"):
            await self._finish(followed, view)
            return
        if view.status == "waiting":
            self._spawn(self.sweep())
        if followed.status_message is None or followed.kind == "schedule":
            return
        now = self._clock()
        said = (
            QUEUED if view.status == "queued" and view.notice == QUEUED else status_line(view, now)
        )
        last_said, last_status, last_at = self._shown.get(
            view.id, ("", "", datetime.min.replace(tzinfo=now.tzinfo))
        )
        if said == last_said or (view.status == last_status and now - last_at < STATUS_EDIT_EVERY):
            return
        self._shown[view.id] = (said, view.status, now)
        await self.edit(followed.chat_id, followed.status_message, said)

    async def _finish(self, followed: store.TelegramTask, view: TaskView) -> None:
        now = self._clock()
        self._shown.pop(view.id, None)
        if followed.status_message is not None and followed.kind != "schedule":
            await self.edit(followed.chat_id, followed.status_message, status_line(view, now))
        message_id = await self.send(followed.chat_id, words.task_ended(view), "qbot's answer")
        await self._send_charts(followed.chat_id, view.charts)
        for video in videos.video_ids(view.answer or ""):
            # The one link Telegram previews: its address rebuilt by qbot from the video's id.
            url = videos.video_url(video)
            await self.send(followed.chat_id, url, "a video's link", preview=url)

        def answered(db: sqlite3.Connection) -> None:
            if message_id is not None:
                store.add_message(db, followed.chat_id, message_id, view.id)
            store.mark_answered(db, view.id, now)

        await self._db(answered)
        self._spawn(self.sweep())

    async def _send_charts(self, chat_id: int, charts: list[Chart]) -> None:
        """Each chart the Task drew, as a photo right after its answer (qbot#86). One Telegram
        doesn't take is logged; the answer has gone either way."""
        for chart in charts:
            if self._stopped:
                return
            try:
                png = await asyncio.to_thread(picture.png, chart)
                sent = await self._client.send_photo(chat_id, png, chart.title)
            except TelegramUnreachable as unreachable:
                log.warning("The Telegram bot couldn't send a chart: %s", unreachable)
                return
            except Exception:
                log.exception("Couldn't draw or send a chart for Telegram")
                return
            if not sent.get("ok"):
                log.warning(
                    "Telegram didn't take a chart (%s): %s",
                    sent.get("error_code"),
                    without_tokens(str(sent.get("description") or "no reason given")),
                )
                return

    # --- What waits for the Owner ---

    async def sweep(self) -> None:
        """Sends what Telegram hasn't shown yet: runs of Schedules made here, Proposals waiting
        in the Inbox and Skill offers under answers given here, each with its buttons; takes the
        buttons off what was decided elsewhere; follows Tasks still to be answered. Safe to call
        any time: the timer calls it each tick."""
        if self._stopped:
            return
        async with self._sweeping:
            owner = self._owner()
            if owner is None:
                return
            now = self._clock()
            for run in await self._db(store.new_schedule_runs, place(owner), now):
                await self._db(store.add_task, run.task_id, owner, "schedule", now)
                said = words.schedule_run_started(run.schedule, run.text, run.late)
                message_id = await self.send(owner, said, "a schedule's run")
                if message_id is not None:
                    await self._db(store.add_message, owner, message_id, run.task_id)
            for followed in await self._db(store.unanswered):
                self.follow(followed.task_id)
            await self._post_proposals(owner)
            await self._post_offers(owner)

    async def _post_proposals(self, owner: int) -> None:
        def read(db: sqlite3.Connection):
            posted = store.posted(db, "proposal")
            waiting = [p for p in inbox.listing(db) if p.status == "waiting" and p.id not in posted]
            settled = {ref: inbox.get(db, ref) for ref, (_, _, done) in posted.items() if not done}
            return posted, waiting, settled, store.continued(db, owner, now)

        now = self._clock()
        posted, waiting, unsettled, continued = await self._db(read)
        for proposal in waiting:
            if proposal.question is not None:
                here = continued is not None and proposal.conversationId == continued
                said, keyboard = words.question(proposal, here=here)
            else:
                said, keyboard = words.proposal(proposal)
            message_id = await self.send(owner, said, "a Proposal to decide", keyboard)
            await self._db(store.add_post, "proposal", proposal.id, owner, message_id)
            if proposal.question is not None and message_id is not None and proposal.taskId:
                # A reply to it is the answer, wherever its Task was asked.
                await self._db(store.add_message, owner, message_id, proposal.taskId)
        for ref, view in unsettled.items():
            if view is not None and view.status == "waiting":
                continue
            chat_id, message_id, _ = posted[ref]
            if view is not None and message_id is not None:
                await self.edit(chat_id, message_id, words.proposal_decided(view))
            await self._db(store.settle, "proposal", ref)

    async def _post_offers(self, owner: int) -> None:
        def read(db: sqlite3.Connection):
            posted = store.posted(db, "offer")
            waiting = [
                view
                for offer_id in store.waiting_offers_under_telegram(db)
                if offer_id not in posted and (view := skills.offer_view(db, offer_id)) is not None
            ]
            unsettled = {
                ref: skills.offer_view(db, ref) for ref, (_, _, done) in posted.items() if not done
            }
            return posted, waiting, unsettled

        posted, waiting, unsettled = await self._db(read)
        for offer in waiting:
            said, keyboard = words.offer(offer)
            message_id = await self.send(owner, said, "a Skill offer", keyboard)
            await self._db(store.add_post, "offer", offer.id, owner, message_id)
        for ref, view in unsettled.items():
            if view is not None and view.status == "waiting":
                continue
            chat_id, message_id, _ = posted[ref]
            if view is not None and message_id is not None:
                await self.edit(chat_id, message_id, view.line)
            await self._db(store.settle, "offer", ref)

    async def stop(self) -> None:
        """Stops writing to Telegram. An album still arriving is handled as it stands first."""
        for album in list(self._albums):
            self._album_done(album)
        pending = list(self._jobs)
        self._stopped = True
        for job in pending:
            job.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
