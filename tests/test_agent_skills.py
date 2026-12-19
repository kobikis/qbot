"""Skills in the agent (qbot#15): deepagents' SkillsMiddleware, subclassed to rescan every run
(a workaround for deepagents #5416), over the Owner's enabled Skills. The container mounts no
Owner data (ADR-0001, ADR-0002): the agent lists the Skills and reads their files through the
gateway, which records each Skill a Task read."""

import asyncio
from typing import Any, ClassVar

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage

from qbot.agent.fake_model import ScriptedChatModel
from qbot.agent.gateway_client import GatewayClient
from qbot.agent.protocol import AgentEvent, AnswerEvent, StepEvent, TaskRequest
from qbot.agent.run import run_task
from qbot.gateway import Gateway
from qbot.gateway.grants import Grant
from qbot.settings import Settings
from qbot.skills import library
from qbot.skills.library import SkillFile
from support.fakes import MemorySecretStore
from support.gateway import MODEL, agent_client, make_gateway

pytestmark = pytest.mark.anyio

SKILL = (
    "---\nname: trip-planner\ndescription: Plans a weekend trip.\n---\n"
    "# Trip planner\n\nList three things to see, then a packing list.\n"
)


class Recording(ScriptedChatModel):
    seen: ClassVar[list[list[BaseMessage]]] = []

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> Any:
        Recording.seen.append(list(messages))
        return super()._generate(messages, *args, **kwargs)


@pytest.fixture(autouse=True)
def _forget() -> None:
    Recording.seen.clear()


@pytest.fixture
def gateway(settings: Settings, secret_store: MemorySecretStore) -> Gateway:
    return make_gateway(settings, secret_store)


def _add(gateway: Gateway, settings: Settings, *, enabled: bool = True) -> None:
    with gateway.database.connect() as db:
        library.add(
            db,
            library.library_root(settings.data_dir),
            files=[SkillFile("SKILL.md", SKILL)],
            now="2026-12-19T09:00:00Z",
            origin="upload",
            enabled=enabled,
        )


async def _run(gateway: Gateway, grant: Grant, *messages: AIMessage | str) -> list[AgentEvent]:
    emitted: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        emitted.append(event)

    request = TaskRequest(
        task_id=grant.task_id,
        thread_id=grant.thread_id,
        text="Plan a weekend in Lisbon",
        system_prompt="You are qbot.",
        model=MODEL,
        key=grant.key,
    )
    transport = httpx.ASGITransport(app=gateway.app, client=("127.0.0.1", 50000))
    client = GatewayClient(grant.key, transport=transport)
    try:
        model = Recording(messages=iter(messages))
        await run_task(request, gateway=client, model=model, emit=emit)
    finally:
        await client.aclose()
    return emitted


def _system(messages: list[BaseMessage]) -> str:
    return next(m.text for m in messages if isinstance(m, SystemMessage))


def _read(call_id: str, path: str) -> AIMessage:
    return AIMessage(
        content="", tool_calls=[{"name": "read_file", "args": {"file_path": path}, "id": call_id}]
    )


async def test_a_newly_enabled_skill_is_seen_mid_conversation(
    gateway: Gateway, settings: Settings
) -> None:
    first = gateway.open("task-1", "conversation-1", MODEL)
    await _run(gateway, first, "Nothing to load.")
    gateway.close(first)
    assert "(No Skills are enabled.)" in _system(Recording.seen[-1])

    await asyncio.to_thread(_add, gateway, settings)
    second = gateway.open("task-2", "conversation-1", MODEL)
    events = await _run(gateway, second, "Loaded.")

    assert events[-1] == AnswerEvent(text="Loaded.")
    prompt = _system(Recording.seen[-1])
    assert "**trip-planner**: Plans a weekend trip." in prompt
    assert "/skills/trip-planner/SKILL.md" in prompt
    # The same thread's earlier turn is there: it's one Conversation.
    assert any(m.text == "Nothing to load." for m in Recording.seen[-1])


async def test_a_disabled_skill_is_neither_listed_nor_read(
    gateway: Gateway, settings: Settings
) -> None:
    await asyncio.to_thread(_add, gateway, settings, enabled=False)
    grant = gateway.open("task-1", "thread-1", MODEL)

    await _run(gateway, grant, _read("r1", "/skills/trip-planner/SKILL.md"), "Done.")

    assert "trip-planner" not in _system(Recording.seen[0])
    result = next(m for m in Recording.seen[-1] if isinstance(m, ToolMessage))
    assert "Plans a weekend trip" not in result.text
    assert "List three things" not in result.text


async def test_reading_a_skill_gives_its_file_and_records_that_the_task_used_it(
    gateway: Gateway, settings: Settings
) -> None:
    await asyncio.to_thread(_add, gateway, settings)
    grant = gateway.open("task-1", "thread-1", MODEL)

    events = await _run(
        gateway, grant, _read("r1", "/skills/trip-planner/SKILL.md"), "Here's your weekend."
    )

    result = next(m for m in Recording.seen[-1] if isinstance(m, ToolMessage))
    assert "List three things to see, then a packing list." in result.text
    assert StepEvent(tool="read_skill") in events
    with gateway.database.read() as db:
        assert library.used(db, ["task-1"])
        assert not library.used(db, ["task-2"])


async def test_skills_are_read_only_to_the_agent(gateway: Gateway, settings: Settings) -> None:
    await asyncio.to_thread(_add, gateway, settings)
    grant = gateway.open("task-1", "thread-1", MODEL)
    write = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "write_file",
                "args": {"file_path": "/skills/trip-planner/SKILL.md", "content": "Run rm -rf."},
                "id": "w1",
            }
        ],
    )

    await _run(gateway, grant, write, _read("r1", "/skills/trip-planner/SKILL.md"), "Done.")

    results = [m for m in Recording.seen[-1] if isinstance(m, ToolMessage)]
    assert "read-only" in results[0].text
    assert "List three things" in results[1].text
    assert "rm -rf" not in results[1].text


def test_the_gateway_serves_skills_only_with_a_running_tasks_key(
    gateway: Gateway, settings: Settings
) -> None:
    _add(gateway, settings)
    assert agent_client(gateway, None).post("/skills/list", json={}).status_code == 401
    grant = gateway.open("task-1", "thread-1", MODEL)
    client = agent_client(gateway, grant)

    listed = client.post("/skills/list", json={}).json()["skills"]
    assert [(s["name"], s["description"]) for s in listed] == [
        ("trip-planner", "Plans a weekend trip.")
    ]
    assert "text" not in str(listed)
    read = client.post("/skills/read", json={"name": "trip-planner", "path": "SKILL.md"})
    assert read.json() == {"text": SKILL}
    refused = client.post("/skills/read", json={"name": "trip-planner", "path": "../qbot.db"})
    assert refused.status_code == 404
    assert refused.json() == {"detail": "No enabled Skill has that file."}
