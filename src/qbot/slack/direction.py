"""Hebrew (and Arabic) in Slack. Slack's blocks have no text direction, only a table column's
alignment, so what can be said is said in the text itself, with Unicode's own invisible marks:

- each line opens with a right-to-left mark, for an app that takes a line's side from its first
  letter, so a line opening with an English word or a number isn't put on the left;
- the line is a right-to-left run of its own, so its words, full stop and brackets are in order
  even in an app that keeps every line on the left;
- each run of figures (`7–8`) stays left to right, or it would show turned around.

The web UI has the same rules for what counts as Hebrew (`web/src/lib/text-direction.ts`).
"""

import re
import unicodedata
from typing import Any

RLM = "\u200f"
_RLI, _LRI, _PDI = "\u2067", "\u2066", "\u2069"
_OPEN = f"{RLM}{_RLI}"
_MARKS = re.compile(f"[{RLM}{_RLI}{_LRI}{_PDI}]")
# Code, a link's address and a bare address say nothing about the language around them.
_NOT_PROSE = re.compile(
    r"```.*?(?:```|\Z)|`[^`\n]*`|\]\([^)\s]*\)|\b(?:https?://|www\.)\S+", re.DOTALL
)
# Hebrew prose is full of English names and terms, so it needn't be most of the letters.
_RTL_SHARE = 0.3
_NUMBER = r"[0-9]+(?:[.,:][0-9]+)*%?"
_FIGURES = re.compile(rf"{_NUMBER}(?:\s?[\u00d7x*–—−/+=-]\s?{_NUMBER})+")


def right_to_left(text: str) -> bool:
    """Whether the text is mainly Hebrew or Arabic, by the letters of all of it."""
    sides = [unicodedata.bidirectional(char) for char in _NOT_PROSE.sub(" ", text)]
    rtl = sum(side in ("R", "AL") for side in sides)
    return rtl > 0 and rtl / (rtl + sides.count("L")) >= _RTL_SHARE


def unmarked(text: str) -> str:
    """The text without the marks: for counting its columns."""
    return _MARKS.sub("", text)


def _figures(text: str) -> str:
    return _FIGURES.sub(lambda run: f"{_LRI}{run.group(0)}{_PDI}", text)


def marked(text: str) -> str:
    """Plain text with each of its lines marked."""
    return "\n".join(
        f"{_OPEN}{_figures(line)}{_PDI}" if line.strip() else line for line in text.split("\n")
    )


def marked_elements(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The words, links and mentions of one paragraph, item, quote or cell, with each of its lines
    marked. Code and links are left as they are, so what is copied from them is exact."""

    def words(element: dict[str, Any]) -> bool:
        return element["type"] == "text" and not element.get("style", {}).get("code")

    out = [
        {**e, "text": _figures(e["text"]).replace("\n", f"{_PDI}\n{_OPEN}")} if words(e) else e
        for e in elements
    ]
    if words(out[0]):
        out[0] = {**out[0], "text": f"{_OPEN}{out[0]['text']}"}
    else:
        out.insert(0, {"type": "text", "text": _OPEN})
    if words(out[-1]):
        out[-1] = {**out[-1], "text": f"{out[-1]['text']}{_PDI}"}
    else:
        out.append({"type": "text", "text": _PDI})
    return out
