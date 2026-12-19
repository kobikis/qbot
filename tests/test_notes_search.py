"""Note search: the words of a title, text, caption or file name find the Note, best match first,
whatever Hebrew prefix letters or English plural endings either side has (a lesson from
2026-12-18). Also: search stays fast at 10k Notes."""

import statistics
import time

import pytest

from qbot.db import Database
from qbot.notes.store import Notes
from qbot.settings import Settings
from support.clients import FakeClock
from support.media import PNG


@pytest.fixture
def notes(settings: Settings, clock: FakeClock) -> Notes:
    database = Database(settings.db_path)
    database.migrate()
    return Notes(database, settings.data_dir, clock)


def found(notes: Notes, query: str) -> list[str]:
    return [note.title for note in notes.search(query, limit=10)]


def test_a_word_finds_the_notes_holding_it_in_title_text_or_caption(notes: Notes) -> None:
    notes.create("Boiler", "Service is due in March")
    notes.create("Groceries", "Milk and bread")
    garage = notes.create("Garage", "")
    photo = notes.attach(garage.id, "panel.png", "image/png", PNG).attachments[0]
    notes.update(garage.id, captions={photo.id: "The boiler fuse panel"})

    assert sorted(found(notes, "boiler")) == ["Boiler", "Garage"]
    assert found(notes, "bread") == ["Groceries"]
    assert found(notes, "dentist") == []


def test_a_title_match_ranks_above_a_text_match(notes: Notes) -> None:
    notes.create("Pasta night", "Buy basil for the boiler room party")
    notes.create("Boiler", "Reset code 4411")

    assert found(notes, "boiler") == ["Boiler", "Pasta night"]


def test_a_note_holding_more_of_the_words_ranks_first(notes: Notes) -> None:
    notes.create("Boiler", "Service is due in March")
    notes.create("Boiler code", "The boiler reset code is 4411")
    notes.create("Groceries", "Milk")

    assert found(notes, "boiler code") == ["Boiler code", "Boiler"]


@pytest.mark.parametrize(
    ("stored", "query"),
    [
        ("והשאלון מולא", "שאלון"),  # and-the-questionnaire, found by questionnaire
        ("בבית של סבתא", "בית"),  # in-the-house
        ("כשהגענו לחתונה", "חתונה"),  # to-the-wedding
        ("ממשרד הפנים", "משרד"),
        ("שאלון", "בשאלון"),  # the query has the prefix, the Note doesn't
        ("שאלון", "והשאלון"),
        ("הגן של הילדים", "גן"),
    ],
)
def test_hebrew_words_match_without_their_prefix_letters(
    notes: Notes, stored: str, query: str
) -> None:
    notes.create("פתק", stored)
    notes.create("אחר", "משהו אחר לגמרי")

    assert found(notes, query) == ["פתק"]


def test_a_short_word_isnt_found_inside_a_longer_one_by_stripping_the_query(
    notes: Notes,
) -> None:
    # שמן (oil) must not turn into מן (from) and find every Note with that word.
    notes.create("Kitchen", "שמן זית")
    notes.create("Letter", "מכתב מן העירייה")

    assert found(notes, "שמן") == ["Kitchen"]


def test_a_hebrew_exact_match_ranks_above_a_prefixed_one(notes: Notes) -> None:
    notes.create("Prefixed", "והשאלון")
    notes.create("Exact", "שאלון")

    assert found(notes, "שאלון") == ["Exact", "Prefixed"]


@pytest.mark.parametrize(
    ("stored", "query"),
    [
        ("Buy batteries", "battery"),
        ("Buy a battery", "batteries"),
        ("Two boxes in the attic", "box"),
        ("The box in the attic", "boxes"),
        ("Passwords for the router", "password"),
        ("The password", "passwords"),
        ("Three wishes", "wish"),
    ],
)
def test_english_plurals_match_their_singular(notes: Notes, stored: str, query: str) -> None:
    notes.create("Found", stored)
    notes.create("Other", "Something else entirely")

    assert found(notes, query) == ["Found"]


def test_a_word_ending_in_s_isnt_cut_into_another_word(notes: Notes) -> None:
    notes.create("Glass", "A glass of water")
    notes.create("Bus", "The bus timetable")

    assert found(notes, "glas") == []
    assert found(notes, "bu") == []
    assert found(notes, "glass") == ["Glass"]
    assert found(notes, "bus") == ["Bus"]


def test_attachment_file_names_are_words_split_at_marks_but_never_by_extension(
    notes: Notes,
) -> None:
    form = notes.create("", "")
    notes.attach(form.id, "שאלון אלכוהול.png", "image/png", PNG)
    scan = notes.create("Scan", "")
    notes.attach(scan.id, "tax_return-2026.final.png", "image/png", PNG)

    assert [n.id for n in notes.search("שאלון", limit=10)] == [form.id]
    assert [n.id for n in notes.search("return final", limit=10)] == [scan.id]
    assert [n.id for n in notes.search("returns", limit=10)] == [scan.id]
    assert notes.search("png", limit=10) == []


def test_search_follows_edits_and_deletes(notes: Notes) -> None:
    note = notes.create("Garden", "Tomatoes")
    photo = notes.attach(note.id, "bed.png", "image/png", PNG).attachments[0]

    notes.update(note.id, text="Basil")
    assert found(notes, "tomatoes") == []
    assert found(notes, "basil") == ["Garden"]

    notes.detach(note.id, photo.id)
    assert found(notes, "bed") == []

    notes.delete(note.id)
    assert found(notes, "garden") == []


def test_marks_niqqud_and_case_dont_matter(notes: Notes) -> None:
    notes.create("Wi-Fi", "Network CABIN-5G, password on the fridge")
    notes.create("ברכה", "שָׁלוֹם")

    assert found(notes, "cabin 5g") == ["Wi-Fi"]
    assert found(notes, "wi fi") == ["Wi-Fi"]
    assert found(notes, "שלום") == ["ברכה"]


@pytest.mark.parametrize("query", ["", "   ", "!!", '" OR *', "NEAR(a b)", "-x", "a"])
def test_a_query_with_no_words_or_with_search_syntax_finds_nothing_and_never_fails(
    notes: Notes, query: str
) -> None:
    notes.create("Something", "plain words only")

    assert found(notes, query) == []


def test_search_syntax_words_are_only_words(notes: Notes) -> None:
    notes.create("Logic", "this OR that, NEAR the end")

    assert found(notes, 'near* OR "x') == ["Logic"]


def test_search_takes_at_most_the_limit(notes: Notes) -> None:
    for n in range(5):
        notes.create(f"Receipt {n}", "receipt")

    assert len(notes.search("receipt", limit=3)) == 3


_VOCABULARY = (
    "boiler garden kitchen receipt invoice passport doctor dentist school holiday flight hotel "
    "car insurance bank tax return wifi router password birthday gift recipe pasta bread "
    "שאלון בית גן ילדים חתונה משרד רופא חשבון ביטוח טיסה מלון מתכון עוגה יום הולדת מתנה"
)
_WORDS = _VOCABULARY.split()
VAV = "\u05d5"


def test_search_stays_under_50_ms_at_10k_notes(notes: Notes) -> None:
    # A generated fixture: 10,000 Notes of 30 to 60 words each, with prefixed Hebrew and plurals.
    notes.create_many(
        (
            f"{_WORDS[n % len(_WORDS)]} {n}",
            " ".join(
                (VAV if (n + k) % 7 == 0 else "")
                + _WORDS[(n * 31 + k * 17) % len(_WORDS)]
                + ("s" if (n + k) % 11 == 0 else "")
                for k in range(30 + n % 31)
            ),
        )
        for n in range(10_000)
    )

    timings: list[float] = []
    for query in ["boiler", "passport dentist", "השאלון", "gifts", "receipt 4242", "nothing-here"]:
        for _ in range(3):
            start = time.perf_counter()
            notes.search(query, limit=10)
            timings.append(time.perf_counter() - start)

    assert len(notes.search("boiler", limit=10)) == 10
    assert statistics.median(timings) < 0.050, f"median {statistics.median(timings) * 1000:.1f} ms"
    assert max(timings) < 0.200
