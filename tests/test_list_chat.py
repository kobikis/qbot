"""`list …` and `lists` answered with no model, the same on every Surface (qbot#10). Ported from
software-factory's `assistant-lists.test.ts` (#273). Slack and Telegram (#20, #21) call
`qbot.lists.chat.reply` too, and act on its `shown` and `confirm_delete` with their buttons."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from qbot.db import Database
from qbot.lists import chat, store
from qbot.lists.chat import ConfirmDelete, ListReply
from qbot.lists.items import Clear, PlainItem, Toggle
from qbot.settings import Settings

NOW = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)


@pytest.fixture
def db(settings: Settings) -> Iterator[sqlite3.Connection]:
    database = Database(settings.db_path)
    database.migrate()
    with database.connect() as conn:
        yield conn


def say(db: sqlite3.Connection, text: str) -> ListReply:
    answered = chat.reply(db, NOW, text)
    assert answered is not None
    return answered


def test_creates_a_list_adds_to_it_and_counts_what_is_open(db: sqlite3.Connection) -> None:
    assert say(db, "list groceries: milk, eggs, bread").text == "groceries: added 3 (3 open)"
    assert say(db, "list Groceries: butter, milk, jam").text == (
        "groceries: added 2, 1 already there (5 open)"
    )


def test_adds_entries_then_changes_one_saying_from_what_to_what(db: sqlite3.Connection) -> None:
    assert say(db, "list phones: kobi: 0546566578, bub: 1234").text == "phones: added kobi, bub"
    assert say(db, "list phones: bub: 0521112233").text == (
        "phones: bub changed from 1234 to 0521112233"
    )
    assert say(db, "list phones: bub: 0521112233").text == "phones: bub is 0521112233 already"


def test_shows_a_list_its_entries_then_open_items_then_ticked(db: sqlite3.Connection) -> None:
    say(db, "list mixed: milk, eggs, bub: 1234")
    [mixed] = store.all_lists(db)
    assert mixed.items is not None
    store.change(db, NOW, mixed.id, Toggle(mixed.items[1].id))

    shown = say(db, "list mixed")

    assert shown.text == "mixed (1 open, 1 entry)\nbub: 1234\n☐ milk\n☑ eggs"
    assert shown.shown is not None
    assert shown.shown.id == mixed.id


def test_shows_one_entry_and_says_so_when_the_word_isnt_a_key(db: sqlite3.Connection) -> None:
    say(db, "list phones: kobi: 0546566578, bub: 0521112233")

    assert say(db, "list phones bub").text == "bub: 0521112233"
    assert say(db, "list PHONES Kobi").text == "kobi: 0546566578"
    assert say(db, "list phones dana").text == 'phones has no key "dana".'
    nowhere = say(db, "list nowhere")
    assert nowhere.text == 'There\'s no list named nowhere. Send "lists" to see yours.'
    assert nowhere.refused


def test_finds_a_list_whose_name_has_spaces(db: sqlite3.Connection) -> None:
    say(db, "list gift ideas: socks, a book")
    assert say(db, "list gift ideas").text == "gift ideas (2 open)\n☐ socks\n☐ a book"
    assert say(db, "list gift ideas remove socks").text == "gift ideas: removed socks (1 open)"


def test_lists_every_list_with_its_counts(db: sqlite3.Connection) -> None:
    assert say(db, "lists").text == 'No lists yet. Send "list groceries: milk, eggs" to start one.'
    say(db, "list groceries: milk, eggs")
    say(db, "list phones: kobi: 1, bub: 2")
    say(db, "list empty:  ,")
    assert say(db, "lists").text == "groceries (2 open) · phones (2)"


def test_removes_an_item_or_a_key_and_clears_the_ticked_items(db: sqlite3.Connection) -> None:
    say(db, "list groceries: milk, eggs, bread")
    say(db, "list phones: bub: 1")

    assert say(db, "list groceries remove EGGS").text == "groceries: removed EGGS (2 open)"
    assert say(db, "list phones remove bub").text == "phones: removed bub"
    assert say(db, "list phones remove dana").text == 'phones has no "dana".'
    assert say(db, "list clear groceries").text == "groceries has no ticked items."
    groceries = store.named(db, "groceries")
    assert groceries is not None
    assert groceries.items is not None
    store.change(db, NOW, groceries.id, Toggle(groceries.items[0].id))
    assert say(db, "list clear groceries").text == "groceries: cleared 1 ticked item (1 open)"


def test_asks_before_deleting_a_list_and_deletes_only_on_delete(db: sqlite3.Connection) -> None:
    say(db, "list groceries: milk, eggs")
    store.create(db, NOW, "empty")
    groceries = store.named(db, "groceries")
    assert groceries is not None

    asked = say(db, "list delete groceries")

    assert asked.text == "Delete groceries and its 2 items?"
    assert asked.confirm_delete == ConfirmDelete(groceries.id, "groceries")
    assert say(db, "list delete empty").text == "Delete empty? It's empty."
    assert len(store.all_lists(db)) == 2
    assert chat.DELETE_BUTTONS == ("Delete", "Keep")
    assert chat.delete_list(db, groceries.id) == "Deleted groceries."
    assert chat.kept_words("empty") == "Kept empty."
    assert [found.title for found in store.all_lists(db)] == ["empty"]


def test_says_which_limit_an_addition_hits(db: sqlite3.Connection) -> None:
    refused = say(db, f"list notes: {'x' * 201}")
    assert (
        refused.text
        == "Couldn't add to notes: An item can be at most 200 characters (one has 201)."
    )
    assert refused.refused
    for n in range(50):
        say(db, f"list list {n}: x")
    assert say(db, "list one more: x").text == (
        "Couldn't add to one more: There are 50 lists already, the most there can be: "
        "delete one first."
    )


def test_leaves_other_words_to_other_commands_and_the_model(db: sqlite3.Connection) -> None:
    assert chat.reply(db, NOW, "list todos") is None
    assert chat.reply(db, NOW, "what's on my list?") is None


def test_the_store_clears_ticked_items_and_keeps_the_owners_words(db: sqlite3.Connection) -> None:
    say(db, "list packing: passport, charger")
    packing = store.named(db, "packing")
    assert packing is not None
    assert packing.items is not None
    store.change(db, NOW, packing.id, Toggle(packing.items[0].id))

    cleared = store.change(db, NOW, packing.id, Clear())

    assert cleared.items is not None
    assert [item.text for item in cleared.items if isinstance(item, PlainItem)] == ["charger"]
