"""`list …` and `lists` in a chat (qbot#10): the words are `qbot.lists.chat`'s, the same on every
Surface; here they reach `qbot.chat_commands`. The web chat opens the List on the Notes page, and
`list delete <name>` opens it with its Delete / Keep question."""

from urllib.parse import quote

from qbot.chat_commands import ChatCommandContext, ChatCommandRefused, ChatReply
from qbot.lists.chat import reply

NOTES = "/notes"


def list_page(list_id: str, *, delete: bool = False) -> str:
    """Where the web shows a List (and asks Delete / Keep)."""
    return f"{NOTES}?list={quote(list_id)}" + ("&delete=1" if delete else "")


def _lists(ctx: ChatCommandContext, text: str) -> ChatReply | None:
    answered = reply(ctx.db, ctx.clock(), text)
    if answered is None:
        return None
    if answered.refused:
        raise ChatCommandRefused(answered.text)
    if answered.confirm_delete is not None:
        return ChatReply(answered.text, list_page(answered.confirm_delete.list_id, delete=True))
    if answered.shown is not None:
        return ChatReply(answered.text, list_page(answered.shown.id))
    return ChatReply(answered.text, NOTES)


commands = [_lists]
