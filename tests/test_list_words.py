"""Lists as the Owner types them, and the rules every List keeps (qbot#10). Ported from
software-factory's `lists.test.ts` (#273)."""

from itertools import count

import pytest

from qbot.lists.items import (
    ITEMS_MAX,
    AddItems,
    Addition,
    ClearList,
    Contents,
    DeleteList,
    Entry,
    EntryItem,
    ListItem,
    ListRefused,
    Lists,
    Plain,
    PlainItem,
    ShowList,
    ValueChange,
    add_to_list,
    items_of,
    list_lines,
    name_problem,
    parse_list_command,
)

_ids = count(1)


def _new_id() -> str:
    return f"i{next(_ids)}"


def _add(
    contents: Contents | None, name: str, text: str, *, change_values: bool = True
) -> Addition:
    return add_to_list(contents, name, items_of(text), change_values=change_values, new_id=_new_id)


def _contents(title: str, *items: ListItem) -> Contents:
    return Contents(title, tuple(items))


def test_items_split_on_commas_and_new_lines_and_the_first_colon_splits_a_key_from_its_value() -> (
    None
):
    assert items_of("milk, eggs,bread\n  butter  ") == [
        Plain("milk"),
        Plain("eggs"),
        Plain("bread"),
        Plain("butter"),
    ]
    assert items_of("kobi: 0546566578, bub: 1234") == [
        Entry("kobi", "0546566578"),
        Entry("bub", "1234"),
    ]
    assert items_of("site: https://example.com") == [Entry("site", "https://example.com")]


def test_a_value_is_kept_as_typed_and_an_item_with_nothing_before_or_after_its_colon_is_plain() -> (
    None
):
    assert items_of("Dana: 054-111 22 33") == [Entry("Dana", "054-111 22 33")]
    assert items_of(":), bub:, , ") == [Plain(":)"), Plain("bub:")]


def test_a_name_is_1_to_40_characters_with_no_colon() -> None:
    assert name_problem("groceries") is None
    assert name_problem("x" * 40) is None
    assert name_problem("x" * 41) == "A list's name can be at most 40 characters."
    assert name_problem("  ") == 'Give the list a name, as in "list groceries: milk, eggs".'
    assert name_problem("phones:kobi") == (
        "A list's name can't hold a colon: put a space after the colon, "
        'as in "list phones: kobi: 054…".'
    )


def test_adding_makes_a_new_list_its_plain_items_open() -> None:
    added = _add(None, "groceries", "milk, eggs, bread")

    assert added.created
    assert added.contents.title == "groceries"
    assert [(i.text, i.done) for i in added.contents.items if isinstance(i, PlainItem)] == [
        ("milk", False),
        ("eggs", False),
        ("bread", False),
    ]
    assert added.added == ["milk", "eggs", "bread"]


def test_adding_to_a_list_skips_an_open_item_and_reopens_a_ticked_one() -> None:
    contents = _contents("Groceries", PlainItem("a", "milk"), PlainItem("b", "Eggs", done=True))

    added = _add(contents, "groceries", "MILK, eggs, bread")

    assert not added.created
    assert added.contents.title == "Groceries"
    assert added.already == ["MILK"]
    assert added.added == ["eggs", "bread"]
    assert added.contents.items[:2] == (PlainItem("a", "milk"), PlainItem("b", "Eggs"))
    assert isinstance(added.contents.items[2], PlainItem)
    assert added.contents.items[2].text == "bread"


def test_a_key_appears_once_whatever_its_case_and_the_owner_changes_its_value() -> None:
    first = _add(None, "phones", "kobi: 0546566578, bub: 1234")
    assert first.added_keys == ["kobi", "bub"]

    changed = _add(first.contents, "phones", "BUB: 0521112233")

    assert changed.changed == [ValueChange("bub", "1234", "0521112233")]
    entries = [(i.key, i.value) for i in changed.contents.items if isinstance(i, EntryItem)]
    assert entries == [("kobi", "0546566578"), ("bub", "0521112233")]


def test_a_value_change_is_held_back_unchanged_when_it_may_only_add() -> None:
    contents = _contents("phones", EntryItem("a", "bub", "1234"))

    held = _add(contents, "phones", "bub: 0521112233, dana: 0549998877", change_values=False)

    assert held.held == [ValueChange("bub", "1234", "0521112233")]
    assert held.changed == []
    assert held.added_keys == ["dana"]
    assert held.contents.items[0] == EntryItem("a", "bub", "1234")


def test_a_key_given_with_the_value_it_has_is_the_same() -> None:
    contents = _contents("phones", EntryItem("a", "bub", "1234"))
    assert _add(contents, "phones", "bub: 1234").same == ["bub"]


def test_agent_items_are_tagged_and_ones_it_added_in_the_same_task_count_as_added_before() -> None:
    first = add_to_list(
        None, "packing", [Plain("passport")], change_values=False, new_id=_new_id,
        by="agent", task_id="task-1",
    )  # fmt: skip
    assert first.contents.items[0] == PlainItem(
        first.contents.items[0].id, "passport", by="agent", task_id="task-1"
    )

    again = add_to_list(
        first.contents, "packing", [Plain("passport")], change_values=False, new_id=_new_id,
        by="agent", task_id="task-1",
    )  # fmt: skip
    other = add_to_list(
        first.contents, "packing", [Plain("passport")], change_values=False, new_id=_new_id,
        by="agent", task_id="task-2",
    )  # fmt: skip

    assert (again.added_before, again.already) == (["passport"], [])
    assert (other.added_before, other.already) == ([], ["passport"])


@pytest.mark.parametrize(
    ("contents", "name", "text", "words"),
    [
        (
            _contents("big", *(PlainItem(f"x{n}", f"item {n}") for n in range(ITEMS_MAX - 1))),
            "big",
            "one, two",
            "A list holds at most 200 items: big has 199, and that would make 201.",
        ),
        (None, "notes", "x" * 201, "An item can be at most 200 characters (one has 201)."),
        (None, "phones", f"{'k' * 41}: 1", "A key can be at most 40 characters (one has 41)."),
        (
            None,
            "phones",
            f"bub: {'1' * 201}",
            "A value can be at most 200 characters (bub's has 201).",
        ),
        (None, "x" * 41, "milk", "A list's name can be at most 40 characters."),
    ],
)
def test_an_addition_says_which_limit_it_hits(
    contents: Contents | None, name: str, text: str, words: str
) -> None:
    with pytest.raises(ListRefused) as refused:
        _add(contents, name, text)
    assert str(refused.value) == words


@pytest.mark.parametrize(
    ("text", "command"),
    [
        (
            "list groceries: milk, eggs, bread",
            AddItems("groceries", (Plain("milk"), Plain("eggs"), Plain("bread"))),
        ),
        (
            "list phones: kobi: 0546566578, bub: 1234",
            AddItems("phones", (Entry("kobi", "0546566578"), Entry("bub", "1234"))),
        ),
        ("List Gift ideas:\nsocks\nbook", AddItems("Gift ideas", (Plain("socks"), Plain("book")))),
        ("/list@qbot_bot groceries: milk", AddItems("groceries", (Plain("milk"),))),
        ("list groceries", ShowList("groceries")),
        ("list groceries:", ShowList("groceries")),
        ("list phones bub", ShowList("phones bub")),
        ("list groceries remove eggs", ShowList("groceries remove eggs")),
        ("lists", Lists()),
        ("/lists", Lists()),
        ("list", Lists()),
        ("list clear groceries", ClearList("groceries")),
        ("list delete gift ideas", DeleteList("gift ideas")),
    ],
)
def test_reads_a_list_command(text: str, command: object) -> None:
    assert parse_list_command(text) == command


@pytest.mark.parametrize(
    "text",
    ["list todos", "todos", "listen to this", "what's on my list?", "note list groceries",
     "playlist: a, b", "lists of things"],
)  # fmt: skip
def test_leaves_other_words_alone(text: str) -> None:
    assert parse_list_command(text) is None


def test_a_list_reads_as_its_entries_then_open_items_then_ticked_ones() -> None:
    items = (
        PlainItem("a", "milk"),
        PlainItem("b", "eggs", done=True),
        EntryItem("c", "bub", "1234"),
    )

    assert list_lines("mixed", items) == [
        "mixed (1 open, 1 entry)",
        "bub: 1234",
        "☐ milk",
        "☑ eggs",
    ]
    assert list_lines("empty", ()) == ["empty (empty)"]
    assert list_lines("phones", items[2:]) == ["phones (1)", "bub: 1234"]
