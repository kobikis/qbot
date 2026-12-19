"""Facts (qbot#11): short facts or standing instructions the Owner writes, in their order, given
to every Task. Settings → Facts works on them through `/api/facts`."""

from typing import Any

from fastapi.testclient import TestClient

from qbot.settings import Settings
from support.authenticator import SoftAuthenticator
from support.clients import local_client, sign_in

FACTS_MAX = 50
FACT_MAX_LENGTH = 300


def _texts(view: dict[str, Any]) -> list[str]:
    return [fact["text"] for fact in view["facts"]]


def _add(owner: TestClient, text: str) -> dict[str, Any]:
    response = owner.post("/api/facts", json={"text": text})
    assert response.status_code == 201, response.text
    return response.json()


def test_no_facts_at_first_and_the_limits_are_said(owner: TestClient) -> None:
    response = owner.get("/api/facts")

    assert response.status_code == 200
    assert response.json() == {"facts": [], "max": FACTS_MAX, "maxLength": FACT_MAX_LENGTH}


def test_adds_facts_in_order_folding_whitespace_and_says_which_is_new(owner: TestClient) -> None:
    _add(owner, "My manager is Dana")
    added = _add(owner, "  The cabin is\nin Metula  ")

    # Whitespace is folded: a Fact is one line of the system prompt.
    assert _texts(added) == ["My manager is Dana", "The cabin is in Metula"]
    assert added["factId"] == added["facts"][1]["id"]
    assert _texts(owner.get("/api/facts").json()) == [
        "My manager is Dana",
        "The cabin is in Metula",
    ]


def test_edits_moves_and_deletes_a_fact_by_its_id(owner: TestClient) -> None:
    _add(owner, "one")
    _add(owner, "two")
    first, _, third = _add(owner, "three")["facts"]

    edited = owner.patch(f"/api/facts/{first['id']}", json={"text": "uno"})
    assert edited.status_code == 200, edited.text
    assert _texts(edited.json()) == ["uno", "two", "three"]
    assert edited.json()["facts"][0]["id"] == first["id"]
    moved = owner.post(f"/api/facts/{third['id']}/move", json={"to": 0})
    assert _texts(moved.json()) == ["three", "uno", "two"]
    # Past the end is the last place.
    moved = owner.post(f"/api/facts/{third['id']}/move", json={"to": 99})
    assert _texts(moved.json()) == ["uno", "two", "three"]
    deleted = owner.delete(f"/api/facts/{first['id']}")
    assert deleted.status_code == 200, deleted.text
    assert _texts(deleted.json()) == ["two", "three"]
    assert _texts(owner.get("/api/facts").json()) == ["two", "three"]


def test_refuses_an_empty_fact_a_long_one_one_too_many_and_one_it_doesnt_have(
    owner: TestClient,
) -> None:
    def refused(response: Any, status: int = 400) -> str:
        assert response.status_code == status, response.text
        return response.json()["detail"]

    assert refused(owner.post("/api/facts", json={"text": " \n "})) == "A fact needs some words."
    assert (
        refused(owner.post("/api/facts", json={"text": "x" * (FACT_MAX_LENGTH + 1)}))
        == f"A fact can be at most {FACT_MAX_LENGTH} characters."
    )
    # Exactly the longest is fine, and folding counts: these are 300 once folded.
    _add(owner, "  " + "y" * FACT_MAX_LENGTH + "  ")
    for n in range(2, FACTS_MAX + 1):
        _add(owner, f"fact {n}")
    assert (
        refused(owner.post("/api/facts", json={"text": "one more"}))
        == f"There are {FACTS_MAX} facts already, the most there can be: forget one first."
    )
    no_such = "There's no such fact (it may be forgotten already)."
    assert refused(owner.delete("/api/facts/nope"), 404) == no_such
    assert refused(owner.patch("/api/facts/nope", json={"text": "x"}), 404) == no_such
    assert refused(owner.post("/api/facts/nope/move", json={"to": 0}), 404) == no_such
    first = owner.get("/api/facts").json()["facts"][0]
    assert refused(owner.patch(f"/api/facts/{first['id']}", json={"text": ""})) == (
        "A fact needs some words."
    )
    assert refused(owner.post(f"/api/facts/{first['id']}/move", json={"to": -1}), 422)
    assert len(owner.get("/api/facts").json()["facts"]) == FACTS_MAX


def test_facts_are_kept_across_a_restart(
    owner: TestClient, settings: Settings, authenticator: SoftAuthenticator
) -> None:
    _add(owner, "Answer in Hebrew")
    with local_client(settings) as again:
        sign_in(again, authenticator)
        assert _texts(again.get("/api/facts").json()) == ["Answer in Hebrew"]
