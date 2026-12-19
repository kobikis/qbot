"""How much of a model's context a Conversation may fill before deepagents summarises it.

The agent gets this with each Task (`TaskRequest.context_tokens`) and gives it to deepagents as
the model's `max_input_tokens`: deepagents then summarises the older turns once a call reaches
85% of it, keeping the latest 10% as they were.

On Claude it is the model's context, at most `CONTEXT_CAP`: past about 200k input tokens a call
costs more per token, and one such call would use up most of a Task's budget. On Ollama it is
None: the agent's Ollama model already says its input limit (from the `num_ctx` the app found,
`ModelChoice.context_tokens`, less the room kept for the answer).
"""

from qbot.agent.protocol import ModelChoice

CONTEXT_CAP = 200_000
# Every Claude model takes at least this many input tokens.
CLAUDE_CONTEXT = 200_000


def context_tokens(model: ModelChoice) -> int | None:
    match model.provider:
        case "anthropic":
            return min(CLAUDE_CONTEXT, CONTEXT_CAP)
        case "ollama":
            return None
