"""The model a Task runs on, chosen from Settings → Model when the Task starts, so a change takes
effect on the next Task.

On Claude: the model (`qbot.model.routing`: the routine model, the model for harder requests, or
the one the Owner named) and its per-Task budget, unless this month's spend has reached the
monthly limit (`qbot.model.monthly`). A request routed to the model for harder requests hands its
Subagents the routine model. The routing question is asked here, through the app's own Anthropic
client with the Owner's key, never through the agent; what it used is the Task's. On Ollama: the
model, after asking Ollama about it (it must still be there, run on this Mac and use tools), with
`context_tokens` set from its context size, because deepagents can't learn it from Ollama: the
agent sets `num_ctx` and its summarisation thresholds from it.
"""

import asyncio
from dataclasses import dataclass

from pydantic import TypeAdapter

from qbot.agent.protocol import ModelChoice
from qbot.db import Database
from qbot.deps import Clock
from qbot.gateway.anthropic import ANTHROPIC_KEY_SECRET, AnthropicUpstream
from qbot.gateway.usage import Usage
from qbot.model import monthly, routing
from qbot.model import settings as stored
from qbot.model.catalog import FULL_EFFORT, claude_label, ollama_base, ollama_model_problem
from qbot.model.ollama import Ollama, OllamaUnreachable
from qbot.secret_store import SecretError, SecretStore
from qbot.time_zone import owner_zone

PICK_AGAIN = "Pick one in Settings → Model."


class ModelUnavailable(Exception):
    """The Task can't run on the chosen model. The message is the Owner's words."""


@dataclass(frozen=True)
class TaskModel:
    choice: ModelChoice
    # What the Owner sees under the answer: "Sonnet 5.6", "qwen3:8b on Ollama".
    label: str
    budget_usd: float | None = None
    ollama_base: str | None = None
    # What its Subagents run on, when that isn't `choice`: a harder request's, the routine model.
    subagent_model: ModelChoice | None = None


_TASK_MODEL = TypeAdapter(TaskModel)


def dump_task_model(model: TaskModel) -> str:
    """The Task's model as JSON, kept with the Task so its later runs run on it too."""
    return _TASK_MODEL.dump_json(model).decode()


def load_task_model(text: str) -> TaskModel:
    return _TASK_MODEL.validate_json(text)


@dataclass(frozen=True)
class ChosenModel:
    model: TaskModel
    # What the routing question used, if it was asked: part of the Task's cost.
    question: Usage | None = None


def _on_claude(name: str, *, everyday: bool = False) -> ModelChoice:
    effort = routing.EVERYDAY_EFFORT if everyday else FULL_EFFORT.get(name)
    return ModelChoice(provider="anthropic", name=name, effort=effort)


class TaskModels:
    def __init__(
        self,
        database: Database,
        ollama: Ollama,
        *,
        anthropic: AnthropicUpstream,
        secret_store: SecretStore,
        clock: Clock,
    ) -> None:
        self._database = database
        self._ollama = ollama
        self._anthropic = anthropic
        self._secret_store = secret_store
        self._clock = clock

    async def for_task(
        self, text: str, *, origin: routing.Origin = "owner", named: str | None = None
    ) -> ChosenModel:
        """The model a Task for `text` runs on: from `origin`, and the Claude model the Owner
        `named` for it, if any. Raises `ModelUnavailable` (in words) if it can't run."""
        now, zone = self._clock(), owner_zone()
        with self._database.read() as db:
            current = stored.load(db)
            spent = monthly.spent_usd(db, now, zone)
        if current.provider == "ollama":
            if named is not None and origin == "owner":
                raise ModelUnavailable(routing.OLLAMA_REFUSAL)
            return ChosenModel(await self._on_ollama(current))
        if spent >= current.monthly_limit_usd:
            raise ModelUnavailable(
                monthly.limit_reached(spent, current.monthly_limit_usd, now, zone)
            )
        question: Usage | None = None
        everyday = harder = False
        if named is not None:
            name = named
        elif origin != "owner":
            name = current.routine_model
        elif current.harder_model == current.routine_model:
            # Either answer would name this model: the Owner isn't kept waiting for one.
            name, everyday = current.routine_model, True
        else:
            harder, question = await self._harder(text, current.routine_model)
            name = current.harder_model if harder else current.routine_model
            everyday = not harder
        return ChosenModel(
            TaskModel(
                choice=_on_claude(name, everyday=everyday),
                label=claude_label(name),
                budget_usd=current.task_budget_usd,
                subagent_model=_on_claude(current.routine_model) if harder else None,
            ),
            question,
        )

    async def _harder(self, text: str, routine_model: str) -> tuple[bool, Usage | None]:
        """Whether the routine model calls the request harder (True if it can't say), and what
        asking it used."""
        try:
            key = await asyncio.to_thread(self._secret_store.read, ANTHROPIC_KEY_SECRET)
        except SecretError:
            key = None
        if not key:
            return True, None
        answer = await self._anthropic.brief_answer(
            key,
            routine_model,
            system=routing.CLASSIFY_SYSTEM,
            text=routing.classify_message(text),
            max_tokens=routing.CLASSIFY_MAX_TOKENS,
        )
        if answer is None:
            return True, None
        return routing.is_harder(answer.text), answer.usage

    async def _on_ollama(self, current: stored.ModelSettings) -> TaskModel:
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
