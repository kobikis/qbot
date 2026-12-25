"""What the Owner can't see in a call they are asked to approve: characters that show as nothing,
or that reorder what is shown (zero-width and direction marks, Unicode tags, variation selectors,
blank letters). Words can be spelled in them, so a mail holding one isn't shown as mail
(`qbot.mcp.mail`), a Reply holding one is refused (`qbot.replies`), and in the exact JSON each is
written out as its escape. An emoji's own
invisible parts are left alone where an emoji uses them.
"""

import json
import re
import unicodedata
from typing import Any

# Letters and marks that draw nothing, besides the categories below.
_BLANK = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]"
)
# Controls, format marks, surrogates, private use, unassigned, line and paragraph separators.
_HIDDEN = {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}
# A picture and the marks that shape it: "❤️", "1️⃣", and "👩‍💻", pictures joined into one.
_SHAPED = re.compile("(?<=[\u203c-\u3299\U0001f000-\U0001faff0-9#*])\ufe0f")
_JOINED = re.compile(
    "(?<=[\u203c-\u3299\ufe0f\U0001f000-\U0001faff])\u200d(?=[\u203c-\u3299\U0001f000-\U0001faff])"
)


def _is_hidden(char: str) -> bool:
    return unicodedata.category(char) in _HIDDEN or _BLANK.match(char) is not None


def _places(text: str) -> list[int]:
    """Where `text` holds a character the Owner couldn't see. A line break and a tab they can."""
    emoji = {m.start() for shape in (_SHAPED, _JOINED) for m in shape.finditer(text)}
    return [
        place
        for place, char in enumerate(text)
        if char not in "\n\t" and place not in emoji and _is_hidden(char)
    ]


def hides(text: str) -> bool:
    return bool(_places(text))


def hidden(text: str) -> list[str]:
    """The characters of `text` the Owner couldn't see, once each, by name ("U+202E")."""
    return list(dict.fromkeys(f"U+{ord(text[place]):04X}" for place in _places(text)))


def exact_json(arguments: dict[str, Any]) -> str:
    """A call's arguments as the Owner reads them: JSON, any language's letters as they are, and
    what they couldn't see as `\\uXXXX`."""
    text = json.dumps(arguments, indent=2, ensure_ascii=False)
    hidden = set(_places(text))
    return "".join(
        json.dumps(char)[1:-1] if place in hidden else char for place, char in enumerate(text)
    )
