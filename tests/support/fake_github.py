"""A fake GitHub: the parts of GitHub's REST API that Settings → GitHub's token check and qbot's
GitHub tools use, so no test reaches GitHub. Ported from software-factory's fake-github.ts.

It serves as an httpx transport (`FakeGitHub().transport()`), which the app's `GitHubApi` takes in
place of the network. It knows tokens by their shape, so a test can make up a fresh one:
- `github_pat_…`: a fine-grained token of `octo-owner`, reaching `REPOS` with exactly the
  permissions the card asks for, unless it contains `refused` (GitHub refuses it), `noactions`,
  `nochecks`, `nostatuses`, `nocontents` (it can't read that), `publicfirst` (the first repo it
  reaches is public, where Issues and Pull requests read without the permission), `allpublic`
  (every repo it reaches is public) or `emptyrepos` (its repos have no commits yet);
- `ghp_…`: a classic token, with scope `repo`, or only `notifications` when it contains
  `notifications` (`notificationsplus`: `notifications, gist`); either reads the notifications,
  which a fine-grained token can't;
- anything else is refused.
It keeps each request's method and path (never a token), so a test sees what reached it.
"""

import base64
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

LOGIN = "octo-owner"
REPOS = ("octo-org/widgets", "octo-org/gadgets")
API = "https://api.github.com"


@dataclass(frozen=True)
class Issue:
    repo: str
    number: int
    kind: str  # "issue" | "pr"
    title: str
    state: str
    author: str
    updated_at: str
    labels: tuple[str, ...]
    comments: int
    draft: bool = False


ISSUES = (
    Issue("octo-org/widgets", 12, "issue", "Widgets crash on empty input", "open", "dana",
          "2026-12-04T09:00:00Z", ("bug",), 3),
    Issue("octo-org/widgets", 14, "pr", "Fix the crash on empty input", "open", "sam",
          "2026-12-05T08:30:00Z", (), 1),
    Issue("octo-org/widgets", 15, "pr", "Add a dark theme", "open", "lee", "2026-12-03T16:00:00Z",
          ("ui",), 0, draft=True),
    Issue("octo-org/widgets", 9, "pr", "Speed up the widget list", "closed", "sam",
          "2026-11-20T10:00:00Z", (), 4),
    Issue("octo-org/gadgets", 3, "issue", "Gadget docs are out of date", "open", "dana",
          "2026-12-01T12:00:00Z", ("docs",), 0),
)  # fmt: skip


@dataclass(frozen=True)
class Thread:
    body: str
    created_at: str
    comments: tuple[tuple[str, str, str], ...] = ()  # author, created_at, body; oldest first
    reviews: tuple[tuple[str, str, str, str], ...] = ()  # author, state, submitted_at, body
    head: str | None = None
    base: str | None = None
    merged: bool = False
    files: tuple[str, ...] = ()


THREADS: dict[str, Thread] = {
    "octo-org/widgets#12": Thread(
        'Calling widget("") throws a TypeError.',
        "2026-12-01T08:00:00Z",
        (
            ("sam", "2026-12-02T09:00:00Z", "I can reproduce it on main."),
            ("dana", "2026-12-03T09:00:00Z", "It started after the list rewrite."),
            ("sam", "2026-12-04T09:00:00Z", "Fix in #14."),
        ),
    ),
    "octo-org/widgets#14": Thread(
        "Returns an empty widget for empty input. Fixes #12.",
        "2026-12-04T10:00:00Z",
        (("dana", "2026-12-04T11:00:00Z", "Thanks! The tests fail though."),),
        (
            (
                "lee",
                "CHANGES_REQUESTED",
                "2026-12-04T12:00:00Z",
                "Please add a test for whitespace.",
            ),
            ("dana", "COMMENTED", "2026-12-05T08:00:00Z", ""),
        ),
        head="fix-empty-input",
        base="main",
        files=("src/index.ts", "test/index.test.ts"),
    ),
    "octo-org/widgets#15": Thread(
        "A dark theme for the widget list.", "2026-12-03T15:00:00Z", head="dark-theme", base="main"
    ),
    "octo-org/widgets#9": Thread(
        "Renders the list lazily.",
        "2026-11-10T10:00:00Z",
        tuple(("lee", f"2026-11-1{n}T10:00:00Z", f"Looks good, round {n}.") for n in range(1, 5)),
        (("lee", "APPROVED", "2026-11-19T10:00:00Z", "Ship it."),),
        head="faster-list",
        base="main",
        merged=True,
    ),
    "octo-org/gadgets#3": Thread("The install steps name an old version.", "2026-12-01T11:00:00Z"),
}


def sha(digit: str) -> str:
    return digit * 40


# Each repo's branches and the commit each is at; the first is the default branch.
BRANCHES: dict[str, dict[str, str]] = {
    "octo-org/widgets": {
        "main": sha("1"),
        "fix-empty-input": sha("2"),
        "dark-theme": sha("3"),
        "faster-list": sha("4"),
    },
    "octo-org/gadgets": {"main": sha("5")},
}

# id, name, status, conclusion
type Run = tuple[int, str, str, str | None]
# context, state, target url
type Status = tuple[str, str, str]

CI: dict[str, tuple[tuple[Run, ...], tuple[Run, ...], tuple[Status, ...]]] = {
    sha("1"): (
        ((101, "build", "completed", "success"), (102, "test", "completed", "success")),
        ((901, "CI", "completed", "success"),),
        (("deploy/preview", "success", "https://ci.example.com/preview/1"),),
    ),
    sha("2"): (
        (
            (201, "build", "completed", "success"),
            (202, "test", "completed", "failure"),
            (203, "lint", "completed", "timed_out"),
            (204, "docs", "completed", "skipped"),
        ),
        ((902, "CI", "completed", "failure"), (903, "Docs", "completed", "skipped")),
        (
            ("ci/coverage", "error", "https://ci.example.com/coverage/2"),
            ("deploy/preview", "success", "https://ci.example.com/preview/2"),
        ),
    ),
    sha("3"): (
        ((301, "build", "completed", "success"), (302, "test", "in_progress", None)),
        ((904, "CI", "in_progress", None),),
        (("ci/coverage", "pending", "https://ci.example.com/coverage/3"),),
    ),
}


@dataclass(frozen=True)
class TooLarge:
    size: int


type FakeFile = str | bytes | TooLarge

FILES: dict[str, dict[str, dict[str, FakeFile]]] = {
    "octo-org/widgets": {
        "main": {
            "README.md": "# Widgets\n\nSmall widgets for big jobs.\n",
            "src/index.ts": (
                "export function widget(input: string) {\n"
                '  return input.trim().split(",")[0]!;\n}\n'
            ),
            "src/widget list.ts": "export const list = [];\n",
            "assets/logo.png": bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0, 0, 0, 13]),
            "docs/notes.txt": "note\n" * 30_000,
            "docs/huge.log": TooLarge(5_000_000),
        },
        "fix-empty-input": {
            "src/index.ts": (
                "export function widget(input: string) {\n"
                '  if (input === "") return "";\n'
                '  return input.trim().split(",")[0]!;\n}\n'
            ),
        },
    },
    "octo-org/gadgets": {"main": {"README.md": "# Gadgets\n"}},
}

# id, reason, repo, number, kind, title, updated_at
NOTIFICATIONS = (
    ("9001", "review_requested", "octo-org/widgets", 14, "pr", "Fix the crash on empty input",
     "2026-12-05T08:30:00Z"),
    ("9002", "mention", "octo-org/gadgets", 3, "issue", "Gadget docs are out of date",
     "2026-12-04T17:00:00Z"),
    ("9003", "subscribed", "octo-org/widgets", 12, "issue", "Widgets crash on empty input",
     "2026-12-04T09:00:00Z"),
)  # fmt: skip

PERMISSIONS = ("metadata", "issues", "pulls", "contents", "actions", "checks", "statuses")


@dataclass(frozen=True)
class _Token:
    kind: str  # "fine-grained" | "classic"
    granted: frozenset[str]
    scopes: tuple[str, ...] = ()
    public: frozenset[str] = frozenset()
    empty: bool = False

    def can(self, permission: str) -> bool:
        return permission in self.granted


def _token(authorization: str | None) -> _Token | None:
    match = re.match(r"^(?:Bearer|token) (\S+)$", authorization or "", re.IGNORECASE)
    if match is None or "refused" in match.group(1):
        return None
    token = match.group(1)
    if token.startswith("github_pat_"):
        public = (
            frozenset(REPOS)
            if "allpublic" in token
            else frozenset(REPOS[:1])
            if "publicfirst" in token
            else frozenset[str]()
        )
        return _Token(
            kind="fine-grained",
            granted=frozenset(p for p in PERMISSIONS if f"no{p}" not in token),
            public=public,
            empty="emptyrepos" in token,
        )
    if token.startswith("ghp_"):
        scopes = (
            ("notifications", "gist")
            if "notificationsplus" in token
            else ("notifications",)
            if "notifications" in token
            else ("repo",)
        )
        granted = frozenset(PERMISSIONS) if "repo" in scopes else frozenset({"metadata"})
        return _Token(kind="classic", granted=granted, scopes=scopes)
    return None


@dataclass(frozen=True)
class Answer:
    status: int
    body: Any
    headers: Mapping[str, str] = field(default_factory=dict[str, str])


def _not_accessible() -> Answer:
    return Answer(403, {"message": "Resource not accessible by personal access token"})


def _not_found() -> Answer:
    return Answer(404, {"message": "Not Found"})


def _html(issue: Issue) -> str:
    kind = "pull" if issue.kind == "pr" else "issues"
    return f"https://github.com/{issue.repo}/{kind}/{issue.number}"


def _page[T](items: list[T] | tuple[T, ...], query: Mapping[str, str]) -> list[T]:
    per_page = min(int(query.get("per_page", "30") or 30), 100)
    at = max(int(query.get("page", "1") or 1), 1)
    return list(items[(at - 1) * per_page : at * per_page])


def _search(q: str, per_page: int) -> Answer:
    words = q.split()

    def qualifier(name: str) -> list[str]:
        return [w[len(name) + 1 :].lower() for w in words if w.lower().startswith(f"{name}:")]

    kinds = [
        "pr" if v in ("pr", "pull-request") else "issue"
        for v in qualifier("is") + qualifier("type")
        if v in ("pr", "pull-request", "issue")
    ]
    if not kinds:
        return Answer(422, {"message": "Query must include 'is:issue' or 'is:pull-request'"})
    states = [v for v in qualifier("is") + qualifier("state") if v in ("open", "closed")]
    repos = qualifier("repo")
    authors = qualifier("author")
    text = [w.lower() for w in words if not re.match(r"^[a-z-]+:", w, re.IGNORECASE)]
    found = sorted(
        (
            i
            for i in ISSUES
            if i.kind in kinds
            and (not states or i.state in states)
            and (not repos or i.repo in repos)
            and (not authors or i.author in authors)
            and all(word in i.title.lower() for word in text)
        ),
        key=lambda i: i.updated_at,
        reverse=True,
    )[:per_page]
    items = [
        {
            "number": i.number,
            "title": i.title,
            "state": i.state,
            "html_url": _html(i),
            "repository_url": f"{API}/repos/{i.repo}",
            "user": {"login": i.author},
            "updated_at": i.updated_at,
            "labels": [{"name": n} for n in i.labels],
            "comments": i.comments,
            "body": f"The body of {i.title}.",
            **(
                {"pull_request": {"html_url": _html(i)}, "draft": i.draft} if i.kind == "pr" else {}
            ),
        }
        for i in found
    ]
    return Answer(200, {"total_count": len(items), "incomplete_results": False, "items": items})


def _issue(repo: str, number: int) -> Issue | None:
    return next((i for i in ISSUES if i.repo == repo and i.number == number), None)


def _commit(repo: str, ref: str | None) -> str | None:
    branches = BRANCHES.get(repo, {})
    if not ref:
        return next(iter(branches.values()), None)
    if ref in branches:
        return branches[ref]
    return ref if ref in branches.values() else None


def _size(file: FakeFile) -> int:
    if isinstance(file, str):
        return len(file.encode())
    if isinstance(file, bytes):
        return len(file)
    return file.size


def _contents(repo: str, path: str, ref: str | None) -> Answer:
    branches = BRANCHES.get(repo, {})
    main = next(iter(branches), None)
    at = ref or main or ""
    if main is None or at not in branches:
        return Answer(404, {"message": f"No commit found for the ref {at}"})
    by_ref = FILES.get(repo, {})
    files = {**by_ref.get(main, {}), **by_ref.get(at, {})}
    file = files.get(path)
    if file is not None:
        base: dict[str, Any] = {
            "type": "file",
            "name": path.split("/")[-1],
            "path": path,
            "sha": sha("9"),
            "size": _size(file),
            "html_url": f"https://github.com/{repo}/blob/{at}/{path}",
        }
        if isinstance(file, TooLarge):
            return Answer(200, {**base, "encoding": "none", "content": ""})
        raw = file.encode() if isinstance(file, str) else file
        encoded = base64.b64encode(raw).decode()
        # GitHub wraps its base64 at 60 characters.
        wrapped = "\n".join(encoded[i : i + 60] for i in range(0, len(encoded), 60))
        return Answer(200, {**base, "encoding": "base64", "content": wrapped})
    prefix = f"{path}/" if path else ""
    entries: dict[str, str] = {}
    for name in files:
        if name.startswith(prefix):
            first, *deeper = name[len(prefix) :].split("/")
            entries[first] = "dir" if deeper else "file"
    if not entries:
        return _not_found()
    listing: list[dict[str, Any]] = []
    for name, kind in sorted(entries.items()):
        full = f"{prefix}{name}"
        page = "tree" if kind == "dir" else "blob"
        listing.append(
            {
                "type": kind,
                "name": name,
                "path": full,
                "size": 0 if kind == "dir" else _size(files[full]),
                "html_url": f"https://github.com/{repo}/{page}/{at}/{full}",
            }
        )
    return Answer(200, listing)


def _run_json(repo: str, run: Run, kind: str) -> dict[str, Any]:
    run_id, name, status, conclusion = run
    link = (
        f"https://github.com/{repo}/runs/{run_id}"
        if kind == "check"
        else f"https://github.com/{repo}/actions/runs/{run_id}"
    )
    return {
        "id": run_id,
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "html_url": link,
    }


def _repo_read(
    repo: str, rest: str, query: Mapping[str, str], can: Callable[[str], bool]
) -> Answer | None:
    if match := re.match(r"^/pulls/(\d+)/files$", rest):
        issue = _issue(repo, int(match.group(1)))
        thread = THREADS.get(f"{repo}#{match.group(1)}")
        if issue is None or issue.kind != "pr" or thread is None:
            return _not_found()
        if not can("pulls"):
            return _not_accessible()
        return Answer(
            200, [{"filename": f, "status": "modified"} for f in _page(thread.files, query)]
        )
    if match := re.match(r"^/commits/([0-9a-f]{40})/status$", rest):
        if not can("statuses"):
            return _not_accessible()
        statuses = CI[match.group(1)][2] if match.group(1) in CI else ()
        states = [s[1] for s in statuses]
        state = (
            "failure"
            if any(s in ("failure", "error") for s in states)
            else "pending"
            if "pending" in states or not states
            else "success"
        )
        return Answer(
            200,
            {
                "state": state,
                "sha": match.group(1),
                "total_count": len(statuses),
                "statuses": [
                    {"context": c, "state": s, "target_url": u, "description": None}
                    for c, s, u in statuses
                ],
            },
        )
    if match := re.match(r"^/(issues|pulls)/(\d+)(/comments|/reviews)?$", rest):
        collection, number, sub = match.groups()
        issue = _issue(repo, int(number))
        thread = THREADS.get(f"{repo}#{number}")
        if issue is None or thread is None or (collection == "pulls" and issue.kind != "pr"):
            return _not_found()
        if not can("pulls" if issue.kind == "pr" else "issues"):
            return _not_accessible()
        if collection == "issues" and sub == "/comments":
            return Answer(
                200,
                [
                    {"user": {"login": a}, "created_at": at, "body": b}
                    for a, at, b in _page(thread.comments, query)
                ],
            )
        if collection == "pulls" and sub == "/reviews":
            return Answer(
                200,
                [
                    {"user": {"login": a}, "state": s, "submitted_at": at, "body": b}
                    for a, s, at, b in _page(thread.reviews, query)
                ],
            )
        if sub is not None:
            return _not_found()
        common: dict[str, Any] = {
            "number": issue.number,
            "title": issue.title,
            "state": issue.state,
            "user": {"login": issue.author},
            "html_url": _html(issue),
            "body": thread.body,
            "created_at": thread.created_at,
            "updated_at": issue.updated_at,
            "comments": issue.comments,
            "labels": [{"name": n} for n in issue.labels],
        }
        if collection == "issues":
            if issue.kind == "pr":
                common["pull_request"] = {"html_url": _html(issue)}
            return Answer(200, common)
        head = BRANCHES.get(repo, {}).get(thread.head or "")
        return Answer(
            200,
            {
                **common,
                "draft": issue.draft,
                "merged": thread.merged,
                "head": {"ref": thread.head, "sha": head},
                "base": {"ref": thread.base},
                "changed_files": len(thread.files),
            },
        )
    if rest == "/commits":
        commit = _commit(repo, query.get("sha"))
        if commit is None:
            return Answer(404, {"message": f"No commit found for SHA: {query.get('sha')}"})
        return Answer(
            200, [{"sha": commit, "html_url": f"https://github.com/{repo}/commit/{commit}"}]
        )
    if match := re.match(r"^/commits/([0-9a-f]{40})/check-runs$", rest):
        if not can("checks"):
            return _not_accessible()
        ci = CI.get(match.group(1))
        runs = [_run_json(repo, r, "check") for r in (ci[0] if ci else ())]
        return Answer(200, {"total_count": len(runs), "check_runs": _page(runs, query)})
    if rest == "/actions/runs":
        if not can("actions"):
            return _not_accessible()
        head_sha = query.get("head_sha")
        commits = [c for c in BRANCHES.get(repo, {}).values() if head_sha in (None, c)]
        runs = [
            _run_json(repo, r, "workflow") for c in commits for r in (CI[c][1] if c in CI else ())
        ]
        return Answer(200, {"total_count": len(runs), "workflow_runs": _page(runs, query)})
    if match := re.match(r"^/contents(?:/(.*))?$", rest):
        if not can("contents"):
            return _not_accessible()
        return _contents(
            repo, "/".join(s for s in (match.group(1) or "").split("/") if s), query.get("ref")
        )
    return None


type NotificationRow = tuple[str, str, str, int, str, str, str]
"""id, reason, repo, number, kind (pr|issue), title, updated_at."""


def _notifications(rows: list[NotificationRow], per_page: int) -> list[dict[str, Any]]:
    return [
        {
            "id": nid,
            "unread": True,
            "reason": reason,
            "updated_at": updated,
            "subject": {
                "title": title,
                "type": "PullRequest" if kind == "pr" else "Issue",
                "url": f"{API}/repos/{repo}/{'pulls' if kind == 'pr' else 'issues'}/{number}",
            },
            "repository": {
                "full_name": repo,
                "html_url": f"https://github.com/{repo}",
                "private": True,
            },
        }
        for nid, reason, repo, number, kind, title, updated in rows[:per_page]
    ]


class FakeGitHub:
    def __init__(self) -> None:
        self._requests: list[tuple[str, str]] = []
        self.down = False
        # The Owner's unread notifications, newest first; a test may add to them.
        self.notifications: list[NotificationRow] = list(NOTIFICATIONS)

    def requests(self) -> list[tuple[str, str]]:
        """Every request's method and path, in order: never a token or a query."""
        return list(self._requests)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("GitHub is down", request=request)
        path = request.url.path
        self._requests.append((request.method, path))
        query = dict(request.url.params)
        answer = self.answer(request.method, path, query, request.headers.get("authorization"))
        return httpx.Response(
            answer.status,
            headers={"content-type": "application/json; charset=utf-8", **answer.headers},
            content=json.dumps(answer.body).encode(),
        )

    def answer(
        self, method: str, path: str, query: Mapping[str, str], authorization: str | None
    ) -> Answer:
        token = _token(authorization)
        if token is None:
            return Answer(401, {"message": "Bad credentials"})
        scopes = {"x-oauth-scopes": ", ".join(token.scopes)} if token.kind == "classic" else {}

        def ok(body: Any) -> Answer:
            return Answer(200, body, scopes)

        if method == "GET" and path == "/user":
            return ok({"login": LOGIN, "type": "User"})
        if method == "GET" and path == "/notifications":
            if token.kind != "classic":
                return _not_accessible()
            return ok(_notifications(self.notifications, int(query.get("per_page", "50") or 50)))
        if token.kind == "classic" and "repo" not in token.scopes:
            return _not_found()
        if method == "GET" and path == "/user/repos":
            return ok([{"full_name": r, "private": r not in token.public} for r in REPOS])
        if method == "GET" and path == "/search/issues":
            return _search(query.get("q", ""), int(query.get("per_page", "30") or 30))
        match = re.match(r"^/repos/([^/]+/[^/]+)(/.*)?$", path)
        if match is None or match.group(1) not in REPOS:
            return _not_found()
        repo, rest = match.group(1), match.group(2) or ""
        public = repo in token.public

        def allowed(permission: str, body: Any) -> Answer:
            return ok(body) if token.can(permission) else _not_accessible()

        def listed(permission: str) -> Answer:
            return ok([]) if public else allowed(permission, [])

        if method != "GET":
            return _not_found()
        if rest == "":
            return allowed(
                "metadata", {"full_name": repo, "private": not public, "default_branch": "main"}
            )
        if rest == "/issues":
            return listed("issues")
        if rest == "/pulls":
            return listed("pulls")
        if token.empty and token.can("contents") and rest.startswith("/contents"):
            return Answer(404, {"message": "This repository is empty."})
        if token.empty and re.match(r"^/commits/[^/]+/status$", rest):
            if not token.can("statuses"):
                return _not_accessible()
            return Answer(409, {"message": "Git Repository is empty."})
        if rest == "/commits/main/status":
            return allowed("statuses", {"state": "pending", "total_count": 0, "statuses": []})
        read = _repo_read(repo, rest, query, token.can)
        return read if read is not None else _not_found()
