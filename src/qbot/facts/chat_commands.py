"""`remember <fact>`, `facts` and `forget fact <n>`, the same on every Surface (ported from
software-factory #260). None of them starts a Task or reaches a model."""

import re

from qbot.commands import CommandContext, CommandReply, SeeAlso
from qbot.facts import store
from qbot.facts.store import FACTS_MAX, PRIVACY_NOTE, FactRefused

FACTS_SECTION = SeeAlso(label="Settings → Facts", path="/settings/facts")
NOTHING_TO_REMEMBER = 'Say what to remember: "remember <fact>".'
NO_FACTS = (
    'No facts yet. Send "remember <fact>" to add one: it goes with every question you ask.\n'
    + PRIVACY_NOTE
)

# `remember …` (or Telegram's `/remember@bot …`): everything after the word is the fact.
_REMEMBER = re.compile(r"^\s*/?remember(?:@\w+)?(?:\s+(.*))?$", re.IGNORECASE | re.DOTALL)
_FACTS = re.compile(r"^\s*/?facts(?:@\w+)?\s*\??\s*$", re.IGNORECASE)
_FORGET_FACT = re.compile(r"^\s*forget\s+fact\s+#?(\d{1,4})\s*$", re.IGNORECASE)


def _remember(context: CommandContext, text: str) -> CommandReply:
    if text.strip() == "":
        return CommandReply(NOTHING_TO_REMEMBER)
    try:
        fact = store.add(context.db, context.now, text)
    except FactRefused as refused:
        return CommandReply(f"Couldn't remember that: {refused}")
    number = len(store.listing(context.db))
    return CommandReply(f"Remembered: {fact.text} (fact {number})\n{PRIVACY_NOTE}", FACTS_SECTION)


def _list(context: CommandContext) -> CommandReply:
    facts = store.listing(context.db)
    if not facts:
        return CommandReply(NO_FACTS, FACTS_SECTION)
    lines = [
        f"Facts ({len(facts)} of {FACTS_MAX}), sent with every question:",
        *(f"{n}. {fact.text}" for n, fact in enumerate(facts, 1)),
        f'Send "forget fact {len(facts)}" to remove one; edit them in Settings → Facts.',
    ]
    return CommandReply("\n".join(lines), FACTS_SECTION)


def _forget(context: CommandContext, number: int) -> CommandReply:
    fact, count = store.remove_number(context.db, number)
    if fact is None:
        there = "is 1" if count == 1 else f"are {count}"
        return CommandReply(f'There\'s no fact {number}: there {there}. Send "facts" to list them.')
    return CommandReply(f"Forgot fact {number}: {fact.text}", FACTS_SECTION)


def fact_command(context: CommandContext, text: str) -> CommandReply | None:
    if (remember := _REMEMBER.match(text)) is not None:
        return _remember(context, remember.group(1) or "")
    if _FACTS.match(text) is not None:
        return _list(context)
    if (forget := _FORGET_FACT.match(text)) is not None:
        return _forget(context, int(forget.group(1)))
    return None


commands = [fact_command]
