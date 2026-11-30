"""Server-side failures expose a correlation id, never internal state."""

from __future__ import annotations

import logging
from io import BytesIO
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import SecretStr

from app.core.dependencies import get_stylist_runner
from app.main import app
from app.schemas.common import ProviderError
from app.services.gemini_key_pool import GeminiKeyPool, key_fingerprint
from app.services.gemini_provider import GeminiDetector, _safe_error_summary

INTERNAL_MARKERS = ("rec-secret-1", "grounding_failed_internal", "bounds_or_grounding")


def _failed_grounding_runner(*args: Any, **kwargs: Any) -> dict[str, Any]:
    raise ProviderError(
        details={
            "reason": "bounds_or_grounding",
            "rec_ids": ["rec-secret-1"],
            "errors": ["grounding_failed_internal"],
        }
    )


def test_provider_error_details_go_to_the_log_not_the_client(caplog: pytest.LogCaptureFixture) -> None:
    app.dependency_overrides[get_stylist_runner] = lambda: _failed_grounding_runner
    with caplog.at_level(logging.ERROR, logger="app.main"):
        response = TestClient(app).post(
            "/api/v1/stylist/chat",
            headers={"X-User-Id": str(uuid4()), "X-Request-Id": "trace-0001-abcd"},
            json={"query": "Mai đi làm mặc gì?"},
        )

    assert response.status_code == 502
    body = response.json()
    assert body["error"]["code"] == "PROVIDER_ERROR"
    assert body["error"]["details"] == {"request_id": "trace-0001-abcd"}
    assert response.headers["X-Request-Id"] == "trace-0001-abcd"
    assert not any(marker in response.text for marker in INTERNAL_MARKERS)
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "trace-0001-abcd" in logged and "rec-secret-1" in logged


@pytest.mark.parametrize("supplied", ["short", "bad id\nINJECTED log line", "x" * 65])
def test_malformed_request_ids_are_replaced(supplied: str) -> None:
    app.dependency_overrides[get_stylist_runner] = lambda: _failed_grounding_runner
    response = TestClient(app).post(
        "/api/v1/stylist/chat",
        headers={"X-User-Id": str(uuid4()), "X-Request-Id": supplied.replace("\n", " ")},
        json={"query": "Mai đi làm mặc gì?"},
    )
    request_id = response.json()["error"]["details"]["request_id"]
    assert request_id != supplied.replace("\n", " ")
    assert len(request_id) == 36
    assert response.headers["X-Request-Id"] == request_id


def test_client_errors_keep_their_actionable_details() -> None:
    response = TestClient(app).post(
        "/api/v1/stylist/chat", headers={"X-User-Id": str(uuid4())}, json={"query": "   "}
    )
    assert response.status_code == 422
    assert response.json()["error"]["details"] != {"request_id": response.headers["X-Request-Id"]}


def test_gemini_error_bodies_are_summarized_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    echoed = "ECHOED-USER-CONTENT"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": f"Bad request: {echoed}"}},
        )

    buffer = BytesIO()
    Image.new("RGB", (64, 64), "white").save(buffer, format="PNG")
    detector = GeminiDetector(
        SecretStr("AIzaSyTESTKEY0000000000000000000000000"),
        "test-model",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ProviderError):
            detector.detect(buffer.getvalue())

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "status=INVALID_ARGUMENT code=400" in logged
    assert echoed not in logged


def test_error_summary_handles_unexpected_bodies() -> None:
    assert _safe_error_summary(httpx.Response(500, text="<html>oops</html>")) == "non-JSON body of 17 bytes"
    assert _safe_error_summary(httpx.Response(500, json={"error": "flat"})) == "unexpected error shape"


def test_key_pool_logs_a_fingerprint_without_key_characters(caplog: pytest.LogCaptureFixture) -> None:
    raw = "AIzaSyREALLOOKINGKEY1234567890abcdWXYZ"
    pool = GeminiKeyPool(api_keys=[SecretStr(raw)], cooldown_seconds=60)
    with caplog.at_level(logging.WARNING):
        pool.mark_rate_limited(SecretStr(raw))
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert key_fingerprint(raw) in logged
    assert "AIza" not in logged and "WXYZ" not in logged
    status = str(pool.get_pool_status())
    assert "AIza" not in status and "WXYZ" not in status
