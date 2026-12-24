"""What the Telegram bot says, fitted to one message (ported from software-factory's
`telegram-message-fit.test.ts`), the pairing code, and the progress line every Surface shows."""

from datetime import UTC, datetime, timedelta

from qbot.inbox.store import EditView, ProposalView
from qbot.lists.items import EntryItem, PlainItem
from qbot.notes.store import Note
from qbot.surfaces.owners import PAIRING_CODE, OneTimeCode
from qbot.surfaces.words import (
    CANT_WATCH,
    duration_text,
    parse_chat_note,
    status_line,
    unreadable_only,
)
from qbot.tasks.service import PlanStep, Step, TaskView
from qbot.telegram import words
from qbot.telegram.api import MAX_MESSAGE_LENGTH, fitted, is_bot_token, without_tokens
from qbot.todos.store import TodoView

NOW = datetime(2026, 12, 18, 10, 2, 5, tzinfo=UTC)


def _task(**fields: object) -> TaskView:
    base: dict[str, object] = {
        "id": "t1",
        "conversationId": "c1",
        "text": "Summarise it all",
        "status": "done",
        "notice": None,
        "startedAt": "2026-12-18T10:00:00+00:00",
        "endedAt": "2026-12-18T10:02:05+00:00",
        "answer": "Found it.",
        "failure": None,
        "steps": [],
        "stepCount": 0,
        "plan": [],
        "lines": [],
        "model": None,
        "cost": None,
    }
    return TaskView.model_validate(base | fields)


def _todo(number: int, text: str, due_text: str | None = None) -> TodoView:
    return TodoView(
        id=f"{number:032x}",
        number=number,
        text=text,
        due=None,
        dueText=due_text,
        source="owner",
        surface="telegram",
        taskId=None,
        taskText=None,
        status="open",
        createdAt="2026-12-01T10:00:00+00:00",
        snoozedUntil=None,
        doneAt=None,
    )


class TestOneMessageWhole:
    def test_a_long_answer_is_cut_and_the_lines_under_it_stay_whole(self) -> None:
        task = _task(
            answer="a" * 6000,
            lines=["Added 2 to-dos."],
            model="Sonnet 5.5",
            cost={
                "usd": 0.01,
                "inputTokens": 1000,
                "outputTokens": 200,
                "cacheWriteTokens": 0,
                "cacheReadTokens": 0,
            },
        )

        text = words.task_ended(task)

        assert len(text) <= MAX_MESSAGE_LENGTH
        assert text.startswith("aaa")
        assert f"a{words.CUT}\n\nAdded 2 to-dos.\n\nSonnet 5.5 · $0.01 · 1.2k tokens" in text
        assert text.endswith("Sonnet 5.5 · $0.01 · 1.2k tokens")
        assert words.CUT not in words.task_ended(_task(answer="Short."))

    def test_a_failure_says_so_with_no_cost(self) -> None:
        task = _task(status="failed", answer=None, failure="It broke.", model="Sonnet 5.5")

        assert words.task_ended(task) == "qbot couldn't do that: It broke."

    def test_twenty_of_the_longest_to_dos_each_line_shortened_with_buttons(self) -> None:
        todos = [_todo(n, f"{n} " + "w" * 196, "was due 2026-12-01") for n in range(1, 26)]

        text, keyboard = words.todos(todos)

        assert len(text) <= MAX_MESSAGE_LENGTH
        lines = text.split("\n")
        assert lines[0] == "To-dos (25 open):"
        assert [line.split(" ")[0] for line in lines[1:21]] == [f"#{n}" for n in range(1, 21)]
        assert "…" in lines[1]
        assert lines[1].endswith(" (was due 2026-12-01)")
        assert lines[-1] == "…and 5 more on the To-dos page."
        assert keyboard is not None
        assert len(keyboard) == 20

    def test_short_to_dos_stay_whole(self) -> None:
        text, _ = words.todos([_todo(1, "Renew the passport")])

        assert text == "To-dos (1 open):\n#1 Renew the passport"

    def test_a_long_list_shortens_its_lines_and_ticks_the_first_50(self) -> None:
        items = tuple(PlainItem(id=f"{n:032x}", text=f"{n} " + "x" * 190) for n in range(200))
        note = Note(
            id="b" * 32,
            title="big",
            text="",
            created_at="2026-12-01T10:00:00+00:00",
            updated_at="2026-12-01T10:00:00+00:00",
            attachments=(),
            items=(EntryItem(id="e" * 32, key="dana", value="054"), *items),
        )

        text, keyboard = words.shown_list(note)

        assert len(text) <= MAX_MESSAGE_LENGTH
        assert text.split("\n")[:2] == ["big (200 open, 1 entry)", "dana: 054"]
        assert keyboard is not None
        assert len(keyboard) == 50
        assert all(len(data.encode()) <= 64 for row in keyboard for _, data in row)

    def test_a_proposal_too_long_to_read_here_has_no_buttons(self) -> None:
        proposal = ProposalView(
            id="c" * 32,
            kind="skill",
            kindLabel="Skill",
            approveLabel="Save skill",
            title="Add the Skill trip-planner",
            detail="x" * 20_000,
            status="waiting",
            createdAt="2026-12-01T10:00:00+00:00",
            decidedAt=None,
            taskId="t1",
            taskText="save as skill",
            conversationId=None,
        )

        long, no_buttons = words.proposal(proposal)
        short, buttons = words.proposal(proposal.model_copy(update={"detail": "Short."}))

        assert len(long) <= MAX_MESSAGE_LENGTH
        assert long.endswith(words.TOO_LONG_HERE)
        assert no_buttons is None
        assert short == "Skill: Add the Skill trip-planner\n\nShort."
        assert buttons == [[("Save skill", f"pa:{'c' * 32}"), ("Reject", f"pr:{'c' * 32}")]]

    def test_an_editable_proposal_shows_its_text_and_both_approve_buttons(self) -> None:
        proposal = ProposalView(
            id="d" * 32,
            kind="demo_reply",
            kindLabel="Reply",
            approveLabel="Send",
            secondLabel="Save as draft",
            edit=EditView(label="Message", agentText="On my way.", maxLength=200, ownerText=None),
            title="Reply to Dana",
            detail="To: Dana",
            status="waiting",
            createdAt="2026-12-01T10:00:00+00:00",
            decidedAt=None,
            taskId="t1",
            taskText="reply to Dana",
            conversationId=None,
        )

        text, buttons = words.proposal(proposal)
        decided = words.proposal_decided(
            proposal.model_copy(update={"status": "approved", "choice": "second"})
        )

        assert text == "Reply: Reply to Dana\n\nTo: Dana\n\nMessage:\nOn my way."
        assert buttons == [
            [("Send", f"pa:{'d' * 32}"), ("Save as draft", f"ps:{'d' * 32}")],
            [("Edit…", f"pe:{'d' * 32}"), ("Reject", f"pr:{'d' * 32}")],
        ]
        assert words.edit_press(f"pe:{'d' * 32}") == "d" * 32
        assert words.proposal_press(f"pe:{'d' * 32}") is None
        assert decided == "Reply: Reply to Dana\nApproved (Save as draft)."
        assert words.proposal_press(f"ps:{'d' * 32}") == words.ProposalPress(
            approve=True, choice="second", proposal_id="d" * 32
        )
        assert words.proposal_press(f"pr:{'d' * 32}") == words.ProposalPress(
            approve=False, choice="approve", proposal_id="d" * 32
        )

    def test_the_bot_api_client_cuts_anything_still_too_long(self) -> None:
        assert len(fitted("y" * 5000)) == MAX_MESSAGE_LENGTH
        assert fitted("") == "…"


class TestProgress:
    def test_the_status_line_says_how_far_the_task_is(self) -> None:
        working = _task(
            status="working",
            endedAt=None,
            startedAt="2026-12-18T10:00:45+00:00",
            steps=[Step(at="x", text="Searching your Notes")],
            plan=[
                PlanStep(text="a", status="completed"),
                PlanStep(text="b", status="pending"),
            ],
        )

        assert status_line(working, NOW) == "Working (1m 20s): Searching your Notes · 1 of 2 done"
        assert status_line(_task(), NOW) == "Done in 2m 05s"
        assert status_line(_task(status="failed"), NOW) == "Failed after 2m 05s"
        assert duration_text(3720) == "1h 02m"


class TestWhatTheOwnerSends:
    def test_a_note_takes_its_first_line_as_title_or_names_the_surface_and_time(self) -> None:
        assert parse_chat_note("note Receipt\nfrom the shop", "Telegram", NOW) == (
            "Receipt",
            "Receipt\nfrom the shop",
        )
        title, body = parse_chat_note("note", "Telegram", NOW) or ("", "")
        assert title.startswith("Note from Telegram, ")
        assert body == ""
        assert parse_chat_note("notes are great", "Telegram", NOW) is None

    def test_audio_alone_cant_be_heard(self) -> None:
        assert unreadable_only("", ["audio/ogg"]) is not None
        assert unreadable_only("transcribe this", ["audio/ogg"]) is None
        assert unreadable_only("", ["audio/ogg", "image/jpeg"]) is None

    def test_video_alone_cant_be_watched(self) -> None:
        assert unreadable_only("", ["video/mp4"]) == CANT_WATCH
        assert unreadable_only("", ["video/mp4", "audio/ogg"]) == CANT_WATCH
        assert unreadable_only("what's this?", ["video/mp4"]) is None
        assert unreadable_only("", ["video/mp4", "image/jpeg"]) is None


class TestTokens:
    def test_only_a_bot_tokens_shape_is_a_token_and_none_reaches_a_log(self) -> None:
        shaped = "123456789:AAEabcdefghijklmnopqrstuvwxyz0123456"
        assert is_bot_token(shaped)
        assert not is_bot_token("123:abc")
        assert without_tokens(f"bad {shaped} here") == "bad [token] here"


class TestPairingCode:
    def test_works_once_with_any_case_or_dashes(self) -> None:
        clock = _Clock()
        pairing = OneTimeCode(PAIRING_CODE, clock)
        code, _ = pairing.start()

        assert len(PAIRING_CODE.normalize(code)) == 8
        assert pairing.attempt(code.lower().replace("-", " ")) == "ok"
        assert pairing.attempt(code) != "ok"

    def test_expires_after_ten_minutes(self) -> None:
        clock = _Clock()
        pairing = OneTimeCode(PAIRING_CODE, clock)
        code, _ = pairing.start()
        clock.now += timedelta(minutes=10)

        assert pairing.attempt(code) != "ok"

    def test_five_wrong_tries_void_it(self) -> None:
        pairing = OneTimeCode(PAIRING_CODE, _Clock())
        code, _ = pairing.start()
        for _ in range(5):
            assert pairing.attempt("AAAA-AAAA") != "ok"

        assert pairing.attempt(code) != "ok"


class _Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now
