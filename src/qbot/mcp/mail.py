"""A mail call put to the Owner as mail, not as JSON: "Send this email to dana@x.com?", then who
it goes to, the subject and the body, exactly as they will be sent.

Only for Gmail's own `send_message`, `reply` and `create_draft`, and only when every argument is
one shown here: anything else (an attachment, HTML, a sent draft, an invisible character)
gives None, and the Owner sees the exact JSON instead. So nothing is ever sent that wasn't shown.
The body comes last: whatever it says can't pass for a header.
"""

from typing import Any, cast

from qbot.mcp.definitions import one_line
from qbot.mcp.visible import hides

GMAIL_HOST = "gmailmcp.googleapis.com"

# Each tool's question, and its Approve button's word.
_ASKS = {
    "send_message": ("Send this email", "Send"),
    "reply": ("Send this reply", "Send"),
    "create_draft": ("Save this draft", "Save draft"),
}
# The field naming the message it answers.
_ANSWERS = {
    "send_message": "replyToMessageId",
    "reply": "messageId",
    "create_draft": "replyToMessageId",
}
_TO = (("to", "To"), ("cc", "Cc"), ("bcc", "Bcc"))
ADDRESS_SHOWN = 60


def is_mail(host: str, tool: str) -> bool:
    return host == GMAIL_HOST and tool in _ASKS


def approve_word(tool: str) -> str:
    return _ASKS[tool][1]


def _line(value: Any) -> str | None:
    """A value that shows as one honest line: no line break, and nothing invisible."""
    if not isinstance(value, str) or not value.strip():
        return None
    if not value.isprintable() or hides(value):
        return None
    return value


def as_mail(
    connection: str, host: str, tool: str, arguments: dict[str, Any]
) -> tuple[str, str] | None:
    """The call's title and its text for the Owner; None when it can't be shown whole as mail."""
    if not is_mail(host, tool):
        return None
    answers = _ANSWERS[tool]
    if not arguments.keys() <= {"to", "cc", "bcc", "subject", "body", answers}:
        return None
    body = arguments.get("body")
    if not isinstance(body, str) or not body.strip() or hides(body):
        return None
    lines: list[str] = []
    everyone: list[str] = []
    for name, label in _TO:
        if name not in arguments:
            continue
        given: Any = arguments[name]
        if not isinstance(given, list):
            return None
        addresses = [_line(address) for address in cast(list[Any], given)]
        if not addresses:
            continue
        shown = [address for address in addresses if address is not None and "," not in address]
        if len(shown) != len(addresses):
            return None
        everyone += shown
        lines.append(f"{label}: {', '.join(shown)}")
    if not everyone:
        return None  # Gmail picks who gets it: the Owner sees that as it is.
    if "subject" in arguments:
        subject = _line(arguments["subject"])
        if subject is None:
            return None
        lines.append(f"Subject: {subject}")
    if answers in arguments:
        message = _line(arguments[answers])
        if message is None:
            return None
        lines.append(f"Answers message: {message}")
    lines.append(f"Through: {connection}")
    first = one_line(everyone[0], ADDRESS_SHOWN)
    others = len(everyone) - 1
    more = "" if not others else f" and {others} other{'' if others == 1 else 's'}"
    return f"{_ASKS[tool][0]} to {first}{more}?", "\n".join(lines) + f"\n\n{body}"
