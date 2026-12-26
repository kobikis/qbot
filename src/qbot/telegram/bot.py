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
what it posted with buttons) is in the database: what every Surface keeps in
`qbot.surfaces.places` and `qbot.surfaces.delivery`, which works out what the Owner is still owed
and when to send it again, and the bot's own in `qbot.telegram.store`."""

import asyncio
import logging
import re
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Concatenate, Literal

from qbot.charts import picture
from qbot.charts.store import Chart
from qbot.conversations import store as conversations
from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.hearing.hearing import Ears
from qbot.inbox import store as inbox
from qbot.lists import chat as list_chat
from qbot.lists import store as lists
from qbot.lists.items import (
    ListRefused,
    PlainItem,
    Toggle,
)
from qbot.skills import proposals as skills
from qbot.skills.drafts import SaveAsSkill
from qbot.surfaces import places, videos
from qbot.surfaces.delivery import (
    AnswerOut,
    Delivery,
    ElsewhereOut,
    OfferOut,
    Outgoing,
    ProposalOut,
    RunOut,
    Unreached,
)
from qbot.surfaces.intake import (
    AnswerRefused,
    CantRead,
    CommandAnswered,
    CommandRefused,
    ConversationGone,
    FileOnMessage,
    FilesNotTaken,
    InConversation,
    Intake,
    ListAnswered,
    NoSuchCommand,
    NoteSaved,
    NotHeard,
    OwnerMessage,
    QuestionAnswered,
    SkillAsked,
    TaskStarted,
    TodosListed,
    files_unused,
)
from qbot.surfaces.words import (
    FILES_UNUSED,
    LISTENING,
    STATUS_EDIT_EVERY,
    status_line,
)
from qbot.tasks.service import QUEUED, TaskService, TaskView
from qbot.telegram import store, words
from qbot.telegram.api import (
    DOWNLOAD_MAX_BYTES,
    BotClient,
    Keyboard,
    TelegramUnreachable,
    without_tokens,
)
from qbot.todos import store as todos

log = logging.getLogger("qbot.telegram")

# How long the bot waits after an album's last part for the next one.
ALBUM_WAIT = 1.5
# How long the bot waits before sending a message again when Telegram couldn't be reached.
RETRY_DELAY = 2.0
# Telegram's errors that say nothing about the message: too many at once, or a bot it doesn't
# take now (its token was refused, or the Owner blocked it).
_NOT_THE_MESSAGE = (401, 403, 429)

_PAIR = re.compile(r"/pair(?:@\w+)?(?:\s+(.*))?", re.I | re.S)
_NEW = re.compile(r"\s*(?:/new(?:@\w+)?(?:\s+(.*))?|new\s*)", re.I | re.S)
_COMMAND = re.compile(r"/([A-Za-z]\w*)(?:@\w+)?")


def as_words(text: str) -> str:
    """`/todos@qbot_bot`, as Telegram sends a command picked from the menu, read as `todos`."""
    match = _COMMAND.match(text)
    return text if match is None else match[1] + text[match.end() :]


def place(chat_id: int) -> str:
    """Where a Schedule asked for in this chat answers (`schedules.thread`)."""
    return places.schedule_thread("telegram", str(chat_id))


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


class TelegramRefusedMessage(Exception):
    """Telegram was reached, and wouldn't take the message."""


class _FromTelegram:
    """One of the Owner's messages (`qbot.surfaces.intake.Sent`)."""

    def __init__(
        self, bot: TelegramBot, chat_id: int, files: list[SentFileRef], reply_to: int | None
    ) -> None:
        self._bot = bot
        self._chat_id = chat_id
        self._files = files
        self._reply_to = reply_to
        self._listening: int | None = None

    async def files(self) -> list[FileOnMessage]:
        def on_message(file: SentFileRef) -> FileOnMessage:
            async def read(_: int) -> bytes:
                return await self._bot.download(file)

            return FileOnMessage(file.name, file.mime_type, read, recorded=file.recorded)

        return [on_message(file) for file in self._files]

    async def listening(self) -> None:
        self._listening = await self._bot.send(self._chat_id, LISTENING, '"listening"')

    async def heard(self, words: str) -> None:
        if self._listening is None:
            await self._bot.send(self._chat_id, words, "what qbot heard")
        else:
            await self._bot.edit(self._chat_id, self._listening, words)

    async def conversation(self) -> InConversation:
        return await self._bot.conversation(self._chat_id, self._reply_to)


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
        self._owner = owner
        self._pair = pair
        # Where the web UI is (`Settings.origin`), for a link to a page of it.
        self._origin = origin
        self._intake = Intake(
            database=database, tasks=tasks, clock=clock, hearing=hearing, data_dir=data_dir
        )
        self._album_wait = album_wait
        self._retry_delay = retry_delay
        self._stopped = False
        self._jobs: set[asyncio.Task[Any]] = set()
        self._following: set[str] = set()
        self._delivery = Delivery(
            database=database,
            tasks=tasks,
            clock=clock,
            surface="telegram",
            send=self._deliver,
            only_place=lambda: None if (chat := owner()) is None else str(chat),
        )
        # Each followed Task's status message as last edited: its words, status, and when.
        self._shown: dict[str, tuple[str, str, datetime]] = {}
        self._albums: dict[str, tuple[list[dict[str, Any]], asyncio.TimerHandle]] = {}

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
        return (await self._try_send(chat_id, text, what, keyboard, preview=preview))[1]

    async def _try_send(
        self,
        chat_id: int,
        text: str,
        what: str,
        keyboard: Keyboard | None = None,
        *,
        preview: str | None = None,
    ) -> tuple[Literal["sent", "refused", "unreachable"], int | None]:
        """`send`, telling a message Telegram won't take from one that may get through later."""
        for attempt in (1, 2):
            if self._stopped:
                break
            try:
                sent = await self._client.send_message(chat_id, text, keyboard, preview=preview)
            except TelegramUnreachable as unreachable:
                if attempt == 2:
                    log.warning(
                        "The Telegram bot couldn't send %s, after trying twice: %s",
                        what,
                        unreachable,
                    )
                    break
                await asyncio.sleep(self._retry_delay)
                continue
            if sent.get("ok"):
                return "sent", _int(_dict(sent.get("result")).get("message_id"))
            code = _int(sent.get("error_code")) or 0
            log.warning(
                "Telegram didn't take %s (%s): %s",
                what,
                code,
                without_tokens(str(sent.get("description") or "no reason given")),
            )
            later = code in _NOT_THE_MESSAGE or code >= 500
            return "unreachable" if later else "refused", None
        return "unreachable", None

    async def edit(
        self, chat_id: int, message_id: int, text: str, keyboard: Keyboard | None = None
    ) -> bool:
        """Rewrites a message. False when Telegram couldn't be reached."""
        if self._stopped:
            return False
        try:
            edited = await self._client.edit_message_text(chat_id, message_id, text, keyboard)
        except TelegramUnreachable as unreachable:
            log.warning("Telegram didn't update a message: %s", unreachable)
            return False
        description = str(edited.get("description") or "")
        if edited.get("ok") or "not modified" in description:
            return True
        code = _int(edited.get("error_code")) or 0
        log.warning("Telegram didn't update a message (%s): %s", code, without_tokens(description))
        return not (code in _NOT_THE_MESSAGE or code >= 500)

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
        typed = said if fresh is None else (fresh[1] or "").strip()
        if fresh is not None:
            await self._db(lambda db: store.set_fresh(db, chat_id, True))
            if not typed and not files:
                await self.send(chat_id, words.NEW_CONVERSATION, "the new-conversation reply")
                return
        text = as_words(typed)
        if text.strip().lower() in ("start", "help"):
            await self.send(chat_id, words.HELP, "the help reply")
            return
        now = self._clock()

        def followed(db: sqlite3.Connection, task_id: str) -> None:
            places.record_task(db, "telegram", task_id, str(chat_id), now)

        message = OwnerMessage(
            text=text,
            surface="telegram",
            # `/new` in the same message wins over what it replies to.
            sent=_FromTelegram(self, chat_id, files, reply_to if fresh is None else None),
            has_files=bool(files),
            start_new_if_gone=True,
            thread=place(chat_id),
            only_a_command=typed.startswith("/"),
            then=followed,
        )
        happened = await self._intake.take(message)
        match happened:
            case NoteSaved(reply):
                await self.send(chat_id, reply, "how a note was saved")
            case SkillAsked(asked):
                await self._save_as_skill(chat_id, asked, reply_to)
            case TodosListed(open_):
                shown, keyboard = words.todos(open_)
                await self.send(chat_id, shown, "the list of to-dos", keyboard)
            case ListAnswered(reply):
                await self._list_reply(chat_id, reply)
            case CommandAnswered(reply):
                await self.send(chat_id, reply, "a command's reply")
                self._spawn(self.sweep())  # The Proposal it opened, if any.
            case CommandRefused(why):
                await self.send(chat_id, why, "why a command couldn't be done")
            case NoSuchCommand():
                await self.send(chat_id, words.HELP, "the help reply")
            case FilesNotTaken(why, kind):
                why = words.couldnt_ask(why) if kind == "unfit" else why
                await self.send(chat_id, why, "why files couldn't go")
            case AnswerRefused(why):
                await self.send(chat_id, why, "why an answer couldn't be taken")
            case QuestionAnswered(task_id):
                self._spawn(self.sweep())  # The question's message says how it was answered.
                self.follow(task_id)
            case TaskStarted(task):
                await self._status_message(chat_id, task)
            case NotHeard():
                pass  # Said where "Listening…" was.
            case ConversationGone(why):  # Never here: a new one is started.
                await self.send(chat_id, why, "that a conversation is gone")
        if files_unused(message, happened):
            await self.send(chat_id, FILES_UNUSED, "that files weren't used")

    async def conversation(self, chat_id: int, reply_to: int | None) -> InConversation:
        """The Conversation a message is in: that of the bot's message it replies to; else, unless
        `/new` came before it, the last one asked here within 30 minutes; else a new one. And the
        Question it replies to, if it replies to one."""
        now = self._clock()

        def find(db: sqlite3.Connection) -> InConversation:
            replied = None if reply_to is None else store.task_of_message(db, chat_id, reply_to)
            fresh = store.fresh(db, chat_id)
            store.set_fresh(db, chat_id, False)
            if replied is not None:
                conversation = conversations.of_task(db, replied)
            else:
                conversation = None if fresh else store.continued(db, chat_id, now)
            question = None if reply_to is None else store.proposal_at(db, chat_id, reply_to)
            return InConversation(conversation, question)

        return await self._db(find)

    async def _list_reply(self, chat_id: int, reply: list_chat.ListReply) -> None:
        if reply.confirm_delete is not None:
            keyboard = words.delete_buttons(reply.confirm_delete.list_id, list_chat.DELETE_BUTTONS)
            await self.send(chat_id, reply.text, "a list's delete question", keyboard)
            return
        if reply.whole and reply.shown is not None:
            listed, keyboard = words.shown_list(reply.shown)
            await self.send(chat_id, listed, "a list", keyboard)
            return
        await self.send(chat_id, reply.text, "a reply about a list")

    async def download(self, file: SentFileRef) -> bytes:
        """A file's bytes. Raises `CantRead` with what to tell the Owner instead."""
        if file.size > DOWNLOAD_MAX_BYTES:
            raise CantRead(words.FILE_TOO_BIG)
        try:
            found = await self._client.get_file(file.file_id)
        except TelegramUnreachable as unreachable:
            raise CantRead(f"Couldn't read {file.name} from Telegram: {unreachable}") from None
        if not found.get("ok"):
            description = str(found.get("description") or "no reason given")
            if "too big" in description.lower():
                raise CantRead(words.FILE_TOO_BIG)
            raise CantRead(
                f"Couldn't read {file.name} from Telegram: {without_tokens(description)}"
            )
        result = _dict(found.get("result"))
        if (_int(result.get("file_size")) or 0) > DOWNLOAD_MAX_BYTES:
            raise CantRead(words.FILE_TOO_BIG)
        path = result.get("file_path")
        if not isinstance(path, str):
            raise CantRead(f"Couldn't read {file.name} from Telegram: it gave no file to download.")
        try:
            return await self._client.download(path)
        except Exception as error:
            raise CantRead(
                f"Couldn't read {file.name} from Telegram: {without_tokens(str(error))}"
            ) from None

    async def _status_message(self, chat_id: int, view: TaskView) -> None:
        """The Task's "working on it" message (or "Queued: …"), then followed until it ends."""
        said = QUEUED if view.status == "queued" and view.notice == QUEUED else words.WORKING
        message_id = await self.send(chat_id, said, '"working on it"')
        if message_id is not None:
            await self._db(lambda db: store.set_status_message(db, view.id, chat_id, message_id))
            self._shown[view.id] = (said, view.status, self._clock())
        self.follow(view.id)

    async def _save_as_skill(self, chat_id: int, asked: SaveAsSkill, reply_to: int | None) -> None:
        """`save as skill [name]`: a Task drafts a Skill from the answer replied to, or else the
        latest one here; the draft then waits for the Owner's approval."""
        if asked.error is not None:
            await self.send(chat_id, words.save_refused(asked.error), "why it couldn't be saved")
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
                self._database, self._tasks, task_id=task_id, name=asked.name
            )
        except skills.SaveRefused as refused:
            await self.send(chat_id, words.save_refused(str(refused)), "why it couldn't be saved")
            return
        await self._started_draft(chat_id, draft)

    async def _started_draft(self, chat_id: int, draft: TaskView) -> None:
        now = self._clock()
        await self._db(
            lambda db: places.record_task(db, "telegram", draft.id, str(chat_id), now, "draft")
        )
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
            await self._decide(decision, answer)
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
            await self.sweep()
            if decided.task is not None:
                await self._started_draft(owner, decided.task)
        else:
            await answer(words.NOT_OURS)

    async def _decide(
        self,
        press: words.ProposalPress,
        answer: Callable[[str], Awaitable[None]],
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
        await self.sweep()  # Its message says how it was decided.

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
        """Follows a Task asked here until it ends: its status message is edited as it works, and
        what it waits on, then its answer, are sent as soon as they're there."""
        if self._stopped or task_id in self._following:
            return
        self._following.add(task_id)
        self._spawn(self._follow(task_id))

    async def _follow(self, task_id: str) -> None:
        try:
            status = await self._db(store.status_message, task_id)
            waiting = False
            async for view in self._tasks.watch(task_id, through_waiting=True):
                if view.status in ("done", "failed"):
                    break
                if status is not None:
                    await self._progress(view, *status)
                if view.status == "waiting" and not waiting:
                    self._spawn(self.sweep())
                waiting = view.status == "waiting"
        finally:
            self._following.discard(task_id)
        await self.sweep()

    async def _progress(self, view: TaskView, chat_id: int, message_id: int) -> None:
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
        await self.edit(chat_id, message_id, said)

    # --- What delivery sends ---

    async def _deliver(self, item: Outgoing) -> str | None:
        """Sends one thing the Owner is owed (`qbot.surfaces.delivery.Send`)."""
        chat_id = int(item.place)
        if isinstance(item, ElsewhereOut):
            about = item.item.task.id if isinstance(item.item, AnswerOut) else None
            return await self._get_through(chat_id, item.words, "where a message is", about=about)
        if isinstance(item, RunOut):
            said = words.schedule_run_started(item.schedule, item.text, item.late)
            return await self._get_through(chat_id, said, "a schedule's run", about=item.task_id)
        if isinstance(item, AnswerOut):
            return await self._answer(chat_id, item.task)
        if item.message is not None:
            now_says = (
                item.offer.line
                if isinstance(item, OfferOut)
                else words.proposal_decided(item.proposal)
            )
            if not await self.edit(chat_id, int(item.message), now_says):
                raise Unreached("an edit didn't get through")
            return item.message
        if isinstance(item, OfferOut):
            said, keyboard = words.offer(item.offer)
            return await self._get_through(chat_id, said, "a Skill offer", keyboard)
        return await self._propose(chat_id, item)

    async def _get_through(
        self,
        chat_id: int,
        text: str,
        what: str,
        keyboard: Keyboard | None = None,
        *,
        about: str | None = None,
    ) -> str:
        """Sends a message, or raises: `Unreached` when it may get through later. A reply to it
        continues the Conversation of the Task it is `about`."""
        outcome, message_id = await self._try_send(chat_id, text, what, keyboard)
        if outcome == "unreachable":
            raise Unreached(f"{what} didn't get through")
        if outcome == "refused":
            raise TelegramRefusedMessage(f"Telegram didn't take {what}")
        if message_id is None:
            return ""
        if about is not None:
            await self._db(store.add_message, chat_id, message_id, about)
        return str(message_id)

    async def _answer(self, chat_id: int, view: TaskView) -> str:
        """The ended Task's answer, after its status message says that it ended; then its charts
        and videos."""
        self._shown.pop(view.id, None)
        status = await self._db(store.status_message, view.id)
        if status is not None:
            await self.edit(*status, status_line(view, self._clock()))
        sent = await self._get_through(
            chat_id, words.task_ended(view), "qbot's answer", about=view.id
        )
        await self._send_charts(chat_id, view.charts)
        for video in videos.video_ids(view.answer or ""):
            # The one link Telegram previews: its address rebuilt by qbot from the video's id.
            url = videos.video_url(video)
            await self.send(chat_id, url, "a video's link", preview=url)
        return sent

    async def _propose(self, chat_id: int, item: ProposalOut) -> str:
        proposal = item.proposal
        if proposal.question is None:
            said, keyboard = words.proposal(proposal)
            return await self._get_through(chat_id, said, "a Proposal to decide", keyboard)
        continued = await self._db(store.continued, chat_id, self._clock())
        here = continued is not None and proposal.conversationId == continued
        said, keyboard = words.question(proposal, here=here)
        # A reply to it is the answer, wherever its Task was asked.
        return await self._get_through(chat_id, said, "a Question", keyboard, about=proposal.taskId)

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

    async def sweep(self) -> None:
        """Sends what the Owner is still owed here, and follows the Tasks asked here that still
        work, as after a restart. Safe to call any time: the timer calls it each tick."""
        owner = self._owner()
        if self._stopped or owner is None:
            return
        for task_id in await self._db(store.with_status, owner):
            self.follow(task_id)
        await self._delivery.deliver()

    async def stop(self) -> None:
        """Stops writing to Telegram. An album still arriving is handled as it stands first."""
        for album in list(self._albums):
            self._album_done(album)
        pending = list(self._jobs)
        self._stopped = True
        for job in pending:
            job.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await self._delivery.aclose()
