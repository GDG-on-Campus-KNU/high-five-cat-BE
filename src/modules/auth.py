import logging
import time

import jwt
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from ..config import (
    ACCESS_TOKEN_TTL,
    ALLOWED_EMAIL_DOMAIN,
    AUTH_SECRET,
    GOOGLE_CLIENT_ID,
    SIGNUP_TOKEN_TTL,
    StatusCode,
)

logger = logging.getLogger(__name__)

AUTH_ALGORITHM = "HS256"
AUTH_SECRET_MIN_BYTES = 32
TOKEN_ACCESS = "access"
TOKEN_SIGNUP = "signup"

_google_request = google_requests.Request()


def auth_check_config() -> None:
    """서버 시작 시 호출. 설정이 빠졌으면 바로 실패시킨다."""
    if not GOOGLE_CLIENT_ID:
        raise RuntimeError("GOOGLE_CLIENT_ID is not set")

    if len(AUTH_SECRET.encode()) < AUTH_SECRET_MIN_BYTES:
        raise RuntimeError(f"CAT_AUTH_SECRET must be at least {AUTH_SECRET_MIN_BYTES} bytes")


def auth_verify_google_token(credential: str) -> tuple[str, str] | StatusCode:
    """프론트가 보낸 구글 ID 토큰을 검증하고 (google_sub, email)을 돌려준다."""
    try:
        claims = id_token.verify_oauth2_token(credential, _google_request, GOOGLE_CLIENT_ID)

    except TransportError:
        logger.exception("Failed to fetch Google certificates")
        return StatusCode.GOOGLE_AUTH_FAILED

    except (ValueError, GoogleAuthError):
        return StatusCode.INVALID_GOOGLE_TOKEN

    # hd는 Google Workspace 계정일 때만 들어 있다 -> 이메일 문자열이 아니라 hd로 학교 계정을 확인
    if claims.get("hd") != ALLOWED_EMAIL_DOMAIN or claims.get("email_verified") is not True:
        return StatusCode.EMAIL_NOT_ALLOWED

    return claims["sub"], claims["email"]


def _encode(claims: dict, ttl: int) -> str:
    issued_at = int(time.time())
    payload = {**claims, "iat": issued_at, "exp": issued_at + ttl}
    return jwt.encode(payload, AUTH_SECRET, algorithm=AUTH_ALGORITHM)


def _decode(token: str, token_type: str) -> dict | None:
    try:
        claims = jwt.decode(
            token,
            AUTH_SECRET,
            algorithms=[AUTH_ALGORITHM],
            options={"require": ["exp", "sub", "typ"]},
        )

    except jwt.InvalidTokenError:
        return None

    if claims["typ"] != token_type:
        return None

    return claims


def auth_create_access_token(user_id: int) -> str:
    return _encode({"sub": str(user_id), "typ": TOKEN_ACCESS}, ACCESS_TOKEN_TTL)


def auth_verify_access_token(token: str) -> int | None:
    claims = _decode(token, TOKEN_ACCESS)
    if claims is None:
        return None

    try:
        return int(claims["sub"])

    except ValueError:
        return None


def auth_create_signup_token(google_sub: str, email: str) -> str:
    return _encode({"sub": google_sub, "email": email, "typ": TOKEN_SIGNUP}, SIGNUP_TOKEN_TTL)


def auth_verify_signup_token(token: str) -> tuple[str, str] | None:
    claims = _decode(token, TOKEN_SIGNUP)
    if claims is None or not isinstance(claims.get("email"), str):
        return None

    return claims["sub"], claims["email"]
