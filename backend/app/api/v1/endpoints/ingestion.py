from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Body, Depends, File, Form, UploadFile, status
from sqlalchemy import update
from sqlalchemy import Engine
from sqlmodel import Session

from app.core.config import get_settings
from app.core.database import get_engine
from app.core.dependencies import (
    get_current_user_id,
    get_db_session,
    get_detector,
    get_object_storage,
    get_vision_provider,
)
from app.models.entities import IngestionBatch, IngestionStatus, InputKind
from app.repositories.object_storage import ObjectStorage
from app.schemas.common import ErrorResponse, SuccessResponse, ValidationError
from app.schemas.ingestion import (
    IngestionBatchReviewResponseData,
    CropUpdateRequest,
    IngestionConfirmRequest,
    IngestionConfirmResponseData,
    IngestionDeleteResponseData,
    IngestionUploadResponseData,
)
from app.services.cleanup_service import cancel_ingestion_batch
from app.services.ingestion_service import (
    confirm_ingestion_batch,
    create_ingestion_batch,
    get_batch_review,
    process_ingestion_batch,
    update_detection_crop,
)
from app.services.providers import DetectorProtocol, VisionProviderProtocol
from app.services.upload_validation import MAX_FILE_SIZE_BYTES
from app.services.usage_quota import QuotaMetric, release as release_quota, reserve as reserve_quota

router = APIRouter(prefix="/ingestions", tags=["ingestion"])


def _run_batch_processing_task(
    batch_id: str,
    user_id: str,
    storage: ObjectStorage,
    detector: DetectorProtocol,
    vision_provider: VisionProviderProtocol,
    engine: object | None = None,
) -> None:
    task_logger = logging.getLogger(__name__)

    target_engine = engine if isinstance(engine, Engine) else get_engine()
    with Session(target_engine) as session:
        try:
            process_ingestion_batch(
                session=session,
                storage=storage,
                detector=detector,
                vision_provider=vision_provider,
                batch_id=batch_id,
                user_id=user_id,
            )
        except Exception as exc:
            task_logger.error("Background processing failed for batch %s: %s", batch_id, exc)
            try:
                session.execute(
                    update(IngestionBatch)
                    .where(
                        IngestionBatch.id == batch_id,
                        IngestionBatch.user_id == user_id,
                        IngestionBatch.status == IngestionStatus.PROCESSING,
                    )
                    .values(status=IngestionStatus.FAILED)
                )
                session.commit()
            except Exception:
                session.rollback()


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=SuccessResponse[IngestionUploadResponseData],
    responses={
        status.HTTP_202_ACCEPTED: {
            "model": SuccessResponse[IngestionUploadResponseData],
            "description": "Ingestion batch accepted and processing started asynchronously.",
        },
        status.HTTP_400_BAD_REQUEST: {
            "model": ErrorResponse,
            "description": "Bad request.",
        },
        status.HTTP_422_UNPROCESSABLE_ENTITY: {
            "model": ErrorResponse,
            "description": "Validation failed on uploaded files or parameters.",
        },
    },
    summary="Upload images for clothing digitization",
    description="Upload 1–10 images for clothing digitization. Stores original assets privately and creates an ingestion batch with status `processing`.",
)
async def upload_ingestion_images(
    background_tasks: BackgroundTasks,
    images: list[UploadFile] = File(
        ...,
        alias="images[]",
        description="1 to 10 image files to ingest (JPEG, PNG, WebP). Max 10MB per file.",
    ),
    declared_input_kind: InputKind | None = Form(
        None,
        description="Optional declared input category/scene kind.",
    ),
    current_user_id: str = Depends(get_current_user_id),
    session: Session = Depends(get_db_session),
    storage: ObjectStorage = Depends(get_object_storage),
    detector: DetectorProtocol = Depends(get_detector),
    vision_provider: VisionProviderProtocol = Depends(get_vision_provider),
) -> SuccessResponse[IngestionUploadResponseData]:
    """Upload 1–10 images for clothing digitization.

    Stores original assets privately and creates an ingestion batch with status `processing`.
    """
    if not images:
        raise ValidationError(
            message="Vui lòng tải lên từ 1 đến 10 ảnh.",
            details={"field": "images[]", "reason": "no_images_provided"},
        )

    # Early rejection if file count exceeds 10 before reading bytes into memory
    if len(images) > 10:
        raise ValidationError(
            message="Số lượng ảnh tải lên phải từ 1 đến 10 ảnh.",
            details={"count": len(images), "min": 1, "max": 10},
        )

    raw_files: list[tuple[str, bytes]] = []
    chunk_size = 64 * 1024  # 64 KB chunks

    for upload_file in images:
        filename = upload_file.filename or "upload.jpg"
        total = bytearray()
        while True:
            chunk = await upload_file.read(chunk_size)
            if not chunk:
                break
            total.extend(chunk)
            if len(total) > MAX_FILE_SIZE_BYTES:
                raise ValidationError(
                    message="Dung lượng ảnh vượt quá giới hạn 10MB.",
                    details={"filename": filename, "max_bytes": MAX_FILE_SIZE_BYTES, "reason": "file_too_large"},
                )
        raw_files.append((filename, bytes(total)))

    # Each accepted image triggers paid detection and attribute extraction.
    settings = get_settings()
    engine = session.get_bind()
    reserved_at = datetime.now(timezone.utc)
    reserve_quota(
        engine,
        settings,
        user_id=current_user_id,
        metric=QuotaMetric.INGESTION_IMAGE,
        amount=len(raw_files),
        now=reserved_at,
    )
    try:
        batch = create_ingestion_batch(
            session=session,
            storage=storage,
            user_id=current_user_id,
            raw_files=raw_files,
            declared_input_kind=declared_input_kind,
        )
    except ValidationError:
        # Rejected before any provider call: return the allowance.
        release_quota(
            engine,
            settings,
            user_id=current_user_id,
            metric=QuotaMetric.INGESTION_IMAGE,
            amount=len(raw_files),
            now=reserved_at,
        )
        raise

    # Trigger async processing background task with injected storage, detector, and engine
    background_tasks.add_task(
        _run_batch_processing_task,
        batch.id,
        current_user_id,
        storage,
        detector,
        vision_provider,
        engine,
    )

    return SuccessResponse(
        data=IngestionUploadResponseData(
            batch_id=batch.id,
            status=batch.status.value,
        )
    )


@router.get(
    "/{batch_id}",
    response_model=SuccessResponse[IngestionBatchReviewResponseData],
)
def get_ingestion_batch(
    batch_id: uuid.UUID,
    current_user_id: str = Depends(get_current_user_id),
    session: Session = Depends(get_db_session),
) -> SuccessResponse[IngestionBatchReviewResponseData]:
    """Retrieve review details, detected bounding boxes, attributes, and quality warnings for a batch."""
    data = get_batch_review(session=session, batch_id=str(batch_id), user_id=current_user_id)
    return SuccessResponse(data=data)


@router.post(
    "/{batch_id}/confirm",
    response_model=SuccessResponse[IngestionConfirmResponseData],
)
def confirm_ingestion(
    batch_id: uuid.UUID,
    payload: IngestionConfirmRequest = Body(...),
    current_user_id: str = Depends(get_current_user_id),
    session: Session = Depends(get_db_session),
) -> SuccessResponse[IngestionConfirmResponseData]:
    """Confirm an ingestion batch into canonical wardrobe items idempotently."""
    confirmed_item_ids = confirm_ingestion_batch(
        session=session,
        batch_id=str(batch_id),
        user_id=current_user_id,
        confirmations=payload.confirmations,
        idempotency_token=payload.idempotency_token,
    )

    return SuccessResponse(
        data=IngestionConfirmResponseData(
            batch_id=str(batch_id),
            status=IngestionStatus.CONFIRMED.value,
            wardrobe_item_ids=confirmed_item_ids,
        )
    )


@router.delete(
    "/{batch_id}",
    response_model=SuccessResponse[IngestionDeleteResponseData],
)
def cancel_ingestion(
    batch_id: uuid.UUID,
    current_user_id: str = Depends(get_current_user_id),
    session: Session = Depends(get_db_session),
    storage: ObjectStorage = Depends(get_object_storage),
) -> SuccessResponse[IngestionDeleteResponseData]:
    """Cancel an unconfirmed ingestion batch and schedule its temporary assets for immediate cleanup."""
    cancelled_batch = cancel_ingestion_batch(
        session=session,
        storage=storage,
        batch_id=str(batch_id),
        user_id=current_user_id,
    )

    return SuccessResponse(
        data=IngestionDeleteResponseData(
            batch_id=cancelled_batch.id,
            status=cancelled_batch.status.value,
        )
    )


@router.patch("/{batch_id}/detections/{detection_id}/crop",
              response_model=SuccessResponse[IngestionBatchReviewResponseData])
def edit_detection_crop(
    batch_id: uuid.UUID, detection_id: uuid.UUID, payload: CropUpdateRequest,
    user_id: str = Depends(get_current_user_id), session: Session = Depends(get_db_session),
    storage: ObjectStorage = Depends(get_object_storage),
) -> SuccessResponse[IngestionBatchReviewResponseData]:
    return SuccessResponse(data=update_detection_crop(
        session=session, storage=storage, user_id=user_id, batch_id=str(batch_id),
        detection_id=str(detection_id), bounding_box=payload.bounding_box))
