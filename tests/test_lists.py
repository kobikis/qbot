"""Lists on the Notes page and in the web chat (qbot#10): the Owner makes one, ticks, edits in
place, reorders, clears the done ones and deletes it; `list …` in the chat is answered by the app,
never by the model. Only the Owner (a signed-in session) reaches it."""

from typing import Any

from fastapi.testclient import TestClient


def _say(owner: TestClient, text: str) -> dict[str, Any]:
    response = owner.post("/api/tasks", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def _change(owner: TestClient, list_id: str, **change: Any) -> Any:
    return owner.patch(f"/api/lists/{list_id}", json={"change": change})


def _list(owner: TestClient, name: str) -> dict[str, Any]:
    [found] = [n for n in owner.get("/api/notes").json()["notes"] if n["title"] == name]
    return found


def test_list_in_the_web_chat_is_answered_by_the_app_and_opens_the_list(owner: TestClient) -> None:
    added = _say(owner, "list groceries: milk, eggs")
    groceries = _list(owner, "groceries")

    assert added == {
        "reply": "groceries: added 2 (2 open)",
        "open": f"/notes?list={groceries['id']}",
    }
    assert _say(owner, "lists") == {"reply": "groceries (2 open)", "open": "/notes"}
    assert _say(owner, "list delete groceries") == {
        "reply": "Delete groceries and its 2 items?",
        "open": f"/notes?list={groceries['id']}&delete=1",
    }
    refused = owner.post("/api/tasks", json={"text": "list nowhere"})
    assert refused.status_code == 400
    assert refused.json()["detail"] == 'There\'s no list named nowhere. Send "lists" to see yours.'
    assert owner.get("/api/tasks").json() == []


def test_a_list_is_a_note_with_items_found_by_its_keys_and_values(owner: TestClient) -> None:
    _say(owner, "list phones: kobi: 0546566578, bub: 1234")
    owner.post("/api/notes", json={"title": "Other", "text": "nothing"})

    phones = _list(owner, "phones")
    found = owner.get("/api/notes", params={"search": "0546566578"}).json()

    assert phones["text"] == ""
    assert [(i["key"], i["value"], i["addedByQbot"]) for i in phones["items"]] == [
        ("kobi", "0546566578", False),
        ("bub", "1234", False),
    ]
    assert [n["title"] for n in found["notes"]] == ["phones"]
    assert [
        n["title"] for n in owner.get("/api/notes", params={"search": "bub"}).json()["notes"]
    ] == ["phones"]


def test_the_owner_makes_a_list_ticks_reorders_edits_and_clears_done(owner: TestClient) -> None:
    created = owner.post("/api/lists", json={"title": "  packing "})
    assert created.status_code == 201, created.text
    packing = created.json()
    assert (packing["title"], packing["items"]) == ("packing", [])

    added = _change(owner, packing["id"], type="add", items="passport, charger, hotel: 03-555 1234")
    passport, charger, hotel = added.json()["items"]
    assert passport == {
        "id": passport["id"],
        "text": "passport",
        "done": False,
        "addedByQbot": False,
    }
    assert hotel == {
        "id": hotel["id"],
        "key": "hotel",
        "value": "03-555 1234",
        "addedByQbot": False,
    }

    _change(owner, packing["id"], type="toggle", itemId=passport["id"])
    _change(owner, packing["id"], type="move", itemId=charger["id"], to=0)
    edited = _change(owner, packing["id"], type="edit", itemId=hotel["id"], value=" 03-555 9999 ")
    assert [(i.get("text"), i.get("done"), i.get("value")) for i in edited.json()["items"]] == [
        ("charger", False, None),
        ("passport", True, None),
        (None, None, "03-555 9999"),
    ]

    cleared = _change(owner, packing["id"], type="clear")
    assert [i.get("text") or i.get("key") for i in cleared.json()["items"]] == ["charger", "hotel"]


def test_a_change_that_cant_be_done_says_why(owner: TestClient) -> None:
    packing = owner.post("/api/lists", json={"title": "packing"}).json()
    entry = _change(owner, packing["id"], type="add", items="hotel: 1").json()["items"][0]

    tick = _change(owner, packing["id"], type="toggle", itemId=entry["id"])
    empty = _change(owner, packing["id"], type="edit", itemId=entry["id"], value=" ")
    gone = _change(owner, packing["id"], type="remove", itemId="nope")
    twice = owner.post("/api/lists", json={"title": "PACKING"})
    colon = owner.post("/api/lists", json={"title": "a:b"})

    assert (tick.status_code, tick.json()["detail"]) == (422, "Only a plain item can be ticked.")
    assert empty.json()["detail"] == "An item can't be empty: remove it instead."
    assert (gone.status_code, gone.json()["detail"]) == (
        404,
        "packing has no such item (it may be removed already).",
    )
    assert (twice.status_code, twice.json()["detail"]) == (
        409,
        "There's a list named packing already.",
    )
    assert colon.status_code == 422
    assert _change(owner, "nope", type="clear").status_code == 404


def test_a_list_is_changed_by_its_items_not_as_a_note_and_deleted_as_one(owner: TestClient) -> None:
    packing = owner.post("/api/lists", json={"title": "packing"}).json()

    as_note = owner.patch(f"/api/notes/{packing['id']}", json={"text": "hello"})
    deleted = owner.delete(f"/api/notes/{packing['id']}")

    assert (as_note.status_code, as_note.json()["detail"]) == (
        409,
        "That's a List: change its items instead.",
    )
    assert deleted.status_code == 204
    assert owner.get("/api/notes").json()["total"] == 0
    assert owner.post("/api/lists", json={"title": "packing"}).status_code == 201
