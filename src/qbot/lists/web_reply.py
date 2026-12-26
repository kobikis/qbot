"""A List command's reply in the web chat (qbot#10): the words are `qbot.lists.chat`'s, the same on
every Surface. The web chat opens the List on the Notes page, and `list delete <name>` opens it
with its Delete / Keep question."""

from urllib.parse import quote

from qbot.lists.chat import ListReply

NOTES = "/notes"


def list_page(list_id: str, *, delete: bool = False) -> str:
    """Where the web shows a List (and asks Delete / Keep)."""
    return f"{NOTES}?list={quote(list_id)}" + ("&delete=1" if delete else "")


def page_of(reply: ListReply) -> str:
    """The page that shows what the command did."""
    if reply.confirm_delete is not None:
        return list_page(reply.confirm_delete.list_id, delete=True)
    return NOTES if reply.shown is None else list_page(reply.shown.id)
