"""`remember <fact>`, `facts` and `forget fact <n>`, the same on every Surface (ported from
software-factory #260). None of them starts a Task or reaches a model. Replies are plain text."""

import re

from qbot.chat_commands import ChatCommandContext, ChatCommandRefused, ChatReply
from qbot.facts import store
from qbot.facts.store import FACTS_MAX, PRIVACY_NOTE, FactRefused

PAGE = "/settings/facts"
NOTHING_TO_REMEMBER = 'Say what to remember: "remember <fact>".'
NO_FACTS = (
    'No facts yet. Send "remember <fact>" to add one: it goes with every question you ask.\n'
    + PRIVACY_NOTE
)

# `remember …` (or Telegram's `/remember@bot …`): everything after the word is the fact.
_REMEMBER = re.compile(r"^\s*/?remember(?:@\w+)?(?:\s+(.*))?$", re.IGNORECASE | re.DOTALL)
_FACTS = re.compile(r"^\s*/?facts(?:@\w+)?\s*\??\s*$", re.IGNORECASE)
_FORGET_FACT = re.compile(r"^\s*forget\s+fact\s+#?(\d{1,4})\s*$", re.IGNORECASE)


def _remember(ctx: ChatCommandContext, text: str) -> ChatReply:
    if text.strip() == "":
        raise ChatCommandRefused(NOTHING_TO_REMEMBER)
    try:
        fact = store.add(ctx.db, ctx.clock(), text)
    except FactRefused as refused:
        raise ChatCommandRefused(f"Couldn't remember that: {refused}") from None
    number = len(store.listing(ctx.db))
    return ChatReply(text=f"Remembered: {fact.text} (fact {number})\n{PRIVACY_NOTE}", open=PAGE)


def _list(ctx: ChatCommandContext) -> ChatReply:
    facts = store.listing(ctx.db)
    if not facts:
        return ChatReply(text=NO_FACTS, open=PAGE)
    lines = [
        f"Facts ({len(facts)} of {FACTS_MAX}), sent with every question:",
        *(f"{n}. {fact.text}" for n, fact in enumerate(facts, 1)),
        f'Send "forget fact {len(facts)}" to remove one; edit them in Settings → Facts.',
    ]
    return ChatReply(text="\n".join(lines), open=PAGE)


def _forget(ctx: ChatCommandContext, number: int) -> ChatReply:
    fact, count = store.remove_number(ctx.db, number)
    if fact is None:
        there = "is 1" if count == 1 else f"are {count}"
        raise ChatCommandRefused(
            f'There\'s no fact {number}: there {there}. Send "facts" to list them.'
        )
    return ChatReply(text=f"Forgot fact {number}: {fact.text}", open=PAGE)


def _facts(ctx: ChatCommandContext, text: str) -> ChatReply | None:
    if (remember := _REMEMBER.match(text)) is not None:
        return _remember(ctx, remember.group(1) or "")
    if _FACTS.match(text) is not None:
        return _list(ctx)
    if (forget := _FORGET_FACT.match(text)) is not None:
        return _forget(ctx, int(forget.group(1)))
    return None


commands = [_facts]
