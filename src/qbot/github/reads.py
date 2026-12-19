"""qbot's GitHub reads as plain data, ported from software-factory's github-gateway-connector.ts and
github-notifications.ts. Each takes the app's `GitHub` (`app.state.github`), which makes only the
GETs on its allow-list, so nothing here can write: no comment, issue, label or merge. Results are
bounded in size. A Watch (#19) can call them with no Task, e.g. `await notifications(github)`.

They raise `GitHubProblem` (its subclass `NotConnected` when there's no token or GitHub refused it)
with words for whoever asked.
"""

import asyncio
import base64
import binascii
import re
from collections.abc import Awaitable, Callable
from typing import Any, Literal
from urllib.parse import quote

from qbot.github.allow_list import is_repo
from qbot.github.client import GitHubProblem, NotConnected
from qbot.github.service import GitHub

type Json = dict[str, Any]

DEFAULT_LIMIT = 20
READ_BODY_CUT = 4_000
COMMENT_MAX = 1_000
COMMENTS_MAX = 20
REVIEWS_MAX = 10
PR_FILES_MAX = 100
FILE_TEXT_MAX = 100_000
FILE_BYTES_MAX = 1_000_000
FOLDER_MAX = 300
NOTIFICATIONS_MAX = 50

# Conclusions that fail: a check run's or workflow run's, and a commit status's failure or error.
FAILED = {"failure", "error", "timed_out", "cancelled", "action_required", "startup_failure"}
REVIEW_STATES = {"approved", "changes_requested", "commented", "dismissed", "pending"}
ENTRY_TYPES = {"file", "dir", "symlink", "submodule"}
_SHA = re.compile(r"^[0-9a-f]{40}$")

REASONS = {
    "review_requested": "Review requested",
    "mention": "Mentioned",
    "team_mention": "Your team was mentioned",
    "assign": "Assigned to you",
    "author": "On something you opened",
    "comment": "You commented",
    "state_change": "Its state changed",
    "subscribed": "Watching",
    "ci_activity": "CI activity",
    "security_alert": "Security alert",
}


def bounded(text: str, limit: int) -> tuple[str, bool]:
    """Text cut at `limit` characters, with an ellipsis, and whether it was."""
    return (text, False) if len(text) <= limit else (text[:limit] + "…", True)


def checked_repo(repo: str) -> str:
    trimmed = repo.strip()
    if not is_repo(trimmed):
        raise GitHubProblem(f'"{repo}" isn\'t a GitHub repo: give it as owner/name.')
    return trimmed


def _obj(value: Any) -> Json:
    return value if isinstance(value, dict) else {}  # pyright: ignore[reportUnknownVariableType]


def _objs(value: Any) -> list[Json]:
    if not isinstance(value, list):
        return []
    return [_obj(item) for item in value]  # pyright: ignore[reportUnknownVariableType]


def _str(value: Any) -> str:
    return value if isinstance(value, str) else "" if value is None else str(value)


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _login(user: Any) -> str:
    return _str(_obj(user).get("login"))


def _labels(labels: Any) -> list[str]:
    return [name for label in _objs(labels) if isinstance(name := label.get("name"), str)]


def _with_cut(record: Json, key: str, text: str, limit: int, flag: str = "truncated") -> Json:
    cut, truncated = bounded(text, limit)
    record[key] = cut
    if truncated:
        record[flag] = True
    return record


def tally(runs: list[tuple[str, str, str | None, str]]) -> Json:
    """How a set of runs (name, status, conclusion, link) went. Skipped and neutral ones pass."""
    pending = [r for r in runs if r[1] != "completed"]
    failures = [r for r in runs if r[1] == "completed" and (r[2] or "") in FAILED]
    result = "failure" if failures else "pending" if pending else "success" if runs else "none"
    return {
        "result": result,
        "total": len(runs),
        "passed": len(runs) - len(pending) - len(failures),
        "failed": len(failures),
        "pending": len(pending),
        "failures": [{"name": n, "conclusion": c, "link": link} for n, _, c, link in failures],
    }


def overall(*tallies: Json) -> str:
    results = {t["result"] for t in tallies if "result" in t}
    return next((r for r in ("failure", "pending", "success") if r in results), "none")


def _run(run: Json) -> tuple[str, str, str | None, str]:
    conclusion = run.get("conclusion")
    return (
        _str(run.get("name")),
        _str(run.get("status")),
        conclusion if isinstance(conclusion, str) else None,
        _str(run.get("html_url")),
    )


def _status(status: Json) -> tuple[str, str, str | None, str]:
    state = _str(status.get("state"))
    pending = state == "pending"
    return (
        _str(status.get("context")),
        "in_progress" if pending else "completed",
        None if pending else state,
        _str(status.get("target_url")),
    )


async def _readable(read: Callable[[], Awaitable[Any]]) -> Any:
    """What GitHub let the token read, or why not, so one unreadable part doesn't sink the rest."""
    try:
        return await read()
    except NotConnected:
        raise
    except GitHubProblem as problem:
        return {"unreadable": problem.words}


# --- github_search ---


def names_kind(text: str) -> bool:
    return re.search(r"(^|\s)(is|type):(issue|pr|pull-request)\b", text, re.IGNORECASE) is not None


def search_text(text: str, kind: str | None, state: str | None) -> str:
    parts = [text.strip(), f"is:{kind}" if kind else "", f"is:{state}" if state else ""]
    return " ".join(p for p in parts if p)


def _hit(item: Json) -> Json:
    pr = item.get("pull_request") is not None
    hit: Json = {
        "repo": re.sub(r"^.*/repos/", "", _str(item.get("repository_url"))),
        "number": _int(item.get("number")),
        "kind": "pr" if pr else "issue",
        "title": _str(item.get("title")),
        "state": "closed" if item.get("state") == "closed" else "open",
        "author": _login(item.get("user")),
        "updatedAt": _str(item.get("updated_at")),
        "link": _str(item.get("html_url")),
        "labels": _labels(item.get("labels")),
        "comments": _int(item.get("comments")),
    }
    if pr and item.get("draft") is True:
        hit["draft"] = True
    return hit


async def search(
    github: GitHub,
    text: str,
    *,
    kind: Literal["issue", "pr"] | None = None,
    state: Literal["open", "closed"] | None = None,
    limit: int = DEFAULT_LIMIT,
) -> list[Json]:
    """Issues and pull requests matching GitHub's search syntax, most recently updated first:
    their facts, never their bodies."""
    # GitHub's issue search wants issues or pull requests named in each query: both, when unsaid.
    kinds: list[str | None] = [kind] if kind else [None] if names_kind(text) else ["issue", "pr"]
    pages = await asyncio.gather(
        *(
            github.read(
                "/search/issues",
                {
                    "q": search_text(text, one, state),
                    "sort": "updated",
                    "order": "desc",
                    "per_page": str(limit),
                },
            )
            for one in kinds
        )
    )
    hits = [_hit(item) for page in pages for item in _objs(_obj(page).get("items"))]
    return sorted(hits, key=lambda hit: hit["updatedAt"], reverse=True)[:limit]


# --- github_read ---


async def _latest_comments(github: GitHub, base: str, number: int, count: int) -> list[Json]:
    """The latest COMMENTS_MAX comments (GitHub lists them oldest first): the last page, and the
    one before when that is short."""
    if count <= 0:
        return []
    last = max(1, -(-count // COMMENTS_MAX))
    pages = [last - 1, last] if last > 1 and count % COMMENTS_MAX else [last]
    lists = await asyncio.gather(
        *(
            github.read(
                f"{base}/issues/{number}/comments",
                {"per_page": str(COMMENTS_MAX), "page": str(page)},
            )
            for page in pages
        )
    )
    comments = [c for page in lists for c in _objs(page)][-COMMENTS_MAX:]
    return [
        _with_cut(
            {"author": _login(c.get("user")), "createdAt": _str(c.get("created_at"))},
            "body",
            _str(c.get("body")),
            COMMENT_MAX,
        )
        for c in comments
    ]


def _review(review: Json) -> Json:
    state = _str(review.get("state")).lower()
    return _with_cut(
        {
            "author": _login(review.get("user")),
            "state": state if state in REVIEW_STATES else "commented",
            "submittedAt": _str(review.get("submitted_at")),
        },
        "body",
        _str(review.get("body")),
        COMMENT_MAX,
    )


async def _check_runs(github: GitHub, base: str, sha: str) -> Json:
    runs = _obj(await github.read(f"{base}/commits/{sha}/check-runs", {"per_page": "100"}))
    return tally([_run(r) for r in _objs(runs.get("check_runs"))])


async def read_item(github: GitHub, repo: str, number: int) -> Json:
    """One issue or pull request: its body cut short, its latest comments, and a pull request's
    branch, reviews, check runs and changed files by name."""
    repo = checked_repo(repo)
    base = f"/repos/{repo}"
    issue = _obj(await github.read(f"{base}/issues/{number}"))
    pr = issue.get("pull_request") is not None
    count = _int(issue.get("comments"))

    async def nothing() -> Any:
        return None

    async def files() -> list[str]:
        listed = await github.read(f"{base}/pulls/{number}/files", {"per_page": str(PR_FILES_MAX)})
        return [_str(f.get("filename")) for f in _objs(listed)][:PR_FILES_MAX]

    comments, pull, reviews, changed = await asyncio.gather(
        _latest_comments(github, base, number, count),
        github.read(f"{base}/pulls/{number}") if pr else nothing(),
        github.read(f"{base}/pulls/{number}/reviews", {"per_page": "100"}) if pr else nothing(),
        _readable(files) if pr else nothing(),
    )
    item: Json = {
        "repo": repo,
        "number": number,
        "kind": "pr" if pr else "issue",
        "title": _str(issue.get("title")),
        "state": "closed" if issue.get("state") == "closed" else "open",
        "author": _login(issue.get("user")),
        "createdAt": _str(issue.get("created_at")),
        "updatedAt": _str(issue.get("updated_at")),
        "link": _str(issue.get("html_url")),
        "labels": _labels(issue.get("labels")),
    }
    _with_cut(item, "body", _str(issue.get("body")), READ_BODY_CUT, "bodyTruncated")
    item["commentCount"] = count
    item["comments"] = comments
    if not pr:
        return item
    pull = _obj(pull)
    head = _obj(pull.get("head"))
    sha = _str(head.get("sha"))
    item["draft"] = pull.get("draft") is True
    item["merged"] = pull.get("merged") is True
    item["head"] = _str(head.get("ref"))
    item["base"] = _str(_obj(pull.get("base")).get("ref"))
    item["reviews"] = [_review(r) for r in _objs(reviews)][-REVIEWS_MAX:]
    item["checks"] = (
        await _readable(lambda: _check_runs(github, base, sha))
        if _SHA.match(sha)
        else {"unreadable": "GitHub gave no head commit for this pull request."}
    )
    if isinstance(changed_files := pull.get("changed_files"), int):
        item["changedFiles"] = changed_files
    item["files"] = changed
    return item


# --- github_file ---


def checked_path(path: str) -> str:
    """A path in a repo, without leading or trailing slashes; one that climbs out is refused."""
    segments = [s for s in path.strip().split("/") if s]
    if any(s in (".", "..") or "\\" in s for s in segments):
        raise GitHubProblem(f'"{path}" isn\'t a path in the repo.')
    return "/".join(segments)


def _text_of(raw: bytes) -> str | None:
    if b"\0" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


async def file(github: GitHub, repo: str, path: str = "", ref: str | None = None) -> Json:
    """A text file, cut at FILE_TEXT_MAX characters, or a folder's listing."""
    repo = checked_repo(repo)
    path = checked_path(path)
    ref = (ref or "").strip() or None
    encoded = "".join(f"/{quote(s, safe='')}" for s in path.split("/")) if path else ""
    found = await github.read(f"/repos/{repo}/contents{encoded}", {"ref": ref} if ref else None)
    at: Json = {"repo": repo, "path": path, **({"ref": ref} if ref else {})}
    if isinstance(found, list):
        entries: list[Json] = []
        for entry in _objs(found):
            kind = _str(entry.get("type"))
            kind = kind if kind in ENTRY_TYPES else "file"
            entries.append(
                {
                    "name": _str(entry.get("name")),
                    "path": _str(entry.get("path")),
                    "type": kind,
                    **({"size": _int(entry.get("size"))} if kind == "file" else {}),
                }
            )
        return {
            "kind": "folder",
            **at,
            "entries": entries[:FOLDER_MAX],
            "truncated": len(entries) > FOLDER_MAX,
        }
    found = _obj(found)
    where = f"{repo}:{path}"
    if found.get("type") != "file":
        kind = _str(found.get("type")) or "thing"
        raise GitHubProblem(f"{where} is a {kind}, not a file or folder I can read.")
    size = _int(found.get("size"))
    if size > FILE_BYTES_MAX or found.get("encoding") != "base64":
        raise GitHubProblem(
            f"{where} is too large to read ({size} bytes; I read files up to {FILE_BYTES_MAX} "
            "bytes)."
        )
    try:
        raw = base64.b64decode(_str(found.get("content")).replace("\n", ""), validate=True)
    except binascii.Error:
        raw = b"\0"
    text = _text_of(raw)
    if text is None:
        raise GitHubProblem(f"{where} is a binary file, so I can't read it as text.")
    cut, truncated = bounded(text, FILE_TEXT_MAX)
    return {
        "kind": "file",
        **at,
        "size": size,
        "text": cut,
        "truncated": truncated,
        "link": _str(found.get("html_url")),
    }


# --- github_ci ---


async def ci(github: GitHub, repo: str, *, pr: int | None = None, ref: str | None = None) -> Json:
    """A pull request's or a ref's CI: its check runs, workflow runs and commit statuses, each
    tallied, and the overall result (failure, pending, success or none)."""
    repo = checked_repo(repo)
    base = f"/repos/{repo}"
    ref = (ref or "").strip() or None
    if pr is not None and ref is not None:
        raise GitHubProblem("Give a pull request or a ref, not both.")
    if pr is not None:
        target = f"PR #{pr}"
        sha = _str(_obj(_obj(await github.read(f"{base}/pulls/{pr}")).get("head")).get("sha"))
    else:
        # The latest commit on the ref (in the query, so a branch with slashes is fine).
        target = ref or "the default branch"
        query = {**({"sha": ref} if ref else {}), "per_page": "1"}
        latest = _objs(await github.read(f"{base}/commits", query))
        sha = _str(latest[0].get("sha")) if latest else ""
    if not _SHA.match(sha):
        raise GitHubProblem(f"GitHub gave no commit for {target} on {repo}.")

    async def workflow_runs() -> Json:
        runs = _obj(await github.read(f"{base}/actions/runs", {"head_sha": sha, "per_page": "100"}))
        return tally([_run(r) for r in _objs(runs.get("workflow_runs"))])

    async def statuses() -> Json:
        combined = _obj(await github.read(f"{base}/commits/{sha}/status", {"per_page": "100"}))
        return tally([_status(s) for s in _objs(combined.get("statuses"))])

    # Each part on its own: a token that can't read one still reports the rest.
    check_runs, workflows, commit_statuses = await asyncio.gather(
        _readable(lambda: _check_runs(github, base, sha)),
        _readable(workflow_runs),
        _readable(statuses),
    )
    return {
        "repo": repo,
        "target": target,
        "sha": sha,
        "result": overall(check_runs, workflows, commit_statuses),
        "checkRuns": check_runs,
        "workflowRuns": workflows,
        "statuses": commit_statuses,
    }


# --- github_notifications ---


def reason_words(reason: str) -> str:
    """A notification's reason in the Owner's words: "Review requested", "Mentioned"…"""
    said = REASONS.get(reason, reason.replace("_", " "))
    return said[:1].upper() + said[1:]


def _notification(thread: Json) -> Json:
    subject = _obj(thread.get("subject"))
    repository = _obj(thread.get("repository"))
    repo = _str(repository.get("full_name"))
    kind = {"PullRequest": "pr", "Issue": "issue"}.get(_str(subject.get("type")), "other")
    number = re.search(r"/(?:pulls|issues)/(\d+)$", _str(subject.get("url")))
    page = _str(repository.get("html_url")) or f"https://github.com/{repo}"
    link = (
        f"https://github.com/{repo}/{'pull' if kind == 'pr' else 'issues'}/{number.group(1)}"
        if kind != "other" and number is not None
        else page
    )
    return {
        "reason": reason_words(_str(thread.get("reason"))),
        "repo": repo,
        "kind": kind,
        "title": _str(subject.get("title")),
        "link": link,
        "updatedAt": _str(thread.get("updated_at")),
    }


async def notifications(github: GitHub, limit: int = NOTIFICATIONS_MAX) -> list[Json]:
    """The Owner's unread notifications, newest first: why each reached them, where and what,
    never its contents. It never marks anything read."""
    threads = await unread_threads(github, limit)
    return [{k: v for k, v in t.items() if k not in ("id", "reasonCode")} for t in threads]


async def unread_threads(github: GitHub, limit: int = NOTIFICATIONS_MAX) -> list[Json]:
    """`notifications`, each with its thread's `id` and GitHub's own `reasonCode` too
    (`review_requested`): what a Watch (qbot#19) keeps and filters by."""
    limit = min(max(1, limit), NOTIFICATIONS_MAX)
    body = await github.notifications({"per_page": str(limit)})
    if not isinstance(body, list):
        raise GitHubProblem("GitHub gave no list of notifications.")
    unread = [
        _notification(t) | {"id": _str(t.get("id")), "reasonCode": _str(t.get("reason"))}
        for t in _objs(body)
        if t.get("unread") is not False
    ]
    return sorted(unread, key=lambda n: n["updatedAt"], reverse=True)[:limit]
