from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request, Response, status
from sqlmodel import Session

from app.core.config import Settings, get_settings
from app.core.dependencies import (
    get_current_user_id,
    get_db_session,
    get_email_rate_limiter,
    get_login_rate_limiter,
    get_mailer,
)
from app.models.entities import User
from app.schemas.auth import (
    AcceptedResponseData,
    AccountResponseData,
    AuthConfigResponseData,
    EmailRequest,
    LoginRequest,
    PasswordResetRequest,
    RegisterRequest,
    RegisterResponseData,
    SignOutResponseData,
    TokenRequest,
)
from app.schemas.common import AuthenticationRequiredError, ErrorResponse, InvalidCredentialsError, SuccessResponse
from app.services.account_service import (
    EmailNotVerifiedError,
    EmailRateLimiter,
    request_password_reset,
    resend_verification,
    reset_password,
    send_verification,
    verify_email,
)
from app.services.auth_service import (
    LoginRateLimiter,
    authenticate,
    create_session,
    register_user,
    revoke_session,
)
from app.services.mailer import Mailer

router = APIRouter(prefix="/auth", tags=["auth"])
logger = logging.getLogger(__name__)


def set_session_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
    )


def _account(user: User, settings: Settings) -> AccountResponseData:
    return AccountResponseData(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        auth_mode=settings.auth_mode,
        email_verified=user.email_verified_at is not None,
    )


def _sign_in(session: Session, response: Response, settings: Settings, user: User, now: datetime) -> None:
    token = create_session(session, user_id=user.id, now=now, ttl=timedelta(hours=settings.session_ttl_hours))
    session.commit()
    set_session_cookie(response, settings, token)


def _client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/config", response_model=SuccessResponse[AuthConfigResponseData])
def auth_config(settings: Settings = Depends(get_settings)) -> SuccessResponse[AuthConfigResponseData]:
    """How registration works here: invite-only or open, and whether email is verified."""
    return SuccessResponse(
        data=AuthConfigResponseData(
            registration_mode=settings.registration_mode,
            email_verification_required=settings.email_verification_required,
        )
    )


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[RegisterResponseData],
    responses={409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def register(
    payload: RegisterRequest,
    response: Response,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
    mailer: Mailer = Depends(get_mailer),
) -> SuccessResponse[RegisterResponseData]:
    """Create an account. With verification on, it is signed in after the emailed link is opened."""
    now = datetime.now(timezone.utc)
    user = register_user(
        session,
        email=payload.email,
        password=payload.password,
        invite_code=payload.invite_code,
        full_name=payload.full_name,
        now=now,
        require_invite=settings.registration_mode == "invite",
    )
    if settings.email_verification_required:
        session.commit()
        try:
            send_verification(session, mailer, settings, user=user, now=now)
        except Exception as error:
            # The account exists; the person can ask for a new link from the sign-in page.
            logger.error("Verification email could not be sent: %s", type(error).__name__)
        return SuccessResponse(data=RegisterResponseData(**_account(user, settings).model_dump(), verification_required=True))

    _sign_in(session, response, settings, user, now)
    return SuccessResponse(data=RegisterResponseData(**_account(user, settings).model_dump(), verification_required=False))


@router.post(
    "/login",
    response_model=SuccessResponse[AccountResponseData],
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 429: {"model": ErrorResponse}},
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
    # Checked after the password, so it reveals nothing to someone without it.
    if settings.email_verification_required and user.email_verified_at is None:
        raise EmailNotVerifiedError()
    _sign_in(session, response, settings, user, datetime.now(timezone.utc))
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
    clear_session_cookie(response, settings)
    return SuccessResponse(data=SignOutResponseData())


@router.post(
    "/verify-email",
    response_model=SuccessResponse[AccountResponseData],
    responses={400: {"model": ErrorResponse}},
)
def confirm_email(
    payload: TokenRequest,
    response: Response,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[AccountResponseData]:
    """Confirm the email from the emailed link and sign the account in."""
    now = datetime.now(timezone.utc)
    user = verify_email(session, raw=payload.token, now=now)
    _sign_in(session, response, settings, user, now)
    return SuccessResponse(data=_account(user, settings))


@router.post("/verify-email/resend", response_model=SuccessResponse[AcceptedResponseData])
def resend_email_verification(
    payload: EmailRequest,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
    mailer: Mailer = Depends(get_mailer),
    limiter: EmailRateLimiter = Depends(get_email_rate_limiter),
) -> SuccessResponse[AcceptedResponseData]:
    """Send a new verification link if the address belongs to an unverified account."""
    try:
        resend_verification(session, mailer, settings, limiter, email=payload.email, now=datetime.now(timezone.utc))
    except Exception as error:
        logger.error("Verification email could not be sent: %s", type(error).__name__)
    return SuccessResponse(data=AcceptedResponseData())


@router.post("/password/forgot", response_model=SuccessResponse[AcceptedResponseData])
def forgot_password(
    payload: EmailRequest,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
    mailer: Mailer = Depends(get_mailer),
    limiter: EmailRateLimiter = Depends(get_email_rate_limiter),
) -> SuccessResponse[AcceptedResponseData]:
    """Email a reset link if the address has an account; the answer is the same either way."""
    try:
        request_password_reset(session, mailer, settings, limiter, email=payload.email, now=datetime.now(timezone.utc))
    except Exception as error:
        logger.error("Password reset email could not be sent: %s", type(error).__name__)
    return SuccessResponse(data=AcceptedResponseData())


@router.post(
    "/password/reset",
    response_model=SuccessResponse[AccountResponseData],
    responses={400: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def complete_password_reset(
    payload: PasswordResetRequest,
    response: Response,
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[AccountResponseData]:
    """Set a new password from the emailed link; other sessions end and this browser is signed in."""
    now = datetime.now(timezone.utc)
    user = reset_password(session, raw=payload.token, new_password=payload.password, now=now)
    _sign_in(session, response, settings, user, now)
    return SuccessResponse(data=_account(user, settings))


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
