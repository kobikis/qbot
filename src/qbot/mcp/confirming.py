"""What an MCP server asks a person before it makes a call (MCP 2026-07-28's form elicitation),
read strictly. Gmail asks before mail goes to anyone but the Owner (qbot#121).

qbot takes one shape: one form with one field, a choice from a short list. Anything else is
refused in words (`Unshowable`), since the Owner couldn't be shown it whole. The message and the
choices are the server's words: plain text, never cut, because the Owner decides on them.
"""

import re
from dataclasses import dataclass
from typing import Any, cast

from qbot.mcp.definitions import plain

MESSAGE_LIMIT = 3_000
OPTIONS_LIMIT = 8
VALUE_LIMIT = 200
LABEL_LIMIT = 60
KEY_LIMIT = 200
STATE_LIMIT = 50_000


class Unshowable(Exception):
    """The server asked something qbot can't put to the Owner."""


@dataclass(frozen=True)
class Form:
    # The server's names for its question and for the question's one field.
    request_key: str
    field: str
    message: str
    # (value, label): the label is what the Owner sees.
    options: tuple[tuple[str, str], ...]
    # The server's own, sent back exactly as it came.
    request_state: str | None

    def value_of(self, label: str) -> str | None:
        return next((value for value, shown in self.options if shown == label), None)


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise Unshowable
    return cast(dict[str, Any], value)


def _only(value: Any) -> tuple[str, dict[str, Any]]:
    """The one entry of a JSON object that must have exactly one."""
    found = _object(value)
    if len(found) != 1:
        raise Unshowable
    [(key, inner)] = found.items()
    if not 1 <= len(key) <= KEY_LIMIT:
        raise Unshowable
    return key, _object(inner)


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= limit:
        raise Unshowable
    return value


def _label(value: Any) -> str:
    # One line, with no control or direction-changing characters: it is a button's word.
    words = re.sub(
        r"[\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]+", " ", _text(value, 500)
    )
    words = " ".join(words.split())
    return _text(words, LABEL_LIMIT)


def _options(field: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    if field.get("type", "string") != "string":
        raise Unshowable
    one_of: Any = field.get("oneOf")
    if isinstance(one_of, list):
        entries = [_object(entry) for entry in cast(list[Any], one_of)]
        values = [entry.get("const") for entry in entries]
        labels = [entry.get("title", entry.get("const")) for entry in entries]
    else:
        listed: Any = field.get("enum")
        if not isinstance(listed, list):
            raise Unshowable
        values = cast(list[Any], listed)
        names: Any = field.get("enumNames")
        labels = values if names is None else names
        if not isinstance(labels, list) or len(cast(list[Any], labels)) != len(values):
            raise Unshowable
        labels = cast(list[Any], labels)
    options = tuple(
        (_text(value, VALUE_LIMIT), _label(label))
        for value, label in zip(values, labels, strict=True)
    )
    if (
        not 1 <= len(options) <= OPTIONS_LIMIT
        or len({label for _, label in options}) != len(options)
        or len({value for value, _ in options}) != len(options)
    ):
        raise Unshowable
    return options


def form_in(result: dict[str, Any]) -> Form:
    """The form in a `tools/call` result whose `resultType` is `input_required`."""
    request_key, request = _only(result.get("inputRequests"))
    if request.get("method") != "elicitation/create":
        raise Unshowable
    params = _object(request.get("params"))
    if params.get("mode", "form") != "form":
        raise Unshowable
    field, choice = _only(_object(params.get("requestedSchema")).get("properties"))
    message = plain(_text(params.get("message"), MESSAGE_LIMIT), MESSAGE_LIMIT)
    state: Any = result.get("requestState")
    if state is not None:
        state = _text(state, STATE_LIMIT)
    return Form(
        request_key=request_key,
        field=field,
        message=_text(message, MESSAGE_LIMIT),
        options=_options(choice),
        request_state=state,
    )
