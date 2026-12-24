"""Text as Slack's rich text blocks, so a message reads as Slack's own composer posts it (ported
from software-factory's rich-text.ts).

Two dialects:
- `mrkdwn`: qbot's own Slack mrkdwn. `&amp;`, `&lt;` and `&gt;` stand for `&`, `<` and `>`, and
  a code block's first line is code.
- `markdown`: the Markdown the agent writes, kept as it is: a code fence's first word names its
  language and is dropped.

Read: `*bold*` (or `**bold**`), `_italic_`, `~strike~`, `` `code` ``, code blocks, `• `, `- ` and
`1. ` lists (indented ones nested), `> ` quotes, `# ` headings (in bold), Markdown tables, Slack's
`<url|text>`, `<@user>`, `<#channel>` and `<!date^…>` tokens, Markdown `[text](url)` links and
bare web addresses. A message's first well-formed table within Slack's limits is a table block;
any other table reads as padded monospace columns, never raw pipes.

A message that is mainly Hebrew is marked to read right to left (`qbot.slack.direction`), and its
table block has its first column on the right.
"""

import re
from dataclasses import dataclass
from typing import Any, Literal, cast

from qbot.slack.direction import marked_elements, right_to_left, unmarked

type Dialect = Literal["mrkdwn", "markdown"]
type Block = dict[str, Any]
type Element = dict[str, Any]
type Style = dict[str, bool]
type Align = Literal["left", "center", "right"] | None

# Slack's limits on table blocks.
TABLE_MAX_ROWS = 100
TABLE_MAX_COLUMNS = 20
TABLE_MAX_CHARACTERS = 10_000

ZWSP = "​"


@dataclass(frozen=True)
class _Table:
    """A run of `|…|` lines as written: its rows' cells (separator rows dropped) and the
    separator's alignments. `headed`: the second line was the `|---|` row."""

    rows: list[list[str]]
    align: list[Align]
    headed: bool
    well_formed: bool


type _Piece = Element | _Table


def rich_text(text: str, dialect: Dialect = "mrkdwn") -> Block:
    """Text as one rich text block (a table in it as monospace columns)."""
    return {"type": "rich_text", "elements": rich_text_elements(text, dialect)}


def rich_text_elements(text: str, dialect: Dialect = "mrkdwn") -> list[Element]:
    """`text` as the elements of a rich text block; several texts' elements go in one block."""
    elements = [
        _table_monospace(piece, dialect) if isinstance(piece, _Table) else piece
        for piece in _pieces(text, dialect)
    ]
    return elements or [_blank()]


def rich_text_blocks(text: str, dialect: Dialect = "mrkdwn") -> list[Block]:
    """Text as the blocks of one message: rich text, with its first Markdown table a table block
    (so a message may be rich text, a table, then rich text)."""
    rtl = right_to_left(text)
    blocks: list[Block] = []
    words: list[Element] = []
    tabled = False
    for piece in _pieces(text, dialect):
        if not isinstance(piece, _Table):
            words.append(_right_to_left(piece) if rtl else piece)
            continue
        table = None if tabled else _table_block(piece, dialect, rtl=rtl)
        if table is None:
            words.append(_table_monospace(piece, dialect))
            continue
        if words:
            blocks.append({"type": "rich_text", "elements": words})
        words = []
        blocks.append(table)
        tabled = True
    if words or not blocks:
        blocks.append({"type": "rich_text", "elements": words or [_blank()]})
    return blocks


def _right_to_left(piece: Element) -> Element:
    """A paragraph, heading, quote or list marked to read right to left; code stays as it is."""
    if piece["type"] == "rich_text_preformatted":
        return piece
    if piece["type"] == "rich_text_list":
        return {**piece, "elements": [_right_to_left(item) for item in piece["elements"]]}
    return {**piece, "elements": marked_elements(piece["elements"])}


def _blank() -> Element:
    return {"type": "rich_text_section", "elements": [{"type": "text", "text": " "}]}


def _unescape(text: str) -> str:
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _pieces(text: str, dialect: Dialect) -> list[_Piece]:
    out: list[_Piece] = []
    parts = text.split("```")
    # An unclosed fence is text, as Slack reads it.
    if len(parts) % 2 == 0:
        last = parts.pop()
        parts[-1] += f"```{last}"
    for index, part in enumerate(parts):
        if index % 2 == 0:
            out.extend(_line_blocks(part, dialect))
        else:
            out.append(_preformatted(_code_of(part, dialect)))
    return out


def _code_of(code: str, dialect: Dialect) -> str:
    """A code block's text: the zero-width spaces that kept backticks apart gone, and a Markdown
    fence's language dropped."""
    text = _unescape(code) if dialect == "mrkdwn" else re.sub(r"^[\w+#.-]*\n", "", code, count=1)
    text = text.replace(f"`{ZWSP}", "`")
    text = re.sub(f"^{ZWSP}|{ZWSP}$", "", text)
    if dialect == "markdown":
        text = re.sub(r"^\n+|\n+$", "", text)
    return text or " "


def _preformatted(text: str) -> Element:
    return {"type": "rich_text_preformatted", "elements": [{"type": "text", "text": text}]}


_BULLET = re.compile(r"^(\s*)(?:[•◦▪‣*-])\s+(.*)$")
_NUMBERED = re.compile(r"^(\s*)(\d+)[.)]\s+(.*)$")
_QUOTE = re.compile(r"^>\s?(.*)$")
_HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*$")
_TABLE = re.compile(r"^\s*\|.*\|\s*$")
_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")


@dataclass
class _List:
    style: Literal["bullet", "ordered"]
    indent: int
    items: list[str]
    start: int | None


def _line_blocks(text: str, dialect: Dialect) -> list[_Piece]:
    """The text between code blocks: paragraphs, lists, quotes, headings and tables."""
    blocks: list[_Piece] = []
    paragraph: list[str] = []
    listing: _List | None = None
    quote: list[str] = []
    table: list[str] = []

    def flush_paragraph() -> None:
        nonlocal paragraph
        # Blank lines at either end only space the block from its neighbours.
        while paragraph and paragraph[0].strip() == "":
            paragraph.pop(0)
        while paragraph and paragraph[-1].strip() == "":
            paragraph.pop()
        if paragraph:
            blocks.append(
                {"type": "rich_text_section", "elements": _inline("\n".join(paragraph), dialect)}
            )
        paragraph = []

    def flush_list() -> None:
        nonlocal listing
        if listing is None:
            return
        block: Block = {"type": "rich_text_list", "style": listing.style}
        if listing.indent > 0:
            block["indent"] = listing.indent
        if listing.start is not None and listing.start != 1:
            block["offset"] = listing.start - 1
        block["elements"] = [
            {"type": "rich_text_section", "elements": _inline(item, dialect)}
            for item in listing.items
        ]
        blocks.append(block)
        listing = None

    def flush_quote() -> None:
        nonlocal quote
        if quote:
            blocks.append(
                {"type": "rich_text_quote", "elements": _inline("\n".join(quote), dialect)}
            )
        quote = []

    def flush_table() -> None:
        nonlocal table
        if table:
            blocks.append(_markdown_table(table, dialect))
        table = []

    def flush_all() -> None:
        flush_paragraph()
        flush_list()
        flush_quote()
        flush_table()

    for line in text.split("\n"):
        bullet = _BULLET.match(line)
        numbered = _NUMBERED.match(line)
        if bullet or numbered:
            if bullet:
                indent_text, body, start = bullet.group(1), bullet.group(2), None
                style: Literal["bullet", "ordered"] = "bullet"
            else:
                numbered = cast(re.Match[str], numbered)
                indent_text, body = numbered.group(1), numbered.group(3)
                start = int(numbered.group(2))
                style = "ordered"
            indent = min(len(indent_text.replace("\t", "    ")) // 2, 8)
            flush_paragraph()
            flush_quote()
            flush_table()
            if listing is not None and (listing.style != style or listing.indent != indent):
                flush_list()
            if listing is None:
                listing = _List(style=style, indent=indent, items=[], start=start)
            listing.items.append(body)
            continue
        quoted = _QUOTE.match(line)
        if quoted:
            flush_paragraph()
            flush_list()
            flush_table()
            quote.append(quoted.group(1))
            continue
        if _TABLE.match(line):
            flush_paragraph()
            flush_list()
            flush_quote()
            table.append(line.strip())
            continue
        heading = _HEADING.match(line)
        if heading:
            flush_all()
            blocks.append(
                {
                    "type": "rich_text_section",
                    "elements": _inline(heading.group(1), dialect, {"bold": True}),
                }
            )
            continue
        if dialect == "markdown" and _RULE.match(line):
            flush_all()
            continue
        # A blank line ends a list or quote; other lines carry on the paragraph.
        if listing is not None or quote or table:
            flush_list()
            flush_quote()
            flush_table()
        paragraph.append(line)
    flush_all()
    return blocks


_SEPARATOR_CELL = re.compile(r"^:?-+:?$")


def _is_separator(row: list[str]) -> bool:
    return bool(row) and all(_SEPARATOR_CELL.match(cell) for cell in row)


def _alignment(cell: str) -> Align:
    if cell.endswith(":"):
        return "center" if cell.startswith(":") else "right"
    return "left" if cell.startswith(":") else None


def _markdown_table(lines: list[str], dialect: Dialect) -> _Table:
    cells = [_table_cells(line, dialect) for line in lines]
    headed = len(cells) >= 2 and _is_separator(cells[1])
    align: list[Align] = [_alignment(cell) for cell in cells[1]] if headed else []
    rows = [row for row in cells if not _is_separator(row)]
    width = len(rows[0]) if rows else 0
    well_formed = (
        headed
        and all(not _is_separator(row) for row in cells[2:])
        and all(len(row) == width for row in rows)
        and len(align) == width
    )
    return _Table(rows=rows, align=align, headed=headed, well_formed=well_formed)


def _table_cells(line: str, dialect: Dialect) -> list[str]:
    """A table line's cells, trimmed: split on `|`, but not an escaped `\\|`, one in code, or one
    in a Slack `<url|text>` token."""
    body = re.sub(r"(?<!\\)\|$", "", re.sub(r"^\|", "", line.strip()))
    cells: list[str] = []
    cell = ""
    code = False
    token = False
    i = 0
    while i < len(body):
        character = body[i]
        if character == "\\" and body[i + 1 : i + 2] == "|":
            cell += "|"
            i += 2
            continue
        if character == "`":
            code = not code
        elif dialect == "mrkdwn" and not code and character == "<":
            token = True
        elif dialect == "mrkdwn" and character == ">":
            token = False
        if character == "|" and not code and not token:
            cells.append(cell.strip())
            cell = ""
            i += 1
            continue
        cell += character
        i += 1
    cells.append(cell.strip())
    return cells


def _table_block(table: _Table, dialect: Dialect, *, rtl: bool = False) -> Block | None:
    """The table as Slack's table block, or None when Slack won't take it. Slack draws columns
    from the left, so a right-to-left table's are given last first, each on its right side."""
    if (
        not table.well_formed
        or len(table.rows) > TABLE_MAX_ROWS
        or len(table.align) > TABLE_MAX_COLUMNS
    ):
        return None

    def shown(cell: str, header: bool) -> Block:
        words = _inline(cell, dialect, {"bold": True} if header else {})
        section = {
            "type": "rich_text_section",
            "elements": marked_elements(words) if rtl else words,
        }
        return {"type": "rich_text", "elements": [section]}

    rows = [[shown(cell, index == 0) for cell in row] for index, row in enumerate(table.rows)]
    align = table.align
    if rtl:
        rows = [row[::-1] for row in rows]
        align = ["center" if a == "center" else "right" for a in reversed(align)]
    block: Block = {"type": "table"}
    if any(a is not None for a in align):
        block["column_settings"] = [{} if a is None else {"align": a} for a in align]
    block["rows"] = rows
    return None if table_characters(block) > TABLE_MAX_CHARACTERS else block


def table_characters(table: Block) -> int:
    """How many characters a table block holds: its cells' words and link addresses."""
    count = 0
    for row in table["rows"]:
        for cell in row:
            if cell.get("type") != "rich_text":
                count += len(cell.get("text") or "")
                continue
            count += len(rich_text_plain(cell))
            for element in cell["elements"]:
                if element["type"] == "rich_text_section":
                    for leaf in element["elements"]:
                        if leaf["type"] == "link":
                            count += len(leaf["url"])
    return count


def _table_monospace(table: _Table, dialect: Dialect) -> Element:
    rows = [
        ["".join(_element_text(e) for e in _inline(cell, dialect)) for cell in row]
        for row in table.rows
    ]
    return _preformatted(_monospace(rows, table.align, table.headed))


def table_as_monospace(table: Block) -> Block:
    """A table block as the rich text that shows it in monospace columns: for when Slack won't
    take the table."""
    rows = [
        [
            rich_text_plain(cell) if cell.get("type") == "rich_text" else (cell.get("text") or "")
            for cell in row
        ]
        for row in table["rows"]
    ]
    align: list[Align] = [setting.get("align") for setting in table.get("column_settings", [])]
    return {"type": "rich_text", "elements": [_preformatted(_monospace(rows, align, True))]}


def _monospace(rows: list[list[str]], align: list[Align], headed: bool) -> str:
    rows = [[unmarked(cell) for cell in row] for row in rows]
    columns = max([0, *(len(row) for row in rows)])
    widths = [
        max([1, *(len(row[c]) if c < len(row) else 0 for row in rows)]) for c in range(columns)
    ]

    def pad(text: str, column: int) -> str:
        room = widths[column] - len(text)
        how = align[column] if column < len(align) else None
        if how == "right":
            return " " * room + text
        if how == "center":
            return " " * (room // 2) + text + " " * (room - room // 2)
        return text + " " * room

    def line(row: list[str]) -> str:
        return "  ".join(
            pad(row[c] if c < len(row) else "", c) for c in range(len(widths))
        ).rstrip()

    lines = [line(row) for row in rows]
    if headed and lines:
        lines.insert(1, "  ".join("-" * size for size in widths))
    return "\n".join(lines) or " "


def _boundary(character: str) -> bool:
    """Whether a style's mark may stand next to this character: anything but a letter or digit."""
    return not (character.isalpha() or character.isnumeric())


_MARKS = {"*": "bold", "_": "italic", "~": "strike"}
_URL = re.compile(r"^https?://[^\s<>()]*[^\s<>().,;:!?'\"*_~]")
_MARKDOWN_LINK = re.compile(r"^\[([^\]\n]+)\]\((https?://[^\s)]+)\)")


def _same_style(a: Style, b: Style) -> bool:
    return all(bool(a.get(key)) == bool(b.get(key)) for key in {*a, *b})


def _inline(text: str, dialect: Dialect, style: Style | None = None) -> list[Element]:
    """Inline text: styles, code, links, mentions and dates."""
    style = style or {}
    out: list[Element] = []
    plain = ""

    def push_text(value: str, extra: Style | None = None) -> None:
        merged = {**style, **(extra or {})}
        words = _unescape(value) if dialect == "mrkdwn" else value
        if words == "":
            return
        if out and out[-1]["type"] == "text" and _same_style(out[-1].get("style", {}), merged):
            out[-1]["text"] += words
            return
        element: Element = {"type": "text", "text": words}
        if merged:
            element["style"] = merged
        out.append(element)

    def flush() -> None:
        nonlocal plain
        push_text(plain)
        plain = ""

    def with_style(element: Element) -> Element:
        return {**element, "style": style} if style else element

    i = 0
    while i < len(text):
        rest = text[i:]
        before = " " if i == 0 else text[i - 1]

        if rest.startswith("`"):
            end = text.find("`", i + 1)
            if end > i + 1:
                flush()
                push_text(text[i + 1 : end], {"code": True})
                i = end + 1
                continue

        if rest.startswith("<"):
            end = text.find(">", i + 1)
            token = None if end == -1 else _slack_token(text[i + 1 : end], dialect)
            if token is not None:
                flush()
                out.append(with_style(token))
                i = end + 1
                continue

        if rest.startswith("["):
            link = _MARKDOWN_LINK.match(rest)
            if link:
                flush()
                out.append(
                    with_style({"type": "link", "url": link.group(2), "text": link.group(1)})
                )
                i += len(link.group(0))
                continue

        if (rest.startswith(("http://", "https://"))) and _boundary(before):
            url = _URL.match(rest)
            if url:
                flush()
                address = _unescape(url.group(0)) if dialect == "mrkdwn" else url.group(0)
                out.append(with_style({"type": "link", "url": address}))
                i += len(url.group(0))
                continue

        mark = text[i]
        if mark in _MARKS and _boundary(before):
            width = 2 if text[i + 1 : i + 2] == mark else 1
            fence = mark * width
            close = _closing_mark(text, i + width, fence)
            if close != -1:
                flush()
                out.extend(_inline(text[i + width : close], dialect, {**style, _MARKS[mark]: True}))
                i = close + width
                continue

        plain += text[i]
        i += 1
    flush()
    return out or [{"type": "text", "text": " "}]


def _closing_mark(text: str, start: int, fence: str) -> int:
    """Where a style that opened just before `start` closes, or -1: never across a blank line,
    never on a space."""
    if start >= len(text) or text[start].isspace():
        return -1
    at = text.find(fence, start)
    while at != -1:
        inner = text[start:at]
        if "\n\n" in inner:
            return -1
        after = text[at + len(fence)] if at + len(fence) < len(text) else " "
        if inner and not text[at - 1].isspace() and _boundary(after) and after != fence[0]:
            return at
        at = text.find(fence, at + 1)
    return -1


_USER = re.compile(r"^@([UW][A-Z0-9]+)$")
_CHANNEL = re.compile(r"^#(C[A-Z0-9]+)$")
_DATE = re.compile(r"^!date\^(\d+)\^([^^]+)(?:\^(\S+))?$")
_LINK_TARGET = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|mailto:)\S+$", re.I)


def _slack_token(token: str, dialect: Dialect) -> Element | None:
    """A Slack `<…>` token as a rich text element, or None when it isn't one."""
    target, _, label_text = token.partition("|")
    label = label_text if "|" in token else None
    if user := _USER.match(target):
        return {"type": "user", "user_id": user.group(1)}
    if channel := _CHANNEL.match(target):
        return {"type": "channel", "channel_id": channel.group(1)}
    if date := _DATE.match(target):
        element: Element = {
            "type": "date",
            "timestamp": int(date.group(1)),
            "format": date.group(2),
        }
        if date.group(3) is not None:
            element["url"] = date.group(3)
        if label is not None:
            element["fallback"] = label
        return element
    if _LINK_TARGET.match(target):
        words = None if label is None else _unescape(label) if dialect == "mrkdwn" else label
        link: Element = {"type": "link", "url": target.replace("&amp;", "&")}
        if words:
            link["text"] = words
        return link
    return None


def rich_text_mrkdwn(block: Block) -> str:
    """A rich text block written back as Slack mrkdwn: what `rich_text` reads, so a test can say
    what a message shows in the words it was written in."""

    def leaf(element: Element) -> str:
        kind = element["type"]
        if kind == "text":
            if element.get("style", {}).get("code"):
                return f"`{_escape(element['text'])}`"
            return _escape(element["text"])
        if kind == "link":
            if element.get("text") is None:
                return f"<{element['url']}>"
            return f"<{element['url']}|{_escape(element['text'])}>"
        if kind == "user":
            return f"<@{element['user_id']}>"
        if kind == "channel":
            return f"<#{element['channel_id']}>"
        if kind == "date":
            url = f"^{element['url']}" if element.get("url") else ""
            fallback = f"|{element['fallback']}" if "fallback" in element else ""
            return f"<!date^{element['timestamp']}^{element['format']}{url}{fallback}>"
        return ""

    marks = [("bold", "*"), ("italic", "_"), ("strike", "~")]

    def render(elements: list[Element], depth: int) -> str:
        if depth == len(marks):
            return "".join(leaf(e) for e in elements)
        key, mark = marks[depth]
        runs: list[tuple[bool, list[Element]]] = []
        for element in elements:
            on = bool(element.get("style", {}).get(key))
            if runs and runs[-1][0] == on:
                runs[-1][1].append(element)
            else:
                runs.append((on, [element]))
        parts: list[str] = []
        for on, run in runs:
            words = render(run, depth + 1)
            if not on:
                parts.append(words)
                continue
            body = words.strip()
            lead = words[: len(words) - len(words.lstrip())]
            trail = words[len(words.rstrip()) :]
            parts.append(words if body == "" else f"{lead}{mark}{body}{mark}{trail}")
        return "".join(parts)

    lines: list[str] = []
    for element in block["elements"]:
        kind = element["type"]
        if kind == "rich_text_section":
            lines.append(render(element["elements"], 0))
        elif kind == "rich_text_quote":
            lines.append(
                "\n".join(f">{line}" for line in render(element["elements"], 0).split("\n"))
            )
        elif kind == "rich_text_preformatted":
            lines.append(f"```{render(element['elements'], 0)}```")
        elif kind == "rich_text_list":
            items: list[str] = []
            for index, item in enumerate(element["elements"]):
                bullet = (
                    "•"
                    if element["style"] == "bullet"
                    else f"{index + 1 + element.get('offset', 0)}."
                )
                indent = "  " * element.get("indent", 0)
                items.append(f"{indent}{bullet} {render(item['elements'], 0)}")
            lines.append("\n".join(items))
    return "\n".join(lines)


def rich_text_plain(block: Block) -> str:
    """The plain words of a rich text block, as a reader sees them."""
    lines: list[str] = []
    for element in block["elements"]:
        if element["type"] == "rich_text_list":
            lines.append(
                "\n".join(
                    "• " + "".join(_element_text(e) for e in item["elements"])
                    for item in element["elements"]
                )
            )
        else:
            lines.append("".join(_element_text(e) for e in element["elements"]))
    return "\n".join(lines)


def _element_text(element: Element) -> str:
    kind = element["type"]
    if kind == "text":
        return element["text"]
    if kind == "link":
        return element.get("text") or element["url"]
    if kind == "user":
        return f"@{element['user_id']}"
    if kind == "channel":
        return f"#{element['channel_id']}"
    if kind == "date":
        return element.get("fallback") or str(element["timestamp"])
    return ""
