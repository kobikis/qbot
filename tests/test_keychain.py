from collections.abc import Sequence

import pytest

from qbot.secret_store import SecretError
from qbot.secret_store.keychain import KeychainSecretStore, SecurityResult
from support.fake_security import FakeSecurity

VALUE = "sk-ant-api03-not-a-real-key"


def test_a_written_secret_reads_back() -> None:
    store = KeychainSecretStore(FakeSecurity())

    store.write("anthropic-api-key", VALUE)

    assert store.read("anthropic-api-key") == VALUE


def test_secrets_live_under_the_qbot_service_with_the_name_as_account() -> None:
    security = FakeSecurity()

    KeychainSecretStore(security).write("anthropic-api-key", VALUE)

    assert security.items == {("qbot", "anthropic-api-key"): VALUE}


def test_a_value_never_goes_on_a_command_line() -> None:
    security = FakeSecurity()
    store = KeychainSecretStore(security)

    store.write("anthropic-api-key", VALUE)
    store.write("anthropic-api-key", VALUE + "-2")

    command_lines = repr(security.argv)
    assert VALUE not in command_lines
    assert VALUE.encode().hex() not in command_lines
    assert security.argv[0] == ["-i"]


def test_writing_again_replaces_the_value() -> None:
    store = KeychainSecretStore(FakeSecurity())

    store.write("slack-bot-token", "xoxb-1")
    store.write("slack-bot-token", "xoxb-2")

    assert store.read("slack-bot-token") == "xoxb-2"


def test_a_missing_secret_reads_as_none() -> None:
    assert KeychainSecretStore(FakeSecurity()).read("nothing-here") is None


def test_deleting_removes_it_and_deleting_again_is_fine() -> None:
    store = KeychainSecretStore(FakeSecurity())
    store.write("slack-bot-token", "xoxb-1")

    store.delete("slack-bot-token")
    store.delete("slack-bot-token")

    assert store.read("slack-bot-token") is None


def test_a_failed_write_says_why_without_the_value() -> None:
    security = FakeSecurity()
    hex_value = VALUE.encode().hex()
    security.fail_with = SecurityResult(
        1,
        "",
        f"security: add-generic-password -X {hex_value} {VALUE}: User interaction is not allowed.",
    )

    with pytest.raises(SecretError) as caught:
        KeychainSecretStore(security).write("anthropic-api-key", VALUE)

    message = str(caught.value)
    assert "User interaction is not allowed" in message
    assert VALUE not in message
    assert hex_value not in message


def test_a_write_the_keychain_did_not_keep_is_an_error() -> None:
    security = FakeSecurity()

    def forgetful(args: Sequence[str], stdin: str | None) -> SecurityResult:
        if args[0] == "-i":
            security.argv.append(list(args))
            return SecurityResult(0, "", "")
        return security(args, stdin)

    with pytest.raises(SecretError, match="didn't keep anthropic-api-key"):
        KeychainSecretStore(forgetful).write("anthropic-api-key", VALUE)


@pytest.mark.parametrize("name", ["", "Has Caps", "with space", "../x", "a" * 64, "-lead"])
def test_a_bad_name_is_refused_before_security_runs(name: str) -> None:
    security = FakeSecurity()

    with pytest.raises(SecretError, match="lowercase letters, digits and dashes"):
        KeychainSecretStore(security).write(name, VALUE)
    assert security.argv == []


@pytest.mark.parametrize(
    ("value", "problem"),
    [
        ("", "can't be empty"),
        ("two\nlines", "one line"),
        (" padded", "start or end with a space"),
        ("café", "printable ASCII"),
    ],
)
def test_a_bad_value_is_refused_before_security_runs(value: str, problem: str) -> None:
    security = FakeSecurity()

    with pytest.raises(SecretError, match=problem):
        KeychainSecretStore(security).write("anthropic-api-key", value)
    assert security.argv == []
