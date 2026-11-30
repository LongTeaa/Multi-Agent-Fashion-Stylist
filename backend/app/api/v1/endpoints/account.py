from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request, Response
from sqlmodel import Session

from app.api.v1.endpoints.auth import clear_session_cookie
from app.core.config import Settings, get_settings
from app.core.dependencies import get_current_user_id, get_db_session, get_object_storage
from app.repositories.object_storage import ObjectStorage
from app.schemas.auth import AcceptedResponseData, AccountDeletionRequest, PasswordChangeRequest
from app.schemas.common import ErrorResponse, SuccessResponse
from app.services.account_service import change_password, delete_account, export_account

router = APIRouter(prefix="/account", tags=["account"])


@router.post(
    "/password",
    response_model=SuccessResponse[AcceptedResponseData],
    responses={403: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def update_password(
    payload: PasswordChangeRequest,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[AcceptedResponseData]:
    """Change the password with the current one; every other session is signed out."""
    change_password(
        session,
        user_id=user_id,
        current_password=payload.current_password,
        new_password=payload.new_password,
        current_token=request.cookies.get(settings.session_cookie_name),
        now=datetime.now(timezone.utc),
    )
    session.commit()
    return SuccessResponse(data=AcceptedResponseData())


@router.get("/export")
def download_account_data(
    user_id: str = Depends(get_current_user_id),
    session: Session = Depends(get_db_session),
    storage: ObjectStorage = Depends(get_object_storage),
) -> Response:
    """A zip with the account's data as JSON and its stored images."""
    archive = export_account(session, storage, user_id=user_id)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return Response(
        content=archive,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="fashion-stylist-du-lieu-{stamp}.zip"',
            "Cache-Control": "no-store",
        },
    )


@router.post(
    "/delete",
    response_model=SuccessResponse[AcceptedResponseData],
    responses={403: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
def remove_account(
    payload: AccountDeletionRequest,
    response: Response,
    user_id: str = Depends(get_current_user_id),
    session: Session = Depends(get_db_session),
    storage: ObjectStorage = Depends(get_object_storage),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[AcceptedResponseData]:
    """Delete the account, all its data and all its images, confirmed with the password."""
    delete_account(session, storage, user_id=user_id, password=payload.password)
    session.commit()
    clear_session_cookie(response, settings)
    return SuccessResponse(data=AcceptedResponseData())
