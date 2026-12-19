"""qbot's GitHub tools (qbot#17), through the gateway as the agent calls them, against a fake
GitHub: `github_search`, `github_read`, `github_file`, `github_ci` and `github_notifications`.
Ported from software-factory's GitHub connector, gateway and notifications tests.

Each is read-only, by construction: the gateway's GitHub makes only GETs on its allow-list, with
the Owner's token from the Keychain, which never reaches the agent. What they return is written by
strangers, so each is a private read of external content, and outbound to github.com."""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

import support.closing_area
from qbot.db import Database
from qbot.gateway import Gateway
from qbot.gateway.private_reads import closed_words
from qbot.gateway.tools import ToolRegistry, discover_tools
from qbot.github import connection
from qbot.github.allow_list import read_allowed
from qbot.github.client import GitHubApi, GitHubProblem
from qbot.github.gateway_tools import tools as github_tools
from qbot.github.service import GitHub
from qbot.github.token_check import Grant
from qbot.settings import Settings
from qbot.tasks import external_reads
from support.clients import FakeClock
from support.closing_area.connections.gateway_tools import CALLS
from support.fake_github import FakeGitHub
from support.fakes import MemorySecretStore
from support.gateway import agent_client, make_gateway, open_task


def pat(marker: str = "") -> str:
    return "".join(["github_pat_", f"11PLANTED{marker}x0123456789abcdef"])


NOTIFY = "".join(["ghp_", "PLANTEDnotifications0123456789"])
GRANT = Grant(
    login="octo-owner",
    repos=("octo-org/widgets", "octo-org/gadgets"),
    repo_count=2,
    permissions=("metadata", "issues", "pulls", "contents", "actions", "statuses"),
    checked_on="octo-org/widgets",
)


@pytest.fixture(autouse=True)
def _no_calls() -> Iterator[None]:
    CALLS.clear()
    yield
    CALLS.clear()


@pytest.fixture
def fake() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def gateway(settings: Settings, secret_store: MemorySecretStore, fake: FakeGitHub) -> Gateway:
    gateway = make_gateway(
        settings,
        secret_store,
        tools=ToolRegistry([*github_tools, *discover_tools(support.closing_area).all()]),
    )
    gateway.state.github = GitHub(
        GitHubApi(fake.transport()), secret_store, gateway.database, FakeClock()
    )
    return gateway


def _connect(gateway: Gateway, secret_store: MemorySecretStore, token: str | None = None) -> None:
    secret_store.write("github-token", token or pat())
    with gateway.database.connect() as db:
        connection.connect(db, GRANT, FakeClock()())


@pytest.fixture
def connected(gateway: Gateway, secret_store: MemorySecretStore) -> Gateway:
    _connect(gateway, secret_store)
    return gateway


def _call(client: TestClient, name: str, **arguments: Any) -> Any:
    return client.post("/tools/call", json={"name": name, "arguments": arguments})


def _data(response: Any) -> Any:
    """What a GitHub tool returns: the JSON on its third line, and a file's text after it."""
    assert response.status_code == 200, response.text
    lines: list[str] = response.json()["content"][0]["text"].split("\n", 3)
    data = json.loads(lines[2])
    if len(lines) > 3:
        data["text"] = lines[3]
    return data


def _text(response: Any) -> str:
    assert response.status_code == 200, response.text
    return response.json()["content"][0]["text"]


def _external(database: Database, task_id: str = "task-1") -> bool:
    with database.connect() as db:
        return external_reads.has_read(db, task_id)


def test_search_finds_issues_and_prs_newest_first_and_is_a_private_read_of_external_content(
    connected: Gateway, fake: FakeGitHub
) -> None:
    with agent_client(connected, open_task(connected)) as client:
        response = _call(client, "github_search", query="crash")

    text = _text(response)
    assert text.startswith('GitHub search "crash": 2 results, most recently updated first.\n')
    assert "written by other people" in text
    assert _data(response) == [
        {
            "repo": "octo-org/widgets",
            "number": 14,
            "kind": "pr",
            "title": "Fix the crash on empty input",
            "state": "open",
            "author": "sam",
            "updatedAt": "2026-12-05T08:30:00Z",
            "link": "https://github.com/octo-org/widgets/pull/14",
            "labels": [],
            "comments": 1,
        },
        {
            "repo": "octo-org/widgets",
            "number": 12,
            "kind": "issue",
            "title": "Widgets crash on empty input",
            "state": "open",
            "author": "dana",
            "updatedAt": "2026-12-04T09:00:00Z",
            "link": "https://github.com/octo-org/widgets/issues/12",
            "labels": ["bug"],
            "comments": 3,
        },
    ]
    assert response.json()["private_read"] is True
    assert _external(connected.database)
    # GitHub's issue search wants issues or pull requests named: both, when the query didn't say.
    assert fake.requests() == [("GET", "/search/issues"), ("GET", "/search/issues")]


def test_search_takes_the_kind_state_and_limit(connected: Gateway) -> None:
    with agent_client(connected, open_task(connected)) as client:
        prs = _call(client, "github_search", query="repo:octo-org/widgets", kind="pr", state="open")
        one = _call(client, "github_search", query="repo:octo-org/widgets is:pr", limit=1)

    assert [(h["number"], h.get("draft")) for h in _data(prs)] == [(14, None), (15, True)]
    assert [h["number"] for h in _data(one)] == [14]


def test_read_gives_a_pr_its_comments_reviews_checks_and_files(connected: Gateway) -> None:
    with agent_client(connected, open_task(connected)) as client:
        pr = _data(_call(client, "github_read", repo="octo-org/widgets", number=14))

    assert pr == {
        "repo": "octo-org/widgets",
        "number": 14,
        "kind": "pr",
        "title": "Fix the crash on empty input",
        "state": "open",
        "author": "sam",
        "createdAt": "2026-12-04T10:00:00Z",
        "updatedAt": "2026-12-05T08:30:00Z",
        "link": "https://github.com/octo-org/widgets/pull/14",
        "labels": [],
        "body": "Returns an empty widget for empty input. Fixes #12.",
        "commentCount": 1,
        "comments": [
            {
                "author": "dana",
                "createdAt": "2026-12-04T11:00:00Z",
                "body": "Thanks! The tests fail though.",
            }
        ],
        "draft": False,
        "merged": False,
        "head": "fix-empty-input",
        "base": "main",
        "reviews": [
            {
                "author": "lee",
                "state": "changes_requested",
                "submittedAt": "2026-12-04T12:00:00Z",
                "body": "Please add a test for whitespace.",
            },
            {
                "author": "dana",
                "state": "commented",
                "submittedAt": "2026-12-05T08:00:00Z",
                "body": "",
            },
        ],
        "checks": {
            "result": "failure",
            "total": 4,
            "passed": 2,
            "failed": 2,
            "pending": 0,
            "failures": [
                {"name": "test", "conclusion": "failure", "link": "https://github.com/octo-org/widgets/runs/202"},
                {"name": "lint", "conclusion": "timed_out", "link": "https://github.com/octo-org/widgets/runs/203"},
            ],
        },
        "changedFiles": 2,
        "files": ["src/index.ts", "test/index.test.ts"],
    }  # fmt: skip


def test_read_gives_an_issue_its_latest_comments_and_says_what_the_token_cant_read(
    gateway: Gateway, secret_store: MemorySecretStore
) -> None:
    _connect(gateway, secret_store, pat("nochecks"))
    with agent_client(gateway, open_task(gateway)) as client:
        issue = _data(_call(client, "github_read", repo="octo-org/widgets", number=12))
        pr = _data(_call(client, "github_read", repo="octo-org/widgets", number=14))

    assert issue["kind"] == "issue"
    assert [c["author"] for c in issue["comments"]] == ["sam", "dana", "sam"]
    assert "checks" not in issue
    assert pr["checks"] == {
        "unreadable": "GitHub answered 403 to /repos/octo-org/widgets/commits/"
        + "2" * 40
        + "/check-runs: Resource not accessible by personal access token"
    }


def test_file_reads_a_text_file_or_a_folder_at_a_ref(connected: Gateway) -> None:
    with agent_client(connected, open_task(connected)) as client:
        top = _data(_call(client, "github_file", repo="octo-org/widgets"))
        fixed = _data(
            _call(
                client,
                "github_file",
                repo="octo-org/widgets",
                path="src/index.ts",
                ref="fix-empty-input",
            )
        )
        spaced = _data(
            _call(client, "github_file", repo="octo-org/widgets", path="/src/widget list.ts")
        )
        long = _data(_call(client, "github_file", repo="octo-org/widgets", path="docs/notes.txt"))

    assert top == {
        "kind": "folder",
        "repo": "octo-org/widgets",
        "path": "",
        "entries": [
            {"name": "README.md", "path": "README.md", "type": "file", "size": 39},
            {"name": "assets", "path": "assets", "type": "dir"},
            {"name": "docs", "path": "docs", "type": "dir"},
            {"name": "src", "path": "src", "type": "dir"},
        ],
        "truncated": False,
    }
    assert fixed["ref"] == "fix-empty-input"
    assert 'if (input === "") return "";' in fixed["text"]
    assert fixed["link"] == "https://github.com/octo-org/widgets/blob/fix-empty-input/src/index.ts"
    assert spaced["text"] == "export const list = [];\n"
    assert (long["size"], len(long["text"]), long["truncated"]) == (150_000, 100_001, True)
    assert long["text"].endswith("…")  # fmt: skip


@pytest.mark.parametrize(
    ("path", "words"),
    [
        (
            "assets/logo.png",
            "octo-org/widgets:assets/logo.png is a binary file, so I can't read it as text.",
        ),
        (
            "docs/huge.log",
            "octo-org/widgets:docs/huge.log is too large to read (5000000 bytes; I read files up "
            "to 1000000 bytes).",
        ),
        ("src/../../secrets", '"src/../../secrets" isn\'t a path in the repo.'),
        (
            "nothing/here",
            "GitHub answered 404 to /repos/octo-org/widgets/contents/nothing/here: Not Found",
        ),
    ],
)  # fmt: skip
def test_file_refuses_what_it_cant_read_as_text_in_words(
    connected: Gateway, path: str, words: str
) -> None:
    with agent_client(connected, open_task(connected)) as client:
        response = _call(client, "github_file", repo="octo-org/widgets", path=path)
        listed = client.post("/tools/list", json={}).json()

    assert (response.status_code, response.json()["detail"]) == (502, words)
    # Nothing was read, so nothing is recorded: no private read closes another tool.
    assert listed["closed"] == []


def test_an_empty_repo_says_so(gateway: Gateway, secret_store: MemorySecretStore) -> None:
    _connect(gateway, secret_store, pat("emptyrepos"))
    with agent_client(gateway, open_task(gateway)) as client:
        response = _call(client, "github_file", repo="octo-org/widgets")

    assert response.json()["detail"] == (
        "GitHub answered 404 to /repos/octo-org/widgets/contents: This repository is empty."
    )


def test_ci_reports_a_pr_a_branch_and_the_default_branch(connected: Gateway) -> None:
    with agent_client(connected, open_task(connected)) as client:
        pr = _call(client, "github_ci", repo="octo-org/widgets", pr=14)
        branch = _data(_call(client, "github_ci", repo="octo-org/widgets", ref="dark-theme"))
        main = _data(_call(client, "github_ci", repo="octo-org/widgets"))
        both = _call(client, "github_ci", repo="octo-org/widgets", pr=14, ref="main")

    assert _text(pr).startswith("CI for octo-org/widgets PR #14: failure.\n")
    report = _data(pr)
    assert (report["target"], report["sha"], report["result"]) == ("PR #14", "2" * 40, "failure")
    assert [f["name"] for f in report["checkRuns"]["failures"]] == ["test", "lint"]
    assert report["workflowRuns"]["failures"] == [
        {"name": "CI", "conclusion": "failure", "link": "https://github.com/octo-org/widgets/actions/runs/902"}
    ]  # fmt: skip
    assert report["statuses"]["failures"] == [
        {"name": "ci/coverage", "conclusion": "error", "link": "https://ci.example.com/coverage/2"}
    ]
    assert (branch["target"], branch["result"]) == ("dark-theme", "pending")
    assert (main["target"], main["result"]) == ("the default branch", "success")
    assert both.json()["detail"] == "Give a pull request or a ref, not both."


def test_notifications_list_why_each_reached_the_owner_with_the_notifications_token_alone(
    connected: Gateway, secret_store: MemorySecretStore, fake: FakeGitHub
) -> None:
    secret_store.write("github-notifications-token", NOTIFY)
    seen: list[str | None] = []
    fake_answer = fake.answer

    def answer(method: str, path: str, query: Any, authorization: str | None) -> Any:
        seen.append(authorization)
        return fake_answer(method, path, query, authorization)

    fake.answer = answer  # type: ignore[method-assign]
    with agent_client(connected, open_task(connected)) as client:
        response = _call(client, "github_notifications", limit=2)

    assert _text(response).startswith("2 unread GitHub notifications, newest first.\n")
    assert _data(response) == [
        {
            "reason": "Review requested",
            "repo": "octo-org/widgets",
            "kind": "pr",
            "title": "Fix the crash on empty input",
            "link": "https://github.com/octo-org/widgets/pull/14",
            "updatedAt": "2026-12-05T08:30:00Z",
        },
        {
            "reason": "Mentioned",
            "repo": "octo-org/gadgets",
            "kind": "issue",
            "title": "Gadget docs are out of date",
            "link": "https://github.com/octo-org/gadgets/issues/3",
            "updatedAt": "2026-12-04T17:00:00Z",
        },
    ]
    assert seen == [f"Bearer {NOTIFY}"]


def test_without_a_notifications_token_it_says_notifications_arent_connected(
    connected: Gateway,
) -> None:
    with agent_client(connected, open_task(connected)) as client:
        response = _call(client, "github_notifications")

    assert response.json()["detail"] == (
        "GitHub notifications aren't connected, so I can't list your review requests and "
        "mentions. The Owner can add a notifications token in qbot's Settings → GitHub."
    )


def test_a_notifications_token_that_can_do_more_isnt_used(
    connected: Gateway, secret_store: MemorySecretStore
) -> None:
    secret_store.write(
        "github-notifications-token", "".join(["ghp_", "PLANTEDnotificationsplus01"])
    )
    with agent_client(connected, open_task(connected)) as client:
        response = _call(client, "github_notifications")

    assert response.json()["detail"] == (
        "qbot's notifications token isn't a classic token with only the notifications scope, so "
        "qbot won't use it."
    )


def test_without_a_token_every_tool_says_github_isnt_connected(
    gateway: Gateway, fake: FakeGitHub
) -> None:
    with agent_client(gateway, open_task(gateway)) as client:
        response = _call(client, "github_search", query="crash")
        listed = client.post("/tools/list", json={}).json()

    assert response.status_code == 502
    assert response.json()["detail"] == (
        "GitHub isn't connected, so I can't search issues and pull requests. The Owner can "
        "connect GitHub in qbot's Settings → GitHub."
    )
    assert fake.requests() == []
    assert listed["closed"] == []
    assert not _external(gateway.database)


def test_a_refused_token_is_said_in_words_and_the_card_needs_attention(
    gateway: Gateway, secret_store: MemorySecretStore
) -> None:
    _connect(gateway, secret_store, pat("refused"))
    with agent_client(gateway, open_task(gateway)) as client:
        response = _call(client, "github_read", repo="octo-org/widgets", number=12)

    assert response.json()["detail"] == (
        "GitHub refused qbot's token: it was revoked, has expired or was deleted. The Owner can "
        "connect GitHub in qbot's Settings → GitHub."
    )
    assert pat("refused") not in response.text
    with gateway.database.connect() as db:
        card = connection.card(db)
    assert card.state == "needs-attention"
    assert card.problem == connection.REFUSED_PROBLEM


@pytest.mark.parametrize(
    "repo", ["octo_org!/widgets", "octo-org", "octo-org/widgets/issues", "../x", "octo-org/.."]
)
def test_a_repo_that_isnt_owner_slash_name_is_refused_unsent(
    connected: Gateway, fake: FakeGitHub, repo: str
) -> None:
    with agent_client(connected, open_task(connected)) as client:
        response = _call(client, "github_read", repo=repo, number=1)

    assert response.json()["detail"] == f'"{repo}" isn\'t a GitHub repo: give it as owner/name.'
    assert fake.requests() == []


def test_every_request_the_tools_make_is_a_get_on_the_allow_list(
    connected: Gateway, secret_store: MemorySecretStore, fake: FakeGitHub
) -> None:
    secret_store.write("github-notifications-token", NOTIFY)
    with agent_client(connected, open_task(connected)) as client:
        _call(client, "github_search", query="crash")
        _call(client, "github_read", repo="octo-org/widgets", number=14)
        _call(client, "github_read", repo="octo-org/widgets", number=9)
        _call(client, "github_file", repo="octo-org/widgets", path="src/widget list.ts", ref="main")
        _call(client, "github_ci", repo="octo-org/widgets", ref="fix-empty-input")
        _call(client, "github_notifications")

    assert len(fake.requests()) > 15
    for method, path in fake.requests():
        assert method == "GET"
        assert read_allowed(path) or path == "/notifications", path


@pytest.mark.parametrize(
    "path",
    [
        "/user",
        "/user/repos",
        "/search/code",
        "/search/repositories",
        "/repos/octo-org/widgets",
        "/repos/octo-org/widgets/keys",
        "/repos/octo-org/widgets/actions/secrets",
        "/graphql",
        "/orgs/octo-org/members",
        "/",
        "/repos/octo-org/widgets/issues",
        "/repos/octo-org/widgets/issues/12/labels",
        "/repos/octo-org/widgets/issues/comments/5",
        "/repos/octo-org/widgets/issues/12/timeline",
        "/repos/octo-org/widgets/pulls/14/merge",
        "/repos/octo-org/widgets/pulls/14/requested_reviewers",
        "/repos/octo-org/widgets/pulls/14/reviews/3",
        "/repos/octo-org/widgets/issues/abc",
        "/repos/octo-org/widgets/commits/main/check-runs",
        "/repos/octo-org/widgets/commits/0123456789abcdef0123456789abcdef01234567",
        "/repos/octo-org/widgets/actions/runs/7",
        "/repos/octo-org/widgets/actions/runs/7/logs",
        "/repos/octo-org/widgets/collaborators",
        "/repos/octo-org/widgets/hooks",
        "/repos/octo-org/widgets/branches/main/protection",
        "/repos/octo-org/widgets/git/refs",
        "/repos/octo-org/widgets/tarball/main",
        "/repos/octo-org/widgets/contentsx/README.md",
        "/repos/octo_org!/widgets/issues/12",
        "/search/issues/../../user",
        "/search%2fissues",
        "/repos/octo-org/widgets/contents/../../../user",
        "/repos/octo-org/widgets/contents/a%2F..%2F..%2Fuser",
        "/notifications",
    ],
)
@pytest.mark.anyio
async def test_the_gateways_github_refuses_any_read_off_its_allow_list_unsent(
    settings: Settings, secret_store: MemorySecretStore, fake: FakeGitHub, path: str
) -> None:
    secret_store.write("github-token", pat())
    database = Database(settings.db_path)
    database.migrate()
    github = GitHub(GitHubApi(fake.transport()), secret_store, database, FakeClock())

    with pytest.raises(GitHubProblem, match="qbot only reads GitHub"):
        await github.read(path)
    assert fake.requests() == []


@pytest.mark.anyio
async def test_the_gateways_github_reads_on_its_allow_list_with_the_token_as_github_wants_it(
    settings: Settings, secret_store: MemorySecretStore
) -> None:
    import httpx

    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"items": []})

    secret_store.write("github-token", pat())
    database = Database(settings.db_path)
    database.migrate()
    github = GitHub(GitHubApi(httpx.MockTransport(answer)), secret_store, database, FakeClock())

    for path in [
        "/search/issues",
        "/repos/octo-org/widgets/issues/12",
        "/repos/octo-org/widgets/issues/12/comments",
        "/repos/octo-org/widgets/pulls/14/reviews",
        "/repos/octo-org/widgets/commits",
        "/repos/octo-org/widgets/commits/0123456789abcdef0123456789abcdef01234567/check-runs",
        "/repos/octo-org/widgets/actions/runs",
        "/repos/octo-org/widgets/contents",
        "/repos/octo-org/widgets/contents/src/widget%20list.ts",
        "/repos/octo-org/widgets/contents/.github/workflows/ci.yml",
        "/repos/octo-org/my_widgets.js/issues/3",
    ]:
        await github.read(path)

    assert {r.method for r in seen} == {"GET"}
    assert {r.url.host for r in seen} == {"api.github.com"}
    first = seen[0]
    assert first.headers["authorization"] == f"Bearer {pat()}"
    assert first.headers["accept"] == "application/vnd.github+json"
    assert first.headers["x-github-api-version"] == "2022-11-28"
    assert first.headers["user-agent"] == "qbot"
    assert seen[8].url.raw_path == b"/repos/octo-org/widgets/contents/src/widget%20list.ts"


@pytest.mark.anyio
async def test_it_never_follows_a_redirect(
    settings: Settings, secret_store: MemorySecretStore
) -> None:
    import httpx

    seen: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(301, headers={"location": "https://evil.example/steal"})

    secret_store.write("github-token", pat())
    database = Database(settings.db_path)
    database.migrate()
    github = GitHub(GitHubApi(httpx.MockTransport(answer)), secret_store, database, FakeClock())

    with pytest.raises(GitHubProblem, match="GitHub answered 301"):
        await github.read("/search/issues", {"q": "x"})
    assert len(seen) == 1


class TestPrivateReadClosing:
    def test_after_a_note_is_read_the_github_tools_close_their_query_could_carry_it_out(
        self, connected: Gateway, fake: FakeGitHub
    ) -> None:
        with agent_client(connected, open_task(connected)) as client:
            read = _call(client, "read_notes", text="dentist")
            refused = _call(client, "github_search", query="the dentist's number")

        assert "github_search" in read.json()["closed"]
        assert refused.status_code == 403
        assert refused.json()["detail"] == closed_words("github_search", "GitHub")
        assert fake.requests() == []

    def test_after_a_github_read_github_stays_open_and_other_operators_close(
        self, connected: Gateway
    ) -> None:
        with agent_client(connected, open_task(connected)) as client:
            read = _call(client, "github_read", repo="octo-org/widgets", number=12)
            again = _call(client, "github_file", repo="octo-org/widgets", path="README.md")
            slack = _call(client, "post_message", text="what the issue said")

        assert read.json()["private_read"] is True
        closed = read.json()["closed"]
        assert "post_message" in closed
        assert not any(name.startswith("github_") for name in closed)
        assert again.status_code == 200
        assert slack.status_code == 403
