"""Settings → Model: Claude (API key, model, per-Task budget) or Ollama (address, model), and the
checks: one minimal request to Claude, Ollama's model list. Fake Anthropic and Ollama only."""

import shutil
import threading
from collections.abc import Iterator
from importlib.resources import files
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from qbot.db import Database
from qbot.gateway.anthropic import AnthropicUpstream
from qbot.model import settings as model_settings
from qbot.settings import Settings
from support.authenticator import SoftAuthenticator
from support.clients import local_client, register_owner
from support.fake_anthropic import FakeAnthropic
from support.fake_ollama import FakeOllama
from support.fakes import MemorySecretStore

KEY = "sk-ant-api03-a-key-that-works"


@pytest.fixture
def fake_anthropic() -> FakeAnthropic:
    return FakeAnthropic()


@pytest.fixture
def fake_ollama() -> FakeOllama:
    return FakeOllama()


@pytest.fixture
def model_owner(
    settings: Settings,
    secret_store: MemorySecretStore,
    authenticator: SoftAuthenticator,
    fake_anthropic: FakeAnthropic,
    fake_ollama: FakeOllama,
) -> Iterator[TestClient]:
    with local_client(
        settings,
        secret_store=secret_store,
        anthropic=AnthropicUpstream(transport=httpx.ASGITransport(fake_anthropic.app)),
        ollama_transport=httpx.ASGITransport(fake_ollama.app),
    ) as client:
        register_owner(client, authenticator)
        yield client


def _put(client: TestClient, **body: Any) -> Any:
    return client.put("/api/model", json=body)


def test_the_model_starts_as_claude_haiku_then_sonnet_with_a_dollar_a_task_and_10_a_month(
    model_owner: TestClient,
) -> None:
    model = model_owner.get("/api/model").json()

    assert model["provider"] == "anthropic"
    assert model["routineModel"] == "claude-haiku-5-5"
    assert model["harderModel"] == "claude-sonnet-5-6"
    assert model["taskBudgetUsd"] == 1
    assert model["monthlyLimitUsd"] == 10
    assert model["monthSpentUsd"] == 0
    assert model["ollamaUrl"] == "http://127.0.0.1:11434"
    assert model["ollamaModel"] is None
    assert model["keySaved"] is False
    assert model["keyCheck"] is None
    assert [m["id"] for m in model["claudeModels"]] == [
        "claude-haiku-5-5",
        "claude-sonnet-5-6",
        "claude-opus-5-5",
    ]
    assert model["claudeModels"][1] == {
        "id": "claude-sonnet-5-6",
        "label": "Sonnet 5.6",
        "note": "Balanced: good answers at a moderate cost",
    }
    assert model["budgetBounds"] == {"min": 0.05, "max": 20, "default": 1}
    assert model["monthlyLimitBounds"] == {"min": 1, "max": 500, "default": 10}


def test_saving_claude_keeps_both_models_the_budget_and_the_monthly_limit(
    model_owner: TestClient,
) -> None:
    saved = _put(
        model_owner,
        provider="anthropic",
        routineModel="claude-sonnet-5-6",
        harderModel="claude-opus-5-5",
        taskBudgetUsd=2.5,
        monthlyLimitUsd=25.5,
    )

    assert saved.status_code == 200, saved.text
    model = model_owner.get("/api/model").json()
    assert model["routineModel"] == "claude-sonnet-5-6"
    assert model["harderModel"] == "claude-opus-5-5"
    assert model["taskBudgetUsd"] == 2.5
    assert model["monthlyLimitUsd"] == 25.5


def test_saving_part_of_claude_keeps_the_rest(model_owner: TestClient) -> None:
    _put(model_owner, provider="anthropic", harderModel="claude-opus-5-5", monthlyLimitUsd=40)

    saved = _put(model_owner, provider="anthropic", taskBudgetUsd=2).json()

    assert saved["routineModel"] == "claude-haiku-5-5"
    assert saved["harderModel"] == "claude-opus-5-5"
    assert saved["monthlyLimitUsd"] == 40


@pytest.mark.parametrize(
    ("body", "words"),
    [
        ({"taskBudgetUsd": 0.01}, "The Task budget is from $0.05 to $20."),
        ({"taskBudgetUsd": 21}, "The Task budget is from $0.05 to $20."),
        ({"taskBudgetUsd": 1.234}, "The Task budget is in whole cents, like 1 or 2.50."),
        ({"monthlyLimitUsd": 0.5}, "The monthly limit is from $1 to $500."),
        ({"monthlyLimitUsd": 501}, "The monthly limit is from $1 to $500."),
        ({"monthlyLimitUsd": 10.001}, "The monthly limit is in whole cents, like 10 or 25.50."),
        (
            {"routineModel": "claude-3-opus"},
            "qbot's Claude model is claude-haiku-5-5, claude-sonnet-5-6 or claude-opus-5-5.",
        ),
        (
            {"harderModel": "gpt-5"},
            "qbot's Claude model is claude-haiku-5-5, claude-sonnet-5-6 or claude-opus-5-5.",
        ),
    ],
)
def test_a_wrong_claude_setting_is_refused_in_words(
    model_owner: TestClient, body: dict[str, Any], words: str
) -> None:
    refused = _put(model_owner, provider="anthropic", **body)

    assert refused.status_code == 400
    assert refused.json()["detail"] == words
    model = model_owner.get("/api/model").json()
    assert (model["taskBudgetUsd"], model["monthlyLimitUsd"]) == (1, 10)
    assert (model["routineModel"], model["harderModel"]) == (
        "claude-haiku-5-5",
        "claude-sonnet-5-6",
    )


def test_saving_ollama_keeps_its_address_and_model(model_owner: TestClient) -> None:
    saved = _put(
        model_owner,
        provider="ollama",
        ollamaUrl=" http://localhost:11500/ ",
        ollamaModel="qwen3:8b",
    )

    assert saved.status_code == 200, saved.text
    model = model_owner.get("/api/model").json()
    assert model["provider"] == "ollama"
    assert model["ollamaUrl"] == "http://localhost:11500"
    assert model["ollamaModel"] == "qwen3:8b"
    # Claude's settings stay as they were, for switching back.
    assert model["routineModel"] == "claude-haiku-5-5"
    assert model["harderModel"] == "claude-sonnet-5-6"


@pytest.mark.parametrize(
    ("body", "words"),
    [
        (
            {"ollamaUrl": "http://192.168.1.5:11434", "ollamaModel": "qwen3:8b"},
            "Ollama's address must be on this Mac: http on 127.0.0.1, localhost or [::1], "
            "like http://127.0.0.1:11434.",
        ),
        (
            {"ollamaUrl": "https://127.0.0.1:11434", "ollamaModel": "qwen3:8b"},
            "Ollama's address must be on this Mac: http on 127.0.0.1, localhost or [::1], "
            "like http://127.0.0.1:11434.",
        ),
        (
            {"ollamaUrl": "http://127.0.0.1:11434/api", "ollamaModel": "qwen3:8b"},
            "Ollama's address must be on this Mac: http on 127.0.0.1, localhost or [::1], "
            "like http://127.0.0.1:11434.",
        ),
        (
            {"ollamaUrl": "http://127.0.0.1:11434", "ollamaModel": "gpt-oss:120b-cloud"},
            "That's one of Ollama's cloud models, which sends what it reads to ollama.com. "
            "Pick a model that runs on this Mac.",
        ),
        (
            {"ollamaUrl": "http://127.0.0.1:11434", "ollamaModel": "no spaces please"},
            "The local model is a model name as Ollama lists it, like llama3.2 or qwen3:8b.",
        ),
        (
            {"ollamaUrl": "http://127.0.0.1:11434"},
            "Pick a local model first: Check Ollama lists the ones it has.",
        ),
    ],
)
def test_a_wrong_ollama_setting_is_refused_in_words(
    model_owner: TestClient, body: dict[str, Any], words: str
) -> None:
    refused = _put(model_owner, provider="ollama", **body)

    assert refused.status_code == 400
    assert refused.json()["detail"] == words
    assert model_owner.get("/api/model").json()["provider"] == "anthropic"


# --- The API key ---


def test_the_api_key_goes_to_the_keychain_and_is_never_sent_back(
    model_owner: TestClient, secret_store: MemorySecretStore
) -> None:
    saved = model_owner.put("/api/model/key", json={"apiKey": f"  {KEY}\n"})

    assert saved.status_code == 200, saved.text
    assert secret_store.read("anthropic-api-key") == KEY
    assert saved.json()["keySaved"] is True
    assert KEY not in model_owner.get("/api/model").text
    # It is listed with the other secrets, by name.
    assert [s["name"] for s in model_owner.get("/api/secrets").json()] == ["anthropic-api-key"]

    removed = model_owner.delete("/api/model/key")
    assert removed.status_code == 200
    assert removed.json()["keySaved"] is False
    assert secret_store.read("anthropic-api-key") is None
    assert model_owner.get("/api/secrets").json() == []


@pytest.mark.parametrize(
    ("value", "words"),
    [
        (
            "sk-ant-oat01-a-subscription-token",
            "That's a Claude subscription token, not an Anthropic API key. Make an API key in "
            "the Claude Console.",
        ),
        (
            "not-a-key",
            "That isn't an Anthropic API key (they start sk-ant-). Make one in the Claude Console.",
        ),
        ("", "Paste an Anthropic API key first."),
    ],
)
def test_something_other_than_an_api_key_is_refused_without_repeating_it(
    model_owner: TestClient, secret_store: MemorySecretStore, value: str, words: str
) -> None:
    refused = model_owner.put("/api/model/key", json={"apiKey": value})

    assert refused.status_code == 400
    assert refused.json()["detail"] == words
    assert secret_store.read("anthropic-api-key") is None


def test_check_sends_claude_one_minimal_request_on_its_cheapest_model(
    model_owner: TestClient, fake_anthropic: FakeAnthropic
) -> None:
    checked = model_owner.post("/api/model/check", json={"apiKey": KEY})

    assert checked.status_code == 200, checked.text
    assert checked.json() == {"works": True, "message": "Claude took the API key."}
    [body] = fake_anthropic.bodies
    assert body["model"] == "claude-haiku-5-5"
    assert body["max_tokens"] == 1
    assert fake_anthropic.keys == [KEY]
    # A pasted key that was checked isn't saved by the check.
    assert model_owner.get("/api/model").json()["keySaved"] is False


def test_check_with_nothing_pasted_checks_the_saved_key_and_remembers_the_result(
    model_owner: TestClient, fake_anthropic: FakeAnthropic
) -> None:
    model_owner.put("/api/model/key", json={"apiKey": KEY})

    checked = model_owner.post("/api/model/check", json={})

    assert checked.json() == {"works": True, "message": "Claude took the API key."}
    assert fake_anthropic.keys == [KEY]
    assert model_owner.get("/api/model").json()["keyCheck"] == {
        "works": True,
        "at": "2026-12-19T09:00:00+00:00",
    }


def test_check_says_when_claude_refuses_the_key(
    model_owner: TestClient, fake_anthropic: FakeAnthropic
) -> None:
    checked = model_owner.post("/api/model/check", json={"apiKey": "sk-ant-api03-refused"})

    assert checked.json() == {
        "works": False,
        "message": "Claude refused the API key: it's wrong or revoked. Make a new one in the "
        "Claude Console.",
    }


def test_check_says_when_the_credit_ran_out(model_owner: TestClient) -> None:
    checked = model_owner.post("/api/model/check", json={"apiKey": "sk-ant-api03-no-credit"})

    assert checked.json()["works"] is False
    assert checked.json()["message"].startswith("Claude says the credit ran out: Your credit")


def test_check_without_a_key_says_to_paste_one(model_owner: TestClient) -> None:
    checked = model_owner.post("/api/model/check", json={})

    assert checked.status_code == 400
    assert checked.json()["detail"] == "Paste an Anthropic API key first."


def test_check_says_when_claude_cant_be_reached(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with local_client(
        settings, anthropic=AnthropicUpstream(transport=httpx.MockTransport(down))
    ) as client:
        register_owner(client, authenticator)
        checked = client.post("/api/model/check", json={"apiKey": KEY}).json()

    assert checked == {"works": False, "message": "Couldn't reach Claude: no route"}


# --- Ollama's check ---


def test_check_ollama_lists_its_models_on_this_mac_without_cloud_ones(
    model_owner: TestClient,
) -> None:
    checked = model_owner.post(
        "/api/model/ollama-check", json={"ollamaUrl": "http://127.0.0.1:11434"}
    )

    assert checked.status_code == 200, checked.text
    assert checked.json() == {
        "ok": True,
        "models": ["qwen3:8b", "llama3.2:latest"],
        "message": "Ollama has 2 models on this Mac: qwen3:8b, llama3.2:latest. Pick one, then "
        "check again to try it.",
    }


def test_check_ollama_tries_the_picked_model_with_a_tiny_prompt(
    model_owner: TestClient, fake_ollama: FakeOllama
) -> None:
    checked = model_owner.post(
        "/api/model/ollama-check",
        json={"ollamaUrl": "http://127.0.0.1:11434", "ollamaModel": "qwen3:8b"},
    ).json()

    assert checked["ok"] is True
    assert checked["message"] == (
        "Ollama has 2 models on this Mac: qwen3:8b, llama3.2:latest. qwen3:8b answered a tiny "
        "prompt, locally and free. It can use tools, and it reads up to 32,768 tokens at a time."
    )
    assert fake_ollama.chats[-1]["messages"] == [
        {"role": "user", "content": "Reply with the word OK."}
    ]


def test_check_ollama_says_when_the_model_cant_use_tools(model_owner: TestClient) -> None:
    checked = model_owner.post(
        "/api/model/ollama-check",
        json={"ollamaUrl": "http://127.0.0.1:11434", "ollamaModel": "llama3.2:latest"},
    ).json()

    assert checked["message"].endswith(
        "llama3.2:latest answered a tiny prompt, locally and free. It can't use tools, which "
        "qbot's Tasks need: pick a model that can."
    )


def test_check_ollama_says_when_it_lacks_the_picked_model(model_owner: TestClient) -> None:
    checked = model_owner.post(
        "/api/model/ollama-check",
        json={"ollamaUrl": "http://127.0.0.1:11434", "ollamaModel": "mistral"},
    ).json()

    assert checked["message"].endswith(
        "It doesn't have mistral: pull it with `ollama pull mistral`, or pick another."
    )


def test_check_ollama_says_when_ollama_isnt_answering(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with local_client(settings, ollama_transport=httpx.MockTransport(down)) as client:
        register_owner(client, authenticator)
        checked = client.post(
            "/api/model/ollama-check", json={"ollamaUrl": "http://localhost:11434"}
        )

    assert checked.status_code == 502
    assert checked.json()["detail"] == (
        "Ollama isn't answering at http://localhost:11434. Start it (`ollama serve`), or check "
        "the address."
    )


def test_check_ollama_only_reaches_this_mac(model_owner: TestClient) -> None:
    checked = model_owner.post(
        "/api/model/ollama-check", json={"ollamaUrl": "http://ollama.example.com:11434"}
    )

    assert checked.status_code == 400
    assert checked.json()["detail"].startswith("Ollama's address must be on this Mac")


def test_saving_works_while_tasks_keep_writing(model_owner: TestClient) -> None:
    """Saving reads the settings, then writes them: a Task writing meanwhile can't make it fail
    with "database is locked"."""
    app: Any = model_owner.app
    database: Database = app.state.database
    stop = threading.Event()

    def busy_task() -> None:
        while not stop.is_set():
            with database.connect() as other:
                other.execute("INSERT OR REPLACE INTO secrets (name, updated_at) VALUES ('t', 'x')")

    writer = threading.Thread(target=busy_task)
    writer.start()
    try:
        statuses = [
            model_owner.put("/api/model", json={"provider": "anthropic", "taskBudgetUsd": 2})
            for _ in range(40)
        ]
    finally:
        stop.set()
        writer.join(timeout=10)

    assert {response.status_code for response in statuses} == {200}


ROUTING_MIGRATION = "0011_model_routing_and_monthly_limit.sql"
SONNET_MIGRATION = "0025_model_sonnet_5_6.sql"


def _migrated_without(tmp_path: Path, *left_out: str) -> tuple[Database, Path]:
    """A database migrated without `left_out`, and the first of them, to add later."""
    bundled = Path(str(files("qbot.migrations")))
    folder = tmp_path / "migrations"
    folder.mkdir()
    for sql in bundled.glob("*.sql"):
        if sql.name not in left_out:
            shutil.copy(sql, folder / sql.name)
    database = Database(tmp_path / "qbot.db", folder)
    database.migrate()
    return database, bundled / left_out[0]


def _migrated_before_routing(tmp_path: Path) -> tuple[Database, Path]:
    return _migrated_without(tmp_path, ROUTING_MIGRATION, SONNET_MIGRATION)


def test_an_existing_claude_model_becomes_the_routine_model_with_the_new_defaults_for_the_rest(
    tmp_path: Path,
) -> None:
    database, routing = _migrated_before_routing(tmp_path)
    with database.connect() as db:
        db.execute(
            "INSERT INTO model_settings (id, provider, claude_model, task_budget_cents, "
            "ollama_url, ollama_model) VALUES (1, 'anthropic', 'claude-opus-5-5', 250, "
            "'http://127.0.0.1:11434', NULL)"
        )
    shutil.copy(routing, tmp_path / "migrations" / ROUTING_MIGRATION)

    database.migrate()

    with database.read() as db:
        current = model_settings.load(db)
    assert current.routine_model == "claude-opus-5-5"
    assert current.harder_model == "claude-sonnet-5-5"
    assert current.task_budget_cents == 250
    assert current.monthly_limit_cents == 1000


def test_with_no_saved_settings_the_new_defaults_hold(tmp_path: Path) -> None:
    database, routing = _migrated_before_routing(tmp_path)
    shutil.copy(routing, tmp_path / "migrations" / ROUTING_MIGRATION)

    database.migrate()

    with database.read() as db:
        current = model_settings.load(db)
    assert (current.routine_model, current.harder_model) == (
        "claude-haiku-5-5",
        "claude-sonnet-5-6",
    )
    assert current.monthly_limit_cents == 1000


def test_sonnet_5_5_becomes_5_6_everywhere_but_in_a_task_that_started(tmp_path: Path) -> None:
    database, sonnet = _migrated_without(tmp_path, SONNET_MIGRATION)
    old, new = "claude-sonnet-5-5", "claude-sonnet-5-6"
    with database.connect() as db:
        db.execute(
            "INSERT INTO model_settings (id, provider, routine_model, harder_model, "
            "task_budget_cents, ollama_url) VALUES (1, 'anthropic', ?, ?, 300, "
            "'http://127.0.0.1:11434')",
            (old, old),
        )
        for conversation, choice in (("sonnet", old), ("opus", "claude-opus-5-5"), ("auto", None)):
            db.execute(
                "INSERT INTO conversations (id, title, started_at, active_at, model_choice) "
                "VALUES (?, 't', 'x', 'x', ?)",
                (conversation, choice),
            )
        db.execute(
            "INSERT INTO tasks (id, text, status, started_at, run_on) "
            "VALUES ('started', 'Hi', 'done', 'x', '{}')"
        )
        for task in ("started", "waiting"):
            db.execute("INSERT INTO task_origins VALUES (?, 'owner', ?)", (task, old))
    shutil.copy(sonnet, tmp_path / "migrations" / SONNET_MIGRATION)

    database.migrate()

    with database.read() as db:
        current = model_settings.load(db)
        choices = dict(db.execute("SELECT id, model_choice FROM conversations").fetchall())
        named = dict(db.execute("SELECT task_id, model FROM task_origins").fetchall())
    assert (current.routine_model, current.harder_model) == (new, new)
    assert current.task_budget_cents == 300
    assert choices == {"sonnet": new, "opus": "claude-opus-5-5", "auto": None}
    assert named == {"started": old, "waiting": new}
