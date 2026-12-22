"""The agent's Schedule tools:

- `track_value`: in a run of a Schedule, the model records a number the Schedule follows. The
  name and unit are checked strictly, and qbot writes the line under the answer itself.
- `propose_schedule` (qbot#56): a Proposal kind. Its `words` are exactly what the Owner would type
  after `schedule` in chat, read by the Schedules' own parser (`parse_schedule_words`), so qbot
  can never propose a rule the Owner couldn't type. Words it can't read are refused in its own
  words, and nothing waits in the Inbox. Approve makes the Schedule just as the Owner's own
  `schedule …` is made once approved: active from then on, answering where the Task answers.
  A proposal from a Task that read external content says so, first, on every Surface.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from pydantic import Field

from qbot.deps import timestamp
from qbot.gateway.tools import (
    GatewayTool,
    NotProposable,
    ProposalKind,
    ProposalText,
    ToolContext,
    ToolInput,
    ToolRefused,
    ToolResult,
)
from qbot.inbox import repeats
from qbot.inbox import store as inbox
from qbot.schedules import service
from qbot.schedules.rules import (
    TEXT_LIMIT,
    ChatSchedule,
    ScheduleError,
    describe_rule,
    describe_skip_check,
    next_run,
    parse_schedule_words,
    schedule_key,
    schedule_words,
)
from qbot.schedules.tracked import PER_RUN, VALUE_LIMIT, TrackedRefused
from qbot.surfaces import places
from qbot.tasks import external_reads
from qbot.time_zone import owner_time_zone


class TrackValue(ToolInput):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    unit: Annotated[str, Field(max_length=40)] = ""
    number: Annotated[float, Field(ge=-VALUE_LIMIT, le=VALUE_LIMIT, allow_inf_nan=False)]


def _track(ctx: ToolContext, args: TrackValue) -> ToolResult:
    try:
        tracked = service.track(ctx.db, ctx.task_id, args.name, args.unit, args.number)
    except TrackedRefused as refused:
        return ToolResult(text=f"Not tracked: {refused}")
    if tracked.line is None:
        return ToolResult(text="Already tracked in this run.")
    ctx.add_answer_line(tracked.line)
    return ToolResult(text=f"Tracked. qbot shows the Owner: {tracked.line}")


# --- propose_schedule ---

WORDS_LIMIT = TEXT_LIMIT + 300
KIND = "schedule"

PROPOSE_DESCRIPTION = (
    "Propose a Schedule to the Owner: a Task qbot runs on its own, once or on a repeating rule, "
    "in the Owner's time zone. Use it when following something up later would clearly help the "
    "Owner (a reminder the day before a flight, a check before a deadline), never for something "
    "they didn't need. `words` are exactly what the Owner would type after `schedule` in chat: "
    "when, then what qbot should do, as in `every monday 8:00 summarise my mail`, `every day at "
    "9 …`, `tomorrow at 9 remind me to check in for my flight`, `on 2026-12-24 at 18:00 …` or "
    "`every month on the 1st at 9:00 …`, optionally ending `only if there's unread mail from "
    "dana@x.com`. Times are 24-hour or am/pm. The Owner approves or rejects it in the Inbox; "
    "nothing runs unless they approve."
)

PROPOSED = "qbot proposes this Schedule, in the words you would type:"
UNTIL_APPROVED = (
    "It never runs unless you approve it. Once approved, pause, edit or delete it on the "
    "Schedules page."
)


class ProposeSchedule(ToolInput):
    words: Annotated[str, Field(min_length=1, max_length=WORDS_LIMIT)]


@dataclass(frozen=True)
class _Asked:
    words: str
    asked: ChatSchedule
    zone: str

    @property
    def key(self) -> str:
        return schedule_key(self.asked.rule, self.asked.text, self.asked.skip_if, self.zone)


def _read(words: str, now: datetime) -> _Asked:
    """The words as the Owner's chat words after `schedule` (a leading `schedule` is allowed),
    read at `now` in the Owner's time zone. Raises `ScheduleError` in the parser's words."""
    after = schedule_words(words)
    # On one line, as the parser reads them: a line break can't fake a line of the Inbox's.
    said = " ".join((after if after is not None else words).split())
    zone = owner_time_zone()
    asked = parse_schedule_words(said, now, zone)
    service.check_text(asked.text)
    return _Asked(said, asked, zone)


def _key_of(words: str, proposed_at: datetime) -> str | None:
    """What a stored proposal's words were read as when it was opened (`qbot.inbox.repeats`)."""
    try:
        return _read(words, proposed_at).key
    except ScheduleError:
        return None


def _already(schedule: service.Schedule) -> str:
    if schedule.status == "waiting":
        return f"That's schedule #{schedule.number}, which already waits for the Owner's approval."
    return f"That's already schedule #{schedule.number} ({schedule.status}): don't propose it."


def _describe_schedule(ctx: ToolContext, args: ProposeSchedule) -> ProposalText:
    now = ctx.clock()
    try:
        read = _read(args.words, now)
    except ScheduleError as refused:
        raise NotProposable(str(refused)) from None
    rule = read.asked.rule
    first = next_run(rule, now, read.zone)
    if first is None:
        raise NotProposable(f"{service.PASSED} Propose a time still to come.")
    repeats.check(ctx.db, task_id=ctx.task_id, kind=KIND, key=read.key, key_of=_key_of, now=now)
    same = service.same_as(ctx.db, read.key)
    if same is not None:
        raise NotProposable(_already(same))
    (count,) = ctx.db.execute("SELECT count(*) FROM schedules").fetchone()
    if count >= service.MAX_SCHEDULES:
        raise NotProposable(
            f"The Owner has {service.MAX_SCHEDULES} schedules already, the most there can be, so "
            "this can't be proposed. Answer without it."
        )
    when = f"{describe_rule(rule)} ({read.zone})"
    if read.asked.skip_if is not None:
        when = f"{when}, {describe_skip_check(read.asked.skip_if)}"
    answers = service.answers_on_thread(places.task_thread(ctx.db, ctx.task_id))
    lines = [
        *external_reads.proposed_after(ctx.db, ctx.task_id),
        PROPOSED,
        f"schedule {read.words}",
        "",
        f"Runs: {when}",
        f"First run: {service.schedule_time(timestamp(first), read.zone)}",
        f"Each run asks qbot: {read.asked.text}",
        f"It {service.ANSWERS_WHERE[answers]}.",
        "",
        UNTIL_APPROVED,
    ]
    return ProposalText(title=f"{describe_rule(rule)}: {read.asked.text}", detail="\n".join(lines))


def _make_schedule(ctx: ToolContext, args: ProposeSchedule) -> ToolResult:
    approved = ctx.approved
    if approved is None:  # The gateway runs a Proposal kind only once it is approved.
        raise ToolRefused("A Schedule is made only once the Owner approves it in the Inbox.")
    # "tomorrow" means what it meant when the Owner read it in the Inbox.
    proposed = inbox.proposed_at(ctx.db, approved.proposal_id)
    basis = datetime.fromisoformat(proposed) if proposed is not None else ctx.clock()
    now = ctx.clock()
    try:
        read = _read(args.words, basis)
        same = service.same_as(ctx.db, read.key)
        if same is not None:
            # The same call again (a resumed Task re-runs its last step) makes nothing new.
            return ToolResult(text=_already(same))
        made = service.create(
            ctx.db,
            now,
            read.zone,
            text=read.asked.text,
            rule=read.asked.rule,
            skip_if=read.asked.skip_if,
            made_in="chat",
            thread=places.task_thread(ctx.db, ctx.task_id),
        )
        made = service.approve(ctx.db, now, made.number)
    except ScheduleError as refused:
        ctx.add_answer_line(f"Couldn't make the schedule you approved: {refused}")
        # Raised, the write rolls back: nothing of it is kept.
        raise ToolRefused(f"No schedule was made: {refused}") from None
    when, next_at = service.schedule_when(made), service.schedule_next_run(made)
    ctx.add_answer_line(f"Made schedule #{made.number}: {when}. {next_at}.")
    return ToolResult(
        text=f"The Owner approved it: made schedule #{made.number}, {when}. {next_at}."
    )


tools = [
    GatewayTool(
        name="track_value",
        description=(
            "Only in a run of one of the Owner's Schedules: record a number the Schedule follows "
            "over time (a price, a rate, a count), as you found it today. `name` is at most 60 "
            "characters and stays the same from run to run; `unit` is at most 10 ($, USD, %), "
            "or empty; `number` is a plain number. qbot shows the change since the last run "
            f"under your answer. At most {PER_RUN} per run."
        ),
        step="Tracking a value",
        input=TrackValue,
        run=_track,
        max_calls_per_task=PER_RUN,
    ),
    GatewayTool(
        name="propose_schedule",
        description=PROPOSE_DESCRIPTION,
        step="Proposing a Schedule",
        input=ProposeSchedule,
        run=_make_schedule,
        # As many as one Task may propose (qbot.inbox), so an approved one is never refused.
        max_calls_per_task=5,
        proposal=ProposalKind(id=KIND, label="Schedule", describe=_describe_schedule),
    ),
]
