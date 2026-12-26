"""qbot's Slack app: Slack's events in, qbot's answers out (ported from the Assistant half of
software-factory's slack-surface.ts).

- **Only the Owner is answered.** The Owner's Slack member id is claimed with a one-time code from
  Settings → Slack (`claim <code>` in a DM with the bot). Anyone else, in a DM or a mention, gets
  `OWNER_ONLY` and nothing runs; before anyone has claimed qbot, everyone gets `NO_OWNER`.
- **Where it listens:** a DM with the bot, and a mention of it in a channel. Other channel
  messages aren't for qbot.
- **A thread is a Conversation.** A message starts a Task, answered in its thread; a reply in
  that thread continues the Conversation. An answer posted at a DM's top level (a Schedule's run)
  starts a thread of its own: a reply under it continues that run's Conversation.
- **Progress:** for a new message, "Asked qbot. It's working on it." is posted at once and edited
  as the Task works, at most every 10 seconds (by the app's clock), then deleted once the answer
  is there. In a thread that is open already, Slack's own status says it instead ("qbot is
  working: Searching your Notes"), or that message if Slack won't show one.
- **Commands** answer with no model: `todo`/`todos` (a menu of Done, Tomorrow and Next week),
  `list`/`lists` (with tick buttons, and Delete/Keep), `remember`/`facts`, `schedule`/
  `schedules`, `watch`/`watches` (once #19 adds them) and `save as skill`. Asked in a channel,
  their replies go to the Owner's DM, since what qbot keeps is theirs.
- **Files** on the Owner's message go with it to its Task, or into the Note it saves
  (`qbot.slack.files`, qbot#100). They are read only once it is known to be the Owner's, and one
  that can't be read is answered in the thread.
- **A clip the Owner recorded** is listened to (`qbot.hearing`, qbot#96): "Listening…" becomes what
  qbot heard, and its words are the question. They never run a command: a word heard wrong
  mustn't change anything by itself.
- **A Question** a Task waits on (`qbot.questions`, qbot#116) is posted in its thread: a reply
  there is the answer.
- **Buttons:** Approve/Reject on each Proposal a Task waits on (and Always allow on a call to a
  connection's read, ADR-0004), and on Skill offers; the message
  changes once it is decided, wherever (`qbot.surfaces.delivery`).
"""

import asyncio
import json
import logging
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

from qbot.charts import picture
from qbot.charts.store import Chart
from qbot.conversations import store as conversations
from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.hearing.hearing import Ears
from qbot.lists.items import ShowList
from qbot.skills.drafts import SaveAsSkill
from qbot.slack import files as slack_files
from qbot.slack import render
from qbot.slack.api import (
    Posted,
    SlackApi,
    SlackApiError,
    SlackImage,
    SlackMessage,
    with_rich_text,
)
from qbot.slack.files import FileRefused, SlackFile
from qbot.surfaces import actions, owners, places, videos
from qbot.surfaces.actions import ActionRefused
from qbot.surfaces.delivery import AnswerOut, Delivery, OfferOut, Outgoing
from qbot.surfaces.intake import (
    AnswerRefused,
    CommandAnswered,
    CommandRefused,
    ConversationGone,
    FileOnMessage,
    FilesNotTaken,
    Happened,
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
)
from qbot.surfaces.owners import OneTimeCode
from qbot.surfaces.words import (
    LISTENING,
    OWNER_ONLY,
    STATUS_EDIT_EVERY,
    WORKING,
    status_line,
    working_on,
)
from qbot.tasks.service import TaskService, TaskView

log = logging.getLogger("qbot.slack")

# How long a message is remembered as taken: Slack's retries come within minutes.
SEEN_FOR = timedelta(days=1)

CHARTS_NEED_SCOPE = (
    "Slack refused a chart's picture: qbot's app lacks the files:write scope. In the app's "
    "settings, under OAuth & Permissions, add files:write to the Bot Token Scopes and reinstall "
    "the app. Its answers still come, with a line naming each chart."
)

_FIRST_MENTION = re.compile(r"^\s*<@[A-Z0-9]+>")
# A person's message: as it is, with files, or a thread's reply also sent to its DM.
_WRITTEN = (None, "file_share", "thread_broadcast")
_CLAIM = re.compile(r"^\s*claim\s+#?(\d{4,12})\s*$", re.I)

CLAIM_REFUSALS = {
    "none": "A claim code reached the bot, but no claim was running. Start one here first: "
    "restarting qbot cancels a claim.",
    "expired": "The code reached the bot after it expired. Claim again for a new one.",
    "wrong": "Someone sent the bot a wrong code.",
    "voided": "The bot got 5 wrong codes, so the claim is cancelled. Claim again for a new one.",
    "not_direct": "The code was posted outside a direct message, so it no longer works: others "
    "may have seen it. Claim again and DM the new code to the bot.",
}


@dataclass(frozen=True)
class Where:
    """A Slack channel, and the thread in it (None: its top level)."""

    channel: str
    thread_ts: str | None = None

    @property
    def place(self) -> str:
        """`qbot.surfaces.places`' string for it."""
        fields = {"channel": self.channel}
        if self.thread_ts is not None:
            fields["thread_ts"] = self.thread_ts
        return json.dumps(fields, separators=(",", ":"))

    @staticmethod
    def of(place: str) -> Where:
        fields = json.loads(place)
        return Where(channel=str(fields["channel"]), thread_ts=fields.get("thread_ts"))

    def message(self, rendered: render.Rendered) -> SlackMessage:
        text, blocks = rendered
        return SlackMessage(
            channel=self.channel, text=text, blocks=blocks, thread_ts=self.thread_ts
        )


def _without_mention(text: str, bot_user_id: str | None) -> str:
    """The words without qbot's own mention; anyone else's stays. Until qbot knows its own id
    (Slack couldn't be asked as it started), that is a mention the message opens with."""
    if bot_user_id is None:
        return _FIRST_MENTION.sub(" ", text)
    return text.replace(f"<@{bot_user_id}>", " ")


def _message_id(posted: Posted) -> str:
    return f"{posted.channel}:{posted.ts}"


def _thread_key(channel: str, thread_ts: str) -> str:
    return f"{channel}:{thread_ts}"


class _FromSlack:
    """One of the Owner's messages (`qbot.surfaces.intake.Sent`), in the thread `key` names."""

    def __init__(
        self, surface: SlackSurface, files: list[dict[str, Any]], where: Where, key: str
    ) -> None:
        self._surface = surface
        self._files = files
        self._where = where
        self._key = key
        self._listening: Posted | None = None

    async def files(self) -> list[FileOnMessage]:
        return await self._surface.files_on(self._files)

    async def listening(self) -> None:
        self._listening = await self._surface.post(self._where, LISTENING)

    async def heard(self, words: str) -> None:
        await self._surface.replace_or_post(self._listening, self._where, render.words(words))

    async def conversation(self) -> InConversation:
        return InConversation(self._surface.conversation_in(self._key))


class SlackSurface:
    def __init__(
        self,
        *,
        database: Database,
        tasks: TaskService,
        clock: Clock,
        api: SlackApi,
        claims: OneTimeCode,
        data_dir: Path,
        origin: str,
        hearing: Ears,
        mcp: actions.Switches,
    ) -> None:
        self._database = database
        # Where the web UI is (`Settings.origin`), for Edit…'s link to a Proposal's page.
        self._origin = origin
        self._intake = Intake(
            database=database, tasks=tasks, clock=clock, hearing=hearing, data_dir=data_dir
        )
        self._mcp = mcp
        self._tasks = tasks
        self._clock = clock
        self._slack = with_rich_text(api)
        self._claims = claims
        self.claim_refusal: str | None = None
        """Why the last claim sent to the bot was refused, for Settings → Slack."""
        self.charts_problem: str | None = None
        """Why the last chart's picture wasn't posted, for Settings → Slack (qbot#86)."""
        self.files_problem: str | None = None
        """Why the last file sent wasn't read, for Settings → Slack (qbot#100)."""
        self.delivery = Delivery(
            database=database, tasks=tasks, clock=clock, surface="slack", send=self._send
        )
        self._followers: set[asyncio.Task[None]] = set()

    async def aclose(self) -> None:
        for follower in self._followers:
            follower.cancel()
        await asyncio.gather(*self._followers, return_exceptions=True)
        await self.delivery.aclose()

    async def deliver(self) -> None:
        await self.delivery.deliver()

    # --- Events ---

    async def on_event(self, event: dict[str, Any], bot_user_id: str | None = None) -> None:
        """A `message` or `app_mention` event from Slack's Events API."""
        kind = event.get("type")
        channel, ts, text = event.get("channel"), event.get("ts"), event.get("text")
        files = slack_files.on_event(event)
        if files and text is None:
            text = ""
        if not isinstance(channel, str) or not isinstance(ts, str) or not isinstance(text, str):
            return
        thread_ts = event.get("thread_ts") if isinstance(event.get("thread_ts"), str) else None
        if kind == "app_mention":
            # Slack sends none for a DM, its docs say; one that came would be as private.
            direct = channel.startswith("D")
        elif kind == "message":
            # Edits, joins and bots' own messages aren't for qbot.
            if event.get("subtype") not in _WRITTEN or event.get("bot_id") is not None:
                return
            if event.get("channel_type") != "im":
                return  # A mention there is answered as its app_mention.
            direct = True
        else:
            return
        if not await self._first_time(channel, ts):
            log.info("Slack delivered a message again; it was taken already")
            return
        user = event.get("user") if isinstance(event.get("user"), str) else None
        said = render.unescape(_without_mention(text, bot_user_id)).strip()
        where = Where(channel=channel, thread_ts=thread_ts or ts)
        claim = _CLAIM.match(said)
        if claim is not None:
            await self._claim(user, claim.group(1), direct, where)
            return
        owner = self._owner()
        if owner is None or user != owner:
            await self._post(where, render.words(OWNER_ONLY if owner else render.NO_OWNER))
            return
        in_thread = thread_ts is not None
        await self._from_owner(said, files, where, direct=direct, in_thread=in_thread)

    async def _first_time(self, channel: str, ts: str) -> bool:
        """Whether this message is new: Slack may deliver one more than once (its retries, or a
        connection it opened again), and a message asks qbot once (qbot#88)."""
        now = self._clock()
        async with self._database.transaction() as db:
            db.execute(
                "DELETE FROM slack_seen_messages WHERE seen_at < ?",
                (timestamp(now - SEEN_FOR),),
            )
            taken = db.execute(
                "INSERT INTO slack_seen_messages (message, seen_at) VALUES (?, ?) "
                "ON CONFLICT (message) DO NOTHING",
                (f"{channel}:{ts}", timestamp(now)),
            )
            return taken.rowcount == 1

    def _owner(self) -> str | None:
        with self._database.read() as db:
            return owners.owner(db, "slack")

    async def _claim(self, user: str | None, code: str, direct: bool, where: Where) -> None:
        """`claim <code>`: works once, in a DM, with the code Settings → Slack shows. A refusal
        reads the same whatever the reason."""
        claimed = False
        if user is None:
            outcome = "none"
        elif not direct:
            outcome = "not_direct" if self._claims.pending() is not None else "none"
            self._claims.cancel()
        else:
            outcome = self._claims.attempt(code)
            claimed = outcome == "ok"
        if claimed and user is not None:
            async with self._database.transaction() as db:
                owners.set_owner(db, "slack", user, self._clock())
            self.claim_refusal = None
        else:
            self.claim_refusal = CLAIM_REFUSALS.get(outcome, CLAIM_REFUSALS["none"])
            log.warning("Slack claim refused: %s", self.claim_refusal)
        await self._post(where, render.words(render.CLAIMED if claimed else render.CLAIM_REFUSED))

    async def _from_owner(
        self,
        text: str,
        files: list[dict[str, Any]],
        where: Where,
        *,
        direct: bool,
        in_thread: bool,
    ) -> None:
        if not text and not files:
            await self._post(where, render.words(render.NO_WORDS))
            return
        key = _thread_key(where.channel, where.thread_ts or "")
        happened = await self._intake.take(
            OwnerMessage(
                text=text,
                surface="slack",
                sent=_FromSlack(self, files, where, key),
                has_files=bool(files),
                start_new_if_gone=True,
                thread=places.schedule_thread("slack", self._schedule_place(where, direct).place),
                then=self._recorder(where, key),
            )
        )
        await self._say_what_happened(happened, where, direct=direct, in_thread=in_thread)
        if files and isinstance(
            happened, SkillAsked | TodosListed | ListAnswered | CommandAnswered | CommandRefused
        ):
            await self._post(where, render.mrkdwn(render.FILES_UNUSED))

    async def _say_what_happened(
        self, happened: Happened, where: Where, *, direct: bool, in_thread: bool
    ) -> None:
        match happened:
            case NoteSaved(reply) | CommandAnswered(reply) | CommandRefused(reply):
                await self._privately(where, direct, render.words(reply))
            case SkillAsked(asked):
                await self._save_as_skill(asked, where, in_thread)
            case TodosListed(open_):
                await self._privately(where, direct, render.todos(open_))
            case ListAnswered(command, reply):
                if reply.confirm_delete is not None:
                    rendered = render.confirm_delete(reply.text, reply.confirm_delete.list_id)
                elif reply.shown is not None and isinstance(command, ShowList):
                    rendered = render.a_list(reply.shown)
                else:
                    rendered = render.words(reply.text)
                await self._privately(where, direct, rendered)
            case FilesNotTaken(why):
                await self._post(where, render.words(why))
            case AnswerRefused(why) | ConversationGone(why):
                await self._post(where, render.words(why))
            case QuestionAnswered():
                await self.deliver()  # The question's message says how it was answered.
            case TaskStarted(task):
                await self._follow(task, where, in_thread=in_thread)
            case NotHeard() | NoSuchCommand():
                pass  # Said where "Listening…" was; never asked for here.

    async def files_on(self, sent: list[dict[str, Any]]) -> list[FileOnMessage]:
        """The files on the Owner's message, each read only when asked."""
        owner = self._owner()

        def on_message(file: SlackFile) -> FileOnMessage:
            async def read(left: int) -> bytes:
                try:
                    data = await slack_files.download(self._slack, file, left)
                except FileRefused as refused:
                    self._files_refused(refused)
                    raise
                self.files_problem = None
                return data

            recorded = file.recorded_by(owner)
            return FileOnMessage(file.name, file.mime_type, read, recorded=recorded)

        try:
            described = await slack_files.described(self._slack, sent)
        except FileRefused as refused:
            self._files_refused(refused)
            raise
        kinds = ", ".join(f"{file.mime_type} {file.subtype}".strip() for file in described)
        log.info("Slack: files on a message: %s", kinds)
        return [on_message(file) for file in described]

    def _files_refused(self, refused: FileRefused) -> None:
        if refused.code == "missing_scope":
            self.files_problem = slack_files.FILES_NEED_SCOPE
        log.warning("Slack: files weren't read (%s)", refused.code or "not ones qbot takes")

    @staticmethod
    def _schedule_place(where: Where, direct: bool) -> Where:
        """Where a Schedule asked for here answers: a DM's runs each arrive as a new message at
        its top level; a channel's keep the thread it was asked in."""
        return Where(channel=where.channel) if direct else where

    async def _privately(self, where: Where, direct: bool, rendered: render.Rendered) -> None:
        """A command's reply: where it was asked in a DM, else by DM with a note in the thread,
        where others read."""
        if direct:
            await self._post(where, rendered)
            return
        owner = self._owner()
        if owner is None:
            return
        await self._post(Where(channel=owner), rendered)
        await self._post(where, render.words(render.ANSWERED_BY_DM))

    # --- Tasks ---

    async def replace_or_post(
        self, posted: Posted | None, where: Where, rendered: render.Rendered
    ) -> None:
        if posted is not None:
            text, blocks = rendered
            try:
                await self._slack.update_message(
                    SlackMessage(channel=posted.channel, ts=posted.ts, text=text, blocks=blocks)
                )
                return
            except Exception:
                log.exception("Slack couldn't update what qbot heard")
        await self._post(where, rendered)

    async def post(self, where: Where, words: str) -> Posted | None:
        return await self._post(where, render.words(words))

    def conversation_in(self, key: str) -> str | None:
        with self._database.read() as db:
            return places.conversation_for(db, "slack", key)

    def _recorder(self, where: Where, key: str | None) -> Callable[[sqlite3.Connection, str], None]:
        """What a Task started here writes with it: where it answers, and (asked in a thread)
        that the thread continues its Conversation."""

        def record(db: sqlite3.Connection, task_id: str) -> None:
            places.record_task(db, "slack", task_id, where.place, self._clock())
            conversation = conversations.of_task(db, task_id)
            if key is not None and conversation is not None:
                places.remember_thread(db, "slack", key, conversation, self._clock())

        return record

    async def _record(self, view: TaskView, where: Where) -> None:
        """A Task started for the Owner elsewhere (a Skill draft) answers here."""
        async with self._database.transaction() as db:
            places.record_task(db, "slack", view.id, where.place, self._clock())

    async def _follow(self, view: TaskView, where: Where, *, in_thread: bool) -> None:
        """Says that the Task is under way, and follows it in the background. `in_thread`: the
        Owner asked in a thread they have open, where Slack's own status shows. A new message's
        thread is closed until something is posted in it."""
        status: _Status | None = None
        if in_thread and view.notice is None and where.thread_ts is not None:
            status = _Status(self._slack, where.channel, where.thread_ts)
            if not await status.show(working_on(view)):
                status = None
        posted = None
        if status is None:
            posted = await self._post(where, render.words(view.notice or WORKING))
        follower = asyncio.create_task(self._progress(view.id, where, posted, status))
        self._followers.add(follower)
        follower.add_done_callback(self._followers.discard)

    async def _progress(
        self, task_id: str, where: Where, posted: Posted | None, status: _Status | None
    ) -> None:
        """Says how the Task is getting on (at most every 10 seconds), and sends what is due
        (Proposals it waits on, then its answer). The progress message goes once the answer is
        there. What Slack wouldn't take (the answer, or a Proposal) is said to be in qbot's own
        chat or Inbox, so the thread never just goes quiet."""
        edited_at: datetime | None = None
        last: TaskView | None = None
        try:
            async for view in self._tasks.watch(task_id, through_waiting=True):
                # Waiting for the Owner, or no longer: said at once, whatever the time.
                before = "working" if last is None else last.status
                turned = view.status != before and "waiting" in (view.status, before)
                if turned and view.status == "waiting":
                    if status is not None:
                        await status.clear()
                    await self.deliver()
                    lost = not self.delivery.reached(task_id)
                else:
                    lost = False
                last = view
                if view.status in ("done", "failed"):
                    break
                now = self._clock()
                if edited_at is None:
                    edited_at = datetime.fromisoformat(view.startedAt)
                if turned or now - edited_at >= STATUS_EDIT_EVERY:
                    edited_at = now
                    line = status_line(view, now)
                    if lost:
                        posted = await self._say(where, posted, f"{line} {IN_INBOX}")
                    elif posted is not None:
                        await self._edit(posted, line)
                    if status is not None and view.status != "waiting":
                        await status.show(working_on(view))
            if status is not None:
                await status.clear()
            await self.deliver()
            final = self._tasks.get(task_id)
            if final is None or final.status not in ("done", "failed"):
                return
            line = status_line(final, self._clock())
            if not self.delivery.reached(task_id):
                await self._say(where, posted, f"{line}. {IN_CHAT}")
            elif posted is not None and not await self._delete(posted):
                await self._edit(posted, line)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Slack couldn't follow Task %s", task_id)
        finally:
            if status is not None:
                status.stop()

    async def _say(self, where: Where, posted: Posted | None, line: str) -> Posted | None:
        """Says `line` in the progress message, or in one of its own when there's none."""
        if posted is None:
            return await self._post(where, render.words(line))
        await self._edit(posted, line)
        return posted

    async def _delete(self, posted: Posted) -> bool:
        try:
            await self._slack.delete_message(posted)
        except Exception:
            log.exception("Slack couldn't delete a Task's progress message")
            return False
        return True

    async def _edit(self, posted: Posted, line: str) -> None:
        try:
            await self._slack.update_message(
                SlackMessage(channel=posted.channel, ts=posted.ts, text=render.escape(line))
            )
        except Exception:
            # The answer still comes as its own message.
            log.exception("Slack couldn't update a Task's progress message")

    async def _post(self, where: Where, rendered: render.Rendered) -> Posted | None:
        try:
            return await self._slack.post_message(where.message(rendered))
        except Exception:
            log.exception("Slack couldn't post a message")
            return None

    # --- What delivery sends ---

    async def _send(self, item: Outgoing) -> str | None:
        where = Where.of(item.place)
        if isinstance(item, AnswerOut):
            posted = await self._slack.post_message(where.message(render.answer(item.task)))
            await self._post_charts(item.task.charts, posted.channel, where.thread_ts)
            await self._post_videos(item.task.answer or "", posted.channel, where.thread_ts)
            if where.thread_ts is None and item.task.conversationId is not None:
                # An answer posted on its own starts a thread: a reply there continues it.
                async with self._database.transaction() as db:
                    places.remember_thread(
                        db,
                        "slack",
                        _thread_key(posted.channel, posted.ts),
                        item.task.conversationId,
                        self._clock(),
                    )
            return _message_id(posted)
        rendered = (
            render.offer(item.offer)
            if isinstance(item, OfferOut)
            else render.question(item.proposal, in_thread=where.thread_ts is not None)
            if item.proposal.question is not None
            else render.proposal(item.proposal, self._origin)
        )
        if item.message is not None:
            channel, _, ts = item.message.partition(":")
            text, blocks = rendered
            await self._slack.update_message(
                SlackMessage(channel=channel, ts=ts, text=text, blocks=blocks)
            )
            return item.message
        if isinstance(item, OfferOut) and where.thread_ts is None and item.under:
            # An offer goes under the answer it is about, which started a thread of its own.
            channel, _, ts = item.under.partition(":")
            where = Where(channel=channel, thread_ts=ts)
        return _message_id(await self._slack.post_message(where.message(rendered)))

    async def _post_charts(self, charts: list[Chart], channel: str, thread_ts: str | None) -> None:
        """Each chart the Task drew, as a picture right under its answer. One Slack refuses is
        logged and said in Settings → Slack; the answer has gone either way."""
        for chart in charts:
            try:
                png = await asyncio.to_thread(picture.png, chart)
                await self._slack.upload_image(
                    SlackImage(
                        channel=channel,
                        png=png,
                        title=chart.title,
                        alt=picture.describe(chart),
                        thread_ts=thread_ts,
                    )
                )
            except SlackApiError as refused:
                if refused.code == "missing_scope":
                    self.charts_problem = CHARTS_NEED_SCOPE
                log.warning("Slack didn't take a chart's picture: %s", refused.code)
                return
            except Exception:
                log.exception("Couldn't post a chart's picture to Slack")
                return
            self.charts_problem = None

    async def _post_videos(self, answer: str, channel: str, thread_ts: str | None) -> None:
        """Each YouTube video the answer links to, as its own message with Slack's player: the
        address qbot rebuilt from the video's id, the one link qbot lets Slack preview."""
        for video in videos.video_ids(answer):
            message = SlackMessage(
                channel=channel, text=videos.video_url(video), thread_ts=thread_ts, previews=True
            )
            try:
                await self._slack.post_message(message)
            except Exception:
                log.exception("Slack couldn't post a video's link")
                return

    # --- Save as skill ---

    async def _save_as_skill(self, asked: SaveAsSkill, where: Where, in_thread: bool) -> None:
        conversation = self._latest_conversation(where, in_thread)
        try:
            draft = await actions.save_as_skill(self._database, self._tasks, conversation, asked)
        except ActionRefused as refused:
            await self._post(where, render.words(f"Couldn't save that as a Skill: {refused}"))
            return
        if draft is None:
            await self._post(where, render.mrkdwn(render.NO_ANSWER_TO_SAVE))
            return
        await self._record(draft, where)
        await self._follow(draft, where, in_thread=in_thread)

    def _latest_conversation(self, where: Where, in_thread: bool) -> str | None:
        """The Conversation `save as skill` is about: the thread's, or at a DM's top level, that
        of the latest Task asked in it."""
        with self._database.read() as db:
            if in_thread and where.thread_ts is not None:
                return places.conversation_for(
                    db, "slack", _thread_key(where.channel, where.thread_ts)
                )
            row = db.execute(
                "SELECT task_id FROM surface_tasks WHERE surface = 'slack' "
                "AND json_extract(place, '$.channel') = ? ORDER BY created_at DESC, rowid DESC "
                "LIMIT 1",
                (where.channel,),
            ).fetchone()
            return None if row is None else conversations.of_task(db, row["task_id"])

    # --- Buttons ---

    async def on_block_actions(self, payload: dict[str, Any]) -> None:
        """A click on one of qbot's buttons (an `interactive` `block_actions` payload)."""
        user = _text(payload, "user", "id")
        channel = _text(payload, "channel", "id") or _text(payload, "container", "channel_id")
        if channel is None:
            return
        ts = _text(payload, "message", "ts")
        clicked = Posted(channel=channel, ts=ts) if ts else None
        where = Where(channel=channel, thread_ts=_text(payload, "message", "thread_ts") or ts)
        owner = self._owner()
        if owner is None or user != owner:
            await self._post(where, render.words(OWNER_ONLY if owner else render.NO_OWNER))
            return
        actions: list[Any] = payload.get("actions") or []
        for action in actions:
            if not isinstance(action, dict):
                continue
            clicked_action = cast(dict[str, Any], action)
            action_id, value = clicked_action.get("action_id"), clicked_action.get("value")
            if value is None:  # A menu's click says what was picked instead.
                value = _text(clicked_action, "selected_option", "value")
            if not isinstance(action_id, str) or action_id not in render.ACTIONS:
                continue
            if not isinstance(value, str):
                continue
            try:
                await self._click(action_id, value, where, clicked)
            except ActionRefused as refused:
                await self._post(where, render.words(render.decision_refused(str(refused))))

    async def _click(
        self, action_id: str, value: str, where: Where, clicked: Posted | None
    ) -> None:
        if action_id in render.QUESTION_ANSWERS:
            await actions.decide_proposal(
                self._database,
                self._tasks,
                self._clock,
                value,
                approve=True,
                answer=render.QUESTION_ANSWERS.index(action_id),
            )
            await self.deliver()
            return
        if action_id in (render.PROPOSAL_APPROVE, render.PROPOSAL_SECOND, render.PROPOSAL_REJECT):
            await actions.decide_proposal(
                self._database,
                self._tasks,
                self._clock,
                value,
                approve=action_id != render.PROPOSAL_REJECT,
                choice="second" if action_id == render.PROPOSAL_SECOND else "approve",
            )
            await self.deliver()
            return
        if action_id == render.PROPOSAL_ALWAYS:
            await actions.always_allow(self._database, self._tasks, self._clock, self._mcp, value)
            await self.deliver()
            return
        if action_id in (render.OFFER_YES, render.OFFER_NO):
            decided = await actions.decide_offer(
                self._database,
                self._tasks,
                self._clock,
                value,
                accept=action_id == render.OFFER_YES,
            )
            await self.deliver()
            if decided.draft is not None:
                await self._record(decided.draft, where)
                await self._follow(decided.draft, where, in_thread=True)
            return
        if action_id == render.TODO_MENU or action_id in render.TODO_ACTIONS:
            picked = (
                render.parse_todo_value(value)
                if action_id == render.TODO_MENU
                else (render.TODO_ACTIONS[action_id], value)
            )
            if picked is None:
                raise ActionRefused(actions.NOT_OURS)
            change, todo_id = picked
            todo = await actions.change_todo(self._database, self._clock, todo_id, change)
            await self._post(where, render.words(actions.todo_changed_words(todo)))
            return
        if action_id == render.LIST_TICK:
            which = render.parse_tick_value(value)
            if which is None:
                raise ActionRefused(actions.NOT_OURS)
            shown = await actions.tick_list_item(self._database, self._clock, *which)
            await self._replace(clicked, render.a_list(shown))
            return
        words = await actions.delete_list(
            self._database, value, delete=action_id == render.LIST_DELETE_YES
        )
        await self._replace(clicked, render.words(words))

    async def _replace(self, clicked: Posted | None, rendered: render.Rendered) -> None:
        if clicked is None:
            return
        text, blocks = rendered
        await self._slack.update_message(
            SlackMessage(channel=clicked.channel, ts=clicked.ts, text=text, blocks=blocks)
        )


# After a status line, when Slack wouldn't take a Proposal's message, or the answer.
IN_INBOX = "in qbot's Inbox: Slack didn't take its message here."
IN_CHAT = "Slack didn't take the answer: it's in qbot's own chat."

# Slack drops a status after 2 minutes: it is said again well before.
STATUS_AGAIN_SECONDS = 60.0


class _Status:
    """Slack's own line in one thread while a Task works there."""

    def __init__(self, slack: SlackApi, channel: str, thread_ts: str) -> None:
        self._slack = slack
        self._channel = channel
        self._thread_ts = thread_ts
        self._shown = ""
        self._again: asyncio.Task[None] | None = None

    async def _set(self, status: str) -> bool:
        try:
            await self._slack.set_status(self._channel, self._thread_ts, render.escape(status))
        except Exception as error:
            # Never what the answer hangs on: only the first one's failure posts a message instead.
            log.warning("Slack didn't take a thread's status: %s", error)
            return False
        return True

    async def show(self, status: str) -> bool:
        self._shown = status
        if not await self._set(status):
            return False
        if self._again is None:
            self._again = asyncio.create_task(self._keep())
        return True

    async def _keep(self) -> None:
        while True:
            await asyncio.sleep(STATUS_AGAIN_SECONDS)
            if self._shown:
                await self._set(self._shown)

    async def clear(self) -> None:
        self._shown = ""
        await self._set("")

    def stop(self) -> None:
        if self._again is not None:
            self._again.cancel()


def _text(payload: dict[str, Any], key: str, field: str) -> str | None:
    """`payload[key][field]` when it is a string."""
    inner = payload.get(key)
    if not isinstance(inner, dict):
        return None
    value = cast(dict[str, Any], inner).get(field)
    return value if isinstance(value, str) and value else None
