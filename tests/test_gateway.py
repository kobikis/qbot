"""The gateway: the agent's only way out (ADR-0001). It refuses everything but a running Task's
calls, and adds the Owner's key to the model call itself."""

import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from qbot.gateway import NO_BROWSERS, NO_KEY_GIVEN, NOT_LOCAL, NOT_SERVED, WRONG_HOST, Gateway
from qbot.gateway.anthropic import NO_KEY, THINKING_BINDING_BETA, AnthropicUpstream
from qbot.settings import Settings
from support.fakes import MemorySecretStore
from support.gateway import agent_client, make_gateway, open_task

OWNER_KEY = "sk-ant-planted-owner-key-0001"


@pytest.fixture
def secret_store() -> MemorySecretStore:
    store = MemorySecretStore()
    store.write("anthropic-api-key", OWNER_KEY)
    return store


@pytest.fixture
def gateway(settings: Settings, secret_store: MemorySecretStore) -> Gateway:
    return make_gateway(settings, secret_store)


def _message_call(model: str = "claude-sonnet-5-5", **extra: Any) -> dict[str, Any]:
    return {
        "model": model,
        "max_tokens": 10,
        "messages": [{"role": "user", "content": "hi"}],
        **extra,
    }


# --- Refusals ---


def test_an_unknown_path_is_refused(gateway: Gateway) -> None:
    with agent_client(gateway, open_task(gateway)) as client:
        for method, path in [
            ("POST", "/api/tasks"),
            ("GET", "/checkpoints/get"),
            ("POST", "/github/repos"),
            ("POST", "/"),
        ]:
            response = client.request(method, path, json={})
            assert response.status_code == 404, path
            assert response.json() == {"detail": NOT_SERVED}


def test_a_call_without_a_running_tasks_key_is_refused(gateway: Gateway) -> None:
    grant = open_task(gateway)
    with agent_client(gateway, None) as client:
        assert client.post("/tools/list", json={}).json() == {"detail": NO_KEY_GIVEN}
        wrong = client.post("/tools/list", json={}, headers={"authorization": "Bearer nope"})
        assert wrong.status_code == 401
        assert client.post("/tools/list", json={}, headers={"x-api-key": grant.key}).is_success

    gateway.close(grant)
    with agent_client(gateway, grant) as client:
        response = client.post("/tools/list", json={})
    assert response.status_code == 401
    assert response.json() == {"detail": NO_KEY_GIVEN}


@pytest.mark.parametrize(
    "host", ["host.docker.internal:3180", "localhost:3180", "127.0.0.1:3180", "evil.example"]
)
def test_a_host_name_other_than_the_gateways_is_refused(gateway: Gateway, host: str) -> None:
    with agent_client(gateway, open_task(gateway), host=host) as client:
        response = client.post("/tools/list", json={})

    assert response.status_code == 403
    assert response.json() == {"detail": WRONG_HOST}


def test_a_caller_off_this_mac_is_refused(gateway: Gateway) -> None:
    grant = open_task(gateway)
    with TestClient(
        gateway.app,
        base_url="http://qbot-gateway:8080",
        client=("192.168.1.20", 40000),
        headers={"authorization": f"Bearer {grant.key}"},
    ) as client:
        response = client.post("/tools/list", json={})

    assert response.status_code == 403
    assert response.json() == {"detail": NOT_LOCAL}


@pytest.mark.parametrize(
    "header", [{"origin": "http://localhost:3100"}, {"sec-fetch-site": "cross-site"}]
)
def test_a_browser_is_refused_even_with_a_key(gateway: Gateway, header: dict[str, str]) -> None:
    with agent_client(gateway, open_task(gateway), **header) as client:
        response = client.post("/tools/list", json={})

    assert response.status_code == 403
    assert response.json() == {"detail": NO_BROWSERS}


def test_the_upstream_is_anthropic_or_a_loopback_fake_only() -> None:
    assert AnthropicUpstream("https://api.anthropic.com").base == "https://api.anthropic.com"
    assert AnthropicUpstream("http://127.0.0.1:9999").base == "http://127.0.0.1:9999"
    for base in ["https://evil.example", "http://api.anthropic.com", "https://127.0.0.1:1"]:
        with pytest.raises(ValueError, match=r"api\.anthropic\.com or a loopback fake"):
            AnthropicUpstream(base)


# --- The model call ---


def test_the_model_call_is_forwarded_to_anthropic_with_the_owners_key_added(
    settings: Settings, secret_store: MemorySecretStore
) -> None:
    seen: list[httpx.Request] = []

    def anthropic(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "msg_1"}, headers={"request-id": "req_1"})

    gateway = make_gateway(settings, secret_store, upstream=anthropic)
    grant = open_task(gateway)
    with agent_client(gateway, None, **{"x-api-key": grant.key}) as client:
        response = client.post(
            "/anthropic/v1/messages",
            json=_message_call(),
            headers={"anthropic-version": "2023-06-01", "cookie": "a=b", "x-other": "1"},
        )

    assert response.status_code == 200
    assert response.json() == {"id": "msg_1"}
    assert response.headers["request-id"] == "req_1"
    [forwarded] = seen
    assert str(forwarded.url) == "https://api.anthropic.com/v1/messages"
    assert forwarded.headers["x-api-key"] == OWNER_KEY
    assert forwarded.headers["anthropic-version"] == "2023-06-01"
    assert "authorization" not in forwarded.headers
    assert "cookie" not in forwarded.headers
    assert "x-other" not in forwarded.headers
    assert grant.key not in str(forwarded.headers) + forwarded.content.decode()
    # As the agent sent it, except that thinking whose prefix changed is dropped, not refused.
    drop = {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
    assert json.loads(forwarded.content) == {**_message_call(), "thinking": drop}
    assert forwarded.headers["anthropic-beta"] == THINKING_BINDING_BETA


def test_a_streamed_answer_passes_through(
    settings: Settings, secret_store: MemorySecretStore
) -> None:
    events = b"event: message_start\ndata: {}\n\nevent: message_stop\ndata: {}\n\n"

    def anthropic(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=events, headers={"content-type": "text/event-stream"})

    gateway = make_gateway(settings, secret_store, upstream=anthropic)
    with agent_client(gateway, open_task(gateway)) as client:
        response = client.post("/anthropic/v1/messages", json=_message_call(stream=True))

    assert response.headers["content-type"] == "text/event-stream"
    assert response.content == events


def test_model_calls_the_gateway_doesnt_allow_are_refused(gateway: Gateway) -> None:
    with agent_client(gateway, open_task(gateway)) as client:
        other_model = client.post("/anthropic/v1/messages", json=_message_call("claude-opus-5-5"))
        mcp = client.post(
            "/anthropic/v1/messages", json=_message_call(mcp_servers=[{"url": "https://x"}])
        )
        other_api = client.post("/anthropic/v1/files", json=_message_call())
        not_json = client.post("/anthropic/v1/messages", content=b"[1, 2]")

    assert other_model.status_code == 403
    assert other_model.json() == {"detail": "This Task runs on claude-sonnet-5-5 only."}
    assert mcp.status_code == 403
    assert other_api.status_code == 404
    assert not_json.status_code == 400


def test_without_an_anthropic_key_the_model_call_says_where_to_add_one(
    settings: Settings,
) -> None:
    gateway = make_gateway(settings, MemorySecretStore())
    with agent_client(gateway, open_task(gateway)) as client:
        response = client.post("/anthropic/v1/messages", json=_message_call())

    assert response.status_code == 503
    assert response.json() == {"detail": NO_KEY}


# --- Checkpoints ---


def _put(client: TestClient, checkpoint_id: str, blob: bytes = b"state") -> None:
    import base64

    response = client.post(
        "/checkpoints/put",
        json={
            "checkpoint_ns": "",
            "checkpoint_id": checkpoint_id,
            "parent_id": None,
            "type": "msgpack",
            "checkpoint": base64.b64encode(blob).decode(),
            "metadata_type": "msgpack",
            "metadata": base64.b64encode(b"meta").decode(),
        },
    )
    assert response.status_code == 200, response.text


def test_checkpoints_are_saved_and_read_for_the_tasks_own_thread_only(gateway: Gateway) -> None:
    mine, theirs = open_task(gateway, "task-1"), open_task(gateway, "task-2")
    with agent_client(gateway, mine) as client:
        _put(client, "0001")
        _put(client, "0002")
        latest = client.post("/checkpoints/get", json={"checkpoint_ns": ""}).json()
        listed = client.post("/checkpoints/list", json={}).json()
    with agent_client(gateway, theirs) as client:
        other = client.post("/checkpoints/get", json={"checkpoint_ns": ""}).json()

    assert latest["checkpoint"]["checkpoint_id"] == "0002"
    assert [c["checkpoint_id"] for c in listed["checkpoints"]] == ["0002", "0001"]
    assert other == {"checkpoint": None}


def test_a_checkpoint_call_that_doesnt_fit_is_refused(gateway: Gateway) -> None:
    with agent_client(gateway, open_task(gateway)) as client:
        extra = client.post("/checkpoints/get", json={"checkpoint_ns": "", "thread_id": "x"})
        bad_id = client.post("/checkpoints/get", json={"checkpoint_ns": "", "checkpoint_id": "../"})

    assert extra.status_code == 422
    assert bad_id.status_code == 422
