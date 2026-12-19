"""The GitHub REST reads qbot makes, each a GET path pattern under api.github.com: anything else is
refused before it leaves qbot, and qbot never sends anything but a GET. Ported from
software-factory's github-allow-list.ts. A later lookup adds its path here, one pattern each,
anchored at both ends.
"""

import re

# A GitHub owner: letters, digits and hyphens, not starting with a hyphen.
OWNER = r"[A-Za-z0-9][A-Za-z0-9-]{0,38}"
# A repo's name: letters, digits, dots, underscores and hyphens, never only dots.
NAME = r"(?!\.+(?:/|$))[A-Za-z0-9_.-]{1,100}"
_REPO = re.compile(rf"^{OWNER}/{NAME}$")

_NUMBER = r"[1-9][0-9]*"
# A commit, by its full SHA: a branch with slashes would make the path ambiguous.
_SHA = r"[0-9a-f]{40}"


def is_repo(value: str) -> bool:
    """Whether `value` is a repo as `owner/name`, as GitHub spells them."""
    return _REPO.match(value) is not None


def _repo_path(rest: str) -> re.Pattern[str]:
    return re.compile(rf"^/repos/{OWNER}/{NAME}{rest}$")


READ_PATHS: tuple[re.Pattern[str], ...] = (
    # Issue and pull request search (github_search).
    re.compile(r"^/search/issues$"),
    # An issue or pull request, its comments, a pull request's facts, reviews and changed files
    # (github_read).
    _repo_path(rf"/issues/{_NUMBER}"),
    _repo_path(rf"/issues/{_NUMBER}/comments"),
    _repo_path(rf"/pulls/{_NUMBER}"),
    _repo_path(rf"/pulls/{_NUMBER}/reviews"),
    _repo_path(rf"/pulls/{_NUMBER}/files"),
    # The latest commit on a ref, a commit's check runs, combined status and workflow runs
    # (github_ci, and github_read's check summary).
    _repo_path(r"/commits"),
    _repo_path(rf"/commits/{_SHA}/check-runs"),
    _repo_path(rf"/commits/{_SHA}/status"),
    _repo_path(r"/actions/runs"),
    # A file or folder (github_file). Dot segments and encoded slashes are refused below.
    _repo_path(r"/contents(?:/[^/]+)*"),
)

# The Owner's notifications, read with the notifications token alone (github_notifications).
NOTIFICATION_PATHS: tuple[re.Pattern[str], ...] = (re.compile(r"^/notifications$"),)

_ODD = re.compile(r"(^|/)\.{1,2}(/|$)|%2f|%5c|\\|//|[?#]", re.IGNORECASE)


def _plain(path: str) -> bool:
    return path.startswith("/") and _ODD.search(path) is None


def read_allowed(path: str) -> bool:
    """Whether qbot reads this GitHub path with the Owner's GitHub token."""
    return _plain(path) and any(pattern.match(path) for pattern in READ_PATHS)


def notifications_path(path: str) -> bool:
    """Whether this is a notifications read, made with the notifications token alone."""
    return _plain(path) and any(pattern.match(path) for pattern in NOTIFICATION_PATHS)
