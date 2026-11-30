import time

import jwt
import pytest
from google.auth.exceptions import TransportError
from sqlalchemy.exc import OperationalError

from src.config import StatusCode
from src.modules import auth, db


def google_claims(**overrides) -> dict:
    claims = {
        "sub": "google-sub-a",
        "email": "a@knu.ac.kr",
        "email_verified": True,
        "hd": "knu.ac.kr",
    }
    claims.update(overrides)
    return {key: value for key, value in claims.items() if value is not None}


@pytest.fixture
def google(auth_config, monkeypatch):
    """구글 ID 토큰 검증을 가짜로 바꾼다. google.claims를 바꾸거나 google.error를 설정해서 쓴다."""

    class FakeGoogle:
        claims = google_claims()
        error: Exception | None = None
        audience = None

    def verify(credential, _request, audience):
        FakeGoogle.audience = audience
        if FakeGoogle.error is not None:
            raise FakeGoogle.error

        return FakeGoogle.claims

    monkeypatch.setattr(auth.id_token, "verify_oauth2_token", verify)
    return FakeGoogle


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ── 설정 ───────────────────────────────────────────────


def test_check_config(auth_config, monkeypatch):
    auth.auth_check_config()

    with monkeypatch.context() as missing_client_id:
        missing_client_id.setattr(auth, "GOOGLE_CLIENT_ID", "")
        with pytest.raises(RuntimeError, match="GOOGLE_CLIENT_ID"):
            auth.auth_check_config()

    monkeypatch.setattr(auth, "AUTH_SECRET", "short")
    with pytest.raises(RuntimeError, match="CAT_AUTH_SECRET"):
        auth.auth_check_config()


# ── 구글 토큰 검증 ─────────────────────────────────────


def test_google_token_checks_our_client_id(google):
    assert auth.auth_verify_google_token("credential") == ("google-sub-a", "a@knu.ac.kr")
    assert google.audience == auth.GOOGLE_CLIENT_ID


@pytest.mark.parametrize(
    "claims",
    [
        pytest.param(google_claims(hd=None, email="a@gmail.com"), id="personal-account"),
        pytest.param(google_claims(hd="other.ac.kr"), id="other-school"),
        # hd 없이 이메일만 학교 주소인 경우도 막는다
        pytest.param(google_claims(hd=None), id="email-only"),
        pytest.param(google_claims(email_verified=False), id="unverified"),
    ],
)
def test_google_token_rejects_non_school_accounts(google, claims):
    google.claims = claims
    assert auth.auth_verify_google_token("credential") == StatusCode.EMAIL_NOT_ALLOWED


def test_google_token_errors(google):
    google.error = ValueError("bad signature")
    assert auth.auth_verify_google_token("credential") == StatusCode.INVALID_GOOGLE_TOKEN

    google.error = TransportError("network down")
    assert auth.auth_verify_google_token("credential") == StatusCode.GOOGLE_AUTH_FAILED


# ── 서버 토큰 ──────────────────────────────────────────


def test_access_token_round_trip(auth_config):
    assert auth.auth_verify_access_token(auth.auth_create_access_token(42)) == 42


def test_signup_token_round_trip(auth_config):
    token = auth.auth_create_signup_token("google-sub-a", "a@knu.ac.kr")
    assert auth.auth_verify_signup_token(token) == ("google-sub-a", "a@knu.ac.kr")


def test_token_types_are_not_interchangeable(auth_config):
    signup = auth.auth_create_signup_token("123", "a@knu.ac.kr")
    access = auth.auth_create_access_token(1)
    assert auth.auth_verify_access_token(signup) is None
    assert auth.auth_verify_signup_token(access) is None


def test_rejects_expired_forged_and_garbage_tokens(auth_config):
    expired = jwt.encode(
        {"sub": "1", "typ": "access", "exp": int(time.time()) - 1}, auth.AUTH_SECRET, algorithm="HS256"
    )
    forged = jwt.encode(
        {"sub": "1", "typ": "access", "exp": int(time.time()) + 60},
        "another-secret-" + "y" * 32,
        algorithm="HS256",
    )
    unsigned = jwt.encode({"sub": "1", "typ": "access", "exp": int(time.time()) + 60}, None, "none")

    for token in [expired, forged, unsigned, "garbage"]:
        assert auth.auth_verify_access_token(token) is None


# ── API ────────────────────────────────────────────────


def test_first_login_then_signup_then_login_again(client, google):
    first = client.post("/api/v1/auth/google", json={"credential": "credential"})
    assert first.status_code == 200
    assert first.json()["registered"] is False
    signup_token = first.json()["signupToken"]

    signup = client.post(
        "/api/v1/auth/signup", json={"signupToken": signup_token, "nickname": "  냥집사  "}
    )
    assert signup.status_code == 200
    body = signup.json()
    assert body["user"]["nickname"] == "냥집사"

    me = client.get("/api/v1/auth/me", headers=bearer(body["accessToken"]))
    assert me.json() == {"code": 0, "user": body["user"]}

    again = client.post("/api/v1/auth/google", json={"credential": "credential"})
    assert again.json()["registered"] is True
    assert again.json()["user"] == body["user"]


@pytest.mark.parametrize(
    ("error", "http_status", "code"),
    [
        (ValueError("bad"), 401, StatusCode.INVALID_GOOGLE_TOKEN),
        (TransportError("down"), 502, StatusCode.GOOGLE_AUTH_FAILED),
    ],
)
def test_google_login_errors(client, google, error, http_status, code):
    google.error = error
    response = client.post("/api/v1/auth/google", json={"credential": "credential"})
    assert (response.status_code, response.json()) == (http_status, {"code": code})


def test_google_login_rejects_non_school_account(client, google):
    google.claims = google_claims(hd=None, email="a@gmail.com")
    response = client.post("/api/v1/auth/google", json={"credential": "credential"})
    assert (response.status_code, response.json()) == (403, {"code": StatusCode.EMAIL_NOT_ALLOWED})


def test_signup_errors(client):
    db.db_create_user("other-sub", "b@knu.ac.kr", "냥집사")
    token = auth.auth_create_signup_token("google-sub-a", "a@knu.ac.kr")

    cases = [
        ("garbage", "고양이", 401, StatusCode.INVALID_SIGNUP_TOKEN),
        (token, "냥집사", 409, StatusCode.NICKNAME_DUPLICATED),
        (token, "a", 422, StatusCode.INVALID_NICKNAME),
    ]
    for signup_token, nickname, http_status, code in cases:
        response = client.post(
            "/api/v1/auth/signup", json={"signupToken": signup_token, "nickname": nickname}
        )
        assert (response.status_code, response.json()) == (http_status, {"code": code})


def test_reused_signup_token_still_requires_valid_nickname(client):
    token = auth.auth_create_signup_token("google-sub-a", "a@knu.ac.kr")
    signup_url = "/api/v1/auth/signup"
    first = client.post(signup_url, json={"signupToken": token, "nickname": "냥집사"})
    assert first.status_code == 200

    invalid = client.post(signup_url, json={"signupToken": token, "nickname": "  x  "})
    assert (invalid.status_code, invalid.json()) == (422, {"code": StatusCode.INVALID_NICKNAME})

    repeated = client.post(signup_url, json={"signupToken": token, "nickname": "다른 닉네임"})
    assert repeated.status_code == 200
    assert repeated.json()["user"] == first.json()["user"]


@pytest.mark.parametrize(
    "authorization",
    [
        pytest.param(None, id="no-header"),
        pytest.param("Bearer garbage", id="garbage"),
        pytest.param("Basic abc", id="wrong-scheme"),
        pytest.param(999, id="deleted-user"),
    ],
)
def test_me_requires_valid_token(client, authorization):
    if isinstance(authorization, int):
        headers = bearer(auth.auth_create_access_token(authorization))
    else:
        headers = {"Authorization": authorization} if authorization else {}

    response = client.get("/api/v1/auth/me", headers=headers)
    assert (response.status_code, response.json()) == (401, {"code": StatusCode.UNAUTHORIZED})
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_me_gets_current_user(client):
    user = db.db_create_user("google-sub-a", "a@knu.ac.kr", "냥집사")
    assert isinstance(user, db.User)
    response = client.get("/api/v1/auth/me", headers=bearer(auth.auth_create_access_token(user.id)))
    assert (response.status_code, response.json()) == (
        200, {"code": StatusCode.SUCCESS, "user": {"id": user.id, "nickname": user.nickname}}
    )


@pytest.mark.parametrize(
    ("method", "path", "operation", "code"),
    [
        ("POST", "/auth/google", "db_get_user_by_google_sub", StatusCode.DATABASE_READ_FAILED),
        ("POST", "/auth/signup", "db_create_user", StatusCode.DATABASE_SAVE_FAILED),
        ("GET", "/auth/me", "db_get_user", StatusCode.DATABASE_READ_FAILED),
        ("GET", "/encyclopedia/list", "db_get_user", StatusCode.DATABASE_READ_FAILED),
    ],
)
def test_auth_database_failure_returns_json(client, google, monkeypatch, method, path, operation, code):
    user = db.db_create_user("google-sub-a", "a@knu.ac.kr", "냥집사")
    assert isinstance(user, db.User)
    headers = bearer(auth.auth_create_access_token(user.id))

    def broken(*_args):
        raise OperationalError("SQL", {}, OSError("disk I/O error"))

    monkeypatch.setattr(db, operation, broken)
    bodies = {
        "/auth/google": {"credential": "google-token"},
        "/auth/signup": {
            "signupToken": auth.auth_create_signup_token("new-sub", "new@knu.ac.kr"),
            "nickname": "신규 사용자",
        },
    }
    response = client.request(method, f"/api/v1{path}", headers=headers, json=bodies.get(path))
    assert (response.status_code, response.json()) == (500, {"code": code})
