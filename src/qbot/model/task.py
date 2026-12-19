"""The model a Task runs on, chosen from Settings → Model when the Task starts, so a change takes
effect on the next Task.

On Claude: the model and its per-Task budget. On Ollama: the model, after asking Ollama about it
(it must still be there, run on this Mac and use tools), with `context_tokens` set from its
context size, because deepagents can't learn it from Ollama: the agent sets `num_ctx` and its
summarisation thresholds from it.
"""

from dataclasses import dataclass

from pydantic import TypeAdapter

from qbot.agent.protocol import ModelChoice
from qbot.db import Database
from qbot.model import settings as stored
from qbot.model.catalog import claude_label, ollama_base, ollama_model_problem
from qbot.model.ollama import Ollama, OllamaUnreachable

PICK_AGAIN = "Pick one in Settings → Model."


class ModelUnavailable(Exception):
    """The Task can't run on the chosen model. The message is the Owner's words."""


@dataclass(frozen=True)
class TaskModel:
    choice: ModelChoice
    # What the Owner sees under the answer: "Sonnet 5.5", "qwen3:8b on Ollama".
    label: str
    budget_usd: float | None = None
    ollama_base: str | None = None


_TASK_MODEL = TypeAdapter(TaskModel)


def dump_task_model(model: TaskModel) -> str:
    """The Task's model as JSON, kept with the Task so its later runs run on it too."""
    return _TASK_MODEL.dump_json(model).decode()


def load_task_model(text: str) -> TaskModel:
    return _TASK_MODEL.validate_json(text)


class TaskModels:
    def __init__(self, database: Database, ollama: Ollama) -> None:
        self._database = database
        self._ollama = ollama

    async def for_task(self) -> TaskModel:
        with self._database.connect() as db:
            current = stored.load(db)
        if current.provider == "anthropic":
            return TaskModel(
                choice=ModelChoice(provider="anthropic", name=current.claude_model),
                label=claude_label(current.claude_model),
                budget_usd=current.task_budget_usd,
            )
        base = ollama_base(current.ollama_url)
        model = current.ollama_model
        if base is None or model is None or ollama_model_problem(model) is not None:
            raise ModelUnavailable(f"qbot has no local model to run on. {PICK_AGAIN}")
        try:
            details = await self._ollama.details(base, model)
        except OllamaUnreachable as error:
            raise ModelUnavailable(str(error)) from None
        if details is None:
            raise ModelUnavailable(
                f"Ollama doesn't have {model} any more: pull it with `ollama pull {model}`, or "
                "pick another in Settings → Model."
            )
        if details.remote:
            raise ModelUnavailable(
                f"{model} runs on ollama.com, not this Mac, so qbot won't send it what it reads. "
                + PICK_AGAIN
            )
        if not details.tools:
            raise ModelUnavailable(
                f"{model} can't use tools, which qbot's Tasks need. Pick another in "
                "Settings → Model."
            )
        return TaskModel(
            choice=ModelChoice(
                provider="ollama", name=model, context_tokens=details.context_tokens
            ),
            label=f"{model} on Ollama",
            ollama_base=base,
        )
