from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from qbot.settings import Settings
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.fake_github import FakeGitHub
from support.fakes import MemorySecretStore


@pytest.fixture
def anyio_backend() -> str:
    """`@pytest.mark.anyio` tests run on asyncio, as the app does."""
    return "asyncio"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", web_dist=tmp_path / "no-ui")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def secret_store() -> MemorySecretStore:
    return MemorySecretStore()


@pytest.fixture
def fake_github() -> FakeGitHub:
    """GitHub, as the app's `client` reaches it: a fake (`support.fake_github`)."""
    return FakeGitHub()


@pytest.fixture
def client(
    settings: Settings, clock: FakeClock, secret_store: MemorySecretStore, fake_github: FakeGitHub
) -> Iterator[TestClient]:
    """The app from the Owner's Mac, before anyone has signed in."""
    with local_client(
        settings, clock=clock, secret_store=secret_store, github_transport=fake_github.transport()
    ) as client:
        yield client


@pytest.fixture
def authenticator(settings: Settings) -> SoftAuthenticator:
    return SoftAuthenticator(settings.origin)


@pytest.fixture
def owner(client: TestClient, authenticator: SoftAuthenticator) -> TestClient:
    """The same client, once the Owner has registered a passkey (and so is signed in)."""
    register_owner(client, authenticator)
    return client
