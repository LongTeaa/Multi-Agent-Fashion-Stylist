import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response
from sqlmodel import Session

from app.core.dependencies import get_current_user_id, get_db_session, get_object_storage
from app.models.entities import MediaAsset, MediaKind
from app.repositories.object_storage import ObjectNotFoundError, ObjectStorage
from app.schemas.common import ForbiddenAssetError, ItemNotFoundError, ValidationError

router = APIRouter(prefix="/media", tags=["media"])


@router.get("/{asset_id}")
def get_media_asset(
    asset_id: uuid.UUID,
    user_id: str = Depends(get_current_user_id),
    session: Session = Depends(get_db_session),
    storage: ObjectStorage = Depends(get_object_storage),
) -> Response:
    """Retrieve and stream a private media asset after validating user ownership."""
    media_asset = session.get(MediaAsset, str(asset_id))
    if media_asset is None or media_asset.deleted_at is not None:
        raise ItemNotFoundError(
            message="Không tìm thấy tệp phương tiện này.",
            code="MEDIA_NOT_FOUND",
        )

    if media_asset.user_id != user_id:
        raise ForbiddenAssetError()

    try:
        content = storage.get_object(
            user_id=media_asset.user_id,
            bucket=media_asset.bucket,
            object_key=media_asset.object_key,
        )
    except ObjectNotFoundError as error:
        raise ItemNotFoundError(
            message="Không tìm thấy tệp phương tiện này trên hệ thống lưu trữ.",
            code="MEDIA_NOT_FOUND",
        ) from error

    # Content-Length is derived from the bytes actually read; size_bytes in the
    # database can drift from storage, and a wrong length breaks the response.
    return Response(
        content=content,
        media_type=media_asset.mime_type,
        headers={"Cache-Control": cache_control_for(media_asset.kind)},
    )


# Avatars, try-on renders and moodboards show or derive from a person's likeness:
# no browser copy may outlive their deletion or a sign-out on a shared device.
_UNCACHED_KINDS = frozenset({MediaKind.TRYON, MediaKind.MOODBOARD})


def cache_control_for(kind: MediaKind) -> str:
    return "no-store" if kind in _UNCACHED_KINDS else "private, max-age=3600"
