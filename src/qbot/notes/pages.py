"""Where the web UI shows a Note."""

from urllib.parse import quote


def note_page(note_id: str) -> str:
    return f"/notes?note={quote(note_id)}"
