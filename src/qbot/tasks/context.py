"""How much of a model's context a Conversation may fill before deepagents summarises it.

The agent gets this with each Task (`TaskRequest.context_tokens`) and gives it to deepagents as
the model's `max_input_tokens`: deepagents then summarises the older turns once a call reaches
85% of it, keeping the latest 10% as they were.

It is the model's context, at most `CONTEXT_CAP`: past about 200k input tokens a Claude call
costs more per token, and one such call would use up most of a Task's budget.
"""

from qbot.agent.protocol import ModelChoice

CONTEXT_CAP = 200_000
# Every Claude model takes at least this many input tokens.
CLAUDE_CONTEXT = 200_000


def context_tokens(model: ModelChoice) -> int:
    match model.provider:
        case "anthropic":
            return min(CLAUDE_CONTEXT, CONTEXT_CAP)
