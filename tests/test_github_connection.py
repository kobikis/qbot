"""Settings → GitHub (qbot#17), ported from software-factory's GitHub for the Assistant card: the
Owner pastes a fine-grained token, qbot checks it with GitHub by reading only, and keeps it in the
Keychain, where only the gateway reads it. An optional classic token with only the
`notifications` scope reads the Owner's notifications. Against a fake GitHub."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from qbot.settings import Settings
from support.fake_github import FakeGitHub
from support.fakes import MemorySecretStore


# Built at run time: no token-shaped text sits in the source.
def pat(marker: str = "") -> str:
    return "".join(["github_pat_", f"11PLANTED{marker}x0123456789abcdef"])


CLASSIC = "".join(["ghp_", "PLANTEDclassic0123456789abcdef"])
NOTIFY = "".join(["ghp_", "PLANTEDnotifications0123456789"])

ROWS = [
    {"label": "Account", "value": "@octo-owner"},
    {"label": "Repos", "value": "octo-org/widgets, octo-org/gadgets"},
    {
        "label": "Permissions",
        "value": "Read Metadata, Issues, Pull requests, Contents, Actions and Commit statuses",
    },
    {"label": "Checked on", "value": "octo-org/widgets"},
]

REFUSED = "GitHub refused this token: it's wrong, expired or revoked. Make a new one and paste it."
CLASSIC_REFUSED = (
    "That's a classic token, which reaches every repo you can. Make a fine-grained token "
    "instead, for only the repos qbot should read."
)


def _check(owner: TestClient, token: str) -> tuple[int, dict[str, object]]:
    response = owner.post("/api/github/check", json={"token": token})
    return response.status_code, response.json()


def test_a_token_check_says_whose_it_is_what_it_reaches_and_reads_reading_only(
    owner: TestClient, fake_github: FakeGitHub, secret_store: MemorySecretStore
) -> None:
    status, found = _check(owner, pat())

    assert status == 200
    assert found == {"login": "octo-owner", "rows": ROWS}
    assert fake_github.requests() == [
        ("GET", "/user"),
        ("GET", "/user/repos"),
        ("GET", "/repos/octo-org/widgets"),
        ("GET", "/repos/octo-org/widgets/issues"),
        ("GET", "/repos/octo-org/widgets/pulls"),
        ("GET", "/repos/octo-org/widgets/contents/"),
        ("GET", "/repos/octo-org/widgets/actions/runs"),
        ("GET", "/repos/octo-org/widgets/commits/main/status"),
    ]
    # A check keeps nothing.
    assert secret_store.values == {}
    assert owner.get("/api/github").json()["state"] == "not-connected"


def test_it_checks_on_a_private_repo_and_says_when_only_a_public_one_was_there(
    owner: TestClient, fake_github: FakeGitHub
) -> None:
    assert _check(owner, pat("publicfirst"))[1]["rows"] == [
        *ROWS[:3],
        {"label": "Checked on", "value": "octo-org/gadgets"},
    ]
    assert all(
        path.startswith("/repos/octo-org/gadgets")
        for _, path in fake_github.requests()
        if path.startswith("/repos/")
    )
    assert _check(owner, pat("allpublic"))[1]["rows"] == [
        *ROWS[:3],
        {
            "label": "Checked on",
            "value": "octo-org/widgets, a public repo: anyone can read its issues and pull "
            "requests, so that doesn't show the token can read them on your private repos",
        },
    ]


def test_an_empty_repo_counts_contents_as_readable_and_says_so(owner: TestClient) -> None:
    assert _check(owner, pat("emptyrepos"))[1]["rows"] == [
        *ROWS[:2],
        {
            "label": "Permissions",
            "value": "Read Metadata, Issues, Pull requests, Contents (the repo is empty), "
            "Actions and Commit statuses",
        },
        ROWS[3],
    ]
    # Without Contents, the empty repo still shows in its commit status having no commit.
    assert _check(owner, pat("emptyreposnocontents"))[1]["rows"] == [
        *ROWS[:2],
        {
            "label": "Permissions",
            "value": "Read Metadata, Issues, Pull requests, Actions and Commit statuses",
        },
        {"label": "Can't read", "value": "Contents"},
        ROWS[3],
    ]


def test_it_says_what_the_token_cant_read_without_refusing_it(owner: TestClient) -> None:
    rows = _check(owner, pat("noactions"))[1]["rows"]
    assert rows == [
        *ROWS[:2],
        {"label": "Permissions", "value": "Read Metadata, Issues, Pull requests, Contents and "
         "Commit statuses"},
        {"label": "Can't read", "value": "Actions"},
        ROWS[3],
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("token", "words"),
    [
        (pat("refused"), REFUSED),
        (CLASSIC, CLASSIC_REFUSED),
        (
            "hunter2",
            "That isn't a GitHub personal access token: a fine-grained one starts with "
            "github_pat_.",
        ),
        (
            "".join(["gho_", "PLANTED0123456789"]),
            "That isn't a GitHub personal access token: a fine-grained one starts with "
            "github_pat_.",
        ),
    ],
)
def test_a_refused_token_is_explained_and_nothing_is_kept(
    owner: TestClient, secret_store: MemorySecretStore, token: str, words: str
) -> None:
    for path in ("/api/github/check", "/api/github"):
        response = owner.post(path, json={"token": token})
        assert response.status_code == 422
        assert response.json() == {"detail": words}
        assert token not in response.text
    assert secret_store.values == {}
    assert owner.get("/api/github").json()["state"] == "not-connected"


def test_an_empty_paste_asks_for_the_token(owner: TestClient) -> None:
    response = owner.post("/api/github/check", json={"token": "  "})
    assert (response.status_code, response.json()) == (400, {"detail": "Paste the token first."})


def test_github_not_answering_keeps_nothing(
    owner: TestClient, fake_github: FakeGitHub, secret_store: MemorySecretStore
) -> None:
    fake_github.down = True
    response = owner.post("/api/github", json={"token": pat()})
    assert response.status_code == 422
    assert response.json() == {
        "detail": "GitHub didn't answer, so nothing was saved. Try again in a moment."
    }
    assert secret_store.values == {}


def test_connecting_keeps_the_token_in_the_keychain_and_the_card_shows_what_it_found(
    owner: TestClient, secret_store: MemorySecretStore, settings: Settings
) -> None:
    token = pat()
    response = owner.post("/api/github", json={"token": f"  {token}  "})

    assert response.status_code == 200
    assert response.json()["message"] == (
        "Connected as @octo-owner. qbot searches and reads your GitHub issues and pull requests."
    )
    assert secret_store.values == {"github-token": token}
    view = owner.get("/api/github").json()
    assert view == {
        "state": "connected",
        "problem": None,
        "rows": [*ROWS, {"label": "Notifications", "value": "Not connected"}],
        "notifications": False,
    }
    # Listed by name in Settings → Secrets, never by value.
    assert [s["name"] for s in owner.get("/api/secrets").json()] == ["github-token"]
    for text in (response.text, owner.get("/api/github").text, _files(settings.data_dir)):
        assert token not in text


def _files(folder: Path) -> str:
    return "\n".join(
        path.read_bytes().decode("latin-1") for path in folder.rglob("*") if path.is_file()
    )


def test_disconnecting_deletes_both_tokens_and_what_the_check_found(
    owner: TestClient, secret_store: MemorySecretStore
) -> None:
    owner.post("/api/github", json={"token": pat()})
    owner.post("/api/github/notifications", json={"token": NOTIFY})

    response = owner.delete("/api/github")

    assert response.status_code == 200
    assert response.json()["message"] == (
        "Disconnected. qbot's GitHub token is deleted; revoke it on GitHub too if you won't use "
        "it again."
    )
    assert secret_store.values == {}
    assert owner.get("/api/github").json() == {
        "state": "not-connected",
        "problem": None,
        "rows": [],
        "notifications": False,
    }
    assert owner.get("/api/secrets").json() == []


def test_deleting_the_token_in_settings_secrets_disconnects_the_card(owner: TestClient) -> None:
    owner.post("/api/github", json={"token": pat()})
    owner.delete("/api/secrets/github-token")
    assert owner.get("/api/github").json()["state"] == "not-connected"


class TestNotifications:
    def test_a_notifications_token_needs_github_connected_first(self, owner: TestClient) -> None:
        response = owner.post("/api/github/notifications", json={"token": NOTIFY})
        assert (response.status_code, response.json()) == (
            409,
            {"detail": "Connect GitHub first, then add its notifications token."},
        )

    def test_a_classic_token_with_only_notifications_is_checked_and_kept(
        self, owner: TestClient, secret_store: MemorySecretStore, fake_github: FakeGitHub
    ) -> None:
        owner.post("/api/github", json={"token": pat()})
        before = len(fake_github.requests())

        response = owner.post("/api/github/notifications", json={"token": NOTIFY})

        assert response.status_code == 200
        assert response.json()["message"] == (
            "Notifications connected. qbot lists your review requests and mentions when you ask."
        )
        assert fake_github.requests()[before:] == [("GET", "/user"), ("GET", "/notifications")]
        assert secret_store.values["github-notifications-token"] == NOTIFY
        view = owner.get("/api/github").json()
        assert view["notifications"] is True
        assert view["rows"][-1] == {
            "label": "Notifications",
            "value": "Review requests and mentions",
        }

    @pytest.mark.parametrize(
        ("token", "words"),
        [
            (
                pat(),
                "That's a fine-grained token, and GitHub's notifications API takes classic tokens "
                "only. Make a classic token with only the notifications scope.",
            ),
            (
                CLASSIC,
                "This token can do more than read notifications (repo). Make a new classic token "
                "with only the notifications scope.",
            ),
            (
                "".join(["ghp_", "PLANTEDnotificationsplus0123"]),
                "This token can do more than read notifications (gist). Make a new classic token "
                "with only the notifications scope.",
            ),
            (
                "".join(["ghp_", "PLANTEDrefused0123456789"]),
                "GitHub refused this token: it's wrong, expired or revoked. Make a new one and "
                "paste it.",
            ),
            ("hunter2", "That isn't a GitHub classic personal access token: one starts with ghp_."),
        ],
    )
    def test_a_refused_notifications_token_is_explained_and_not_kept(
        self, owner: TestClient, secret_store: MemorySecretStore, token: str, words: str
    ) -> None:
        owner.post("/api/github", json={"token": pat()})
        response = owner.post("/api/github/notifications", json={"token": token})
        assert (response.status_code, response.json()) == (422, {"detail": words})
        assert "github-notifications-token" not in secret_store.values

    def test_removing_the_notifications_token_keeps_github(
        self, owner: TestClient, secret_store: MemorySecretStore
    ) -> None:
        owner.post("/api/github", json={"token": pat()})
        owner.post("/api/github/notifications", json={"token": NOTIFY})

        response = owner.delete("/api/github/notifications")

        assert response.json()["message"] == (
            "Notifications disconnected. The notifications token is deleted; revoke it on GitHub "
            "too if you won't use it again."
        )
        assert set(secret_store.values) == {"github-token"}
        assert owner.get("/api/github").json()["state"] == "connected"
