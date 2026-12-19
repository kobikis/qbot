"""Secrets in the macOS Keychain, as generic passwords under the service `qbot`."""

import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from qbot.secret_store import SecretError, secret_name_problem, secret_value_problem

KEYCHAIN_SERVICE = "qbot"

# `security` exits with this when the keychain has no such item.
_ITEM_NOT_FOUND = 44


@dataclass(frozen=True)
class SecurityResult:
    code: int
    stdout: str
    stderr: str


# Runs one `security` command, with optional stdin. Tests pass a fake and never touch a Keychain.
SecurityExec = Callable[[Sequence[str], str | None], SecurityResult]


def run_security(args: Sequence[str], stdin: str | None) -> SecurityResult:
    """Runs macOS's own /usr/bin/security. Its input and output may be secrets: never log them."""
    done = subprocess.run(  # noqa: S603 - a fixed binary, and arguments that hold no value
        ["/usr/bin/security", *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )
    return SecurityResult(done.returncode, done.stdout, done.stderr)


class KeychainSecretStore:
    """Each secret is a generic password: service `qbot`, account the secret's name.

    A value never goes on a command line, where `ps` would show it: a write sends `security -i`
    its command on stdin, with the value as hex (`-X`), and reads it back to be sure.
    """

    def __init__(self, security: SecurityExec = run_security) -> None:
        self._security = security

    def read(self, name: str) -> str | None:
        _check_name(name)
        result = self._security(["find-generic-password", *self._item(name), "-w"], None)
        if result.code == _ITEM_NOT_FOUND:
            return None
        if result.code != 0:
            raise SecretError(
                f"Couldn't read {name} from the Keychain (security exit {result.code}): "
                f"{result.stderr.strip()}"
            )
        # `-w` prints the password and one newline.
        return result.stdout.removesuffix("\n")

    def write(self, name: str, value: str) -> None:
        _check_name(name)
        problem = secret_value_problem(value)
        if problem is not None:
            raise SecretError(problem)
        hex_value = value.encode().hex()
        command = " ".join(["add-generic-password", "-U", *self._item(name), "-X", hex_value])
        result = self._security(["-i"], f"{command}\n")
        if result.code != 0 or result.stderr.strip() != "":
            reason = (
                result.stderr.replace(hex_value, "<value>").replace(value, "<value>").strip()
            ).split("\n")[0]
            raise SecretError(
                f"Couldn't store {name} in the Keychain (security exit {result.code}): {reason}"
            )
        # `security -i` exits 0 for some failures, so the value is read back.
        if self.read(name) != value:
            raise SecretError(f"The Keychain didn't keep {name}.")

    def delete(self, name: str) -> None:
        _check_name(name)
        result = self._security(["delete-generic-password", *self._item(name)], None)
        if result.code not in (0, _ITEM_NOT_FOUND):
            raise SecretError(
                f"Couldn't delete {name} from the Keychain (security exit {result.code}): "
                f"{result.stderr.strip()}"
            )

    @staticmethod
    def _item(name: str) -> list[str]:
        return ["-s", KEYCHAIN_SERVICE, "-a", name]


def _check_name(name: str) -> None:
    problem = secret_name_problem(name)
    if problem is not None:
        raise SecretError(problem)
