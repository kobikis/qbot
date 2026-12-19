"""Settings → GitHub's words, ported from software-factory's github-connection.ts and its
connection view: why a pasted token isn't kept, and what the card lists of a connected one."""

from collections.abc import Sequence
from typing import Literal

type Permission = Literal["metadata", "issues", "pulls", "contents", "actions", "statuses"]

# The reads qbot checks a token can make, one per asked permission. Write on Issues and Pull
# requests is asked for (for approved comments and issues, after cutover) but never checked:
# checking it would mean writing.
CHECKED_PERMISSIONS: tuple[Permission, ...] = (
    "metadata",
    "issues",
    "pulls",
    "contents",
    "actions",
    "statuses",
)

PERMISSION_WORDS: dict[Permission, str] = {
    "metadata": "Metadata",
    "issues": "Issues",
    "pulls": "Pull requests",
    "contents": "Contents",
    "actions": "Actions",
    "statuses": "Commit statuses",
}


def listed(items: Sequence[str]) -> str:
    """ "a", "a and b", "a, b and c"."""
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} and {items[-1]}"


TOKEN_WORDS = {
    "not-a-token": (
        "That isn't a GitHub personal access token: a fine-grained one starts with github_pat_."
    ),
    "refused": "GitHub refused this token: it's wrong, expired or revoked. Make a new one and "
    "paste it.",
    "classic": "That's a classic token, which reaches every repo you can. Make a fine-grained "
    "token instead, for only the repos qbot should read.",
    "no-repos": "This token reaches no repos. Edit it on GitHub and pick the repos qbot should "
    "read.",
    "unreachable": "GitHub didn't answer, so nothing was saved. Try again in a moment.",
}


def notifications_token_words(
    problem: str, scopes: Sequence[str] = (), login: str = "", expected: str = ""
) -> str:
    match problem:
        case "not-a-token":
            return "That isn't a GitHub classic personal access token: one starts with ghp_."
        case "fine-grained":
            return (
                "That's a fine-grained token, and GitHub's notifications API takes classic tokens "
                "only. Make a classic token with only the notifications scope."
            )
        case "refused":
            return TOKEN_WORDS["refused"]
        case "beyond":
            return (
                f"This token can do more than read notifications ({listed(scopes)}). Make a new "
                "classic token with only the notifications scope."
            )
        case "no-notifications":
            return (
                "This token can't read notifications. Make a new classic token with only the "
                "notifications scope."
            )
        case "other-account":
            return (
                f"This token is @{login}'s, but qbot's GitHub token is @{expected}'s. Make the "
                "notifications token on the same account."
            )
        case _:
            return TOKEN_WORDS["unreachable"]


def repos_words(repos: Sequence[str], count: int, more_repos: bool) -> str:
    more = count - len(repos)
    rest = (
        f" and at least {more} more"
        if more_repos
        else f" and {more} more (all {count} repos it can reach)"
        if more > 0
        else ""
    )
    return "None" if not repos else f"{', '.join(repos)}{rest}"


def permissions_words(permissions: Sequence[Permission], empty_repo: bool) -> str | None:
    def word(permission: Permission) -> str:
        if permission == "contents" and empty_repo:
            return f"{PERMISSION_WORDS['contents']} (the repo is empty)"
        return PERMISSION_WORDS[permission]

    return f"Read {listed([word(p) for p in permissions])}" if permissions else None


def checked_on_words(checked_on: str, public: bool) -> str:
    if not public:
        return checked_on
    return (
        f"{checked_on}, a public repo: anyone can read its issues and pull requests, so that "
        "doesn't show the token can read them on your private repos"
    )
