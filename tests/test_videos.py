"""The YouTube videos an answer links to (qbot#90): only their 11-character ids are taken, and
qbot rebuilds each address itself, so a preview never opens anything else the model wrote."""

import pytest

from qbot.surfaces.videos import MAX_VIDEOS, video_ids, video_url


@pytest.mark.parametrize(
    ("answer", "ids"),
    [
        ("[Watch](https://www.youtube.com/watch?v=jVBlkOF8sHk) (1:09:30)", ["jVBlkOF8sHk"]),
        ("https://youtu.be/M6mYodf0dJM?t=10", ["M6mYodf0dJM"]),
        ("https://m.youtube.com/watch?feature=share&v=dtAJ2dOd3ko", ["dtAJ2dOd3ko"]),
        ("https://www.youtube.com/shorts/dtAJ2dOd3ko and /embed/ too", ["dtAJ2dOd3ko"]),
        ("https://www.youtube.com/embed/AAAAAAAAAAA", ["AAAAAAAAAAA"]),
        ("http://youtube.com/live/BBBBBBBBBBB", ["BBBBBBBBBBB"]),
        ("https://youtu.be/jVBlkOF8sHk https://youtu.be/jVBlkOF8sHk", ["jVBlkOF8sHk"]),
        ("https://www.youtube.com/@mattpocockuk/videos", []),
        ("https://www.youtube.com/watch?v=tooShort", []),
        ("https://www.youtube.com/watch?v=jVBlkOF8sHkTOOLONG", []),
        ("https://notyoutube.example/watch?v=jVBlkOF8sHk", []),
    ],
)
def test_finds_the_videos_an_answer_links_to(answer: str, ids: list[str]) -> None:
    assert video_ids(answer) == ids


def test_at_most_three() -> None:
    answer = " ".join(f"https://youtu.be/{letter * 11}" for letter in "ABCDE")
    assert video_ids(answer) == [letter * 11 for letter in "ABC"][:MAX_VIDEOS]


def test_the_address_is_qbots_own() -> None:
    assert video_url("jVBlkOF8sHk") == "https://www.youtube.com/watch?v=jVBlkOF8sHk"
    with pytest.raises(ValueError, match="not a YouTube video id"):
        video_url("jVBlkOF8sHk&x=1")
