"""`propose_skill`: how a drafting Task (Save as skill) proposes the Skill it drafted. It is a
Proposal kind (ADR-0003 amendment): the agent pauses before each call, the app checks the draft
strictly (`qbot.skills.drafts`) and shows the whole SKILL.md in the Inbox, and it runs only once
the Owner approves, adding the Skill to Skills, enabled."""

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
    ToolResult,
)
from qbot.skills import library
from qbot.skills.drafts import DRAFT_BYTES, DraftRefused, SkillDraft, check_skill_draft
from qbot.skills.proposals import draft_of, offer_switch

NOT_DRAFTING = (
    "propose_skill only works when the Owner asks to save an answer as a Skill (Save as skill). "
    "Answer without it."
)


class ProposeSkill(ToolInput):
    skill: Annotated[str, Field(min_length=1, max_length=DRAFT_BYTES)]


def added_line(name: str) -> str:
    return f"Added {name} to Skills, enabled."


def _checked(ctx: ToolContext, args: ProposeSkill) -> SkillDraft:
    draft = draft_of(ctx.db, ctx.task_id)
    if draft is None:
        raise NotProposable(NOT_DRAFTING)
    try:
        return check_skill_draft(args.skill, draft.name)
    except DraftRefused as refused:
        raise NotProposable(str(refused)) from None


def _describe(ctx: ToolContext, args: ProposeSkill) -> ProposalText:
    checked = _checked(ctx, args)
    if ctx.db.execute("SELECT 1 FROM skills WHERE name = ?", (checked.name,)).fetchone():
        raise NotProposable(
            f"Skills already has a Skill called {checked.name}. Propose it under another name."
        )
    return ProposalText(title=f"Add the Skill {checked.name}", detail=checked.text.rstrip("\n"))


def _add(ctx: ToolContext, args: ProposeSkill) -> ToolResult:
    try:
        checked = _checked(ctx, args)
        library.add(
            ctx.db,
            library.root_of(ctx.db),
            files=[library.SkillFile(library.ENTRY, checked.text)],
            now=timestamp(ctx.clock()),
            origin="proposal",
        )
    except (NotProposable, library.SkillRefused) as refused:
        reason = refused.reason if isinstance(refused, NotProposable) else str(refused)
        ctx.add_answer_line(f"Couldn't add the Skill: {reason}")
        return ToolResult(text=f"The Owner approved it, but it couldn't be added: {reason}")
    ctx.add_answer_line(added_line(checked.name))
    offer_switch(ctx.db, ctx.clock(), ctx.task_id, checked.name)
    return ToolResult(
        text=f"The Owner approved it: {checked.name} is in Skills now, enabled. Say so in one line."
    )


tools = [
    GatewayTool(
        name="propose_skill",
        description=(
            "Propose a Skill for the Owner's approval: the whole SKILL.md (front matter with "
            "only name and description, then the instructions). Only for a Task that saves an "
            "answer as a Skill. The Owner approves it in the Inbox before it is added."
        ),
        step="Proposing a Skill",
        input=ProposeSkill,
        run=_add,
        max_calls_per_task=3,
        max_result_chars=2000,
        proposal=ProposalKind(id="skill", label="Skill", describe=_describe, approve="Save skill"),
    )
]
