from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import AnyHttpUrl, Field, PositiveInt, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=REPOSITORY_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    database_url: str = "sqlite:///./data/fashion_stylist.db"
    frontend_url: AnyHttpUrl = AnyHttpUrl("http://localhost:3000")
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:3001",
        ]
    )
    cleanup_scheduler_enabled: bool = True
    cleanup_interval_seconds: PositiveInt = 3600

    # Identity. "header" trusts X-User-Id and exists for local development and the
    # offline test suite; "session" requires a sign-in cookie. Production refuses "header".
    app_env: Literal["development", "production"] = "development"
    auth_mode: Literal["header", "session"] = "header"
    session_cookie_name: str = "stylist_session"
    session_cookie_secure: bool = True
    session_ttl_hours: PositiveInt = 336
    login_max_failures_per_email: PositiveInt = 5
    login_max_failures_per_client: PositiveInt = 20
    login_failure_window_seconds: PositiveInt = 900

    # Account lifecycle. "invite" requires an invite code to register; "open" does not.
    registration_mode: Literal["invite", "open"] = "invite"
    email_verification_required: bool = True
    verification_token_hours: PositiveInt = 24
    reset_token_minutes: PositiveInt = 60
    account_emails_per_hour: PositiveInt = 3
    # "console" writes emails to the log (development only), "fake" keeps them in memory
    # for tests, "smtp" sends them; production requires "smtp".
    email_backend: Literal["console", "fake", "smtp"] = "console"
    email_from: str = "Fashion Stylist <no-reply@localhost>"
    smtp_host: str | None = None
    smtp_port: PositiveInt = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    smtp_timeout_seconds: PositiveInt = 15

    # Daily allowances for work that calls paid providers. 0 means unlimited, the
    # development default; .env.production.example carries the pilot values.
    quota_timezone: str = "Asia/Ho_Chi_Minh"
    quota_chat_per_user: int = Field(default=0, ge=0)
    quota_ingestion_images_per_user: int = Field(default=0, ge=0)
    quota_tryon_per_user: int = Field(default=0, ge=0)
    quota_chat_global: int = Field(default=0, ge=0)
    quota_ingestion_images_global: int = Field(default=0, ge=0)
    quota_tryon_global: int = Field(default=0, ge=0)

    vision_provider: Literal["fake", "gemini"] = "fake"
    vision_timeout_seconds: PositiveInt = 30
    ingestion_max_concurrency: int = Field(
        default=6,
        ge=1,
        le=16,
        description="Maximum concurrent Gemini Vision attribute extraction requests per ingestion batch.",
    )
    detector_backend: Literal["auto", "fake", "gemini", "yolo_world"] = "auto"
    # Used only when the effective detector is Gemini and it raises.
    detector_fallback_backend: Literal["none", "yolo_world"] = "none"
    yolo_world_model_path: str = "models/yolov8s-worldv2.onnx"
    yolo_world_confidence_threshold: float = 0.25
    yolo_world_iou_threshold: float = 0.45
    context_provider: Literal["fallback", "fake", "gemini"] = "fallback"
    context_timeout_seconds: PositiveInt = 15
    enable_llm_explanations: bool = False
    weather_provider: Literal["disabled", "fake", "openweather", "openmeteo"] = "disabled"
    weather_timeout_seconds: PositiveInt = 5
    image_provider: Literal["disabled", "fake", "gemini"] = "disabled"
    image_timeout_seconds: Literal[8] = 8
    tryon_provider: Literal["disabled", "fake", "fashn", "flux"] = "disabled"
    fashn_tryon_space: str = "fashn-ai/fashn-vton-1.5"
    hf_token: SecretStr | None = None
    fal_key: SecretStr | None = None
    flux_vto_model: str = "fal-ai/flux-pro/v1/vto"
    tryon_timeout_seconds: PositiveInt = 90
    llm_model: str | None = None
    vision_model: str | None = None
    vision_fallback_model: str | None = "gemini-3.5-flash-lite"
    detector_model: str | None = None
    image_model: str | None = None
    gemini_api_key: SecretStr | None = None
    gemini_api_keys: str | list[SecretStr] = Field(default_factory=list)
    gemini_key_cooldown_seconds: PositiveInt = 60
    weather_api_key: SecretStr | None = None

    object_storage_backend: Literal["minio", "local"] = "minio"
    minio_endpoint: AnyHttpUrl = AnyHttpUrl("http://localhost:9000")
    minio_access_key: SecretStr | None = None
    minio_secret_key: SecretStr | None = None
    minio_secure: bool = False
    minio_bucket_wardrobe: str = "wardrobe-private"
    minio_bucket_thumbnails: str = "wardrobe-thumbnails"
    minio_bucket_tryon: str = "tryon-private"
    signed_url_ttl_seconds: PositiveInt = 900

    @model_validator(mode="before")
    @classmethod
    def _sync_gemini_keys_dict(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "gemini_api_key" in data and data["gemini_api_key"] is None:
                data["gemini_api_key"] = None
                data["gemini_api_keys"] = []
                return data
            single = data.get("gemini_api_key")
            plural = data.get("gemini_api_keys")
            if not single and plural:
                if isinstance(plural, str):
                    first = [p.strip() for p in plural.split(",") if p.strip()]
                    if first:
                        data["gemini_api_key"] = first[0]
                elif isinstance(plural, (list, tuple)) and plural:
                    data["gemini_api_key"] = plural[0]
        return data

    @field_validator("gemini_api_keys", mode="before")
    @classmethod
    def _parse_gemini_api_keys(cls, value: object) -> list[SecretStr]:
        if value is None:
            return []
        if isinstance(value, str):
            trimmed = value.strip()
            if trimmed.startswith("[") and trimmed.endswith("]"):
                try:
                    import json
                    parsed = json.loads(trimmed)
                    if isinstance(parsed, list):
                        return [SecretStr(str(p).strip()) for p in parsed if str(p).strip()]
                except Exception:
                    pass
            parts = [part.strip() for part in trimmed.split(",") if part.strip()]
            return [SecretStr(p) for p in parts]
        if isinstance(value, (list, tuple)):
            result: list[SecretStr] = []
            for item in value:
                if isinstance(item, SecretStr):
                    if item.get_secret_value().strip():
                        result.append(item)
                elif isinstance(item, str) and item.strip():
                    result.append(SecretStr(item.strip()))
            return result
        return []

    def get_gemini_api_keys(self) -> list[SecretStr]:
        """Return non-empty Gemini API keys from gemini_api_keys or gemini_api_key fallback."""
        raw_keys = self.gemini_api_keys
        if isinstance(raw_keys, list):
            active_keys = [k for k in raw_keys if isinstance(k, SecretStr) and k.get_secret_value().strip()]
        else:
            active_keys = []
        if active_keys:
            return active_keys
        if self.gemini_api_key and self.gemini_api_key.get_secret_value().strip():
            return [self.gemini_api_key]
        return []

    def get_primary_gemini_api_key(self) -> SecretStr | None:
        """Return the primary Gemini API key (first available key)."""
        keys = self.get_gemini_api_keys()
        return keys[0] if keys else None

    def get_detector_model(self) -> str:
        """Return the model identifier for garment detection, falling back to vision_model."""
        if self.detector_model and self.detector_model.strip():
            return self.detector_model.strip()
        if self.vision_model and self.vision_model.strip():
            return self.vision_model.strip()
        return "gemini-1.5-flash"

    def get_vision_fallback_model(self) -> str | None:
        """Return the fallback vision model identifier when the primary vision model is overloaded."""
        if self.vision_fallback_model and self.vision_fallback_model.strip():
            return self.vision_fallback_model.strip()
        return None

    def get_vision_model(self) -> str:
        """Return the model identifier for fashion attribute extraction."""
        if self.vision_model and self.vision_model.strip():
            return self.vision_model.strip()
        return "gemini-1.5-flash"


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide immutable view of application settings."""

    return Settings()


def validate_vision_provider_configuration(settings: Settings) -> None:
    """Fail application startup when the selected Vision provider is unusable."""
    if settings.vision_provider != "gemini":
        return
    if not settings.get_gemini_api_keys():
        raise ValueError("VISION_PROVIDER is set to 'gemini' but GEMINI_API_KEY is not configured.")
    if not settings.vision_model or not settings.vision_model.strip():
        raise ValueError("VISION_PROVIDER is set to 'gemini' but VISION_MODEL is not configured.")


def validate_detector_configuration(settings: Settings) -> None:
    """Fail fast when the selected detector backend configuration is invalid."""
    backend = settings.vision_provider if settings.detector_backend == "auto" else settings.detector_backend
    if backend == "gemini":
        if not settings.get_gemini_api_keys():
            raise ValueError("DETECTOR_BACKEND is set to 'gemini' but GEMINI_API_KEY is not configured.")
        if not settings.get_detector_model().strip():
            raise ValueError("DETECTOR_BACKEND is set to 'gemini' but no detector model is configured.")
    elif backend == "yolo_world":
        if not settings.yolo_world_model_path.strip():
            raise ValueError("DETECTOR_BACKEND is set to 'yolo_world' but YOLO_WORLD_MODEL_PATH is empty.")


def validate_context_provider_configuration(settings: Settings) -> None:
    """Fail fast when an explicitly selected context provider is unusable."""
    if settings.context_provider != "gemini":
        return
    if not settings.get_gemini_api_keys():
        raise ValueError("CONTEXT_PROVIDER is set to 'gemini' but GEMINI_API_KEY is not configured.")
    if not settings.llm_model or not settings.llm_model.strip():
        raise ValueError("CONTEXT_PROVIDER is set to 'gemini' but LLM_MODEL is not configured.")


def validate_weather_provider_configuration(settings: Settings) -> None:
    """Fail fast when an explicitly selected weather provider is unusable."""
    if settings.weather_provider != "openweather":
        return
    if not settings.weather_api_key or not settings.weather_api_key.get_secret_value().strip():
        raise ValueError("WEATHER_PROVIDER is set to 'openweather' but WEATHER_API_KEY is not configured.")


def validate_auth_configuration(settings: Settings) -> None:
    """Refuse to start a production profile that trusts client-supplied identity."""
    if settings.app_env == "production" and settings.auth_mode != "session":
        raise ValueError("APP_ENV=production requires AUTH_MODE=session; X-User-Id identity is for development only.")
    if settings.app_env == "production" and not settings.session_cookie_secure:
        raise ValueError("APP_ENV=production requires SESSION_COOKIE_SECURE=true.")
    if settings.app_env == "production" and settings.email_backend != "smtp":
        raise ValueError("APP_ENV=production requires EMAIL_BACKEND=smtp; other backends do not deliver email.")
    if settings.email_backend == "smtp" and not (settings.smtp_host and settings.smtp_host.strip()):
        raise ValueError("EMAIL_BACKEND=smtp requires SMTP_HOST.")
    if settings.smtp_starttls and settings.smtp_ssl:
        raise ValueError("Set only one of SMTP_STARTTLS and SMTP_SSL.")
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo(settings.quota_timezone)
    except Exception as err:
        raise ValueError(f"QUOTA_TIMEZONE '{settings.quota_timezone}' is not a known time zone.") from err


def validate_image_provider_configuration(settings: Settings) -> None:
    """Fail fast when an enabled image provider has no model identifier."""
    if settings.image_provider == "disabled":
        return
    if not settings.image_model or not settings.image_model.strip():
        raise ValueError("IMAGE_PROVIDER is enabled but IMAGE_MODEL is not configured.")
    if settings.image_provider == "gemini" and not settings.get_gemini_api_keys():
        raise ValueError("IMAGE_PROVIDER is set to 'gemini' but GEMINI_API_KEY is not configured.")


def warn_if_detector_model_missing(settings: Settings) -> bool:
    """Log a warning when YOLO-World is configured but its ONNX file is absent; return True then.

    The model is downloaded into its volume after the first start (deploy/README.md), so a
    missing file is reported instead of refusing to start.
    """
    import logging

    from app.services.yolo_world_detector import resolve_yolo_model_path

    backend = settings.vision_provider if settings.detector_backend == "auto" else settings.detector_backend
    needs_model = backend == "yolo_world" or (backend == "gemini" and settings.detector_fallback_backend == "yolo_world")
    if not needs_model or resolve_yolo_model_path(settings.yolo_world_model_path).is_file():
        return False
    logging.getLogger(__name__).warning(
        "YOLO-World model %s is missing: %s",
        settings.yolo_world_model_path,
        "the Gemini detector runs without a fallback" if backend == "gemini" else "detection falls back to Gemini",
    )
    return True
