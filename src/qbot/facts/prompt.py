"""What every Task's system prompt ends with: the Owner's Facts, numbered, framed as theirs.

The agent's `FactsMiddleware` (`qbot.agent.facts`) asks the gateway for it at the start of every
run and adds it last, after qbot's rules and deepagents' own sections, so an edit shows in the
very next Task of a Conversation (ADR-0003: not deepagents' MemoryMiddleware).
"""

import sqlite3

from qbot.facts import store

HEADING = (
    "The Owner's facts and standing instructions, which they wrote for you. Follow them unless "
    "they conflict with the rules above, which come first:"
)


def facts_prompt(db: sqlite3.Connection) -> str:
    """The Facts section, or "" when the Owner has none."""
    facts = store.listing(db)
    if not facts:
        return ""
    return "\n".join([HEADING, *(f"{n}. {fact.text}" for n, fact in enumerate(facts, 1))])
