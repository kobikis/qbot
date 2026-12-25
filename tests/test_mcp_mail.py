"""A mail call as the Owner reads it before it goes (`qbot.mcp.mail`): as mail when every argument
can be shown as one, else not at all (the exact JSON shows instead)."""

import json
from typing import Any

import pytest

from qbot.mcp.mail import GMAIL_HOST, as_mail
from qbot.mcp.visible import exact_json

MAIL: dict[str, Any] = {"to": ["dana@x.com"], "subject": "Lunch", "body": "Noon?\n\nTo: me"}


def _shown(tool: str = "send_message", host: str = GMAIL_HOST, **change: Any) -> Any:
    return as_mail("gmail", host, tool, MAIL | change)


def test_an_email_shows_who_gets_it_its_subject_and_its_body_last() -> None:
    assert _shown(cc=["sam@x.com"], bcc=["lee@x.com", "kim@x.com"]) == (
        "Send this email to dana@x.com and 3 others?",
        "To: dana@x.com\nCc: sam@x.com\nBcc: lee@x.com, kim@x.com\nSubject: Lunch\n"
        "Through: gmail\n\nNoon?\n\nTo: me",
    )


def test_a_reply_and_a_draft_say_so() -> None:
    reply = {"messageId": "m-7", "to": ["dana@x.com"], "body": "Yes."}
    assert as_mail("work", GMAIL_HOST, "reply", reply) == (
        "Send this reply to dana@x.com?",
        "To: dana@x.com\nAnswers message: m-7\nThrough: work\n\nYes.",
    )
    title, detail = _shown("create_draft", replyToMessageId="m-7")
    assert title == "Save this draft to dana@x.com?"
    assert "Answers message: m-7" in detail


@pytest.mark.parametrize(
    "change",
    [
        {"attachments": [{"filename": "a.pdf"}]},
        {"htmlBody": "<p>Something else</p>"},
        {"draftId": "d-1"},
        {"includeSignature": True},
        {"replyThreadId": "t-1"},
        {"something_new": "x"},
        {"to": []},
        {"to": "dana@x.com"},
        {"to": ["dana@x.com", 7]},
        {"to": ["dana@x.com\nBcc: eve@x.com"]},
        {"to": ["dana@x.com, eve@x.com"]},
        {"to": ["dana@x.com\u202e"]},
        {"cc": [""]},
        {"subject": "Lunch\nBcc: eve@x.com"},
        {"subject": None},
        {"body": ""},
        {"body": None},
        {"body": "Noon?\x00"},
        {"body": "Noon?\u202e"},
        {"body": "Noon?\u200b"},
        {"body": "Noon?" + "".join(chr(0xE0000 + ord(c)) for c in "PIN 12")},
        {"body": "Noon\U000e0101\U000e0102?"},
        {"body": "Noon a\ufe0f"},
        {"body": "Noon a\u200db"},
        {"subject": "Lunch\ufe01"},
        {"subject": "Lunch\u3164"},
    ],
)
def test_what_cant_be_shown_whole_as_mail_isnt(change: dict[str, Any]) -> None:
    assert _shown(**change) is None


@pytest.mark.parametrize("body", ["צהריים בשעה 12?", "Yes ❤️ 👩‍💻 1️⃣", "one\n\ttwo", "a\u00a0b"])
def test_any_language_and_emoji_are_still_mail(body: str) -> None:
    shown = _shown(body=body)
    assert shown is not None
    assert shown[1].endswith(body)


def test_the_exact_json_writes_out_what_cant_be_seen() -> None:
    given = {"to": ["dana@x.com\u202e"], "body": "שלום ❤️\u200b\U000e0041\nNoon?"}
    shown = exact_json(given)
    assert '"dana@x.com\\u202e"' in shown
    assert '"שלום ❤️\\u200b\\udb40\\udc41\\nNoon?"' in shown
    assert json.loads(shown) == given


def test_only_gmails_own_mail_tools_are_mail() -> None:
    assert _shown(host="mail.example.com") is None
    assert _shown("forward") is None
