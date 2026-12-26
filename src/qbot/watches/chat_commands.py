"""Watches in chat, answered by the app with no model (on every Surface): `watches` lists them,
`watch pause|resume|delete N` changes one, and `watch <source> … then …` asks for one, which
waits for the Owner's approval in the Inbox."""

from qbot.chat_commands import ChatCommandContext, ChatCommandRefused, ChatReply
from qbot.watches import service
from qbot.watches.rules import (
    ChangeWatch,
    ListWatches,
    WatchRefused,
    parse_watch_words,
    watch_chat_command,
)

INBOX = "/inbox"


def _watches(ctx: ChatCommandContext, text: str) -> ChatReply | None:
    command = watch_chat_command(text)
    if command is None:
        return None
    if isinstance(command, ListWatches):
        return ChatReply(text=service.listed(ctx.db), open=service.PAGE)
    try:
        if isinstance(command, ChangeWatch):
            match command.change:
                case "pause":
                    watch = service.pause(ctx.db, command.number)
                case "resume":
                    watch = service.resume(ctx.db, ctx.clock(), command.number)
                case "delete":
                    watch = service.delete(ctx.db, ctx.clock(), command.number)
            return ChatReply(text=service.changed_text(command.change, watch), open=service.PAGE)
        parsed = parse_watch_words(command.words)
        made = service.create(
            ctx.db,
            ctx.clock(),
            parsed,
            made_in=ctx.surface,
            thread=ctx.thread,
            private_thread=ctx.private_thread,
        )
    except (WatchRefused, service.NoSuchWatch) as refused:
        raise ChatCommandRefused(str(refused)) from None
    return ChatReply(
        text=f"Watch #{made.number} waits for your approval in the Inbox: {made.name}.",
        open=INBOX,
    )


commands = [_watches]
