"""The login API: the only API routes that work without a session (`public_router`)."""

import secrets
from typing import Annotated, Any

from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from pydantic import BaseModel
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes
from webauthn.helpers.cose import COSEAlgorithmIdentifier
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from qbot.auth import owner, sessions
from qbot.auth.ceremonies import CEREMONY_COOKIE, CEREMONY_LENGTH, Ceremonies
from qbot.auth.guard import NOT_SIGNED_IN, SESSION_COOKIE, has_session
from qbot.deps import ClockDep, DbDep, SettingsDep
from qbot.settings import UI_HOSTNAME

public_router = APIRouter(prefix="/auth")

SessionCookie = Annotated[str | None, Cookie(alias=SESSION_COOKIE)]
CeremonyCookie = Annotated[str | None, Cookie(alias=CEREMONY_COOKIE)]

ALREADY_REGISTERED = "qbot already has a passkey."
NO_PASSKEY = "qbot has no passkey yet."
NOT_REGISTERED = "The passkey wasn't registered. Try again."
NOT_SIGNED_IN_WITH_PASSKEY = "That passkey didn't sign you in. Try again."
WRONG_RECOVERY_CODE = "That recovery code doesn't work."

# Touch ID and other platform passkeys use ES256; RS256 covers Windows Hello.
_ALGORITHMS = [
    COSEAlgorithmIdentifier.ECDSA_SHA_256,
    COSEAlgorithmIdentifier.RSASSA_PKCS1_v1_5_SHA_256,
]


class AuthState(BaseModel):
    owner: bool
    passkey: bool
    signedIn: bool


class RecoveryCode(BaseModel):
    recoveryCode: str | None


class RecoverBody(BaseModel):
    code: str


def _ceremonies(request: Request) -> Ceremonies:
    return request.app.state.ceremonies


def _json(content: str) -> Response:
    return Response(content=content, media_type="application/json")


def _set_cookie(response: Response, name: str, value: str, max_age: int) -> None:
    response.set_cookie(name, value, max_age=max_age, httponly=True, samesite="strict", path="/")


def _start_session(response: Response, db: DbDep, clock: ClockDep) -> None:
    token = sessions.start(db, clock())
    _set_cookie(response, SESSION_COOKIE, token, int(sessions.SESSION_LENGTH.total_seconds()))


@public_router.get("/state")
def state(db: DbDep, clock: ClockDep, token: SessionCookie = None) -> AuthState:
    return AuthState(
        owner=owner.user_handle(db) is not None,
        passkey=owner.has_passkey(db),
        signedIn=has_session(db, clock, token),
    )


def _may_register(db: DbDep, clock: ClockDep, token: str | None) -> None:
    """A passkey is registered on first visit, or by the signed-in Owner after a recovery."""
    if owner.has_passkey(db):
        raise HTTPException(status_code=409, detail=ALREADY_REGISTERED)
    if owner.user_handle(db) is not None and not has_session(db, clock, token):
        raise HTTPException(status_code=401, detail=NOT_SIGNED_IN)


@public_router.post("/register/options")
def register_options(
    request: Request, db: DbDep, clock: ClockDep, token: SessionCookie = None
) -> Response:
    _may_register(db, clock, token)
    handle = owner.user_handle(db) or secrets.token_bytes(32)
    options = generate_registration_options(
        rp_id=UI_HOSTNAME,
        rp_name="qbot",
        user_id=handle,
        user_name="owner",
        user_display_name="Owner",
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        supported_pub_key_algs=_ALGORITHMS,
    )
    ceremony_id = _ceremonies(request).begin("register", options.challenge, handle, clock())
    response = _json(options_to_json(options))
    _set_cookie(response, CEREMONY_COOKIE, ceremony_id, int(CEREMONY_LENGTH.total_seconds()))
    return response


@public_router.post("/register")
def register(
    credential: dict[str, Any],
    request: Request,
    response: Response,
    db: DbDep,
    clock: ClockDep,
    settings: SettingsDep,
    token: SessionCookie = None,
    ceremony_id: CeremonyCookie = None,
) -> RecoveryCode:
    _may_register(db, clock, token)
    ceremony = _ceremonies(request).take(ceremony_id, "register", clock())
    if ceremony is None:
        raise HTTPException(status_code=400, detail=NOT_REGISTERED)
    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=ceremony.challenge,
            expected_rp_id=UI_HOSTNAME,
            expected_origin=settings.origin,
            require_user_verification=True,
            supported_pub_key_algs=_ALGORITHMS,
        )
    except (WebAuthnException, ValueError, KeyError, TypeError) as error:
        raise HTTPException(status_code=400, detail=NOT_REGISTERED) from error
    now = clock()
    code = None
    if owner.user_handle(db) is None:
        code = owner.create(db, ceremony.user_handle, now)
    owner.add_passkey(
        db,
        owner.Passkey(verified.credential_id, verified.credential_public_key, verified.sign_count),
        now,
    )
    _start_session(response, db, clock)
    response.delete_cookie(CEREMONY_COOKIE, path="/")
    return RecoveryCode(recoveryCode=code)


@public_router.post("/sign-in/options")
def sign_in_options(request: Request, db: DbDep, clock: ClockDep) -> Response:
    keys = owner.passkeys(db)
    handle = owner.user_handle(db)
    if not keys or handle is None:
        raise HTTPException(status_code=409, detail=NO_PASSKEY)
    options = generate_authentication_options(
        rp_id=UI_HOSTNAME,
        allow_credentials=[PublicKeyCredentialDescriptor(id=key.credential_id) for key in keys],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    ceremony_id = _ceremonies(request).begin("sign-in", options.challenge, handle, clock())
    response = _json(options_to_json(options))
    _set_cookie(response, CEREMONY_COOKIE, ceremony_id, int(CEREMONY_LENGTH.total_seconds()))
    return response


@public_router.post("/sign-in", status_code=204)
def sign_in(
    credential: dict[str, Any],
    request: Request,
    db: DbDep,
    clock: ClockDep,
    settings: SettingsDep,
    ceremony_id: CeremonyCookie = None,
) -> Response:
    ceremony = _ceremonies(request).take(ceremony_id, "sign-in", clock())
    refused = HTTPException(status_code=401, detail=NOT_SIGNED_IN_WITH_PASSKEY)
    if ceremony is None:
        raise refused
    try:
        passkey = owner.find_passkey(db, base64url_to_bytes(str(credential.get("rawId", ""))))
        if passkey is None:
            raise refused
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=ceremony.challenge,
            expected_rp_id=UI_HOSTNAME,
            expected_origin=settings.origin,
            credential_public_key=passkey.public_key,
            credential_current_sign_count=passkey.sign_count,
            require_user_verification=True,
        )
    except (WebAuthnException, ValueError, KeyError, TypeError) as error:
        raise refused from error
    owner.passkey_used(db, passkey.credential_id, verified.new_sign_count, clock())
    response = Response(status_code=204)
    _start_session(response, db, clock)
    response.delete_cookie(CEREMONY_COOKIE, path="/")
    return response


@public_router.post("/recover")
def recover(body: RecoverBody, response: Response, db: DbDep, clock: ClockDep) -> RecoveryCode:
    """The recovery code signs the Owner in once. It removes the old passkeys (they may be on a
    lost device) and gives a new code, so the Owner is never left without a way back in."""
    new_code = owner.recover(db, body.code)
    if new_code is None:
        raise HTTPException(status_code=401, detail=WRONG_RECOVERY_CODE)
    _start_session(response, db, clock)
    return RecoveryCode(recoveryCode=new_code)


@public_router.post("/sign-out", status_code=204)
def sign_out(db: DbDep, token: SessionCookie = None) -> Response:
    if token is not None:
        sessions.end(db, token)
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response
