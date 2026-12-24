"""Connecting qbot's own Slack app: its manifest, checking the two tokens the Owner pastes, and
Slack's answers in plain words (ported from software-factory's slack-connection.ts and
slack-app.ts). Tokens go in the Authorization header only, never a URL, a log line or an error.
"""

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from qbot.slack.api import SlackWeb

BOT_TOKEN_SECRET = "slack-bot-token"  # noqa: S105 (a name, not a value)
APP_TOKEN_SECRET = "slack-app-token"  # noqa: S105 (a name, not a value)

# What qbot's Slack app needs: mentions and DMs read, messages written, and buttons.
# files:read reads the files on the Owner's messages (qbot#100); files:write posts a chart qbot
# drew as a picture under its answer (qbot#86).
BOT_SCOPES = [
    "app_mentions:read",
    "chat:write",
    "files:read",
    "files:write",
    "im:history",
    "im:write",
]

MANIFEST: dict[str, Any] = {
    "display_information": {
        "name": "qbot",
        "description": "Your own assistant: ask it anything, and decide what it proposes.",
    },
    "features": {
        "app_home": {
            "messages_tab_enabled": True,
            "messages_tab_read_only_enabled": False,
        },
        "bot_user": {"display_name": "qbot", "always_online": True},
    },
    "oauth_config": {"scopes": {"bot": BOT_SCOPES}},
    "settings": {
        "event_subscriptions": {"bot_events": ["app_mention", "message.im"]},
        "interactivity": {"is_enabled": True},
        "org_deploy_enabled": False,
        "socket_mode_enabled": True,
        "token_rotation_enabled": False,
    },
}

APPS_URL = "https://api.slack.com/apps"


def manifest_json() -> str:
    """The manifest as the JSON the Owner pastes into Slack's "From an app manifest" box."""
    return json.dumps(MANIFEST, indent=2)


def new_app_url() -> str:
    """Slack's new-app page with qbot's manifest filled in."""
    return f"{APPS_URL}?new_app=1&manifest_json={quote(json.dumps(MANIFEST))}"


def app_id_from_token(app_token: str) -> str | None:
    """The app's id, which Slack writes into every app-level token (`xapp-1-A0123ABCD-…`). Not a
    secret: it is in the app's settings URL."""
    found = re.match(r"^xapp-\d+-(A[A-Z0-9]+)-", app_token)
    return None if found is None else found.group(1)


def app_settings_url(app_id: str | None) -> str:
    return APPS_URL if app_id is None else f"{APPS_URL}/{quote(app_id)}"


_WHERE = {
    "bot": "Copy the Bot User OAuth Token from the app's OAuth & Permissions page.",
    "app": "Make one under the app's Basic Information → App-Level Tokens, with the "
    "connections:write scope.",
}


def trouble(error: str | None) -> str:
    """A Slack answer nothing more specific explains."""
    if error == "ratelimited":
        return "Slack is limiting requests right now. Wait a minute and try again."
    if error in ("unreachable", "timeout"):
        why = "it didn't answer in time" if error == "timeout" else "the network failed"
        return f"Couldn't reach Slack: {why}. Check this Mac's connection and try again."
    # Slack's codes are short snake_case words; anything else isn't repeated.
    code = f" ({error})" if error is not None and re.fullmatch(r"[a-z0-9_]{1,60}", error) else ""
    return f"Slack refused the request{code}. Try again, or check the app's settings."


def token_problem(kind: str, error: str | None) -> str:
    """Slack's error codes for a token, in plain words."""
    token = "bot token" if kind == "bot" else "app token"
    where = _WHERE[kind]
    if error in ("invalid_auth", "not_authed"):
        return f"Slack doesn't recognise this {token}. {where}"
    if error == "token_revoked":
        return f"This {token} was revoked. {where}"
    if error == "token_expired":
        return f"This {token} has expired. {where}"
    if error == "account_inactive":
        return (
            f"The app behind this {token} was uninstalled, or its workspace is gone. Install the "
            "app again, then copy its new tokens."
        )
    if error == "not_allowed_token_type":
        return f"That's not {'a bot' if kind == 'bot' else 'an app-level'} token. {where}"
    if error == "missing_scope":
        if kind == "app":
            return f"This app token lacks the connections:write scope. {where}"
        return "This bot token lacks a scope Slack needs for the check. Reinstall the app."
    return trouble(error)


@dataclass(frozen=True)
class TokenCheck:
    """Who the tokens connect qbot as, or why each one won't do, in words."""

    bot_problem: str | None = None
    app_problem: str | None = None
    workspace: str = ""
    bot: str = ""
    bot_user_id: str = ""

    @property
    def ok(self) -> bool:
        return self.bot_problem is None and self.app_problem is None


async def check_tokens(web: SlackWeb, bot_token: str, app_token: str) -> TokenCheck:
    """Checks both tokens with Slack before they are saved: the bot token with `auth.test`, the
    app token with `apps.connections.open` (which hands out a Socket Mode address without
    connecting to it)."""
    bot, app = bot_token.strip(), app_token.strip()

    async def bot_check() -> dict[str, Any] | str:
        if not bot.startswith("xoxb-"):
            return (
                f"Paste the bot token. {_WHERE['bot']}"
                if bot == ""
                else (f"A bot token starts with xoxb-. {_WHERE['bot']}")
            )
        return await web.call("auth.test", bot, {})

    async def app_check() -> dict[str, Any] | str:
        if not app.startswith("xapp-"):
            return (
                f"Paste the app token. {_WHERE['app']}"
                if app == ""
                else (f"An app token starts with xapp-. {_WHERE['app']}")
            )
        return await web.call("apps.connections.open", app, {})

    bot_answer, app_answer = await asyncio.gather(bot_check(), app_check())

    def problem(kind: str, answer: dict[str, Any] | str) -> str | None:
        if isinstance(answer, str):
            return answer
        return None if answer.get("ok") else token_problem(kind, _code(answer))

    bot_problem, app_problem = problem("bot", bot_answer), problem("app", app_answer)
    if bot_problem is not None or app_problem is not None or isinstance(bot_answer, str):
        return TokenCheck(bot_problem=bot_problem, app_problem=app_problem)
    return TokenCheck(
        workspace=str(bot_answer.get("team") or "your workspace"),
        bot=str(bot_answer.get("user") or "bot"),
        bot_user_id=str(bot_answer.get("user_id") or ""),
    )


def _code(answer: dict[str, Any]) -> str | None:
    error = answer.get("error")
    return error if isinstance(error, str) else None
