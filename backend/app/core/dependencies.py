from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from functools import lru_cache
from typing import Annotated, Any

from fastapi import Depends, Header, Request
from pydantic import SecretStr
from sqlmodel import Session

from app.core.config import (
    REPOSITORY_ROOT,
    Settings,
    get_settings,
    validate_context_provider_configuration,
    validate_detector_configuration,
    validate_image_provider_configuration,
    validate_vision_provider_configuration,
    validate_weather_provider_configuration,
)
from app.core.database import get_engine
from app.repositories.object_storage import (
    LocalObjectStorage,
    MinioObjectStorage,
    ObjectStorage,
    StorageBuckets,
)
from app.schemas.common import AuthenticationRequiredError, ValidationError
from app.services.providers import DetectorProtocol, ImageProviderProtocol, VisionProviderProtocol
from app.services.providers import ContextLLMProviderProtocol, WeatherProviderProtocol, TryOnProviderProtocol


def get_db_session() -> Iterator[Session]:
    """Yield a database session within an automatic transaction boundary."""
    with Session(get_engine()) as session:
        yield session


@lru_cache
def get_object_storage() -> ObjectStorage:
    """Return the configured process-wide ObjectStorage adapter."""
    settings = get_settings()
    buckets = StorageBuckets.from_settings(settings)

    if settings.object_storage_backend == "local":
        storage_root = REPOSITORY_ROOT / "data" / "storage"
        return LocalObjectStorage(root=storage_root, buckets=buckets)

    return MinioObjectStorage.from_settings(settings)


def get_current_user_id(
    request: Request,
    session: Annotated[Session, Depends(get_db_session)],
    x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
) -> str:
    """Return the caller's user id.

    In ``session`` mode the id comes only from a valid sign-in cookie and X-User-Id is
    ignored. In ``header`` mode (local development and the offline tests) the header is
    trusted after UUID validation.
    """
    settings = get_settings()
    if settings.auth_mode == "session":
        from app.services.auth_service import resolve_session

        token = request.cookies.get(settings.session_cookie_name)
        user_id = resolve_session(session, token=token, now=datetime.now(timezone.utc)) if token else None
        if user_id is None:
            raise AuthenticationRequiredError()
        return user_id

    if not x_user_id or not x_user_id.strip():
        raise ValidationError(
            message="Dữ liệu không hợp lệ. Vui lòng kiểm tra lại.",
            details={"field": "X-User-Id", "reason": "missing_or_empty"},
        )
    trimmed = x_user_id.strip()
    try:
        parsed = uuid.UUID(trimmed)
    except Exception:
        raise ValidationError(
            message="Dữ liệu không hợp lệ. Vui lòng kiểm tra lại.",
            details={"field": "X-User-Id", "reason": "must_be_valid_uuid"},
        )
    return str(parsed)


def validate_client_session_id_header(
    x_client_session_id: Annotated[str | None, Header(alias="X-Client-Session-Id")] = None,
) -> str | None:
    """Extract and validate optional X-Client-Session-Id header as UUID v4."""
    if x_client_session_id is None:
        return None
    trimmed = x_client_session_id.strip()
    if not trimmed:
        return None
    try:
        parsed = uuid.UUID(trimmed)
        if parsed.version != 4:
            raise ValueError
    except Exception:
        raise ValidationError(
            message="Dữ liệu không hợp lệ. Vui lòng kiểm tra lại.",
            details={"field": "X-Client-Session-Id", "reason": "must_be_valid_uuid_v4"},
        )
    return str(parsed)


def reconcile_client_session_id(
    header_session_id: str | None,
    body_session_id: str | None,
) -> str | None:
    """Reconcile session identifier between X-Client-Session-Id header and request body.

    Enforces contract invariant:
    - If both header and body session IDs are present, they MUST match.
    - Discrepancy raises HTTP 422 ValidationError.
    """
    if header_session_id and body_session_id:
        if header_session_id != body_session_id:
            raise ValidationError(
                message="Dữ liệu không hợp lệ. Vui lòng kiểm tra lại.",
                details={
                    "field": "client_session_id",
                    "reason": "header_and_body_mismatch",
                    "header": header_session_id,
                    "body": body_session_id,
                },
            )
        return header_session_id
    return header_session_id or body_session_id



_key_pool_instance: Any = None
_key_pool_signature: tuple[tuple[str, ...], float] | None = None


def get_gemini_key_pool(settings: Settings | None = None) -> Any:
    """Return process-wide singleton GeminiKeyPool instance matching configured keys."""
    global _key_pool_instance, _key_pool_signature
    if settings is None:
        settings = get_settings()

    from app.services.gemini_key_pool import GeminiKeyPool

    active_keys = settings.get_gemini_api_keys() or [SecretStr("placeholder-key")]
    keys_tuple = tuple(k.get_secret_value() for k in active_keys)
    cooldown = float(settings.gemini_key_cooldown_seconds)
    current_sig = (keys_tuple, cooldown)

    if _key_pool_instance is None or _key_pool_signature != current_sig:
        _key_pool_instance = GeminiKeyPool(
            api_keys=list(active_keys),
            cooldown_seconds=cooldown,
        )
        _key_pool_signature = current_sig

    return _key_pool_instance


logger = logging.getLogger(__name__)

_yolo_world_detector_instance: DetectorProtocol | None = None
_yolo_world_detector_signature: tuple[str, float, float] | None = None


def get_yolo_world_detector(settings: Settings | None = None) -> DetectorProtocol:
    """Return process-wide cached YoloWorldDetector instance matching current configuration."""
    global _yolo_world_detector_instance, _yolo_world_detector_signature
    if settings is None:
        settings = get_settings()

    current_sig = (
        settings.yolo_world_model_path,
        float(settings.yolo_world_confidence_threshold),
        float(settings.yolo_world_iou_threshold),
    )

    if _yolo_world_detector_instance is None or _yolo_world_detector_signature != current_sig:
        from app.services.yolo_world_detector import YoloWorldDetector, resolve_yolo_model_path

        resolved_path = resolve_yolo_model_path(settings.yolo_world_model_path)
        _yolo_world_detector_instance = YoloWorldDetector(
            model_path=str(resolved_path),
            confidence_threshold=settings.yolo_world_confidence_threshold,
            iou_threshold=settings.yolo_world_iou_threshold,
        )
        _yolo_world_detector_signature = current_sig

    return _yolo_world_detector_instance


def get_detector() -> DetectorProtocol:
    """Honor explicit detector selection; auto follows the Vision provider for compatibility."""
    settings = get_settings()
    backend = settings.vision_provider if settings.detector_backend == "auto" else settings.detector_backend

    if backend == "fake":
        from app.services.fakes.vision_fakes import FakeDetector

        return FakeDetector(mode="multi_item")

    if backend == "yolo_world":
        validate_detector_configuration(settings)
        from app.services.yolo_world_detector import resolve_yolo_model_path

        model_file = resolve_yolo_model_path(settings.yolo_world_model_path)
        if not model_file.is_file():
            if settings.get_gemini_api_keys():
                logger.warning(
                    "YOLO-World model '%s' not found on disk. Falling back to GeminiDetector.",
                    settings.yolo_world_model_path,
                )
                from app.services.gemini_provider import GeminiDetector

                key_pool = get_gemini_key_pool(settings)
                return GeminiDetector(
                    api_key=key_pool.keys[0],
                    model=settings.get_detector_model(),
                    timeout_seconds=float(settings.vision_timeout_seconds),
                    key_pool=key_pool,
                )
        return get_yolo_world_detector(settings)

    if backend == "gemini":
        if settings.detector_backend == "auto":
            validate_vision_provider_configuration(settings)
        validate_detector_configuration(settings)

        from app.services.gemini_provider import GeminiDetector

        key_pool = get_gemini_key_pool(settings)
        gemini_detector = GeminiDetector(
            api_key=key_pool.keys[0],
            model=settings.get_detector_model(),
            timeout_seconds=float(settings.vision_timeout_seconds),
            key_pool=key_pool,
        )
        return _with_detector_fallback(settings, gemini_detector)

    raise ValueError(f"Unsupported detector_backend: '{settings.detector_backend}'")


def _with_detector_fallback(settings: Settings, gemini_detector: DetectorProtocol) -> DetectorProtocol:
    """Wrap the Gemini detector with a lazily loaded YOLO-World fallback when configured."""
    if settings.detector_fallback_backend != "yolo_world":
        return gemini_detector
    if not settings.yolo_world_model_path.strip():
        logger.warning("DETECTOR_FALLBACK_BACKEND=yolo_world but YOLO_WORLD_MODEL_PATH is empty; no fallback.")
        return gemini_detector

    from app.services.fallback_detector import FallbackDetector
    from app.services.yolo_world_detector import resolve_yolo_model_path

    if not resolve_yolo_model_path(settings.yolo_world_model_path).is_file():
        logger.warning(
            "DETECTOR_FALLBACK_BACKEND=yolo_world but model '%s' is not on disk; no fallback.",
            settings.yolo_world_model_path,
        )
        return gemini_detector
    return FallbackDetector(
        gemini_detector,
        lambda: get_yolo_world_detector(settings),
        primary_name="gemini",
        secondary_name="yolo_world",
    )


def get_vision_provider() -> VisionProviderProtocol:
    """Return the vision attribute extraction provider instance based on configured VISION_PROVIDER."""
    settings = get_settings()

    if settings.vision_provider == "fake":
        from app.services.fakes.vision_fakes import FakeVisionProvider

        return FakeVisionProvider(scenario="golden_polo")

    if settings.vision_provider == "gemini":
        validate_vision_provider_configuration(settings)

        from app.services.gemini_provider import GeminiVisionProvider

        key_pool = get_gemini_key_pool(settings)
        fallback_model = (
            settings.vision_fallback_model.strip()
            if settings.vision_fallback_model and settings.vision_fallback_model.strip()
            else None
        )
        return GeminiVisionProvider(
            api_key=key_pool.keys[0],
            model=settings.get_vision_model(),
            timeout_seconds=float(settings.vision_timeout_seconds),
            key_pool=key_pool,
            fallback_model=fallback_model,
        )

    raise ValueError(f"Unsupported vision_provider: '{settings.vision_provider}'")


def get_utc_clock() -> Callable[[], datetime]:
    """Return a callable that produces the current timezone-aware UTC datetime."""
    return lambda: datetime.now(timezone.utc)


def get_context_llm_provider() -> ContextLLMProviderProtocol | None:
    """Return the configured context provider; offline MVP uses parser fallback."""
    settings = get_settings()
    if settings.context_provider == "fallback":
        return None
    if settings.context_provider == "fake":
        from app.services.fakes.context_fakes import FakeLLMProvider

        return FakeLLMProvider()
    validate_context_provider_configuration(settings)
    from app.services.context_providers import GeminiContextProvider

    key_pool = get_gemini_key_pool(settings)
    return GeminiContextProvider(
        api_key=key_pool.keys[0],
        model=settings.llm_model,
        timeout_seconds=float(settings.context_timeout_seconds),
        key_pool=key_pool,
        # One attempt per call inside a chat request: a slow or rate-limited provider falls
        # back to the rule parser within CONTEXT_TIMEOUT_SECONDS instead of retrying and
        # sleeping. The key pool still rotates keys across requests. Benchmark runs build
        # their own provider with retries (backend/tests/evaluation/benchmark/runner.py).
        max_retries=0,
    )


def get_weather_provider() -> WeatherProviderProtocol | None:
    """Return the configured weather provider; offline MVP keeps deterministic defaults."""
    settings = get_settings()
    if settings.weather_provider == "disabled":
        return None
    if settings.weather_provider == "openmeteo":
        from app.services.weather_providers import OpenMeteoProvider
        return OpenMeteoProvider(timeout_seconds=float(settings.weather_timeout_seconds))
    if settings.weather_provider == "fake":
        from app.services.fakes.context_fakes import FakeWeatherProvider

        return FakeWeatherProvider()
    validate_weather_provider_configuration(settings)
    from app.services.context_providers import OpenWeatherProvider

    return OpenWeatherProvider(
        api_key=settings.weather_api_key,
        timeout_seconds=float(settings.weather_timeout_seconds),
    )


def get_image_provider() -> ImageProviderProtocol | None:
    """Return the optional illustrative-lookbook image provider."""
    settings = get_settings()
    if settings.image_provider == "disabled":
        return None

    validate_image_provider_configuration(settings)
    if settings.image_provider == "fake":
        from app.services.fakes.image_fakes import FakeImageProvider

        return FakeImageProvider(model=settings.image_model or "")
    if settings.image_provider == "gemini":
        from app.services.gemini_image_provider import GeminiImageProvider

        return GeminiImageProvider(
            api_key=settings.gemini_api_key or settings.get_primary_gemini_api_key(),
            model=settings.image_model or "",
            timeout_seconds=float(settings.image_timeout_seconds),
        )

    raise ValueError(f"Unsupported image_provider: '{settings.image_provider}'")


def get_tryon_provider() -> TryOnProviderProtocol | None:
    """Return the configured virtual try-on provider."""
    settings = get_settings()
    if settings.tryon_provider == "disabled":
        return None
    if settings.tryon_provider == "fake":
        from app.services.fakes.tryon_fakes import FakeTryOnProvider

        return FakeTryOnProvider()
    if settings.tryon_provider == "fashn":
        from app.services.fashn_tryon_provider import FashnTryOnProvider

        hf_token_val = settings.hf_token.get_secret_value() if settings.hf_token else None
        return FashnTryOnProvider(
            space_name=settings.fashn_tryon_space,
            hf_token=hf_token_val,
            timeout_seconds=int(settings.tryon_timeout_seconds),
        )

    if settings.tryon_provider == "flux":
        from app.services.flux_vto_provider import FluxVtoTryOnProvider

        fal_key = settings.fal_key.get_secret_value() if settings.fal_key else ""
        if not fal_key.strip():
            raise ValueError("FAL_KEY is required when TRYON_PROVIDER=flux.")
        return FluxVtoTryOnProvider(
            api_key=fal_key,
            model=settings.flux_vto_model,
            timeout_seconds=float(settings.tryon_timeout_seconds),
        )

    raise ValueError(f"Unsupported tryon_provider: '{settings.tryon_provider}'")


StylistRunner = Callable[..., Any]


def get_stylist_runner() -> StylistRunner:
    """Return the runner callable for stylist recommendations."""
    from app.agents.stylist_graph import execute_stylist_recommendation

    return execute_stylist_recommendation


def get_feedback_cadence_service(
    clock: Callable[[], datetime] = Depends(get_utc_clock),
) -> Any:
    """Return configured FeedbackCadenceService with injected UTC clock."""
    from app.services.feedback_cadence_service import FeedbackCadenceService

    return FeedbackCadenceService(clock=clock)


@lru_cache
def get_login_rate_limiter() -> Any:
    """Return the process-wide failed sign-in counter."""
    from app.services.auth_service import LoginRateLimiter

    settings = get_settings()
    return LoginRateLimiter(
        max_per_email=settings.login_max_failures_per_email,
        max_per_client=settings.login_max_failures_per_client,
        window_seconds=settings.login_failure_window_seconds,
    )


def require_session_in_session_mode(
    request: Request,
    session: Annotated[Session, Depends(get_db_session)],
) -> None:
    """Guard routes that carry no per-user data (preset images, operational metrics).

    In ``session`` mode they need a valid sign-in like every other route; in ``header``
    mode they stay open so that plain <img> requests keep working during development.
    """
    if get_settings().auth_mode == "session":
        get_current_user_id(request, session)


@lru_cache
def get_mailer() -> Any:
    """Return the process-wide mailer for the configured EMAIL_BACKEND."""
    from app.services.mailer import build_mailer

    return build_mailer(get_settings())


@lru_cache
def get_email_rate_limiter() -> Any:
    """Return the process-wide limit on verification and reset emails per address."""
    from app.services.account_service import EmailRateLimiter

    return EmailRateLimiter(limit=get_settings().account_emails_per_hour)
