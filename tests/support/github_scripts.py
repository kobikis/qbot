"""A fake model that looks things up on GitHub (tests/e2e_app.py, web/e2e/github.after.spec.ts):
- "look up github: <query>" calls github_search, then answers one line a hit, e.g.
  "PR octo-org/widgets#14 Fix the crash on empty input (open, by sam)";
- "look up github ci: owner/name#N" calls github_ci for that pull request, then answers
  "CI for octo-org/widgets PR #14: failure" and each failed check with its link.
A tool's refusal ("GitHub isn't connected, …") is the answer."""

import json
import re
from typing import Any, override

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from qbot.agent.protocol import TaskRequest

SEARCH = re.compile(r"^look up github:\s*(.+)$", re.IGNORECASE)
CI = re.compile(r"^look up github ci:\s*([\w.-]+/[\w.-]+)#(\d+)\s*$", re.IGNORECASE)


def _call(text: str) -> dict[str, Any] | None:
    if (ci := CI.match(text)) is not None:
        return {"name": "github_ci", "args": {"repo": ci[1], "pr": int(ci[2])}, "id": "github-1"}
    if (search := SEARCH.match(text)) is not None:
        args = {"query": search[1].strip(), "limit": 5}
        return {"name": "github_search", "args": args, "id": "github-1"}
    return None


def _answer(name: str, text: str) -> str:
    lines = text.split("\n", 3)
    if len(lines) < 3 or not lines[2].startswith(("[", "{")):
        return text.removeprefix("Refused: ")
    data: Any = json.loads(lines[2])
    if name == "github_ci":
        out = [f"CI for {data['repo']} {data['target']}: {data['result']}"]
        for part in ("checkRuns", "workflowRuns", "statuses"):
            out += [f"{f['name']} {f['link']}" for f in data[part].get("failures", [])]
        return "\n".join(out)
    return (
        "\n".join(
            f"{'PR' if h['kind'] == 'pr' else 'Issue'} {h['repo']}#{h['number']} {h['title']} "
            f"({h['state']}, by {h['author']})"
            for h in data
        )
        or "GitHub found nothing."
    )


class GitHubLookupModel(BaseChatModel):
    @override
    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self

    @property
    @override
    def _llm_type(self) -> str:
        return "github-lookup-fake"

    @override
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        question = next(m for m in reversed(messages) if isinstance(m, HumanMessage))
        asked = messages.index(question)
        results = [m for m in messages[asked:] if isinstance(m, ToolMessage)]
        if not results:
            call = _call(str(question.text).strip())
            reply = AIMessage(content="", tool_calls=[call] if call else [])
        else:
            last = results[-1]
            text = last.content if isinstance(last.content, str) else str(last.content)
            if isinstance(last.content, list):
                blocks: list[Any] = list(last.content)
                text = "".join(b if isinstance(b, str) else str(b.get("text", "")) for b in blocks)
            reply = AIMessage(content=_answer(str(last.name), text))
        return ChatResult(generations=[ChatGeneration(message=reply)])


def github_script(request: TaskRequest) -> BaseChatModel | None:
    return GitHubLookupModel() if _call(request.text.strip()) is not None else None
