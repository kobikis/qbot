"""Slack's rich text: how qbot's words and the agent's Markdown read in Slack, ported with
software-factory's rich-text.test.ts."""

import json
from typing import Any

import pytest

from qbot.slack.api import (
    Block,
    Posted,
    SlackApiError,
    SlackImage,
    SlackMessage,
    with_rich_text,
)
from qbot.slack.direction import right_to_left
from qbot.slack.rich_text import rich_text, rich_text_blocks, rich_text_mrkdwn

pytestmark = pytest.mark.anyio


def section(*elements: Any) -> dict[str, Any]:
    return {"type": "rich_text_section", "elements": list(elements)}


def text(value: str, style: dict[str, bool] | None = None) -> dict[str, Any]:
    return {"type": "text", "text": value, **({"style": style} if style else {})}


def cell(*elements: Any) -> dict[str, Any]:
    return {"type": "rich_text", "elements": [section(*elements)]}


def monospace(value: str) -> dict[str, Any]:
    return {
        "type": "rich_text",
        "elements": [{"type": "rich_text_preformatted", "elements": [text(value)]}],
    }


class TestQbotsMrkdwn:
    def test_reads_bold_italic_strike_and_code_and_undoes_slacks_escapes(self) -> None:
        assert rich_text("*Inbox:* Fix &lt;the&gt; _login_ &amp; ~old~ `a && b` flow") == {
            "type": "rich_text",
            "elements": [
                section(
                    text("Inbox:", {"bold": True}),
                    text(" Fix <the> "),
                    text("login", {"italic": True}),
                    text(" & "),
                    text("old", {"strike": True}),
                    text(" "),
                    text("a && b", {"code": True}),
                    text(" flow"),
                )
            ],
        }

    def test_leaves_snake_case_a_lone_star_and_2_times_3_alone(self) -> None:
        assert rich_text("my_snake_case * 2 * 3") == {
            "type": "rich_text",
            "elements": [section(text("my_snake_case * 2 * 3"))],
        }

    def test_reads_slacks_links_mentions_and_dates(self) -> None:
        block = rich_text(
            "<https://x.example/pr/1|PR #1> for <@UOWNER> at <!date^1796399100^{time}|10:25>, "
            "see <https://x.example>"
        )
        assert block["elements"] == [
            section(
                {"type": "link", "url": "https://x.example/pr/1", "text": "PR #1"},
                text(" for "),
                {"type": "user", "user_id": "UOWNER"},
                text(" at "),
                {"type": "date", "timestamp": 1796399100, "format": "{time}", "fallback": "10:25"},
                text(", see "),
                {"type": "link", "url": "https://x.example"},
            )
        ]

    def test_makes_bullet_lines_a_list_and_a_code_block_preformatted(self) -> None:
        block = rich_text("*Holdout:*\n• *H1* passed\n• H2 failed\n```a &lt; b\n`​`x```\ndone")
        assert block["elements"] == [
            section(text("Holdout:", {"bold": True})),
            {
                "type": "rich_text_list",
                "style": "bullet",
                "elements": [
                    section(text("H1", {"bold": True}), text(" passed")),
                    section(text("H2 failed")),
                ],
            },
            {"type": "rich_text_preformatted", "elements": [text("a < b\n``x")]},
            section(text("done")),
        ]

    def test_writes_back_as_the_mrkdwn_it_was_read_from(self) -> None:
        mrkdwn = (
            "*Inbox:* Fix &lt;it&gt;\n_Proposed by the PM: adding it to `STANDARDS.md`._\n"
            "• *H1* passed: <https://x.example|see>\n```code```"
        )
        assert rich_text_mrkdwn(rich_text(mrkdwn)) == mrkdwn


class TestTheAgentsMarkdown:
    def test_reads_headings_bold_lists_quotes_tables_and_fenced_code(self) -> None:
        markdown = (
            "# Today\n\n**Mail:** 3 new\n\n1. First\n2. Second\n   - nested\n\n> quoted\n\n"
            "| a | b |\n|---|---|\n| 1 | 2 |\n\n```ts\nconst a = 1 < 2;\n```\n---\n"
            "Bye [docs](https://docs.example)."
        )
        assert rich_text(markdown, "markdown")["elements"] == [
            section(text("Today", {"bold": True})),
            section(text("Mail:", {"bold": True}), text(" 3 new")),
            {
                "type": "rich_text_list",
                "style": "ordered",
                "elements": [section(text("First")), section(text("Second"))],
            },
            {
                "type": "rich_text_list",
                "style": "bullet",
                "indent": 1,
                "elements": [section(text("nested"))],
            },
            {"type": "rich_text_quote", "elements": [text("quoted")]},
            # One rich text block can't hold a table block, so the table reads as columns.
            {"type": "rich_text_preformatted", "elements": [text("a  b\n-  -\n1  2")]},
            {"type": "rich_text_preformatted", "elements": [text("const a = 1 < 2;")]},
            section(
                text("Bye "),
                {"type": "link", "url": "https://docs.example", "text": "docs"},
                text("."),
            ),
        ]

    def test_keeps_amp_as_the_agent_wrote_it_and_links_bare_addresses(self) -> None:
        assert rich_text("Tom &amp; Jerry at https://x.example/a_b.", "markdown")["elements"] == [
            section(
                text("Tom &amp; Jerry at "),
                {"type": "link", "url": "https://x.example/a_b"},
                text("."),
            )
        ]

    def test_is_never_an_empty_block(self) -> None:
        assert rich_text("", "markdown")["elements"] == [section(text(" "))]


FLIGHT_PRICES = "\n".join(
    [
        "Today's TLV → LHR prices:",
        "",
        "| Source | Today | Yesterday | Change |",
        "|:---|---:|---:|:---:|",
        "| [Skyscanner](https://www.skyscanner.com/transport/flights/tlv/lhr/) | $412 | $430 "
        "| **−$18** |",
        "| [Google Flights](https://www.google.com/travel/flights) | $405 | $405 | `same` |",
        "",
        "Cheapest is **Google Flights**.",
    ]
)


def test_a_markdown_table_becomes_a_table_block_between_the_words_around_it() -> None:
    bold = {"bold": True}
    assert rich_text_blocks(FLIGHT_PRICES, "markdown") == [
        {"type": "rich_text", "elements": [section(text("Today's TLV → LHR prices:"))]},
        {
            "type": "table",
            "column_settings": [
                {"align": "left"},
                {"align": "right"},
                {"align": "right"},
                {"align": "center"},
            ],
            "rows": [
                [
                    cell(text("Source", bold)),
                    cell(text("Today", bold)),
                    cell(text("Yesterday", bold)),
                    cell(text("Change", bold)),
                ],
                [
                    cell(
                        {
                            "type": "link",
                            "url": "https://www.skyscanner.com/transport/flights/tlv/lhr/",
                            "text": "Skyscanner",
                        }
                    ),
                    cell(text("$412")),
                    cell(text("$430")),
                    cell(text("−$18", bold)),
                ],
                [
                    cell(
                        {
                            "type": "link",
                            "url": "https://www.google.com/travel/flights",
                            "text": "Google Flights",
                        }
                    ),
                    cell(text("$405")),
                    cell(text("$405")),
                    cell(text("same", {"code": True})),
                ],
            ],
        },
        {
            "type": "rich_text",
            "elements": [section(text("Cheapest is "), text("Google Flights", bold), text("."))],
        },
    ]


class TestATableSlackCantShowAsATable:
    def test_reads_a_ragged_table_as_padded_aligned_columns(self) -> None:
        ragged = (
            "| Source | Today |\n|:---|---:|\n| [Skyscanner](https://sky.example) | **$412** |\n"
            "| `Kayak` |"
        )
        assert rich_text_blocks(ragged, "markdown") == [
            monospace("Source      Today\n----------  -----\nSkyscanner   $412\nKayak")
        ]

    @pytest.mark.parametrize(
        "table",
        [
            "| n |\n|---|\n" + "\n".join(f"| {n} |" for n in range(100)),
            "|" + " c |" * 21 + "\n|" + "---|" * 21 + "\n|" + " 1 |" * 21,
            "| a | b |\n|---|---|\n"
            + "\n".join(f"| {'x' * 100} | {'y' * 100} |" for _ in range(51)),
        ],
        ids=["101 rows", "21 columns", "over 10,000 characters"],
    )
    def test_reads_a_table_past_slacks_limits_as_monospace_columns(self, table: str) -> None:
        blocks = rich_text_blocks(table, "markdown")
        assert [block["type"] for block in blocks] == ["rich_text"]
        assert blocks[0]["elements"][0]["type"] == "rich_text_preformatted"
        assert "|" not in json.dumps(blocks)

    def test_makes_only_the_first_table_a_table_block(self) -> None:
        blocks = rich_text_blocks(
            "| a | b |\n|---|---|\n| 1 | 2 |\n\nand\n\n| c | d |\n|---|---|\n| 3 | 4 |", "markdown"
        )
        assert [block["type"] for block in blocks] == ["table", "rich_text"]
        assert blocks[1] == {
            "type": "rich_text",
            "elements": [
                section(text("and")),
                {"type": "rich_text_preformatted", "elements": [text("c  d\n-  -\n3  4")]},
            ],
        }

    def test_splits_a_mrkdwn_tables_cells_around_slack_links_and_escapes(self) -> None:
        assert rich_text_blocks(
            "| PR | Note |\n|---|---|\n| <https://x.example/pr/1|PR #1> | a &lt; b \\| c |"
        ) == [
            {
                "type": "table",
                "rows": [
                    [cell(text("PR", {"bold": True})), cell(text("Note", {"bold": True}))],
                    [
                        cell({"type": "link", "url": "https://x.example/pr/1", "text": "PR #1"}),
                        cell(text("a < b | c")),
                    ],
                ],
            }
        ]


class Recording:
    """A Slack that refuses with `refuse` any blocks, or only blocks with a table in them."""

    def __init__(self, refuse: str | None = None, refused: str = "blocks") -> None:
        self.posted: list[SlackMessage] = []
        self.refuse = refuse
        self.refused = refused

    async def post_message(self, message: SlackMessage) -> Posted:
        blocks = message.blocks
        refuses = (
            any(block["type"] == "table" for block in blocks or [])
            if self.refused == "tables"
            else blocks is not None
        )
        if self.refuse and refuses:
            raise SlackApiError(self.refuse)
        self.posted.append(message)
        return Posted(channel=message.channel, ts="1.0")

    async def update_message(self, message: SlackMessage) -> None:
        await self.post_message(message)

    async def delete_message(self, posted: Posted) -> None:
        raise AssertionError("Nothing to delete here.")

    async def set_status(self, channel: str, thread_ts: str, status: str) -> None:
        raise AssertionError("No status here.")

    async def upload_image(self, image: SlackImage) -> None:
        raise AssertionError("No picture here.")

    async def file_info(self, file_id: str) -> dict[str, Any]:
        raise AssertionError("No file here.")

    async def download(self, url: str, limit: int) -> bytes:
        raise AssertionError("No file here.")


class TestPostingAsRichText:
    async def test_gives_a_text_only_message_its_rich_text_and_leaves_own_blocks_alone(
        self,
    ) -> None:
        slack = Recording()
        api = with_rich_text(slack)
        own: list[Block] = [{"type": "divider"}]
        await api.post_message(SlackMessage(channel="C1", text="*Hi*"))
        await api.post_message(SlackMessage(channel="C1", text="fallback", blocks=own))
        assert slack.posted == [
            SlackMessage(
                channel="C1",
                text="*Hi*",
                blocks=[{"type": "rich_text", "elements": [section(text("Hi", {"bold": True}))]}],
            ),
            SlackMessage(channel="C1", text="fallback", blocks=own),
        ]

    async def test_posts_the_text_alone_when_slack_refuses_the_blocks(self) -> None:
        slack = Recording("msg_blocks_too_long")
        await with_rich_text(slack).post_message(SlackMessage(channel="C1", text="a long answer"))
        assert slack.posted == [SlackMessage(channel="C1", text="a long answer")]

    async def test_never_drops_buttons(self) -> None:
        slack = Recording("msg_blocks_too_long")
        api = with_rich_text(slack)
        words = [rich_text("a long answer", "markdown")]
        await api.post_message(SlackMessage(channel="C1", text="a long answer", blocks=words))
        with pytest.raises(SlackApiError, match="msg_blocks_too_long"):
            await api.post_message(
                SlackMessage(
                    channel="C1",
                    text="an item",
                    blocks=[*words, {"type": "actions", "elements": []}],
                )
            )
        assert slack.posted == [SlackMessage(channel="C1", text="a long answer")]

    async def test_posts_a_text_only_messages_table_as_a_table_block(self) -> None:
        slack = Recording()
        await with_rich_text(slack).post_message(SlackMessage(channel="C1", text=FLIGHT_PRICES))
        assert slack.posted == [
            SlackMessage(channel="C1", text=FLIGHT_PRICES, blocks=rich_text_blocks(FLIGHT_PRICES))
        ]
        assert [b["type"] for b in slack.posted[0].blocks or []] == [
            "rich_text",
            "table",
            "rich_text",
        ]

    async def test_posts_only_the_first_table_and_none_past_10000_characters(self) -> None:
        slack = Recording()
        api = with_rich_text(slack)
        big = "| a | b |\n|---|---|\n" + "\n".join(
            f"| {'x' * 100} | {'y' * 100} |" for _ in range(30)
        )
        first = rich_text_blocks(big, "markdown")[0]
        second = rich_text_blocks("| c |\n|---|\n| 3 |", "markdown")[0]
        await api.post_message(SlackMessage(channel="C1", text="two", blocks=[first, second]))
        await api.post_message(
            SlackMessage(channel="C1", text="too much", blocks=[first, rich_text("and"), first])
        )
        assert [[b["type"] for b in m.blocks or []] for m in slack.posted] == [
            ["table", "rich_text"],
            ["table", "rich_text", "rich_text"],
        ]
        assert (slack.posted[0].blocks or [])[1] == monospace("c\n-\n3")

    async def test_posts_a_refused_table_as_monospace_columns_with_its_buttons(self) -> None:
        slack = Recording("invalid_blocks", "tables")
        api = with_rich_text(slack)
        buttons: Block = {"type": "actions", "elements": []}
        await api.post_message(SlackMessage(channel="C1", text=FLIGHT_PRICES))
        await api.post_message(
            SlackMessage(
                channel="C1",
                text="an item",
                blocks=[*rich_text_blocks("| a | b |\n|---|---|\n| 1 | 2 |"), buttons],
            )
        )
        assert [b["type"] for b in slack.posted[0].blocks or []] == ["rich_text"] * 3
        assert (slack.posted[0].blocks or [])[1] == monospace(
            "Source          Today  Yesterday  Change\n"
            "--------------  -----  ---------  ------\n"
            "Skyscanner       $412       $430   −$18\n"
            "Google Flights   $405       $405   same"
        )
        assert slack.posted[1].blocks == [monospace("a  b\n-  -\n1  2"), buttons]

    async def test_still_fails_on_any_other_error(self) -> None:
        with pytest.raises(SlackApiError, match="channel_not_found"):
            await with_rich_text(Recording("channel_not_found")).post_message(
                SlackMessage(channel="C1", text="hi")
            )


# --- Hebrew ---

RLM, RLI, LRI, PDI = "\u200f", "\u2067", "\u2066", "\u2069"


def rtl(words: str) -> str:
    return f"{RLM}{RLI}{words}{PDI}"


def test_text_is_hebrew_by_all_its_letters_not_its_first() -> None:
    assert right_to_left("Moovit החזיר לי שגיאה 403.")
    assert right_to_left("[הסרטון](https://www.youtube.com/watch?v=a-very-long-latin-address)")
    assert not right_to_left("What does the word שלום mean in English?")
    assert not right_to_left("7–8")


def test_a_hebrew_answer_is_marked_to_read_right_to_left() -> None:
    answer = (
        "RDL מחליף דדליפט,\n3–5 דקות.\n\n"
        "- [קישור](https://example.com)\n- הריצו `uv run`\n\n"
        "```\nקשת 3–5\n```"
    )

    [block] = rich_text_blocks(answer, "markdown")

    paragraph, items, code = block["elements"]
    first, second = rtl("RDL מחליף דדליפט,"), rtl(f"{LRI}3–5{PDI} דקות.")
    assert paragraph == section(text(f"{first}\n{second}"))
    link = {"type": "link", "url": "https://example.com", "text": "קישור"}
    assert items["elements"] == [
        section(text(f"{RLM}{RLI}"), link, text(PDI)),
        section(text(f"{RLM}{RLI}הריצו "), text("uv run", {"code": True}), text(PDI)),
    ]
    assert code["elements"] == [text("קשת 3–5")]


def test_a_hebrew_table_starts_on_the_right() -> None:
    table = "| תרגיל | סטים |\n|---|:-:|\n| סקוואט | 3\u00d75–6 |"

    [block] = rich_text_blocks(table, "markdown")

    bold = {"bold": True}
    assert block == {
        "type": "table",
        "column_settings": [{"align": "center"}, {"align": "right"}],
        "rows": [
            [cell(text(rtl("סטים"), bold)), cell(text(rtl("תרגיל"), bold))],
            [cell(text(rtl(f"{LRI}3\u00d75–6{PDI}"))), cell(text(rtl("סקוואט")))],
        ],
    }


def test_an_english_answer_has_no_marks() -> None:
    blocks = rich_text_blocks("The word שלום means hello: 3–5 times.\n\n- one", "markdown")
    assert not any(mark in json.dumps(blocks, ensure_ascii=False) for mark in (RLM, RLI, LRI))
