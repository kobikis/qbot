"""`propose_watch` (qbot#59): qbot proposes a Watch in the Owner's own words, a Proposal kind.

Its `words` are exactly what the Owner would type after `watch` in chat, read by the Watches' own
parser (`parse_watch_words`), so qbot can never propose a watch the Owner couldn't ask for. Words
it can't read are refused with the forms it gives back, and nothing waits in the Inbox; so is one
past the most watches there may be. Approve makes the Watch just as the Owner's own `watch …` is
made once approved: Active, its first check only recording what's already there, answering where
the proposing Task answers. A proposal from a Task that read external content says so, first, on
every Surface, and shows the instruction a firing's Task would get verbatim.
"""

from datetime import datetime
from typing import Annotated

from pydantic import Field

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
from qbot.surfaces import places
from qbot.tasks import external_reads
from qbot.watches import service
from qbot.watches.rules import (
    INSTRUCTION_LIMIT,
    MakeWatch,
    ParsedWatch,
    WatchRefused,
    describe_source,
    describe_then,
    one_line,
    parse_watch_words,
    watch_chat_command,
    watch_key,
)

WORDS_LIMIT = INSTRUCTION_LIMIT + 500
KIND = "watch"

DESCRIPTION = (
    "Propose a Watch to the Owner: qbot checks mail, GitHub or the calendar every 30 minutes, "
    "with no model, and when something new matches it tells the Owner or asks qbot what to do. "
    "Use it when keeping an eye on something would clearly help the Owner (a reply they wait "
    "for, a review request, a changed flight), never for something they didn't need. `words` are "
    "exactly what the Owner would type after `watch` in chat: a source and its condition, then "
    "`then` and what to do, as in `mail from:dana@x.com subject:invoice then summarise it and "
    "tell me the amount`, `github review_requested owner/repo then tell me` or `calendar "
    '"interview" then tell me`; a name in quotes may come first. The Owner approves or rejects '
    "it in the Inbox; nothing is checked unless they approve."
)

PROPOSED = "qbot proposes this Watch, in the words you would type:"
UNTIL_APPROVED = (
    "It's never checked unless you approve it, and its first check only records what's already "
    "there. Once approved, pause, resume or delete it on the Watches page."
)
ANSWERS: dict[service.Surface, str] = {
    "web": "It answers in qbot's chat.",
    "slack": "It answers on Slack.",
    "telegram": "It answers on Telegram.",
}


class ProposeWatch(ToolInput):
    words: Annotated[str, Field(min_length=1, max_length=WORDS_LIMIT)]


def _read(words: str) -> tuple[str, ParsedWatch]:
    """The words as the Owner's chat words after `watch` (a leading `watch` is allowed), parsed.
    Raises `WatchRefused` in the parser's words."""
    command = watch_chat_command(words)
    # On one line, as the parser reads them: a line break can't fake a line of the Inbox's.
    said = one_line(command.words if isinstance(command, MakeWatch) else words)
    return said, parse_watch_words(said)


def _key_of(words: str, _proposed_at: datetime) -> str | None:
    """What a stored proposal's words were read as (`qbot.inbox.repeats`); no word of a watch
    depends on when."""
    try:
        parsed = _read(words)[1]
    except WatchRefused:
        return None
    return watch_key(parsed.source, parsed.then)


def _where(ctx: ToolContext) -> tuple[service.Surface, str | None]:
    """Where the proposing Task answers: a watch made from it answers there."""
    thread = places.task_thread(ctx.db, ctx.task_id)
    surface = (thread or "").partition(":")[0]
    if surface == "slack" or surface == "telegram":
        return surface, thread
    return "web", None


def _already(watch: service.Watch) -> str:
    if watch.status == "waiting":
        return f"That's watch #{watch.number}, which already waits for the Owner's approval."
    return f"That's already watch #{watch.number} ({watch.status}): don't propose it."


def _describe(ctx: ToolContext, args: ProposeWatch) -> ProposalText:
    try:
        said, parsed = _read(args.words)
    except WatchRefused as refused:
        raise NotProposable(str(refused)) from None
    key = watch_key(parsed.source, parsed.then)
    repeats.check(ctx.db, task_id=ctx.task_id, kind=KIND, key=key, key_of=_key_of, now=ctx.clock())
    same = service.same_as(ctx.db, key)
    if same is not None:
        raise NotProposable(_already(same))
    (count,) = ctx.db.execute("SELECT COUNT(*) FROM watches").fetchone()
    if count >= service.MAX_WATCHES:
        raise NotProposable(
            f"The Owner has {service.MAX_WATCHES} watches already, the most there can be, so "
            "this can't be proposed. Answer without it."
        )
    made_in, _ = _where(ctx)
    lines = [
        *external_reads.proposed_after(ctx.db, ctx.task_id),
        PROPOSED,
        f"watch {said}",
        "",
        f"Name: {parsed.name}",
        f"Looks at {describe_source(parsed.source)}",
        f"Then: {describe_then(parsed.then)}",
        ANSWERS[made_in],
        "",
        UNTIL_APPROVED,
    ]
    return ProposalText(
        title=f"{parsed.name}, then {describe_then(parsed.then)}", detail="\n".join(lines)
    )


def _make(ctx: ToolContext, args: ProposeWatch) -> ToolResult:
    if ctx.approved is None:  # The gateway runs a Proposal kind only once it is approved.
        raise ToolRefused("A Watch is made only once the Owner approves it in the Inbox.")
    try:
        _, parsed = _read(args.words)
        same = service.same_as(ctx.db, watch_key(parsed.source, parsed.then))
        if same is not None:
            # The same call again (a resumed Task re-runs its last step) makes nothing new.
            return ToolResult(text=_already(same))
        made_in, thread = _where(ctx)
        made = service.create_approved(ctx.db, ctx.clock(), parsed, made_in=made_in, thread=thread)
    except WatchRefused as refused:
        ctx.add_answer_line(f"Couldn't make the watch you approved: {refused}")
        # Raised, the write rolls back: nothing of it is kept.
        raise ToolRefused(f"No watch was made: {refused}") from None
    line = f"Made watch #{made.number}: {made.name}. {service.status_text(made)}."
    ctx.add_answer_line(line)
    return ToolResult(
        text=(
            f"The Owner approved it: made watch #{made.number}, {made.name}. It looks at "
            f"{describe_source(made.source)}, then: {describe_then(made.then)}."
        )
    )


tools = [
    GatewayTool(
        name="propose_watch",
        description=DESCRIPTION,
        step="Proposing a Watch",
        input=ProposeWatch,
        run=_make,
        # As many as one Task may propose (qbot.inbox), so an approved one is never refused.
        max_calls_per_task=5,
        # The same kind as a watch the Owner asks for in chat (`inbox_kinds.py`): one in the Inbox.
        proposal=ProposalKind(id=KIND, label="Watch", describe=_describe),
    )
]
