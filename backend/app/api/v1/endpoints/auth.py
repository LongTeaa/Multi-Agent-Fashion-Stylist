from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request, Response, status
from sqlmodel import Session

from app.core.config import Settings, get_settings
from app.core.dependencies import get_current_user_id, get_db_session, get_login_rate_limiter
from app.models.entities import User
from app.schemas.auth import AccountResponseData, LoginRequest, RegisterRequest, SignOutResponseData
from app.schemas.common import AuthenticationRequiredError, ErrorResponse, InvalidCredentialsError, SuccessResponse
from app.services.auth_service import (
    LoginRateLimiter,
    authenticate,
    create_session,
    register_user,
    revoke_session,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_session_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )


def _account(user: User, settings: Settings) -> AccountResponseData:
    return AccountResponseData(
        user_id=user.id, email=user.email, full_name=user.full_name, auth_mode=settings.auth_mode
    )


def _client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[AccountResponseData],
    responses={409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def register(
    payload: RegisterRequest,
    response: Response,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[AccountResponseData]:
    """Create an account with an invite code and sign it in."""
    now = datetime.now(timezone.utc)
    user = register_user(
        session,
        email=payload.email,
        password=payload.password,
        invite_code=payload.invite_code,
        full_name=payload.full_name,
        now=now,
    )
    token = create_session(session, user_id=user.id, now=now, ttl=timedelta(hours=settings.session_ttl_hours))
    session.commit()
    _set_session_cookie(response, settings, token)
    return SuccessResponse(data=_account(user, settings))


@router.post(
    "/login",
    response_model=SuccessResponse[AccountResponseData],
    responses={401: {"model": ErrorResponse}, 429: {"model": ErrorResponse}},
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
    limiter: LoginRateLimiter = Depends(get_login_rate_limiter),
) -> SuccessResponse[AccountResponseData]:
    """Sign in with email and password. The same error covers an unknown email and a wrong password."""
    client = _client_address(request)
    limiter.check(email=payload.email, client=client)
    try:
        user = authenticate(session, email=payload.email, password=payload.password)
    except InvalidCredentialsError:
        limiter.record_failure(email=payload.email, client=client)
        raise
    limiter.record_success(email=payload.email)
    now = datetime.now(timezone.utc)
    token = create_session(session, user_id=user.id, now=now, ttl=timedelta(hours=settings.session_ttl_hours))
    session.commit()
    _set_session_cookie(response, settings, token)
    return SuccessResponse(data=_account(user, settings))


@router.post("/logout", response_model=SuccessResponse[SignOutResponseData])
def logout(
    request: Request,
    response: Response,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[SignOutResponseData]:
    """Revoke the current session, if any, and clear the cookie. Safe to repeat."""
    token = request.cookies.get(settings.session_cookie_name)
    if token:
        revoke_session(session, token=token, now=datetime.now(timezone.utc))
        session.commit()
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
    )
    return SuccessResponse(data=SignOutResponseData())


@router.get(
    "/me",
    response_model=SuccessResponse[AccountResponseData],
    responses={401: {"model": ErrorResponse}},
)
def me(
    user_id: str = Depends(get_current_user_id),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[AccountResponseData]:
    """Return the signed-in account. In header mode the user row may not exist yet."""
    user = session.get(User, user_id)
    if user is None:
        if settings.auth_mode == "session":
            raise AuthenticationRequiredError()
        return SuccessResponse(
            data=AccountResponseData(user_id=user_id, email=None, full_name=None, auth_mode="header")
        )
    return SuccessResponse(data=_account(user, settings))
