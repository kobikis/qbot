"""Settings → Secrets: tokens and keys the Owner pastes, kept in the macOS Keychain.

Everything that stores or reads a secret goes through `SecretStore`. The app uses
`KeychainSecretStore`; tests use a fake. A value is never returned to the UI, logged, or put in
an error message.
"""

import re
from typing import Protocol

_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_PRINTABLE = re.compile(r"^[\x20-\x7e]+$")
MAX_VALUE_LENGTH = 8192


class SecretError(Exception):
    """A secret couldn't be read, stored or deleted. Its message never holds a value."""


def secret_name_problem(name: str) -> str | None:
    """Why `name` can't name a secret, if it can't."""
    if not _NAME.match(name):
        return "A secret's name is lowercase letters, digits and dashes, like anthropic-api-key."
    return None


def secret_value_problem(value: str) -> str | None:
    """Why `value` can't be stored, if it can't. The message never repeats the value."""
    if value == "":
        return "A secret can't be empty."
    if "\n" in value or "\r" in value:
        return "A secret must be one line of text."
    if len(value) > MAX_VALUE_LENGTH:
        return f"A secret can't be longer than {MAX_VALUE_LENGTH} characters."
    if not _PRINTABLE.match(value):
        return "A secret must be printable ASCII text."
    if value.strip() != value:
        return "A secret can't start or end with a space."
    return None


class SecretStore(Protocol):
    """Where secrets live. Names are checked with `secret_name_problem` before they get here."""

    def read(self, name: str) -> str | None: ...

    def write(self, name: str, value: str) -> None: ...

    def delete(self, name: str) -> None: ...
