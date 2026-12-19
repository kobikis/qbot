import re
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from qbot.settings import Settings
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner, sign_in

PUBLIC_API = {
    "/api/health",
    "/api/auth/state",
    "/api/auth/register/options",
    "/api/auth/register",
    "/api/auth/sign-in/options",
    "/api/auth/sign-in",
    "/api/auth/recover",
    "/api/auth/sign-out",
}


def _state(client: TestClient) -> dict[str, bool]:
    return client.get("/api/auth/state").json()


def _sign_out(client: TestClient) -> None:
    assert client.post("/api/auth/sign-out").status_code == 204


def test_on_first_visit_nobody_is_set_up(client: TestClient) -> None:
    assert _state(client) == {"owner": False, "passkey": False, "signedIn": False}


def test_registering_a_passkey_signs_the_owner_in_and_shows_a_recovery_code(
    client: TestClient, authenticator: SoftAuthenticator
) -> None:
    code = register_owner(client, authenticator)

    assert re.fullmatch(r"[0-9A-Z]{5}(-[0-9A-Z]{5}){3}", code)
    assert _state(client) == {"owner": True, "passkey": True, "signedIn": True}
    assert client.get("/api/secrets").status_code == 200


def test_the_registration_asks_for_a_discoverable_passkey_with_user_verification(
    client: TestClient, settings: Settings
) -> None:
    options = client.post("/api/auth/register/options").json()

    assert options["rp"] == {"id": "localhost", "name": "qbot"}
    assert options["authenticatorSelection"]["residentKey"] == "required"
    assert options["authenticatorSelection"]["userVerification"] == "required"
    assert settings.origin == f"http://localhost:{settings.port}"


def test_a_second_registration_is_refused(owner: TestClient) -> None:
    response = owner.post("/api/auth/register/options")

    assert response.status_code == 409
    assert response.json()["detail"] == "qbot already has a passkey."


def test_the_session_cookie_lasts_30_days_and_scripts_cannot_read_it(
    client: TestClient, authenticator: SoftAuthenticator
) -> None:
    options = client.post("/api/auth/register/options").json()
    response = client.post("/api/auth/register", json=authenticator.create(options))

    cookie = next(
        value
        for key, value in response.headers.multi_items()
        if key == "set-cookie" and "qbot_session=" in value
    )
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie
    assert f"Max-Age={30 * 24 * 3600}" in cookie


def test_signing_out_then_in_with_the_passkey(
    owner: TestClient, authenticator: SoftAuthenticator
) -> None:
    _sign_out(owner)
    assert _state(owner) == {"owner": True, "passkey": True, "signedIn": False}
    assert owner.get("/api/secrets").status_code == 401

    sign_in(owner, authenticator)

    assert _state(owner)["signedIn"] is True
    assert owner.get("/api/secrets").status_code == 200


def test_a_session_ends_after_30_days(owner: TestClient, clock: FakeClock) -> None:
    clock.advance(timedelta(days=30) - timedelta(seconds=1))
    assert owner.get("/api/secrets").status_code == 200

    clock.advance(timedelta(seconds=1))

    assert owner.get("/api/secrets").status_code == 401
    assert _state(owner)["signedIn"] is False


def test_requests_without_a_session_get_401(client: TestClient) -> None:
    response = client.get("/api/secrets")

    assert response.status_code == 401
    assert response.json() == {"detail": "Sign in to qbot first."}


def test_every_api_route_needs_a_session_except_login(client: TestClient) -> None:
    app: FastAPI = client.app  # pyright: ignore[reportAssignmentType]
    api_routes = [
        (context.path or "", context.methods or set[str]())
        for context in iter_route_contexts(app.routes)
        if (context.path or "").startswith("/api/")
    ]
    assert {path for path, _ in api_routes} >= PUBLIC_API

    for route_path, methods in api_routes:
        if route_path in PUBLIC_API:
            continue
        path = re.sub(r"\{[^}]+\}", "x", route_path)
        for method in methods:
            response = client.request(method, path)
            assert response.status_code == 401, f"{method} {route_path}"


def test_an_unknown_api_path_without_a_session_gets_401_not_the_ui(client: TestClient) -> None:
    assert client.get("/api/nothing-here").status_code == 401


def _sign_in_options(client: TestClient) -> dict[str, object]:
    return client.post("/api/auth/sign-in/options").json()


def test_a_passkey_used_from_another_origin_is_refused(
    owner: TestClient, authenticator: SoftAuthenticator
) -> None:
    _sign_out(owner)

    response = owner.post(
        "/api/auth/sign-in",
        json=authenticator.get(_sign_in_options(owner), origin="http://localhost:9999"),
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "That passkey didn't sign you in. Try again."
    assert _state(owner)["signedIn"] is False


def test_a_passkey_without_user_verification_is_refused(
    owner: TestClient, authenticator: SoftAuthenticator
) -> None:
    _sign_out(owner)
    authenticator.verify_user = False

    response = owner.post("/api/auth/sign-in", json=authenticator.get(_sign_in_options(owner)))

    assert response.status_code == 401


def test_another_passkey_is_refused(owner: TestClient, settings: Settings) -> None:
    _sign_out(owner)
    stranger = SoftAuthenticator(settings.origin)
    stranger.user_handle = b"someone"

    response = owner.post("/api/auth/sign-in", json=stranger.get(_sign_in_options(owner)))

    assert response.status_code == 401


def test_a_sign_in_answer_cannot_be_replayed(
    owner: TestClient, authenticator: SoftAuthenticator
) -> None:
    _sign_out(owner)
    answer = authenticator.get(_sign_in_options(owner))
    assert owner.post("/api/auth/sign-in", json=answer).status_code == 204
    _sign_out(owner)

    assert owner.post("/api/auth/sign-in", json=answer).status_code == 401


def test_signing_in_without_asking_for_options_first_is_refused(
    owner: TestClient, authenticator: SoftAuthenticator
) -> None:
    _sign_out(owner)
    answer = authenticator.get({"challenge": "AAAA", "rpId": "localhost"})

    assert owner.post("/api/auth/sign-in", json=answer).status_code == 401


def test_sign_in_options_before_any_passkey_say_to_register(client: TestClient) -> None:
    response = client.post("/api/auth/sign-in/options")

    assert response.status_code == 409
    assert response.json()["detail"] == "qbot has no passkey yet."


def test_the_recovery_code_signs_in_once_and_replaces_the_passkeys(
    client: TestClient, settings: Settings, authenticator: SoftAuthenticator
) -> None:
    code = register_owner(client, authenticator)
    _sign_out(client)

    response = client.post("/api/auth/recover", json={"code": code.lower().replace("-", " ")})

    assert response.status_code == 200
    new_code = response.json()["recoveryCode"]
    assert new_code != code
    assert _state(client) == {"owner": True, "passkey": False, "signedIn": True}

    # The old passkey no longer signs in, and the old code no longer works.
    _sign_out(client)
    refused = client.post("/api/auth/sign-in/options")
    assert refused.status_code == 409
    again = client.post("/api/auth/recover", json={"code": code})
    assert again.status_code == 401
    assert again.json()["detail"] == "That recovery code doesn't work."

    # The new code works, and the Owner registers a new passkey.
    assert client.post("/api/auth/recover", json={"code": new_code}).status_code == 200
    final_code = client.post("/api/auth/recover", json={"code": "nope"})
    assert final_code.status_code == 401
    newer = SoftAuthenticator(settings.origin)
    options = client.post("/api/auth/register/options").json()
    registered = client.post("/api/auth/register", json=newer.create(options))
    assert registered.status_code == 200
    _sign_out(client)
    sign_in(client, newer)
    assert _state(client) == {"owner": True, "passkey": True, "signedIn": True}


def test_after_a_recovery_only_the_signed_in_owner_may_register(
    client: TestClient, authenticator: SoftAuthenticator
) -> None:
    code = register_owner(client, authenticator)
    _sign_out(client)
    client.post("/api/auth/recover", json={"code": code})
    _sign_out(client)

    response = client.post("/api/auth/register/options")

    assert response.status_code == 401


def test_a_wrong_recovery_code_is_refused(owner: TestClient) -> None:
    _sign_out(owner)

    response = owner.post("/api/auth/recover", json={"code": "AAAAA-BBBBB-CCCCC-DDDDD"})

    assert response.status_code == 401
    assert _state(owner)["signedIn"] is False


@pytest.mark.parametrize("client_host", ["192.168.1.20", "172.17.0.2"])
def test_requests_from_another_machine_are_refused(
    settings: Settings, authenticator: SoftAuthenticator, client_host: str
) -> None:
    with local_client(settings) as local:
        register_owner(local, authenticator)
        cookies = dict(local.cookies)
    with local_client(settings, client_host=client_host, cookies=cookies) as remote:
        response = remote.get("/api/secrets")
        assert response.status_code == 403
        assert response.json() == {"detail": "qbot only answers on this Mac."}
        assert remote.get("/api/health").status_code == 403
        assert remote.get("/").status_code == 403


def test_requests_for_another_host_name_are_refused(owner: TestClient) -> None:
    for host in ["host.docker.internal:3100", "evil.example:3100", "localhost.evil.example"]:
        response = owner.get("/api/secrets", headers={"host": host})
        assert response.status_code == 403, host


def test_a_change_sent_from_another_site_is_refused(owner: TestClient) -> None:
    response = owner.put(
        "/api/secrets/x-token",
        json={"value": "abc"},
        headers={"origin": "http://localhost:9999"},
    )

    assert response.status_code == 403


def test_the_ui_at_127_0_0_1_moves_to_localhost_where_passkeys_work(
    client: TestClient, settings: Settings
) -> None:
    response = client.get(
        "/notes?x=1", headers={"host": f"127.0.0.1:{settings.port}"}, follow_redirects=False
    )

    assert response.status_code == 308
    assert response.headers["location"] == f"http://localhost:{settings.port}/notes?x=1"


def test_the_api_still_answers_at_127_0_0_1(client: TestClient, settings: Settings) -> None:
    response = client.get("/api/health", headers={"host": f"127.0.0.1:{settings.port}"})

    assert response.json() == {"status": "ok"}
