"""`save as skill` typed in the web chat: the app answers where the button is. (Slack and
Telegram, #20 and #21, read it under a Task with `qbot.skills.drafts.parse_save_as_skill` and call
`qbot.skills.proposals.save_as_skill`, since there it replies to one answer.)"""

from qbot.chat_commands import ChatCommandContext, ChatReply
from qbot.skills.drafts import parse_save_as_skill

WHERE = "To save an answer as a Skill, press Save as skill under it."


def _save_as_skill(ctx: ChatCommandContext, text: str) -> ChatReply | None:
    if ctx.surface != "web" or parse_save_as_skill(text) is None:
        return None
    return ChatReply(text=WHERE)


commands = [_save_as_skill]
