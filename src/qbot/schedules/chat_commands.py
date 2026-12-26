"""Schedules in chat, answered by the app with no model: `schedules` lists them,
`schedule pause|resume|delete <n>` changes one, and `schedule <when> <what>` asks for one, which
waits for the Owner's approval in the Inbox."""

import re

from qbot.chat_commands import ChatCommandContext, ChatCommandRefused, ChatReply
from qbot.schedules import service
from qbot.schedules.rules import ScheduleError, parse_schedule_words, schedule_words
from qbot.time_zone import owner_time_zone

_LIST = re.compile(r"\s*schedules\s*[.?!]?\s*", re.I)
_CHANGE = re.compile(r"\s*schedule\s+(pause|resume|delete)\s+#?(\d{1,9})\s*[.!]?\s*", re.I)
PAGE = service.PAGE
INBOX = "/inbox"


def _schedules(ctx: ChatCommandContext, text: str) -> ChatReply | None:
    if _LIST.fullmatch(text):
        return ChatReply(text=service.listed(ctx.db), open=PAGE)
    try:
        if change := _CHANGE.fullmatch(text):
            verb, number = change.group(1).lower(), int(change.group(2))
            if verb == "pause":
                service.pause(ctx.db, number)
                return ChatReply(text=f"Paused schedule #{number}.", open=PAGE)
            if verb == "resume":
                resumed = service.resume(ctx.db, ctx.clock(), number)
                return ChatReply(
                    text=f"Resumed schedule #{number}. {service.schedule_next_run(resumed)}.",
                    open=PAGE,
                )
            service.delete(ctx.db, ctx.clock(), number)
            return ChatReply(text=f"Deleted schedule #{number}.", open=PAGE)
        words = schedule_words(text)
        if words is None:
            return None
        now, zone = ctx.clock(), owner_time_zone()
        asked = parse_schedule_words(words, now, zone)
        made = service.ask_for(
            ctx.db,
            now,
            zone,
            text=asked.text,
            rule=asked.rule,
            skip_if=asked.skip_if,
            thread=ctx.thread,
            private_thread=ctx.private_thread,
        )
    except ScheduleError as refused:
        raise ChatCommandRefused(str(refused)) from None
    return ChatReply(
        text=f"Schedule #{made.number} waits for your approval in the Inbox: "
        f"{service.schedule_when(made)}.",
        open=INBOX,
    )


commands = [_schedules]
