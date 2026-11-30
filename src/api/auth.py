import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from ..config import StatusCode
from ..modules import auth, db

router = APIRouter(prefix="/auth")
bearer = HTTPBearer(auto_error=False)
logger = logging.getLogger(__name__)

AUTH_HTTP_STATUS = {
    StatusCode.INVALID_GOOGLE_TOKEN: status.HTTP_401_UNAUTHORIZED,
    StatusCode.GOOGLE_AUTH_FAILED: status.HTTP_502_BAD_GATEWAY,
    StatusCode.EMAIL_NOT_ALLOWED: status.HTTP_403_FORBIDDEN,
    StatusCode.INVALID_SIGNUP_TOKEN: status.HTTP_401_UNAUTHORIZED,
    StatusCode.NICKNAME_DUPLICATED: status.HTTP_409_CONFLICT,
    StatusCode.INVALID_NICKNAME: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


class GoogleLoginRequest(BaseModel):
    credential: str = Field(min_length=1)


class SignupRequest(BaseModel):
    signup_token: str = Field(alias="signupToken", min_length=1)
    nickname: str


class UnauthorizedError(Exception):
    pass


class AuthDatabaseError(Exception):
    def __init__(self, code: StatusCode):
        super().__init__(code)
        self.code = code


def auth_database_error_handler(_request: Request, exc: AuthDatabaseError) -> JSONResponse:
    logger.error("Authentication database operation failed", exc_info=exc.__cause__)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"code": exc.code.value},
    )


def auth_unauthorized_handler(_request: Request, _exc: UnauthorizedError) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={"code": StatusCode.UNAUTHORIZED.value},
        headers={"WWW-Authenticate": "Bearer"},
    )


async def auth_access_user_id(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> int:
    """Verify the token and extract the user ID for the SQLite lookup."""
    user_id = auth.auth_verify_access_token(credentials.credentials) if credentials else None
    if user_id is None:
        raise UnauthorizedError
    return user_id


AccessUserId = Annotated[int, Depends(auth_access_user_id)]


def auth_require_user(user_id: int) -> db.User:
    try:
        user = db.db_get_user(user_id)
    except SQLAlchemyError as error:
        raise AuthDatabaseError(StatusCode.DATABASE_READ_FAILED) from error

    if user is None:
        raise UnauthorizedError

    return user


async def auth_current_user(user_id: AccessUserId) -> db.User:
    return await run_in_threadpool(auth_require_user, user_id)


CurrentUser = Annotated[db.User, Depends(auth_current_user)]


async def auth_optional_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> db.User | None:
    if request.headers.get("authorization") is None:
        return None
    user_id = auth.auth_verify_access_token(credentials.credentials) if credentials else None
    if user_id is None:
        raise UnauthorizedError
    return await run_in_threadpool(auth_require_user, user_id)


OptionalCurrentUser = Annotated[db.User | None, Depends(auth_optional_current_user)]


def auth_error(code: StatusCode) -> JSONResponse:
    return JSONResponse(status_code=AUTH_HTTP_STATUS[code], content={"code": code.value})


def auth_user_json(user: db.User) -> dict:
    return {"id": user.id, "nickname": user.nickname}


def auth_login_response(user: db.User) -> dict:
    return {
        "code": StatusCode.SUCCESS.value,
        "registered": True,
        "accessToken": auth.auth_create_access_token(user.id),
        "user": auth_user_json(user),
    }


@router.post("/google")
async def auth_google_login(body: GoogleLoginRequest):
    """가입된 유저면 로그인 토큰을, 처음 온 유저면 닉네임 제출용 가입 토큰을 준다."""
    return await run_in_threadpool(_auth_google_login_response, body.credential)


def _auth_google_login_response(credential: str):
    result = auth.auth_verify_google_token(credential)
    if isinstance(result, StatusCode):
        return auth_error(result)

    google_sub, email = result
    try:
        user = db.db_get_user_by_google_sub(google_sub)
    except SQLAlchemyError as error:
        raise AuthDatabaseError(StatusCode.DATABASE_READ_FAILED) from error

    if user is not None:
        return auth_login_response(user)

    return {
        "code": StatusCode.SUCCESS.value,
        "registered": False,
        "signupToken": auth.auth_create_signup_token(google_sub, email),
    }


@router.post("/signup")
async def auth_signup(body: SignupRequest):
    identity = auth.auth_verify_signup_token(body.signup_token)
    if identity is None:
        return auth_error(StatusCode.INVALID_SIGNUP_TOKEN)

    google_sub, email = identity
    try:
        user = await run_in_threadpool(db.db_create_user, google_sub, email, body.nickname)
    except SQLAlchemyError as error:
        raise AuthDatabaseError(StatusCode.DATABASE_SAVE_FAILED) from error

    if isinstance(user, StatusCode):
        return auth_error(user)

    return auth_login_response(user)


@router.get("/me")
async def auth_me(user: CurrentUser):
    return {"code": StatusCode.SUCCESS.value, "user": auth_user_json(user)}
