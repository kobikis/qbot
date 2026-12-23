"""The YouTube videos an answer links to, for a player under it on Slack and Telegram (qbot#90).

Link previews stay off for everything the model writes: a preview makes Slack's or Telegram's
servers open the link as soon as the message arrives, and a link can carry the Owner's data in
its address. A video is the one exception, and qbot writes its address itself: only the
11-character video id is taken from the answer, and the link is rebuilt around it, so nothing
else the model wrote can ride along.
"""

import re

MAX_VIDEOS = 3

# A video's id in the links YouTube uses: watch?v=, youtu.be/, shorts/, embed/, live/.
_ID = r"([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])"
_LINKS = re.compile(
    r"https?://(?:(?:www|m|music)\.)?(?:"
    rf"youtube\.com/watch\?(?:[^\s)\]>\"']*?&)?v={_ID}"
    rf"|youtube\.com/(?:shorts|embed|live)/{_ID}"
    rf"|youtu\.be/{_ID}"
    r")",
    re.IGNORECASE,
)


def video_ids(answer: str) -> list[str]:
    """The videos `answer` links to, in order, each once, at most `MAX_VIDEOS`."""
    found: list[str] = []
    for match in _LINKS.finditer(answer):
        video = next(group for group in match.groups() if group is not None)
        if video not in found:
            found.append(video)
        if len(found) == MAX_VIDEOS:
            break
    return found


def video_url(video: str) -> str:
    """The video's address, as qbot writes it."""
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", video) is None:
        raise ValueError("not a YouTube video id")
    return f"https://www.youtube.com/watch?v={video}"
