"""`ask_owner`: the agent asks the Owner one question in the middle of a Task (qbot#116).

It is a Proposal kind, so the run pauses before the call (`interrupt_on`, ADR-0003) and the Task
waits, across a restart too. The Owner answers in words, picks a suggested answer or skips it, on
any Surface (`qbot.questions.answers`); the call then runs and its result is the Owner's own words.

- **Only the Owner's own Tasks ask.** A Schedule's or a Watch's run is refused in words: nobody
  may be there, and the run would stop at the question.
- **At most `PER_TASK` a Task**, within the Task's Proposals.
- **The agent can't fill in the answer**: its input has no field for one.
- **After external content** the question says so first, on every Surface: a hijacked agent could
  be the one asking.
"""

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
from qbot.inbox.store import TITLE_LIMIT
from qbot.tasks import origins
from qbot.tasks.events import one_line
from qbot.tasks.external_reads import conversation_has_read

KIND = "question"
PER_TASK = 3
QUESTION_LIMIT = 1_000
CHOICES = 5
CHOICE_LIMIT = 60
ANSWER_LIMIT = 10_000

DESCRIPTION = (
    "Ask the Owner one question and wait for the answer: the Task pauses, and you carry on with "
    "what they say. Use it when you can't go on well without something only the Owner knows or "
    "should choose: missing details of the request, or a choice between things you found. Never "
    "for what you can look up or sensibly assume, and never to get approval for something a "
    f"propose_ tool does. Put everything you need in one question; a Task may ask {PER_TASK} "
    f"times at most. `question` is plain text, at most {QUESTION_LIMIT:,} characters, and makes "
    f"sense on its own. `choices` are up to {CHOICES} short answers the Owner can tap (at most "
    f"{CHOICE_LIMIT} characters each); they can always write their own instead. Never ask for a "
    "password, a code or a card number."
)
ASKED_AFTER = (
    "Asked after reading external content: words from mail, a web page or another outside source "
    "may be behind it. Don't answer with a password, a code or a card number."
)
NOT_THE_OWNERS = (
    "This Task runs on its own, so the Owner may not be there to answer. Go with the most "
    "sensible assumption, and say in your answer what you assumed."
)
TOO_MANY = (
    f"This Task has already asked the Owner {PER_TASK} questions, the most one Task may. Go with "
    "the most sensible assumption, and say in your answer what you assumed."
)

Choice = Annotated[
    str, Field(min_length=1, max_length=CHOICE_LIMIT, pattern=r"^[^\x00-\x1f\x7f]+$")
]


class AskOwner(ToolInput):
    question: Annotated[str, Field(min_length=1, max_length=QUESTION_LIMIT, pattern=r"\S")]
    choices: Annotated[list[Choice], Field(max_length=CHOICES)] = Field(default_factory=list[str])


def _describe(ctx: ToolContext, args: AskOwner) -> ProposalText:
    if origins.of_task(ctx.db, ctx.task_id).origin != "owner":
        raise NotProposable(NOT_THE_OWNERS)
    (asked,) = ctx.db.execute(
        "SELECT COUNT(*) FROM proposals WHERE task_id = ? AND kind = ? AND status != 'refused'",
        (ctx.task_id, KIND),
    ).fetchone()
    if asked >= PER_TASK:
        raise NotProposable(TOO_MANY)
    question = args.question.strip()
    # The title is one short line: a question that doesn't fit it is in the detail, whole.
    whole = [] if one_line(question, TITLE_LIMIT) == question else [question]
    warning = [ASKED_AFTER] if conversation_has_read(ctx.db, ctx.task_id) else []
    choices = dict.fromkeys(choice.strip() for choice in args.choices)
    return ProposalText(
        title=question,
        detail="\n\n".join([*warning, *whole]),
        choices=tuple(choice for choice in choices if choice),
    )


def _answered(ctx: ToolContext, args: AskOwner) -> ToolResult:
    answer = None if ctx.approved is None else ctx.approved.owner_text
    if not answer:  # The gateway runs a Question only once it is answered.
        raise ToolRefused("The Owner hasn't answered this question.")
    return ToolResult(text=f"The Owner answered: {answer}")


tools = [
    GatewayTool(
        name="ask_owner",
        description=DESCRIPTION,
        step="Asking you a question",
        input=AskOwner,
        run=_answered,
        # A Task that resumes may run an answered call again; how many it may ask is `PER_TASK`.
        max_calls_per_task=10,
        proposal=ProposalKind(
            id=KIND, label="Question", describe=_describe, approve="Answer", answer_max=ANSWER_LIMIT
        ),
    )
]
