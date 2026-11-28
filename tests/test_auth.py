import time

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.auth.exceptions import TransportError

from src.api.auth import CurrentUser, UnauthorizedError, auth_unauthorized_handler
from src.api.auth import router as auth_router
from src.config import StatusCode
from src.modules import auth, db

SECRET = "test-secret-" + "x" * 32
CLIENT_ID = "test-client.apps.googleusercontent.com"


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    assert db.db_init(tmp_path / "test.sqlite3")
    monkeypatch.setattr(auth, "AUTH_SECRET", SECRET)
    monkeypatch.setattr(auth, "GOOGLE_CLIENT_ID", CLIENT_ID)


@pytest.fixture
def client():
    app = FastAPI()
    app.add_exception_handler(UnauthorizedError, auth_unauthorized_handler)
    app.include_router(auth_router)

    @app.get("/protected")
    def protected(user: CurrentUser):
        return {"id": user.id}

    return TestClient(app)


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
def google(monkeypatch):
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


def test_check_config(monkeypatch):
    auth.auth_check_config()

    monkeypatch.setattr(auth, "GOOGLE_CLIENT_ID", "")
    with pytest.raises(RuntimeError, match="GOOGLE_CLIENT_ID"):
        auth.auth_check_config()

    monkeypatch.setattr(auth, "GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setattr(auth, "AUTH_SECRET", "short")
    with pytest.raises(RuntimeError, match="CAT_AUTH_SECRET"):
        auth.auth_check_config()


# ── 구글 토큰 검증 ─────────────────────────────────────


def test_google_token_checks_our_client_id(google):
    assert auth.auth_verify_google_token("credential") == ("google-sub-a", "a@knu.ac.kr")
    assert google.audience == CLIENT_ID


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


def test_access_token_round_trip():
    assert auth.auth_verify_access_token(auth.auth_create_access_token(42)) == 42


def test_signup_token_round_trip():
    token = auth.auth_create_signup_token("google-sub-a", "a@knu.ac.kr")
    assert auth.auth_verify_signup_token(token) == ("google-sub-a", "a@knu.ac.kr")


def test_token_types_are_not_interchangeable():
    signup = auth.auth_create_signup_token("123", "a@knu.ac.kr")
    access = auth.auth_create_access_token(1)
    assert auth.auth_verify_access_token(signup) is None
    assert auth.auth_verify_signup_token(access) is None


def test_rejects_expired_forged_and_garbage_tokens():
    expired = jwt.encode(
        {"sub": "1", "typ": "access", "exp": int(time.time()) - 1}, SECRET, algorithm="HS256"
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
    first = client.post("/auth/google", json={"credential": "credential"})
    assert first.status_code == 200
    assert first.json()["registered"] is False
    signup_token = first.json()["signupToken"]

    signup = client.post(
        "/auth/signup", json={"signupToken": signup_token, "nickname": "  냥집사  "}
    )
    assert signup.status_code == 200
    body = signup.json()
    assert body["user"]["nickname"] == "냥집사"

    me = client.get("/auth/me", headers=bearer(body["accessToken"]))
    assert me.json() == {"code": 0, "user": body["user"]}

    again = client.post("/auth/google", json={"credential": "credential"})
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
    response = client.post("/auth/google", json={"credential": "credential"})
    assert (response.status_code, response.json()) == (http_status, {"code": code})


def test_google_login_rejects_non_school_account(client, google):
    google.claims = google_claims(hd=None, email="a@gmail.com")
    response = client.post("/auth/google", json={"credential": "credential"})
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
            "/auth/signup", json={"signupToken": signup_token, "nickname": nickname}
        )
        assert (response.status_code, response.json()) == (http_status, {"code": code})


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="no-header"),
        pytest.param(bearer("garbage"), id="garbage"),
        pytest.param({"Authorization": "Basic abc"}, id="wrong-scheme"),
        # 서명은 맞지만 DB에 없는 유저
        pytest.param(bearer(jwt.encode(
            {"sub": "999", "typ": "access", "exp": int(time.time()) + 60}, SECRET, "HS256"
        )), id="deleted-user"),
    ],
)
def test_protected_route_requires_valid_token(client, headers):
    response = client.get("/protected", headers=headers)
    assert (response.status_code, response.json()) == (401, {"code": StatusCode.UNAUTHORIZED})
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_protected_route_gets_current_user(client):
    user = db.db_create_user("google-sub-a", "a@knu.ac.kr", "냥집사")
    assert isinstance(user, db.User)
    response = client.get("/protected", headers=bearer(auth.auth_create_access_token(user.id)))
    assert response.json() == {"id": user.id}
