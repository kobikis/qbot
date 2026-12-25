"""A fake model for proposed Notes in the e2e app (web/e2e/notes.spec.ts): "Propose notes:
<title> = <text> | <title> = <text> …" calls `propose_notes` with them; once the Owner decides it
answers "Approved: …" or "Rejected: …" (`ProposingChatModel`)."""

from langchain_core.language_models import BaseChatModel

from qbot.agent.protocol import TaskRequest
from support.proposing_model import ProposingChatModel

PROPOSE = "Propose notes:"


def note_script(request: TaskRequest) -> BaseChatModel | None:
    """A model for a question proposing Notes, or None for any other."""
    if not request.text.startswith(PROPOSE):
        return None
    notes: list[dict[str, str]] = []
    for part in request.text.removeprefix(PROPOSE).split("|"):
        title, _, text = part.partition("=")
        notes.append({"title": title.strip(), "text": text.strip()})
    call = {"name": "propose_notes", "args": {"notes": notes}, "id": "notes-1"}
    return ProposingChatModel(calls=[call])
