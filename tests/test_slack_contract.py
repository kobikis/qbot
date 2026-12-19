"""Opt-in contract test against the real Slack (qbot#20): checks that what the fake Slack
(`tests/support/fake_slack.py`) does is what Slack does. Run only by the Owner:

    QBOT_SLACK_CONTRACT=1 uv run pytest tests/test_slack_contract.py

It reads qbot's Slack app tokens from the Keychain (`slack-bot-token`, `slack-app-token`, as
Settings → Slack saves them) and the claimed Owner from qbot's database (`QBOT_DATA_DIR`, or the
default). It posts one DM to the Owner, with a table and buttons that do nothing, edits it, and
opens a Socket Mode connection until Slack says hello. Stop qbot first: Slack spreads events over
every open connection.
"""

import asyncio
import json
import os

import pytest

from qbot.db import Database
from qbot.settings import Settings
from qbot.slack.api import HttpSlackWeb, SlackMessage, WebSlackApi, with_rich_text
from qbot.slack.connection import APP_TOKEN_SECRET, BOT_TOKEN_SECRET, check_tokens
from qbot.slack.socket_mode import connect_websocket
from qbot.surfaces import owners

pytestmark = pytest.mark.skipif(
    os.environ.get("QBOT_SLACK_CONTRACT") != "1",
    reason="Talks to the real Slack: set QBOT_SLACK_CONTRACT=1 to run it.",
)


def _setup() -> tuple[str, str, str]:
    from qbot.secret_store.keychain import KeychainSecretStore

    store = KeychainSecretStore()
    bot, app = store.read(BOT_TOKEN_SECRET), store.read(APP_TOKEN_SECRET)
    with Database(Settings.from_env().db_path).read() as db:
        owner = owners.owner(db, "slack")
    if bot is None or app is None or owner is None:
        pytest.fail("Connect Slack and claim it in Settings → Slack first.")
    return bot, app, owner


def test_slack_answers_as_the_fake_does() -> None:
    async def run() -> None:
        bot, app, owner = _setup()
        web = HttpSlackWeb()
        try:
            check = await check_tokens(web, bot, app)
            assert check.ok, (check.bot_problem, check.app_problem)

            slack = with_rich_text(WebSlackApi(web, bot))
            posted = await slack.post_message(
                SlackMessage(
                    channel=owner,
                    text="qbot contract test:\n| a | b |\n|---|---|\n| 1 | 2 |",
                )
            )
            assert posted.channel.startswith("D")
            await slack.update_message(
                SlackMessage(
                    channel=posted.channel,
                    ts=posted.ts,
                    text="qbot contract test: edited.",
                    blocks=[
                        {"type": "section", "text": {"type": "plain_text", "text": "Edited."}},
                        {
                            "type": "actions",
                            "elements": [
                                {
                                    "type": "button",
                                    "action_id": "contract",
                                    "value": "contract",
                                    "text": {"type": "plain_text", "text": "Does nothing"},
                                }
                            ],
                        },
                    ],
                )
            )

            opened = await web.call("apps.connections.open", app, {})
            assert opened["ok"] is True
            connection = await connect_websocket(opened["url"])
            try:
                hello = json.loads(await asyncio.wait_for(connection.recv(), 15))
                assert hello["type"] == "hello"
            finally:
                await connection.close()

            refused = await web.call("auth.test", "xoxb-not-a-real-token", {})
            assert refused["ok"] is False
            assert refused["error"] == "invalid_auth"
        finally:
            await web.aclose()

    asyncio.run(run())
