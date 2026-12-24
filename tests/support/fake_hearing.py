"""A fake of qbot's hearing (`create_app(hearing=)`): the words it is given for each recording's
bytes. No test opens audio or runs a model."""

from qbot.hearing.hearing import CantHear, Heard, Language


class FakeHearing:
    def __init__(self, says: dict[bytes, str] | None = None, *, otherwise: str = "") -> None:
        self.says = says or {}
        self.otherwise = otherwise
        self.heard: list[bytes] = []
        self.refusal: str | None = None

    async def hear(self, recording: bytes) -> Heard:
        self.heard.append(recording)
        if self.refusal is not None:
            raise CantHear(self.refusal)
        text = self.says.get(recording, self.otherwise)
        if not text:
            raise CantHear("The fake wasn't told what that recording says.")
        language: Language = "he" if any("\u0590" <= c <= "\u05ff" for c in text) else "en"
        return Heard(text=text, language=language)

    async def aclose(self) -> None:
        pass
