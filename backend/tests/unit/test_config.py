from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings

EXPECTED_ENV_KEYS = {
    "INGESTION_MAX_CONCURRENCY",
    "VISION_FALLBACK_MODEL",
    "DATABASE_URL",
    # Read by compose.yaml for the PostgreSQL service, not by Settings.
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "APP_ENV",
    "AUTH_MODE",
    "SESSION_COOKIE_NAME",
    "SESSION_COOKIE_SECURE",
    "SESSION_TTL_HOURS",
    "LOGIN_MAX_FAILURES_PER_EMAIL",
    "LOGIN_MAX_FAILURES_PER_CLIENT",
    "LOGIN_FAILURE_WINDOW_SECONDS",
    "REGISTRATION_MODE",
    "EMAIL_VERIFICATION_REQUIRED",
    "VERIFICATION_TOKEN_HOURS",
    "RESET_TOKEN_MINUTES",
    "ACCOUNT_EMAILS_PER_HOUR",
    "EMAIL_BACKEND",
    "EMAIL_FROM",
    "SMTP_HOST",
    "SMTP_PORT",
    "SMTP_USERNAME",
    "SMTP_PASSWORD",
    "SMTP_STARTTLS",
    "SMTP_SSL",
    "SMTP_TIMEOUT_SECONDS",
    "QUOTA_TIMEZONE",
    "QUOTA_CHAT_PER_USER",
    "QUOTA_INGESTION_IMAGES_PER_USER",
    "QUOTA_TRYON_PER_USER",
    "QUOTA_CHAT_GLOBAL",
    "QUOTA_INGESTION_IMAGES_GLOBAL",
    "QUOTA_TRYON_GLOBAL",
    "FRONTEND_URL",
    "VISION_PROVIDER",
    "VISION_TIMEOUT_SECONDS",
    "DETECTOR_BACKEND",
    "DETECTOR_FALLBACK_BACKEND",
    "YOLO_WORLD_MODEL_PATH",
    "YOLO_WORLD_CONFIDENCE_THRESHOLD",
    "YOLO_WORLD_IOU_THRESHOLD",
    "CONTEXT_PROVIDER",
    "CONTEXT_TIMEOUT_SECONDS",
    "ENABLE_LLM_EXPLANATIONS",
    "WEATHER_PROVIDER",
    "WEATHER_TIMEOUT_SECONDS",
    "IMAGE_PROVIDER",
    "IMAGE_TIMEOUT_SECONDS",
    "TRYON_PROVIDER",
    "FASHN_TRYON_SPACE",
    "HF_TOKEN",
    "FAL_KEY",
    "FLUX_VTO_MODEL",
    "TRYON_TIMEOUT_SECONDS",
    "LLM_MODEL",
    "VISION_MODEL",
    "DETECTOR_MODEL",
    "IMAGE_MODEL",
    "GEMINI_API_KEY",
    "GEMINI_API_KEYS",
    "GEMINI_KEY_COOLDOWN_SECONDS",
    "WEATHER_API_KEY",
    "OBJECT_STORAGE_BACKEND",
    "MINIO_ENDPOINT",
    "MINIO_ACCESS_KEY",
    "MINIO_SECRET_KEY",
    "MINIO_SECURE",
    "MINIO_BUCKET_WARDROBE",
    "MINIO_BUCKET_THUMBNAILS",
    "MINIO_BUCKET_TRYON",
    "SIGNED_URL_TTL_SECONDS",
}


def test_defaults_match_environment_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    for field_name in Settings.model_fields:
        monkeypatch.delenv(field_name.upper(), raising=False)

    settings = Settings(_env_file=None)

    assert settings.database_url == "sqlite:///./data/fashion_stylist.db"
    assert str(settings.frontend_url) == "http://localhost:3000/"
    assert settings.object_storage_backend == "minio"
    assert settings.vision_provider == "fake"
    assert settings.vision_timeout_seconds == 30
    assert settings.detector_backend == "auto"
    assert settings.detector_fallback_backend == "none"
    assert settings.yolo_world_model_path == "models/yolov8s-worldv2.onnx"
    assert settings.yolo_world_confidence_threshold == 0.25
    assert settings.yolo_world_iou_threshold == 0.45
    assert settings.context_provider == "fallback"
    assert settings.context_timeout_seconds == 15
    assert settings.enable_llm_explanations is False
    assert settings.weather_provider == "disabled"
    assert settings.weather_timeout_seconds == 5
    assert settings.image_provider == "disabled"
    assert settings.image_timeout_seconds == 8
    assert settings.tryon_provider == "disabled"
    assert settings.fashn_tryon_space == "fashn-ai/fashn-vton-1.5"
    assert settings.hf_token is None
    assert settings.fal_key is None
    assert settings.flux_vto_model == "fal-ai/flux-pro/v1/vto"
    assert settings.tryon_timeout_seconds == 90
    assert str(settings.minio_endpoint) == "http://localhost:9000/"
    assert settings.minio_secure is False
    assert settings.minio_bucket_wardrobe == "wardrobe-private"
    assert settings.minio_bucket_thumbnails == "wardrobe-thumbnails"
    assert settings.minio_bucket_tryon == "tryon-private"
    assert settings.signed_url_ttl_seconds == 900


def test_environment_values_are_parsed_and_secrets_are_masked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OBJECT_STORAGE_BACKEND", "local")
    monkeypatch.setenv("MINIO_SECURE", "true")
    monkeypatch.setenv("SIGNED_URL_TTL_SECONDS", "120")
    monkeypatch.setenv("GEMINI_API_KEY", "test-only-secret")
    monkeypatch.setenv("TRYON_PROVIDER", "flux")
    monkeypatch.setenv("FAL_KEY", "fal-test-only-secret")

    settings = Settings(_env_file=None)

    assert settings.object_storage_backend == "local"
    assert settings.minio_secure is True
    assert settings.signed_url_ttl_seconds == 120
    assert settings.gemini_api_key is not None
    assert settings.gemini_api_key.get_secret_value() == "test-only-secret"
    assert "test-only-secret" not in repr(settings)
    assert settings.tryon_provider == "flux"
    assert settings.fal_key is not None and settings.fal_key.get_secret_value() == "fal-test-only-secret"
    assert "fal-test-only-secret" not in repr(settings)

    with pytest.raises(ValidationError):
        settings.database_url = "sqlite:///./data/other.db"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OBJECT_STORAGE_BACKEND", "public-cloud"),
        ("SIGNED_URL_TTL_SECONDS", "0"),
        ("FRONTEND_URL", "not-a-url"),
        ("CONTEXT_PROVIDER", "unknown"),
        ("WEATHER_PROVIDER", "unknown"),
        ("IMAGE_PROVIDER", "unknown"),
        ("IMAGE_TIMEOUT_SECONDS", "9"),
        ("TRYON_PROVIDER", "unknown"),
        ("TRYON_TIMEOUT_SECONDS", "0"),
    ],
)
def test_invalid_environment_values_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_env_example_contains_the_complete_contract() -> None:
    repository_root = Path(__file__).resolve().parents[3]
    lines = (repository_root / ".env.example").read_text(encoding="utf-8").splitlines()
    entries = dict(
        line.split("=", maxsplit=1)
        for line in lines
        if line and not line.startswith("#")
    )

    assert entries.keys() == EXPECTED_ENV_KEYS
    assert entries["GEMINI_API_KEY"] == "your_api_key"
    # Measured Phase 5 choice: Gemini detector and attributes on 3.6-flash, YOLO-World fallback.
    assert entries["DETECTOR_FALLBACK_BACKEND"] == "yolo_world"
    assert entries["DETECTOR_MODEL"] == "gemini-3.6-flash"
    assert entries["VISION_MODEL"] == "gemini-3.6-flash"
    assert entries["VISION_FALLBACK_MODEL"] == "gemini-3.5-flash-lite"
    assert entries["WEATHER_API_KEY"] == "your_weather_api_key"
    assert entries["MINIO_ACCESS_KEY"] == "your_access_key"
    assert entries["MINIO_SECRET_KEY"] == "your_secret_key"
    assert entries["HF_TOKEN"] == "your_hf_token"
    assert entries["FAL_KEY"] == "your_fal_key"


def test_validate_detector_configuration() -> None:
    from pydantic import SecretStr
    from app.core.config import validate_detector_configuration

    # Gemini backend requires API key and model
    with pytest.raises(ValueError, match="GEMINI_API_KEY is not configured"):
        validate_detector_configuration(
            Settings(
                detector_backend="gemini",
                gemini_api_key=None,
                gemini_api_keys=[],
            )
        )

    # Gemini with key is valid
    validate_detector_configuration(
        Settings(
            detector_backend="gemini",
            gemini_api_key=SecretStr("mock-key"),
            vision_model="gemini-1.5-flash",
        )
    )

    # YOLO-World backend with valid model path passes
    validate_detector_configuration(
        Settings(
            detector_backend="yolo_world",
            yolo_world_model_path="models/yolov8s-worldv2.onnx",
        )
    )

    # YOLO-World with empty path raises ValueError
    with pytest.raises(ValueError, match="YOLO_WORLD_MODEL_PATH is empty"):
        validate_detector_configuration(
            Settings(
                detector_backend="yolo_world",
                yolo_world_model_path="   ",
            )
        )
