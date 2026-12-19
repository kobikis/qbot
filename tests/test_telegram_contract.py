"""Opt-in contract test against the real Telegram Bot API (qbot#21): checks that what the fake
Telegram (`tests/support/fake_telegram.py`) does is what Telegram does. Run only by the Owner:

    QBOT_TELEGRAM_CONTRACT=1 uv run pytest tests/test_telegram_contract.py

It reads the bot token and the Owner's Telegram user id from the Keychain (`telegram-bot`,
`telegram-owner-user-id`, as Settings → Telegram saves them), sends two messages to the Owner's
chat (one with buttons) and edits one. Stop qbot first: Telegram gives updates to one poller.
"""

import asyncio
import os

import pytest

from qbot.telegram.api import MAX_MESSAGE_LENGTH, BotClient, HttpBotApi
from qbot.telegram.service import OWNER_SECRET, TOKEN_SECRET

pytestmark = pytest.mark.skipif(
    os.environ.get("QBOT_TELEGRAM_CONTRACT") != "1",
    reason="Talks to the real Telegram: set QBOT_TELEGRAM_CONTRACT=1 to run it.",
)


def _bot() -> tuple[BotClient, HttpBotApi, int]:
    from qbot.secret_store.keychain import KeychainSecretStore

    store = KeychainSecretStore()
    token = store.read(TOKEN_SECRET)
    owner = store.read(OWNER_SECRET)
    if token is None or owner is None:
        pytest.fail("Connect Telegram and pair it in Settings → Telegram first.")
    api = HttpBotApi()
    return BotClient(api, token), api, int(owner)


def test_telegram_answers_as_the_fake_does() -> None:
    async def run() -> None:
        bot, api, owner = _bot()
        try:
            me = await bot.call("getMe")
            assert me["ok"] is True
            assert me["result"]["is_bot"] is True
            assert isinstance(me["result"]["username"], str)

            sent = await bot.send_message(
                owner,
                "qbot contract test: buttons below do nothing.",
                [[("Approve", "pa:contract"), ("Reject", "pr:contract")]],
            )
            assert sent["ok"] is True
            message_id = sent["result"]["message_id"]
            assert isinstance(message_id, int)

            edited = await bot.edit_message_text(owner, message_id, "qbot contract test: edited.")
            assert edited["ok"] is True
            unchanged = await bot.edit_message_text(
                owner, message_id, "qbot contract test: edited."
            )
            assert unchanged["ok"] is False
            assert "not modified" in str(unchanged.get("description"))

            longest = await bot.send_message(owner, "x" * (MAX_MESSAGE_LENGTH + 100))
            assert longest["ok"] is True
            assert len(longest["result"]["text"]) == MAX_MESSAGE_LENGTH

            polled = await bot.call(
                "getUpdates", {"timeout": 0, "allowed_updates": ["message", "callback_query"]}
            )
            assert polled["ok"] is True
            assert isinstance(polled["result"], list)

            refused = await api.call("123456789:AAEnot-a-real-token-0123456789abcdefgh", "getMe")
            assert refused["ok"] is False
            assert refused["error_code"] in (401, 404)
        finally:
            await api.aclose()

    asyncio.run(run())
