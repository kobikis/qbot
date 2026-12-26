"""The app as Playwright's e2e tests run it (web/playwright.config.ts): real, except that its
data dir starts empty and its secrets go to memory, never the Keychain.

It is only importable from tests/ (uvicorn --app-dir tests), so the service can't run it.
Later tickets wire their fakes (fake Slack…) in here.

The agent runs in-process on the scripted fake model (`qbot.agent.fake_model.demo_script`: a
Plan, then a Markdown answer), through the real gateway, slowly enough for the Chat page's live
progress to be seen. A Task whose text is `track: name = 612 $` tracks that value instead
(`support.schedule_agent`). A spec that needs another script adds to `_model`, which picks a
script by the question's words. The app's timer ticks every second, on the real clock.

A question starting "Send a message:" (web/e2e/inbox.spec.ts) instead calls the test-only
`send_message` tool, which is marked for approval (tests/support/approval_area): its Proposal
waits in the Inbox, and the answer says what the Owner decided.

"Ask me: <question> | <suggested answer>…" calls `ask_owner` (tests/support/question_scripts.py,
web/e2e/questions.spec.ts).

A Task that drafts a Skill (Save as skill under an answer, web/e2e/skills.spec.ts) proposes a
SKILL.md made from the request it learns from (tests/support/skill_model.py).

"Propose a fact: …" and "Show my facts" are Facts' (tests/support/fact_scripts.py,
web/e2e/facts.spec.ts).
"Propose notes: <title> = <text> | …" calls `propose_notes` (tests/support/note_scripts.py,
web/e2e/notes.spec.ts).
"add to lists: …" and "change list value: …" drive qbot's List tools (`support.list_scripts`).

GitHub is a fake in this process (`support.fake_github`: its tokens are known by their shape), for
Settings → GitHub's check and qbot's GitHub tools. "look up github: <query>" and
"look up github ci: owner/name#N" call them (`support.github_scripts`,
web/e2e/github.after.spec.ts).
"recall memory: <words>" calls `recall` and answers with what it found (`support.memory_model`,
web/e2e/memory.spec.ts).

Every MCP connection reaches one fake MCP server with its own OAuth (tests/support/fake_mcp.py),
whatever its address, and the browser reaches its consent page at `/fake-mcp/<host>/…` on this
app. "MCP call: <connection> <title>" calls `<connection>__create_task` with that title, an Ask
call whose Proposal waits in the Inbox (web/e2e/connections.spec.ts).
A connection at gmailmcp.googleapis.com lists a fake Gmail's tools instead (`gmail_tools()`, with
`reply` and `create_draft`). "Draft a reply: <body>" calls `propose_reply` with that body, a Reply
to Dana whose body the Owner edits in the Inbox before Send (web/e2e/replies.spec.ts).
"Confirmed call: <connection> <text>" calls `<connection>__post_update`, which the server asks the
Owner to confirm once they approved it (`support.confirming_model`, web/e2e/confirming.spec.ts).
A connection at scoped.mcp.example offers a scope that only reads beside one that writes, so its
sign-in asks what qbot may do (web/e2e/connections.spec.ts).

The Browser is a fake serving the fixture pages (tests/fixtures/browser, `support.fake_browser`)
at `BROWSER_PAGES`' addresses. "browse: <url> | <step>…" opens the page, takes each step and
answers with what the Browser last showed (`support.browser_model`, web/e2e/browser.spec.ts).

A question with `AGENT_DOWN` in it makes the agent unable to start for `DOWN_FOR` seconds, as when
Docker Desktop stops (qbot#6): Tasks queue, the banner shows, then the queue runs. It disturbs every
Task meanwhile, so only `web/e2e/*.after.spec.ts` (run after every other spec) asks it.

A question with `THROUGH_GATEWAY` in it runs on the agent's real Claude or Ollama client instead
(whichever Settings → Model names), through the gateway to a fake Anthropic and a fake Ollama in
this process (tests/support/fake_anthropic.py, fake_ollama.py). Any loopback address reaches the
fake Ollama. The Keychain stand-in reads a fake Anthropic API key when none is saved, so those
Tasks work whatever other specs do to Settings → Secrets, and specs that expect no secrets still
see none listed. Every Owner's Task on Claude asks the fake Anthropic the routing question first
(`qbot.model.routing`): "routine", or "harder" for a question with `fake_anthropic.HARDER` in it.
"""

import os
import shutil
import time
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
from fastapi import FastAPI
from langchain_core.language_models import BaseChatModel
from starlette.routing import Mount
from starlette.types import Receive, Scope, Send

import support.approval_area
from qbot.agent.fake_model import demo_model
from qbot.agent.model import AgentModels
from qbot.agent.protocol import TaskRequest
from qbot.app import create_app
from qbot.container.docker import DOCKER_NOT_RUNNING
from qbot.gateway import Gateway
from qbot.gateway.anthropic import AnthropicUpstream
from qbot.gateway.tools import ToolRegistry, discover_tools
from qbot.mcp.service import McpNetwork
from qbot.settings import Settings
from qbot.tasks.runner import AgentUnavailable, InProcessAgentRunner, through_gateway
from support.browser_model import browsing_or
from support.confirming_model import ConfirmingChatModel
from support.fact_scripts import fact_script
from support.fake_anthropic import FakeAnthropic
from support.fake_browser import FakeBrowser
from support.fake_github import FakeGitHub
from support.fake_hearing import FakeHearing
from support.fake_mcp import GMAIL_HOST, FakeMcp, gmail_tools, tool
from support.fake_ollama import FakeOllama
from support.fake_slack import FakeSlack, FakeSocketMode
from support.fake_slack import web_transport as slack_transport
from support.fake_telegram import FakeTelegram
from support.fakes import MemorySecretStore
from support.github_scripts import github_script
from support.list_scripts import list_script
from support.memory_model import recall_memory_or
from support.note_scripts import note_script
from support.proposing_model import ProposingChatModel, searching, send_call
from support.question_scripts import question_script
from support.recall_model import recall_or
from support.schedule_agent import track_script
from support.skill_model import drafting_model
from support.todo_scripts import todo_script

# Seconds before each fake model turn, so the e2e tests see the Task working.
MODEL_DELAY = 0.8
# The timer ticks each second, so a Schedule's run starts within a second of its minute.
TIMER_SECONDS = 1.0
# "recall notes: <words>" runs the Note-recalling fake: search_notes, then what it found;
# "recall memory: <words>" the Memory-recalling one: recall, then what it found.
# "browse: <url> | …" the Browsing one: open_page, each step, then what the Browser showed.
_demo = browsing_or(recall_memory_or(recall_or(demo_model(delay=MODEL_DELAY))))
# What the fake Browser serves: a hotel search and its results.
BROWSER_PAGES = {
    "https://stays.example/": "hotel-search.html",
    "https://stays.example/results": "hotel-results.html",
}
SEND = "Send a message:"
MCP_CALL = "MCP call:"
CONFIRMED_CALL = "Confirmed call:"
CONFIRM_HOST = "confirming.mcp.example"
SCOPED_HOST = "scoped.mcp.example"
REPLY = "Draft a reply:"
# "Chart: <title>" draws a year of a share's price under the answer (qbot#84).
CHART = "Chart:"
# A question with this in it takes longer: long enough to write a follow-up while it works.
SLOW = "(slow)"
_slow = demo_model(delay=2.5)
THROUGH_GATEWAY = "[through the gateway]"
# 12,000 tokens in and 500 out a call: $0.029 a call on Sonnet 5.6.
FAKE_USAGE = {"input_tokens": 12_000, "output_tokens": 500}


class E2eSecretStore(MemorySecretStore):
    """Secrets in memory, with a fake Anthropic API key until one is saved."""

    def read(self, name: str) -> str | None:
        value = super().read(name)
        if value is None and name == "anthropic-api-key":
            return "sk-ant-api03-e2e-fake"
        return value


def _model(request: TaskRequest) -> BaseChatModel:
    # Save as skill (web/e2e/skills.spec.ts): the drafting Task proposes a Skill of its request.
    drafting = drafting_model(request)
    if drafting is not None:
        return drafting
    if request.text.startswith(SEND):
        text = request.text.removeprefix(SEND).strip()[:500] or "Hello."
        return ProposingChatModel(calls=[send_call("send-1", "Dana", text)])
    if request.text.startswith(MCP_CALL):
        connection, _, title = request.text.removeprefix(MCP_CALL).strip().partition(" ")
        name = f"{connection}__create_task"
        call = {"name": name, "args": {"title": title[:200]}, "id": "mcp-1"}
        return ProposingChatModel(before=[searching(name)], calls=[call])
    if request.text.startswith(CONFIRMED_CALL):
        connection, _, text = request.text.removeprefix(CONFIRMED_CALL).strip().partition(" ")
        name = f"{connection}__post_update"
        call = {"name": name, "args": {"text": text[:200]}, "id": "post-1"}
        return ConfirmingChatModel(calls=[searching(name), call])
    if request.text.startswith(CHART):
        args = {
            "title": request.text.removeprefix(CHART).strip()[:80] or "A chart",
            "kind": "line",
            "unit": "$",
            "labels": ["Jan", "Mar", "May", "Jul", "Sep", "Nov", "Dec"],
            "series": [
                {"name": "NVDA", "values": [189.21, 172.4, 150.9, 160.5, 142, 131.3, 139.06]}
            ],
            "source": "Yahoo Finance",
        }
        return ProposingChatModel(calls=[{"name": "show_chart", "args": args, "id": "chart-1"}])
    if request.text.startswith(REPLY):
        body = request.text.removeprefix(REPLY).strip()[:2000] or "Thursday works."
        args = {
            "message_id": "message-1",
            "to": "Dana <dana@example.com>",
            "subject": "Re: Lunch",
            "answering": "Dana asks whether lunch on Thursday works.",
            "body": body,
        }
        return ProposingChatModel(calls=[{"name": "propose_reply", "args": args, "id": "reply-1"}])
    if SLOW in request.text:
        return _slow(request)
    asking = question_script(request)
    if asking is not None:
        return asking
    github = github_script(request)
    if github is not None:
        return github
    # `track: name = 612 $` tracks a value (in a Schedule's run); "action items: …" adds to-dos;
    # "Propose a fact: …" and "Show my facts" are Facts'.
    return (
        track_script(request.text, delay=MODEL_DELAY)
        or todo_script(request, delay=MODEL_DELAY)
        or fact_script(request, delay=MODEL_DELAY)
        or list_script(request, delay=MODEL_DELAY)
        or note_script(request)
        or _demo(request)
    )


AGENT_DOWN = "(agent down)"
DOWN_FOR = 6.0
# How often the app asks whether the agent is back (the service: every 5 seconds).
RETRY_EVERY = 0.5


class E2EAgent:
    def __init__(self, gateway: Gateway) -> None:
        real = through_gateway(gateway)

        def model(request: TaskRequest) -> BaseChatModel | AgentModels:
            return real(request) if THROUGH_GATEWAY in request.text else _model(request)

        self._inner = InProcessAgentRunner(gateway, model)
        self._down_until = 0.0
        self._downed: set[str] = set()

    async def prepare(self) -> None:
        if time.monotonic() < self._down_until:
            raise AgentUnavailable(DOCKER_NOT_RUNNING)

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        if AGENT_DOWN in request.text and request.task_id not in self._downed:
            self._downed.add(request.task_id)
            self._down_until = time.monotonic() + DOWN_FOR
        await self.prepare()
        async for line in self._inner.run(request):
            yield line


class _BrowserWay:
    """The fake MCP server as the browser reaches it, at /fake-mcp/<host>/… on this app."""

    def __init__(self, fake: FakeMcp) -> None:
        self._fake = fake

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path: str = scope["path"]
        if not path.startswith("/fake-mcp/"):
            path = "/fake-mcp" + path
        await self._fake({**scope, "path": path, "root_path": ""}, receive, send)


def create_e2e_app() -> FastAPI:
    settings = Settings.from_env()
    if os.environ.get("QBOT_DATA_DIR") is None or settings.data_dir == Settings().data_dir:
        raise SystemExit("The e2e app needs its own QBOT_DATA_DIR.")
    shutil.rmtree(settings.data_dir, ignore_errors=True)
    Path(settings.data_dir).mkdir(parents=True)
    post = tool("post_update", "Posts an update.", properties={"text": {"type": "string"}})
    fake_mcp = FakeMcp(
        host_tools={GMAIL_HOST: gmail_tools(), CONFIRM_HOST: [post]},
        host_scopes={SCOPED_HOST: ["tasks:read", "tasks:write"]},
        confirms={"post_update": "Post this update for **everyone** to see?"},
    )
    origin = settings.origin

    def browser_url(url: str) -> str:
        return f"{origin}/fake-mcp/{url.removeprefix('https://')}"

    app = create_app(
        settings,
        secret_store=E2eSecretStore(),
        agent_runner=E2EAgent,
        gateway_tools=ToolRegistry(
            [*discover_tools().all(), *discover_tools(support.approval_area).all()]
        ),
        timer_seconds=TIMER_SECONDS,
        anthropic=AnthropicUpstream(
            transport=httpx.ASGITransport(FakeAnthropic(usage=FAKE_USAGE).app)
        ),
        ollama_transport=httpx.ASGITransport(FakeOllama().app),
        mcp_network=McpNetwork(transport=httpx.ASGITransport(fake_mcp), browser_url=browser_url),
        github_transport=FakeGitHub().transport(),
        telegram_api=FakeTelegram(),
        slack_transport=slack_transport(slack=FakeSlack()),
        slack_connect=FakeSocketMode().connect,
        browser=FakeBrowser(BROWSER_PAGES),
        hearing=FakeHearing(otherwise="What should I pack for Lisbon?"),
    )
    # Ahead of the UI, which answers every other path.
    app.router.routes.insert(0, Mount("/fake-mcp", app=_BrowserWay(fake_mcp)))
    app.state.tasks.agent.retry_every = RETRY_EVERY
    return app
