from __future__ import annotations

import logging
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
from datetime import timedelta
from typing import Any, Sequence

from sqlmodel import Session, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy import update, func

from app.agents.garment_profile import (
    FULL_LENGTH_CATEGORIES,
    FULL_LENGTH_VALUES,
    default_length,
    normalize_functional_flags,
)
from app.core.config import get_settings
from app.models.entities import (
    DetectionStatus,
    IngestionBatch,
    IngestionDetection,
    IngestionStatus,
    InputKind,
    ItemMedia,
    ItemMediaRole,
    MediaAsset,
    MediaKind,
    OrphanMediaCleanup,
    User,
    VALID_LENGTH_VALUES,
    WardrobeCategory,
    WardrobeItem,
    new_uuid,
    utc_now,
)
from app.repositories.object_storage import ObjectStorage
from app.schemas.common import (
    AppException,
    ForbiddenAssetError,
    IngestionNotReadyError,
    ItemNotFoundError,
    ProviderError,
    ValidationError,
)
from app.schemas.ingestion import (
    DetectionConfirmationItem,
    DetectionReviewItem,
    SourceImageReview,
    IngestionBatchReviewResponseData,
)
from app.services.classifier import classify_scene
from app.services.cleanup_service import stage_object_upload
from app.services.crop_engine import crop_item_and_generate_thumbnail
from app.services.crop_policy import review_crop_boxes
from app.services.providers import (
    BoundingBoxDetection,
    DetectorProtocol,
    VisionExtractionResult,
    VisionProviderProtocol,
)
from app.services.retrieval_document_service import refresh_retrieval_document
from app.services.upload_validation import ValidatedImage, validate_image_bytes

logger = logging.getLogger(__name__)


def compute_spatial_context(
    box: tuple[float, float, float, float],
    scene_kind: InputKind | str | None = None,
    detected_label: str | None = None,
    person_box: tuple[float, float, float, float] | None = None,
    all_boxes: list[tuple[float, float, float, float]] | None = None,
    source_dimensions: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Compute layout metrics using source pixels for garment proportions.

    Callers without source dimensions retain the historical square-frame
    assumption. Image-processing callers must supply the oriented source size.
    """
    xmin, ymin, xmax, ymax = box
    width = round(max(0.0, xmax - xmin), 4)
    height = round(max(0.0, ymax - ymin), 4)
    center_y = round((ymin + ymax) / 2.0, 4)
    source_width, source_height = source_dimensions or (1, 1)
    aspect_ratio = round(
        (width * source_width) / max(0.001, height * source_height), 2
    )

    # Classify garment shape proportion from aspect ratio
    if aspect_ratio >= 1.15:
        shape_type = "wide_horizontal"  # Cropped tops, shorts, mini skirts, accessories
    elif aspect_ratio >= 0.70:
        shape_type = "standard_square"  # Standard t-shirts, shirts, hoodies
    else:
        shape_type = "tall_vertical"    # Long trousers, maxi dresses, trench coats

    scene_str = scene_kind.value if isinstance(scene_kind, InputKind) else str(scene_kind or "unknown")

    body_zone: str | None = None
    person_relative: bool = False
    norm_center_y: float = center_y

    # If worn outfit with a person reference box, normalize coordinates relative to the person's body
    if scene_str == InputKind.WORN_OUTFIT.value and person_box is not None:
        p_xmin, p_ymin, p_xmax, p_ymax = person_box
        p_height = max(0.01, p_ymax - p_ymin)
        # Position relative to top of the person's head (0.0) down to feet (1.0)
        norm_center_y = round((center_y - p_ymin) / p_height, 4)
        person_relative = True

        if norm_center_y < 0.35:
            body_zone = "upper_torso_head"
        elif norm_center_y < 0.58:
            body_zone = "mid_torso_waist"
        elif norm_center_y < 0.85:
            body_zone = "lower_body_legs"
        else:
            body_zone = "feet_footwear"
    elif scene_str == InputKind.WORN_OUTFIT.value:
        # Fallback when person_box is not available, use frame coordinates
        if center_y < 0.35:
            body_zone = "upper_torso_head"
        elif center_y < 0.58:
            body_zone = "mid_torso_waist"
        elif center_y < 0.85:
            body_zone = "lower_body_legs"
        else:
            body_zone = "feet_footwear"

    # Flat-lay / Multi-item relative layout ranking
    flat_lay_rank: str | None = None
    if scene_str in (InputKind.MULTI_ITEM.value, "flat_lay") and all_boxes and len(all_boxes) >= 2:
        sorted_centers = sorted([(b[1] + b[3]) / 2.0 for b in all_boxes])
        current_rank_idx = 0
        min_diff = 999.0
        for idx, c in enumerate(sorted_centers):
            diff = abs(c - center_y)
            if diff < min_diff:
                min_diff = diff
                current_rank_idx = idx

        total_items = len(sorted_centers)
        if current_rank_idx == 0:
            flat_lay_rank = "top_layer"
        elif current_rank_idx == total_items - 1:
            flat_lay_rank = "bottom_layer"
        else:
            flat_lay_rank = "middle_layer"

    result: dict[str, Any] = {
        "box": [xmin, ymin, xmax, ymax],
        "relative_height_percent": round(height * 100, 1),
        "relative_width_percent": round(width * 100, 1),
        "center_y": center_y,
        "aspect_ratio": aspect_ratio,
        "shape_type": shape_type,
        "estimated_body_zone": body_zone,
        "person_relative": person_relative,
        "scene_kind": scene_str,
        "detected_label": detected_label or "clothing",
    }
    if person_box is not None:
        p_xmin, p_ymin, p_xmax, p_ymax = person_box
        p_height = max(0.01, p_ymax - p_ymin)
        result["person_box"] = list(person_box)
        result["person_relative_center_y"] = norm_center_y
        result["person_relative_y_min"] = round(max(0.0, (ymin - p_ymin) / p_height), 4)
        result["person_relative_y_max"] = round(max(0.0, (ymax - p_ymin) / p_height), 4)
        result["person_relative_height_percent"] = round(height / p_height * 100, 1)
    if flat_lay_rank is not None:
        result["flat_lay_rank"] = flat_lay_rank

    return result



def create_ingestion_batch(
    *,
    session: Session,
    storage: ObjectStorage,
    user_id: str,
    raw_files: Sequence[tuple[str, bytes]],
    declared_input_kind: InputKind | None = None,
) -> IngestionBatch:
    """Create an ingestion batch, store raw images privately in ObjectStorage,

    and record the batch and media assets in the database.
    """
    if len(raw_files) < 1 or len(raw_files) > 10:
        raise ValidationError(
            message="Số lượng ảnh tải lên phải từ 1 đến 10 ảnh.",
            details={"count": len(raw_files), "min": 1, "max": 10},
        )

    validated_images: list[ValidatedImage] = []
    for filename, raw_bytes in raw_files:
        validated_img = validate_image_bytes(raw_bytes)
        validated_images.append(validated_img)

    if session.get(User, user_id) is None:
        session.add(User(id=user_id))
        session.commit()

    batch_id = new_uuid()
    now = utc_now()
    batch = IngestionBatch(
        id=batch_id,
        user_id=user_id,
        input_kind=declared_input_kind or InputKind.UNKNOWN,
        status=IngestionStatus.PROCESSING,
        quality_warnings=[],
        created_at=now,
        expires_at=now + timedelta(hours=24),
    )
    uploaded_objects: list[tuple[str, str]] = []
    upload_manifests: list[OrphanMediaCleanup] = []
    settings = get_settings()
    bucket_name = settings.minio_bucket_wardrobe
    upload_plan: list[tuple[ValidatedImage, str, str]] = []
    for val_img in validated_images:
        asset_id = new_uuid()
        object_key = f"users/{user_id}/ingestions/{batch_id}/original/{asset_id}.{val_img.extension}"
        upload_plan.append((val_img, asset_id, object_key))
    try:
        # Commit manifests before any storage write. The batch stays uncommitted.
        for _, _, object_key in upload_plan:
            upload_manifests.append(
                stage_object_upload(
                    session=session,
                    user_id=user_id,
                    bucket=bucket_name,
                    object_key=object_key,
                )
            )

        session.add(batch)
        for val_img, asset_id, object_key in upload_plan:
            storage.put_object(
                user_id=user_id,
                bucket=bucket_name,
                object_key=object_key,
                data=val_img.raw_bytes,
                content_type=val_img.mime_type,
            )
            uploaded_objects.append((bucket_name, object_key))

            media_asset = MediaAsset(
                id=asset_id,
                user_id=user_id,
                ingestion_batch_id=batch_id,
                kind=MediaKind.ORIGINAL,
                bucket=bucket_name,
                object_key=object_key,
                mime_type=val_img.mime_type,
                size_bytes=val_img.size_bytes,
                width=val_img.width,
                height=val_img.height,
                sha256=val_img.sha256,
                created_at=now,
            )
            session.add(media_asset)

        for manifest in upload_manifests:
            session.delete(manifest)
        session.commit()
        session.refresh(batch)
        return batch

    except Exception as exc:
        session.rollback()
        for bucket, key in uploaded_objects:
            try:
                storage.delete_object(user_id=user_id, bucket=bucket, object_key=key)
            except Exception as cleanup_err:
                logger.error(
                    "Compensating cleanup failed for user=%s bucket=%s key=%s: %s",
                    user_id,
                    bucket,
                    key,
                    cleanup_err,
                )
                # A pre-upload manifest is already committed for this key.
                logger.error("Staged media cleanup remains pending: %s", key)

        if isinstance(exc, (AppException, ValidationError)):
            raise exc

        logger.error("Failed to create ingestion batch for user %s: %s", user_id, exc)
        raise AppException(
            message="Không thể xử lý yêu cầu tải ảnh lên. Vui lòng thử lại sau.",
            status_code=500,
            code="INGESTION_UPLOAD_FAILED",
        ) from exc


@dataclass(frozen=True)
class _PreparedCropTask:
    """Data prepared on the main thread for a single cropped garment before Vision extraction."""

    global_index: int
    source_asset_id: str
    box_det: BoundingBoxDetection
    raw_bounding_box: tuple[float, float, float, float] | None
    crop_asset_id: str
    crop_bytes: bytes
    spatial_ctx: dict[str, Any]


def _extract_single_crop_safe(
    vision_provider: VisionProviderProtocol,
    batch_id: str,
    task: _PreparedCropTask,
) -> VisionExtractionResult:
    """Pure network/compute worker executed inside ThreadPoolExecutor.

    MUST NOT access SQLAlchemy Session, SQLite, or ObjectStorage.
    """
    try:
        return vision_provider.extract_attributes(
            task.crop_bytes,
            spatial_context=task.spatial_ctx,
        )
    except TimeoutError:
        logger.warning("Vision provider timed out for batch %s crop", batch_id)
        return VisionExtractionResult(
            attributes={
                "category": "unknown",
                "style": "casual",
                "comfort_level": 3,
                "silhouette_level": 3,
                "length": "hip",
                "functional_flags": [],
            },
            field_confidence={
                "category": 0.5,
                "style": 0.5,
                "comfort_level": 0.5,
                "silhouette_level": 0.5,
                "length": 0.5,
            },
            quality_warnings=["Nhận diện thuộc tính quá thời gian. Vui lòng kiểm tra thủ công."],
        )
    except (ProviderError, Exception) as p_err:
        logger.warning("Vision provider error for batch %s crop: %s", batch_id, p_err)
        return VisionExtractionResult(
            attributes={
                "category": "unknown",
                "style": "casual",
                "comfort_level": 3,
                "silhouette_level": 3,
                "length": "hip",
                "functional_flags": [],
            },
            field_confidence={
                "category": 0.5,
                "style": 0.5,
                "comfort_level": 0.5,
                "silhouette_level": 0.5,
                "length": 0.5,
            },
            quality_warnings=["Chưa trích xuất được thuộc tính. Vui lòng bổ sung thủ công."],
        )


def process_ingestion_batch(
    *,
    session: Session,
    storage: ObjectStorage,
    detector: DetectorProtocol,
    vision_provider: VisionProviderProtocol,
    batch_id: str,
    user_id: str,
) -> IngestionBatch:
    """Run object detection, crop candidate items, extract vision attributes,

    and persist IngestionDetection records in state `needs_review`.

    INVARIANT: MUST NOT create any WardrobeItem records here.
    """
    batch = session.get(IngestionBatch, batch_id)
    if batch is None:
        raise ItemNotFoundError("Không tìm thấy lượt tải lên này.")
    if batch.user_id != user_id:
        raise ForbiddenAssetError()
    if batch.status != IngestionStatus.PROCESSING:
        return batch

    original_assets = session.exec(
        select(MediaAsset).where(
            MediaAsset.ingestion_batch_id == batch_id,
            MediaAsset.kind == MediaKind.ORIGINAL,
        )
    ).all()

    crop_objects_created: list[tuple[str, str]] = []
    pending_media: list[MediaAsset] = []
    pending_detections: list[IngestionDetection] = []
    crop_manifests: list[OrphanMediaCleanup] = []
    warnings_accumulator: list[str] = list(batch.quality_warnings or [])

    settings = get_settings()
    wardrobe_bucket = settings.minio_bucket_wardrobe
    thumbnail_bucket = settings.minio_bucket_thumbnails

    def check_cancelled_and_abort() -> bool:
        session.expire(batch, ["status"])
        if batch.status != IngestionStatus.PROCESSING:
            logger.info(
                "Batch %s is no longer in PROCESSING status (%s); aborting worker.",
                batch_id,
                batch.status,
            )
            for bkt, key in crop_objects_created:
                try:
                    storage.delete_object(user_id=user_id, bucket=bkt, object_key=key)
                except Exception as del_err:
                    logger.error("Cancelled crop cleanup pending for %s: %s", key, del_err)
            return True
        return False

    def add_warning(msg: str) -> None:
        if msg not in warnings_accumulator:
            warnings_accumulator.append(msg)

    detected_kinds: list[InputKind] = []
    total_boxes_count = 0
    prepared_tasks: list[_PreparedCropTask] = []

    try:
        for asset in original_assets:
            if check_cancelled_and_abort():
                return session.get(IngestionBatch, batch_id) or batch

            image_bytes = storage.get_object(
                user_id=user_id,
                bucket=asset.bucket,
                object_key=asset.object_key,
            )

            detection_res: DetectionResult | None = None
            raw_detection_boxes: list[BoundingBoxDetection] = []
            try:
                detection_res = classify_scene(
                    detector=detector,
                    image_bytes=image_bytes,
                    declared_input_kind=batch.input_kind,
                )
                detected_boxes = review_crop_boxes(detection_res)
                raw_detection_boxes = list(detection_res.boxes)
                detected_kinds.append(detection_res.input_kind)
                for warning in detection_res.quality_warnings:
                    add_warning(warning)
            except TimeoutError:
                logger.warning("Detector timed out for batch %s", batch_id)
                if check_cancelled_and_abort():
                    return session.get(IngestionBatch, batch_id) or batch
                add_warning("Nhận diện món đồ quá thời gian. Vui lòng kiểm tra thủ công.")
                detected_boxes = []
            except (ProviderError, Exception) as det_err:
                logger.warning("Detector error for batch %s: %s", batch_id, det_err)
                if check_cancelled_and_abort():
                    return session.get(IngestionBatch, batch_id) or batch
                add_warning("Chưa tự động phát hiện được món đồ. Vui lòng kiểm tra thủ công.")
                detected_boxes = []

            if not detected_boxes:
                # 4.2 Fallback: Create provisional full-image detection box so manual review can proceed and confirm
                add_warning(
                    "Không thể tự động phân tách riêng lẻ trang phục từ ảnh này (ảnh nền phức tạp hoặc nhiều chi tiết). "
                    "Hệ thống đã chọn toàn bộ ảnh để bạn xem xét và điều chỉnh thủ công."
                )
                detected_boxes = [
                    BoundingBoxDetection(box=(0.0, 0.0, 1.0, 1.0), label="clothing", confidence=0.5)
                ]
            elif len(detected_boxes) == 1:
                b = detected_boxes[0].box
                if (b[2] - b[0]) * (b[3] - b[1]) >= 0.95:
                    add_warning(
                        "Vùng chọn hiện tại bao phủ gần như toàn bộ khung hình. "
                        "Nếu ảnh chụp nhiều lớp đồ hoặc nền phức tạp, bạn có thể chỉnh sửa lại vùng chọn trước khi lưu."
                    )

            total_boxes_count += len(detected_boxes)

            current_scene_kind = (
                detection_res.input_kind
                if detection_res is not None
                else (batch.input_kind if batch.input_kind not in (None, InputKind.UNKNOWN) else InputKind.UNKNOWN)
            )

            # For each candidate detected region, crop and extract attributes
            for detection_index, box_det in enumerate(detected_boxes):
                if check_cancelled_and_abort():
                    return session.get(IngestionBatch, batch_id) or batch

                cropped = crop_item_and_generate_thumbnail(image_bytes, box_det.box)
                item_candidate_id = new_uuid()

                # Store crop in wardrobe bucket
                crop_key = f"users/{user_id}/items/{item_candidate_id}/crop/v1.{cropped.crop_extension}"
                crop_manifests.append(
                    stage_object_upload(
                        session=session,
                        user_id=user_id,
                        bucket=wardrobe_bucket,
                        object_key=crop_key,
                    )
                )
                if check_cancelled_and_abort():
                    return session.get(IngestionBatch, batch_id) or batch
                storage.put_object(
                    user_id=user_id,
                    bucket=wardrobe_bucket,
                    object_key=crop_key,
                    data=cropped.crop_bytes,
                    content_type=cropped.crop_mime_type,
                )
                crop_objects_created.append((wardrobe_bucket, crop_key))

                # Store thumbnail in thumbnail bucket
                thumb_key = f"users/{user_id}/items/{item_candidate_id}/thumbnail/v1.{cropped.thumb_extension}"
                crop_manifests.append(
                    stage_object_upload(
                        session=session,
                        user_id=user_id,
                        bucket=thumbnail_bucket,
                        object_key=thumb_key,
                    )
                )
                if check_cancelled_and_abort():
                    return session.get(IngestionBatch, batch_id) or batch
                storage.put_object(
                    user_id=user_id,
                    bucket=thumbnail_bucket,
                    object_key=thumb_key,
                    data=cropped.thumb_bytes,
                    content_type=cropped.thumb_mime_type,
                )
                crop_objects_created.append((thumbnail_bucket, thumb_key))

                crop_asset_id = new_uuid()
                crop_media_asset = MediaAsset(
                    id=crop_asset_id,
                    user_id=user_id,
                    ingestion_batch_id=batch_id,
                    kind=MediaKind.CROP,
                    bucket=wardrobe_bucket,
                    object_key=crop_key,
                    mime_type=cropped.crop_mime_type,
                    size_bytes=cropped.crop_size_bytes,
                    width=cropped.crop_width,
                    height=cropped.crop_height,
                    sha256=cropped.crop_sha256,
                )
                pending_media.append(crop_media_asset)

                thumb_asset_id = new_uuid()
                thumb_media_asset = MediaAsset(
                    id=thumb_asset_id,
                    user_id=user_id,
                    ingestion_batch_id=batch_id,
                    kind=MediaKind.THUMBNAIL,
                    bucket=thumbnail_bucket,
                    object_key=thumb_key,
                    mime_type=cropped.thumb_mime_type,
                    size_bytes=cropped.thumb_size_bytes,
                    width=cropped.thumb_width,
                    height=cropped.thumb_height,
                    sha256=cropped.thumb_sha256,
                )
                pending_media.append(thumb_media_asset)

                # Prepare spatial context and queue crop for Phase 2 parallel extraction
                all_candidate_boxes = [d.box for d in detected_boxes]
                spatial_ctx = compute_spatial_context(
                    box=box_det.box,
                    scene_kind=current_scene_kind,
                    detected_label=box_det.label,
                    person_box=detection_res.person_box if detection_res is not None else None,
                    all_boxes=all_candidate_boxes,
                    source_dimensions=(asset.width, asset.height)
                    if asset.width and asset.height
                    else None,
                )
                raw_bbox = (
                    raw_detection_boxes[detection_index].box
                    if detection_index < len(raw_detection_boxes)
                    else None
                )
                prepared_tasks.append(
                    _PreparedCropTask(
                        global_index=len(prepared_tasks),
                        source_asset_id=asset.id,
                        box_det=box_det,
                        raw_bounding_box=raw_bbox,
                        crop_asset_id=crop_asset_id,
                        crop_bytes=cropped.crop_bytes,
                        spatial_ctx=spatial_ctx,
                    )
                )

        # Phase 2: Extract structured attributes in parallel across worker threads
        if check_cancelled_and_abort():
            return session.get(IngestionBatch, batch_id) or batch

        max_concurrency = max(1, int(getattr(settings, "ingestion_max_concurrency", 6)))
        if not prepared_tasks:
            extraction_results: list[VisionExtractionResult] = []
        elif len(prepared_tasks) == 1 or max_concurrency == 1:
            extraction_results = [
                _extract_single_crop_safe(vision_provider, batch_id, task)
                for task in prepared_tasks
            ]
        else:
            worker_count = min(len(prepared_tasks), max_concurrency)
            with ThreadPoolExecutor(
                max_workers=worker_count,
                thread_name_prefix="ingestion-vision",
            ) as executor:
                futures = [
                    executor.submit(_extract_single_crop_safe, vision_provider, batch_id, task)
                    for task in prepared_tasks
                ]
                extraction_results = [future.result() for future in futures]

        # Phase 3: Normalize attributes, accumulate warnings, and stage detections in deterministic order
        if check_cancelled_and_abort():
            return session.get(IngestionBatch, batch_id) or batch

        for task, extraction in zip(prepared_tasks, extraction_results, strict=True):
            # Normalize proposed fashion domain attributes
            norm_attrs = dict(extraction.attributes)
            try:
                c_val = int(norm_attrs.get("comfort_level", 3))
                norm_attrs["comfort_level"] = max(1, min(5, c_val))
            except (ValueError, TypeError):
                norm_attrs["comfort_level"] = 3

            try:
                s_val = int(norm_attrs.get("silhouette_level", 3))
                norm_attrs["silhouette_level"] = max(1, min(5, s_val))
            except (ValueError, TypeError):
                norm_attrs["silhouette_level"] = 3

            raw_len = str(norm_attrs.get("length", "hip")).strip().lower()
            norm_attrs["length"] = raw_len if raw_len in VALID_LENGTH_VALUES else "hip"

            if "functional_flags" in norm_attrs and isinstance(norm_attrs["functional_flags"], list):
                norm_attrs["functional_flags"] = normalize_functional_flags(norm_attrs["functional_flags"])[0]
            else:
                norm_attrs["functional_flags"] = []

            norm_conf = dict(extraction.field_confidence)
            for field_key in ("comfort_level", "silhouette_level", "length"):
                if field_key not in norm_conf:
                    norm_conf[field_key] = 0.50

            # Flag fields with confidence < 0.70
            low_conf_fields = [
                field for field, conf in norm_conf.items() if conf < 0.70
            ]
            if low_conf_fields:
                add_warning(f"Một số trường có độ tin cậy thấp (< 70%): {', '.join(low_conf_fields)}.")

            for warning in extraction.quality_warnings:
                add_warning(warning)

            detection_id = new_uuid()
            detection = IngestionDetection(
                id=detection_id,
                user_id=user_id,
                ingestion_batch_id=batch_id,
                crop_media_asset_id=task.crop_asset_id,
                source_media_asset_id=task.source_asset_id,
                bounding_box=task.box_det.box,
                raw_bounding_box=task.raw_bounding_box,
                proposed_attributes=norm_attrs,
                field_confidence=norm_conf,
                status=DetectionStatus.PROPOSED,
            )
            pending_detections.append(detection)

        # Final check before committing NEEDS_REVIEW
        if check_cancelled_and_abort():
            return session.get(IngestionBatch, batch_id) or batch

        # Resolve aggregate input_kind
        if batch.input_kind not in (None, InputKind.UNKNOWN):
            resolved_input_kind = batch.input_kind
        elif len(detected_kinds) == 1:
            resolved_input_kind = detected_kinds[0]
        else:
            if total_boxes_count == 1:
                resolved_input_kind = InputKind.SINGLE_ITEM
            elif total_boxes_count > 1:
                resolved_input_kind = InputKind.MULTI_ITEM
            else:
                resolved_input_kind = InputKind.CLUTTERED

        # Claim the final state under the SQLite writer lock. Cancellation
        # cannot win after this update, and a cancelled worker cannot revive it.
        claimed = session.execute(
            update(IngestionBatch)
            .where(
                IngestionBatch.id == batch_id,
                IngestionBatch.user_id == user_id,
                IngestionBatch.status == IngestionStatus.PROCESSING,
            )
            .values(
                status=IngestionStatus.NEEDS_REVIEW,
                input_kind=resolved_input_kind,
                quality_warnings=list(warnings_accumulator),
            )
        )
        if claimed.rowcount != 1:
            session.rollback()
            check_cancelled_and_abort()
            return session.get(IngestionBatch, batch_id) or batch
        session.add_all(pending_media)
        session.flush()
        session.add_all(pending_detections)
        for manifest in crop_manifests:
            session.delete(manifest)
        session.commit()
        session.refresh(batch)
        return batch

    except (ProviderError, Exception) as exc:
        session.rollback()
        # Compensating cleanup of transient crops
        for bucket, key in crop_objects_created:
            try:
                storage.delete_object(user_id=user_id, bucket=bucket, object_key=key)
            except Exception as cleanup_err:
                logger.error("Transient crop cleanup pending for %s: %s", key, cleanup_err)

        batch = session.get(IngestionBatch, batch_id)
        if batch and batch.status == IngestionStatus.PROCESSING:
            err_msg = str(getattr(exc, "message", exc))
            fail_warnings = list(batch.quality_warnings or [])
            fail_warnings.append(f"Xử lý ảnh thất bại: {err_msg}")
            claimed_failure = session.execute(
                update(IngestionBatch)
                .where(
                    IngestionBatch.id == batch_id,
                    IngestionBatch.user_id == user_id,
                    IngestionBatch.status == IngestionStatus.PROCESSING,
                )
                .values(status=IngestionStatus.FAILED, quality_warnings=fail_warnings)
            )
            if claimed_failure.rowcount != 1:
                session.rollback()
                return session.get(IngestionBatch, batch_id) or batch
            session.commit()
            session.refresh(batch)
            return batch
        return batch or IngestionBatch(id=batch_id, user_id=user_id)
        raise


def get_batch_review(
    *,
    session: Session,
    batch_id: str,
    user_id: str,
) -> IngestionBatchReviewResponseData:
    """Retrieve review details for an ingestion batch, ensuring user ownership isolation."""
    batch = session.get(IngestionBatch, batch_id)
    if batch is None:
        raise ItemNotFoundError("Không tìm thấy lượt tải lên này.")
    if batch.user_id != user_id:
        raise ForbiddenAssetError()

    originals = session.exec(
        select(MediaAsset).where(
            MediaAsset.ingestion_batch_id == batch_id,
            MediaAsset.kind == MediaKind.ORIGINAL,
            MediaAsset.user_id == user_id,
            MediaAsset.deleted_at.is_(None),
        ).order_by(MediaAsset.created_at, MediaAsset.id)
    ).all()
    original_media_url = f"/api/v1/media/{originals[0].id}" if len(originals) == 1 else None

    detections = session.exec(
        select(IngestionDetection).where(IngestionDetection.ingestion_batch_id == batch_id)
    ).all()

    detection_items: list[DetectionReviewItem] = []
    for det in detections:
        crop_url = f"/api/v1/media/{det.crop_media_asset_id}" if det.crop_media_asset_id else ""
        detection_items.append(
            DetectionReviewItem(
                detection_id=det.id,
                source_media_asset_id=det.source_media_asset_id,
                crop_url=crop_url,
                bounding_box=det.bounding_box,
                raw_bounding_box=det.raw_bounding_box,
                attributes=det.proposed_attributes,
                field_confidence=det.field_confidence,
            )
        )

    completed_batches = session.exec(select(func.count()).select_from(IngestionBatch).where(
        IngestionBatch.user_id == user_id,
        IngestionBatch.status == IngestionStatus.CONFIRMED,
        IngestionBatch.id != batch_id,
    )).one()
    return IngestionBatchReviewResponseData(
        batch_id=batch.id,
        input_kind=batch.input_kind.value,
        status=batch.status.value,
        detections=detection_items,
        quality_warnings=batch.quality_warnings,
        original_media_url=original_media_url,
        show_review_hint=completed_batches < 2 or (completed_batches - 2) % 12 == 11,
        source_images=[SourceImageReview(media_asset_id=a.id, media_url=f"/api/v1/media/{a.id}",
                                        width=a.width, height=a.height) for a in originals],
    )


def confirm_ingestion_batch(
    *,
    session: Session,
    batch_id: str,
    user_id: str,
    confirmations: list[DetectionConfirmationItem],
    idempotency_token: str | None = None,
) -> list[str]:
    """Idempotently confirm an ingestion batch.

    Creates WardrobeItem and ItemMedia records for accepted detections.
    If already confirmed, returns existing item IDs without duplicate creation.
    """
    batch = session.get(IngestionBatch, batch_id)
    if batch is None:
        raise ItemNotFoundError("Không tìm thấy lượt tải lên này.")
    if batch.user_id != user_id:
        raise ForbiddenAssetError()

    fingerprint = sha256(
        json.dumps(
            sorted(
                (item.model_dump(mode="json") for item in confirmations),
                key=lambda item: item["detection_id"],
            ),
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()

    def confirmed_item_ids(confirmed_batch: IngestionBatch) -> list[str]:
        if confirmed_batch.confirmation_fingerprint not in (None, fingerprint):
            raise AppException(
                message="Nội dung xác nhận không khớp với lần gửi trước.",
                status_code=409,
                code="IDEMPOTENCY_CONFLICT",
            )
        existing_items = session.exec(
            select(WardrobeItem).where(
                WardrobeItem.ingestion_batch_id == batch_id,
                WardrobeItem.user_id == user_id,
            )
        ).all()
        return [item.id for item in existing_items]

    # Idempotency: Return existing confirmed items only for the same payload.
    if batch.status == IngestionStatus.CONFIRMED:
        return confirmed_item_ids(batch)

    if batch.status != IngestionStatus.NEEDS_REVIEW:
        raise IngestionNotReadyError(
            message=f"Lượt tải lên ở trạng thái {batch.status.value}, không thể xác nhận.",
            status_code=409,
        )

    # Load all detections belonging to this batch and user
    detections = session.exec(
        select(IngestionDetection).where(
            IngestionDetection.ingestion_batch_id == batch_id,
            IngestionDetection.user_id == user_id,
        )
    ).all()
    detection_map = {d.id: d for d in detections}

    # Validate that every submitted detection ID belongs to this batch and user
    for conf in confirmations:
        if conf.detection_id not in detection_map:
            other_detection = session.get(IngestionDetection, conf.detection_id)
            if other_detection and other_detection.user_id != user_id:
                raise ForbiddenAssetError()
            raise ValidationError(
                message="Mã phát hiện không tồn tại hoặc không thuộc lượt tải lên này.",
                details={"detection_id": conf.detection_id},
            )

    # Invariant: All detections in this batch must be explicitly reviewed (accepted or rejected)
    missing_ids = set(detection_map.keys()) - {c.detection_id for c in confirmations}
    if missing_ids:
        raise ValidationError(
            message="Bạn phải xác nhận hoặc từ chối tất cả các món đồ đã phát hiện trước khi hoàn tất.",
            details={"missing_detection_ids": sorted(list(missing_ids))},
        )

    conf_map = {c.detection_id: c for c in confirmations}
    created_item_ids: list[str] = []

    try:
        claimed = session.execute(
            update(IngestionBatch)
            .where(
                IngestionBatch.id == batch_id,
                IngestionBatch.user_id == user_id,
                IngestionBatch.status == IngestionStatus.NEEDS_REVIEW,
                IngestionBatch.expires_at > utc_now(),
            )
            .execution_options(synchronize_session="fetch")
            .values(
                status=IngestionStatus.CONFIRMED,
                confirmation_token=idempotency_token,
                confirmation_fingerprint=fingerprint,
            )
        )
        if claimed.rowcount != 1:
            session.rollback()
            session.expire(batch)
            if batch.status == IngestionStatus.CONFIRMED:
                return confirmed_item_ids(batch)
            raise IngestionNotReadyError()

        for detection in detections:
            conf = conf_map.get(detection.id)
            if conf is None:
                # Omitted detection remains proposed until explicitly reviewed
                continue

            if not conf.accepted:
                detection.status = DetectionStatus.REJECTED
                session.add(detection)
                continue

            detection.status = DetectionStatus.ACCEPTED
            session.add(detection)

            # Merge user custom attributes if supplied
            attrs = dict(detection.proposed_attributes)
            if conf.custom_attributes:
                custom_dict = conf.custom_attributes.model_dump(
                    exclude_unset=True, exclude_none=True
                )
                attrs.update(custom_dict)

            # Align item_id with the object key storage path users/{user_id}/items/{item_id}/...
            item_id = new_uuid()
            crop_asset = (
                session.get(MediaAsset, detection.crop_media_asset_id)
                if detection.crop_media_asset_id
                else None
            )
            if crop_asset and crop_asset.object_key:
                parts = crop_asset.object_key.split("/")
                if len(parts) >= 4 and parts[2] == "items":
                    item_id = parts[3]

            category_raw = attrs.get("category")
            if not category_raw or str(category_raw).strip() in ("", "unknown", "none"):
                raise ValidationError(
                    message="Danh mục trang phục là bắt buộc và phải được chọn hợp lệ.",
                    details={"category": category_raw},
                )
            if isinstance(category_raw, WardrobeCategory):
                category_enum = category_raw
            else:
                try:
                    category_enum = WardrobeCategory(str(category_raw))
                except (ValueError, TypeError):
                    raise ValidationError(
                        message=f"Danh mục '{category_raw}' không hợp lệ. Vui lòng chọn một danh mục hợp lệ.",
                        details={"category": category_raw},
                    )

            sub_cat_raw = attrs.get("sub_category")
            if not sub_cat_raw or str(sub_cat_raw).strip().lower() in ("", "clothing", "garment", "apparel", "unknown", "none"):
                sub_category = category_enum.value
            else:
                norm_sub = str(sub_cat_raw).strip().lower()
                subtype_alias_map = {
                    "sneaker": "sneakers",
                    "loafer": "loafers",
                    "boot": "boots",
                    "sandal": "sandals",
                    "slide": "slides",
                    "jean": "jeans",
                    "pant": "trousers",
                    "pants": "trousers",
                    "skirt": "skirt",
                    "skirts": "skirt",
                    "oxford_shoes": "oxford",
                    "oxfords": "oxford",
                }
                sub_category = subtype_alias_map.get(norm_sub, str(sub_cat_raw).strip())

            formality_raw = attrs.get("formality_level", 3)
            try:
                formality_level = int(formality_raw)
                if not (1 <= formality_level <= 5):
                    raise ValueError()
            except (ValueError, TypeError):
                raise ValidationError(
                    message="Độ trang trọng (formality_level) phải từ 1 đến 5.",
                    details={"formality_level": formality_raw},
                )

            comfort_raw = attrs.get("comfort_level", 3)
            try:
                comfort_level = int(comfort_raw)
                if not (1 <= comfort_level <= 5):
                    raise ValueError()
            except (ValueError, TypeError):
                raise ValidationError(
                    message="Độ thoải mái (comfort_level) phải từ 1 đến 5.",
                    details={"comfort_level": comfort_raw},
                )

            silhouette_raw = attrs.get("silhouette_level", 3)
            try:
                silhouette_level = int(silhouette_raw)
                if not (1 <= silhouette_level <= 5):
                    raise ValueError()
            except (ValueError, TypeError):
                raise ValidationError(
                    message="Dáng tổng thể (silhouette_level) phải từ 1 đến 5.",
                    details={"silhouette_level": silhouette_raw},
                )

            raw_len = attrs.get("length")
            if raw_len:
                norm_len = str(raw_len).strip().lower()
                if norm_len not in VALID_LENGTH_VALUES:
                    allowed = ", ".join(sorted(VALID_LENGTH_VALUES))
                    raise ValidationError(
                        message=f"Độ dài (length) phải thuộc một trong các giá trị: {allowed}.",
                        details={"length": raw_len},
                    )
                length_val = norm_len
            else:
                length_val = default_length(category_enum.value, sub_category)
            # Bottoms/dresses only distinguish short vs. full length.
            if category_enum.value in FULL_LENGTH_CATEGORIES and length_val not in FULL_LENGTH_VALUES:
                length_val = default_length(category_enum.value, sub_category)

            wardrobe_item = WardrobeItem(
                id=item_id,
                user_id=user_id,
                ingestion_batch_id=batch_id,
                ingestion_detection_id=detection.id,
                category=category_enum,
                sub_category=sub_category,
                primary_color=str(attrs.get("primary_color") or "unknown"),
                secondary_color=attrs.get("secondary_color"),
                pattern=str(attrs.get("pattern") or "unknown"),
                material=str(attrs.get("material") or "unknown"),
                style=str(attrs.get("style") or "casual"),
                fit=str(attrs.get("fit") or "regular"),
                formality_level=formality_level,
                comfort_level=comfort_level,
                silhouette_level=silhouette_level,
                length=length_val,
                season=list(attrs.get("season", [])),
                weather_suitability=list(attrs.get("weather_suitability", [])),
                functional_flags=normalize_functional_flags(attrs.get("functional_flags", []))[0],
                free_text_tags=list(attrs.get("free_text_tags", [])),
                field_confidence=detection.field_confidence,
                is_active=True,
                is_user_confirmed=True,
                times_worn=0,
            )
            session.add(wardrobe_item)
            session.flush()
            refresh_retrieval_document(session, wardrobe_item)
            created_item_ids.append(item_id)

            # Link Primary ItemMedia (Crop)
            if detection.crop_media_asset_id:
                item_media_primary = ItemMedia(
                    wardrobe_item_id=item_id,
                    media_asset_id=detection.crop_media_asset_id,
                    user_id=user_id,
                    role=ItemMediaRole.PRIMARY,
                )
                session.add(item_media_primary)

            # Link Thumbnail ItemMedia
            thumb_asset = session.exec(
                select(MediaAsset).where(
                    MediaAsset.ingestion_batch_id == batch_id,
                    MediaAsset.kind == MediaKind.THUMBNAIL,
                    MediaAsset.object_key.like(f"%items/{item_id}/thumbnail/%"),
                )
            ).first()
            if thumb_asset:
                item_media_thumb = ItemMedia(
                    wardrobe_item_id=item_id,
                    media_asset_id=thumb_asset.id,
                    user_id=user_id,
                    role=ItemMediaRole.THUMBNAIL,
                )
                session.add(item_media_thumb)

        session.commit()
    except IntegrityError:
        session.rollback()
        # Concurrency race: If another request just confirmed this batch, return existing items idempotently
        refreshed_batch = session.get(IngestionBatch, batch_id)
        if refreshed_batch and refreshed_batch.status == IngestionStatus.CONFIRMED:
            return confirmed_item_ids(refreshed_batch)
        raise
    except Exception:
        session.rollback()
        raise

    return created_item_ids


def update_detection_crop(
    *, session: Session, storage: ObjectStorage, user_id: str, batch_id: str,
    detection_id: str, bounding_box: tuple[float, float, float, float],
) -> IngestionBatchReviewResponseData:
    """Replace a review crop while serializing with confirmation and cleanup."""
    batch = session.get(IngestionBatch, batch_id)
    detection = session.get(IngestionDetection, detection_id)
    if batch is None or batch.user_id != user_id or detection is None:
        raise ItemNotFoundError()
    if detection.user_id != user_id or detection.ingestion_batch_id != batch_id:
        raise ItemNotFoundError()
    source = session.get(MediaAsset, detection.source_media_asset_id) if detection.source_media_asset_id else None
    if (source is None or source.user_id != user_id or source.ingestion_batch_id != batch_id
            or source.kind != MediaKind.ORIGINAL or source.deleted_at is not None):
        raise ValidationError(details={"reason": "source_image_unavailable"})
    if batch.status != IngestionStatus.NEEDS_REVIEW:
        raise IngestionNotReadyError()
    original = storage.get_object(user_id=user_id, bucket=source.bucket, object_key=source.object_key)
    try:
        cropped = crop_item_and_generate_thumbnail(original, bounding_box)
    except ValueError as error:
        raise ValidationError(details={"reason": "invalid_crop"}) from error
    settings = get_settings()
    candidate_id = new_uuid()
    outputs = [
        (MediaKind.CROP, settings.minio_bucket_wardrobe,
         f"users/{user_id}/items/{candidate_id}/crop/v1.png", cropped.crop_bytes,
         cropped.crop_mime_type, cropped.crop_width, cropped.crop_height, cropped.crop_sha256),
        (MediaKind.THUMBNAIL, settings.minio_bucket_thumbnails,
         f"users/{user_id}/items/{candidate_id}/thumbnail/v1.webp", cropped.thumb_bytes,
         cropped.thumb_mime_type, cropped.thumb_width, cropped.thumb_height, cropped.thumb_sha256),
    ]
    manifests = [stage_object_upload(session=session, user_id=user_id, bucket=bucket, object_key=key)
                 for _, bucket, key, *_ in outputs]
    try:
        claimed = session.execute(update(IngestionBatch).where(
            IngestionBatch.id == batch_id, IngestionBatch.user_id == user_id,
            IngestionBatch.status == IngestionStatus.NEEDS_REVIEW,
            IngestionBatch.expires_at > utc_now(),
        ).values(status=IngestionStatus.NEEDS_REVIEW).execution_options(synchronize_session="fetch"))
        if claimed.rowcount != 1:
            raise IngestionNotReadyError()
        session.refresh(detection)
        assets: list[MediaAsset] = []
        for kind, bucket, key, data, mime, width, height, digest in outputs:
            storage.put_object(user_id=user_id, bucket=bucket, object_key=key,
                               data=data, content_type=mime)
            media = MediaAsset(user_id=user_id, ingestion_batch_id=batch_id, kind=kind,
                               bucket=bucket, object_key=key, mime_type=mime, size_bytes=len(data),
                               width=width, height=height, sha256=digest)
            session.add(media)
            assets.append(media)
        session.flush()
        detection.crop_media_asset_id = assets[0].id
        detection.bounding_box = bounding_box
        # Attributes are retained for explicit user review, not silently re-inferred.
        detection.field_confidence = {key: min(value, 0.69)
                                      for key, value in detection.field_confidence.items()}
        detection.updated_at = utc_now()
        session.add(detection)
        for manifest in manifests:
            session.delete(manifest)
        session.commit()
    except Exception:
        session.rollback()
        # Committed manifests ensure failed uploads converge through cleanup.
        raise
    return get_batch_review(session=session, batch_id=batch_id, user_id=user_id)


INTERRUPTED_WARNING = "Quá trình xử lý bị gián đoạn khi hệ thống khởi động lại. Vui lòng tải ảnh lên lại."


def fail_interrupted_batches(session: Session) -> int:
    """Mark batches left ``processing`` by a restart as ``failed``; return how many.

    Ingestion runs as an in-process background task and the API runs one process,
    so at startup no batch can still be processing. Their originals expire with the
    batch and are removed by the cleanup scheduler.
    """
    stuck = session.exec(
        select(IngestionBatch).where(IngestionBatch.status == IngestionStatus.PROCESSING)
    ).all()
    for batch in stuck:
        batch.status = IngestionStatus.FAILED
        batch.quality_warnings = [*(batch.quality_warnings or []), INTERRUPTED_WARNING]
        session.add(batch)
    session.commit()
    return len(stuck)
