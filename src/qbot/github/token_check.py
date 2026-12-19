"""Settings → GitHub's check of a pasted token, ported from software-factory's
github-token-check.ts: whose it is, which repos it reaches and what it can read. It only reads:
it never tries a write to learn whether the token could, so the card asks the Owner to give no
more than the permissions it lists. Nothing it learns is secret; the token goes only to GitHub,
in the authorization header.
"""

import re
from dataclasses import dataclass
from typing import Any, Literal, cast

from qbot.github.client import GitHubApi, GitHubUnreachable, json_field, oauth_scopes
from qbot.github.words import CHECKED_PERMISSIONS, Permission

FINE_GRAINED = re.compile(r"^github_pat_[A-Za-z0-9_]{1,250}$")
CLASSIC = re.compile(r"^ghp_[A-Za-z0-9]{1,250}$")

SHOWN_REPOS = 20
REPOS_PAGE = 100
EMPTY_REPO_MESSAGE = "This repository is empty."

# What each permission's read asks of the checked repo; commit statuses are read at its default
# branch.
_PROBES: dict[Permission, str] = {
    "metadata": "",
    "issues": "/issues",
    "pulls": "/pulls",
    "contents": "/contents/",
    "actions": "/actions/runs",
}

type TokenProblem = Literal["not-a-token", "refused", "classic", "no-repos", "unreachable"]


@dataclass(frozen=True)
class Grant:
    """What the check found: none of it secret."""

    login: str
    repos: tuple[str, ...]
    repo_count: int
    permissions: tuple[Permission, ...]
    checked_on: str
    missing: tuple[Permission, ...] = ()
    more_repos: bool = False
    checked_on_public: bool = False
    empty_repo: bool = False


@dataclass(frozen=True)
class Refused:
    problem: TokenProblem


async def check_token(api: GitHubApi, token: str) -> Grant | Refused:
    """`GET /user` (whose; a classic token is refused), `GET /user/repos` (what it reaches), then a
    read per asked permission on one repo, a private one when it reaches one: on a public repo
    anyone reads issues and pull requests, so those reads would prove nothing. A repo with no
    commits answers Contents with a 404 and its status with a 409, counted as readable."""
    if CLASSIC.match(token):
        return Refused("classic")
    if not FINE_GRAINED.match(token):
        return Refused("not-a-token")
    try:
        user = await api.get("/user", token)
        if user.status == 401:
            return Refused("refused")
        if user.status != 200:
            return Refused("unreachable")
        if user.scopes is not None:
            return Refused("classic")
        login = json_field(user.body, "login")
        if not isinstance(login, str):
            return Refused("unreachable")

        listed = await api.get("/user/repos", token, {"per_page": "100", "sort": "pushed"})
        if listed.status == 401:
            return Refused("refused")
        body: Any = listed.body
        repos_listed = cast(list[Any], body) if isinstance(body, list) else None
        if listed.status != 200 or repos_listed is None:
            return Refused("unreachable")
        found: list[tuple[str, bool]] = []
        for repo in repos_listed:
            name = json_field(repo, "full_name")
            if isinstance(name, str):
                found.append((name, json_field(repo, "private") is True))
        if not found:
            return Refused("no-repos")
        checked, private = next((r for r in found if r[1]), found[0])
        probed = f"/repos/{checked}"

        permissions: list[Permission] = []
        default_branch = "HEAD"
        empty = False
        for permission in CHECKED_PERMISSIONS:
            path = (
                f"{probed}/commits/{default_branch}/status"
                if permission == "statuses"
                else f"{probed}{_PROBES[permission]}"
            )
            query = None if permission == "metadata" else {"per_page": "1"}
            read = await api.get(path, token, query)
            if read.status >= 500:
                return Refused("unreachable")
            if permission == "metadata":
                branch = json_field(read.body, "default_branch")
                if isinstance(branch, str) and re.match(r"^[A-Za-z0-9._/-]{1,250}$", branch):
                    default_branch = branch
            if (
                permission == "contents"
                and read.status == 404
                and json_field(read.body, "message") == EMPTY_REPO_MESSAGE
            ) or (permission == "statuses" and read.status == 409):
                empty = True
                permissions.append(permission)
            elif read.status == 200:
                permissions.append(permission)
    except GitHubUnreachable:
        return Refused("unreachable")
    repos = tuple(name for name, _ in found)
    return Grant(
        login=login,
        repos=repos[:SHOWN_REPOS],
        repo_count=len(repos),
        more_repos=len(repos_listed) >= REPOS_PAGE,
        permissions=tuple(permissions),
        missing=tuple(p for p in CHECKED_PERMISSIONS if p not in permissions),
        checked_on=checked,
        checked_on_public=not private,
        empty_repo=empty,
    )


type NotificationsProblem = Literal[
    "not-a-token", "fine-grained", "refused", "beyond", "no-notifications", "unreachable"
]


@dataclass(frozen=True)
class NotificationsRefused:
    problem: NotificationsProblem
    scopes: tuple[str, ...] = ()


async def check_notifications_token(api: GitHubApi, token: str) -> str | NotificationsRefused:
    """The login of a classic token with only the `notifications` scope that reads them: GitHub
    names a classic token's scopes on every answer. A fine-grained token is refused unsent:
    GitHub's notifications API takes classic tokens only."""
    if FINE_GRAINED.match(token):
        return NotificationsRefused("fine-grained")
    if not CLASSIC.match(token):
        return NotificationsRefused("not-a-token")
    try:
        user = await api.get("/user", token)
        if user.status == 401:
            return NotificationsRefused("refused")
        if user.status != 200:
            return NotificationsRefused("unreachable")
        if user.scopes is None:
            return NotificationsRefused("fine-grained")
        login = json_field(user.body, "login")
        if not isinstance(login, str):
            return NotificationsRefused("unreachable")
        scopes = oauth_scopes(user.scopes)
        beyond = tuple(scope for scope in scopes if scope != "notifications")
        if beyond:
            return NotificationsRefused("beyond", beyond)
        if "notifications" not in scopes:
            return NotificationsRefused("no-notifications")
        read = await api.get("/notifications", token, {"per_page": "1"})
    except GitHubUnreachable:
        return NotificationsRefused("unreachable")
    if read.status == 401:
        return NotificationsRefused("refused")
    if read.status in (403, 404):
        return NotificationsRefused("no-notifications")
    if read.status != 200:
        return NotificationsRefused("unreachable")
    return login
