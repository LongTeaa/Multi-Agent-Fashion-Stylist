import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.api.v1.router import api_router
from app.core.config import (
    get_settings,
    validate_auth_configuration,
    validate_context_provider_configuration,
    validate_detector_configuration,
    validate_weather_provider_configuration,
    warn_if_detector_model_missing,
    validate_image_provider_configuration,
    validate_vision_provider_configuration,
)
from app.core.database import get_engine, validate_database_schema_revision
from app.repositories.object_storage import ObjectNotFoundError, ObjectStorageError
from app.schemas.common import AppException, CrossSiteRequestError

from app.services.cleanup_scheduler import start_cleanup_scheduler, stop_cleanup_scheduler
from app.services.ingestion_service import fail_interrupted_batches
from sqlmodel import Session

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Validate provider configuration, database schema, and manage operational background tasks."""
    settings = get_settings()
    validate_auth_configuration(settings)
    validate_vision_provider_configuration(settings)
    validate_image_provider_configuration(settings)
    # Fail at startup rather than on the first request that needs the provider.
    validate_detector_configuration(settings)
    validate_context_provider_configuration(settings)
    validate_weather_provider_configuration(settings)
    warn_if_detector_model_missing(settings)
    validate_database_schema_revision(get_engine())
    with Session(get_engine()) as session:
        interrupted = fail_interrupted_batches(session)
    if interrupted:
        logger.warning("Marked %d ingestion batch(es) interrupted by the restart as failed.", interrupted)

    if settings.cleanup_scheduler_enabled:
        start_cleanup_scheduler(interval_seconds=settings.cleanup_interval_seconds)

    try:
        yield
    finally:
        if settings.cleanup_scheduler_enabled:
            await stop_cleanup_scheduler()


app = FastAPI(
    title="Multi-Agent Fashion Stylist API",
    version="0.1.0",
    lifespan=lifespan,
)

settings = get_settings()
cors_origins = list(settings.cors_origins)
frontend_url_str = str(settings.frontend_url).rstrip("/")
if frontend_url_str and frontend_url_str not in cors_origins:
    cors_origins.append(frontend_url_str)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9-]{8,64}")


def request_id_for(request: Request) -> str:
    """Correlation id of this request: a well-formed X-Request-Id, else a new UUID.

    Other values are replaced so a client cannot inject text into the logs.
    """
    existing = getattr(request.state, "request_id", None)
    if isinstance(existing, str):
        return existing
    supplied = request.headers.get("x-request-id", "")
    request_id = supplied if _REQUEST_ID_PATTERN.fullmatch(supplied) else str(uuid4())
    request.state.request_id = request_id
    return request_id


def _request_origin(request: Request) -> str | None:
    origin = request.headers.get("origin")
    if origin:
        return origin.rstrip("/")
    referer = request.headers.get("referer")
    if referer:
        parts = urlsplit(referer)
        if parts.scheme and parts.netloc:
            return f"{parts.scheme}://{parts.netloc}"
    return None


@app.middleware("http")
async def attach_request_id(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request_id = request_id_for(request)
    response = await call_next(request)
    response.headers["X-Request-Id"] = request_id
    return response


@app.middleware("http")
async def reject_cross_site_writes(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """In session mode, state-changing API requests must come from an allowed origin.

    The session cookie is SameSite=Lax; this check also covers same-site attackers and
    browsers without SameSite support. Requests without Origin or Referer are refused.
    """
    current = get_settings()
    if (
        current.auth_mode == "session"
        and request.method not in _SAFE_METHODS
        and request.url.path.startswith("/api/")
    ):
        allowed = {origin.rstrip("/") for origin in current.cors_origins}
        allowed.add(str(current.frontend_url).rstrip("/"))
        if _request_origin(request) not in allowed:
            error = CrossSiteRequestError()
            return JSONResponse(
                status_code=error.status_code,
                content={
                    "success": False,
                    "error": {"code": error.code, "message": error.message, "details": None},
                },
            )
    return await call_next(request)


@app.exception_handler(AppException)
async def handle_app_exception(request: Request, exc: AppException) -> JSONResponse:
    details = exc.details
    if exc.status_code >= 500:
        # Server-side failures never expose internal state (graph errors, identifiers,
        # provider messages). The client gets a correlation id; the log keeps the rest.
        request_id = request_id_for(request)
        logger.error(
            "%s %s [request_id=%s] on %s %s: %s",
            exc.status_code,
            exc.code,
            request_id,
            request.method,
            request.url.path,
            exc.details,
        )
        details = {"request_id": request_id}
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "error": {
                "code": exc.code,
                "message": exc.message,
                "details": details,
            },
        },
    )


@app.exception_handler(RequestValidationError)
async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "success": False,
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "Dữ liệu không hợp lệ. Vui lòng kiểm tra lại.",
                "details": jsonable_encoder(
                    exc.errors(), custom_encoder={ValueError: str}
                ),
            },
        },
    )


@app.exception_handler(ObjectNotFoundError)
async def handle_object_not_found(_: Request, exc: ObjectNotFoundError) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={
            "success": False,
            "error": {
                "code": "OBJECT_NOT_FOUND",
                "message": "Không tìm thấy tệp phương tiện yêu cầu trên hệ thống lưu trữ.",
                "details": None,
            },
        },
    )


@app.exception_handler(ObjectStorageError)
async def handle_object_storage_error(_: Request, exc: ObjectStorageError) -> JSONResponse:
    logger.error("Object storage error: %s", exc)
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "success": False,
            "error": {
                "code": "STORAGE_ERROR",
                "message": "Hệ thống lưu trữ tệp tạm thời gặp sự cố. Vui lòng thử lại sau.",
                "details": None,
            },
        },
    )


@app.exception_handler(IntegrityError)
async def handle_integrity_error(_: Request, exc: IntegrityError) -> JSONResponse:
    logger.warning("Database integrity conflict: %s", exc)
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "success": False,
            "error": {
                "code": "DATA_CONFLICT",
                "message": "Dữ liệu bị xung đột hoặc đã tồn tại trên hệ thống.",
                "details": None,
            },
        },
    )


@app.exception_handler(SQLAlchemyError)
async def handle_database_error(_: Request, exc: SQLAlchemyError) -> JSONResponse:
    logger.error("Database error: %s", exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "success": False,
            "error": {
                "code": "DATABASE_ERROR",
                "message": "Đã xảy ra lỗi cơ sở dữ liệu. Vui lòng thử lại sau.",
                "details": None,
            },
        },
    )


@app.exception_handler(Exception)
async def handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
    request_id = request_id_for(request)
    logger.exception(
        "Unhandled exception [request_id=%s] on %s %s: %s",
        request_id,
        request.method,
        request.url.path,
        exc,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "success": False,
            "error": {
                "code": "INTERNAL_SERVER_ERROR",
                "message": "Đã xảy ra lỗi hệ thống không mong muốn. Vui lòng thử lại sau.",
                "details": {"request_id": request_id},
            },
        },
    )


app.include_router(api_router)


@app.get("/health", tags=["system"])
def health_check() -> dict[str, str]:
    """Report whether the API process is ready to accept requests."""

    return {"status": "ok"}
