from __future__ import annotations

import base64
import json
import logging
import time
from typing import Annotated, Any

import httpx
from pydantic import BaseModel, Field, SecretStr, ValidationError, model_validator

from app.models.entities import (
    BoundingBox,
    ConfidenceValue,
    InputKind,
    VALID_LENGTH_VALUES,
)
from app.agents.garment_profile import normalize_functional_flags
from app.schemas.common import ProviderError
from app.services.gemini_key_pool import GeminiKeyPool, key_fingerprint
from app.services.providers import (
    BoundingBoxDetection,
    DetectionResult,
    VisionExtractionResult,
)

logger = logging.getLogger(__name__)


def _safe_error_summary(resp: httpx.Response) -> str:
    """Operational fields of a Gemini error response, never its free-text body.

    Bodies can echo request content; logs keep only the status name and code.
    """
    try:
        error = resp.json().get("error", {})
    except (ValueError, AttributeError):
        return f"non-JSON body of {len(resp.content)} bytes"
    if not isinstance(error, dict):
        return "unexpected error shape"
    return f"status={error.get('status')} code={error.get('code')}"

TRANSIENT_HTTP_STATUS_CODES = {429, 503}


def _detect_image_mime_type(image_bytes: bytes) -> str:
    """Return the MIME type encoded by supported image bytes."""
    if image_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if (
        len(image_bytes) >= 12
        and image_bytes.startswith(b"RIFF")
        and image_bytes[8:12] == b"WEBP"
    ):
        return "image/webp"
    raise ProviderError("Dữ liệu ảnh gửi đến dịch vụ AI không hợp lệ.")


class GeminiBoxDetection(BaseModel):
    """Pydantic model for validating Gemini bounding box detection output."""

    # Native Gemini box_2d is YXYX on a 0..1000 grid. The old explicitly
    # canonical `box` field remains readable, but is never rescaled/guessed.
    box: BoundingBox | None = None
    box_2d: tuple[
        Annotated[float, Field(ge=0, le=1000)],
        Annotated[float, Field(ge=0, le=1000)],
        Annotated[float, Field(ge=0, le=1000)],
        Annotated[float, Field(ge=0, le=1000)],
    ] | None = None
    label: str
    confidence: float = Field(default=0.95, ge=0.0, le=1.0)

    def canonical_box(self) -> BoundingBox:
        if self.box_2d is not None:
            ymin, xmin, ymax, xmax = self.box_2d
            return xmin / 1000, ymin / 1000, xmax / 1000, ymax / 1000
        assert self.box is not None
        return self.box

    @model_validator(mode="after")
    def validate_coordinate_contract(self) -> GeminiBoxDetection:
        if (self.box is None) == (self.box_2d is None):
            raise ValueError("Exactly one explicit coordinate format is required")
        xmin, ymin, xmax, ymax = self.canonical_box()
        if xmin >= xmax or ymin >= ymax:
            raise ValueError("Degenerate or reversed detection box")
        return self


class GeminiDetectorOutput(BaseModel):
    """Pydantic model for validating Gemini clothing detector structured JSON."""

    input_kind: InputKind
    boxes: list[GeminiBoxDetection] = Field(default_factory=list)
    quality_warnings: list[str] = Field(default_factory=list)


class GeminiVisionOutput(BaseModel):
    """Pydantic model for validating Gemini fashion attribute extraction structured JSON."""

    attributes: dict[str, Any]
    field_confidence: dict[str, float] = Field(default_factory=dict)
    quality_warnings: list[str] = Field(default_factory=list)


def _extract_json_from_gemini_response(response_payload: dict[str, Any]) -> str:
    """Extract raw JSON text from a Gemini generateContent response structure."""
    candidates = response_payload.get("candidates")
    if not candidates or not isinstance(candidates, list):
        raise ProviderError("Dịch vụ AI trả về phản hồi không có nội dung kết quả.")

    first_candidate = candidates[0]
    content = first_candidate.get("content", {})
    parts = content.get("parts", [])
    if not parts or not isinstance(parts, list):
        raise ProviderError("Dịch vụ AI trả về phần nội dung rỗng.")

    text = parts[0].get("text", "").strip()
    # Strip markdown code fencing if model wrapped it in ```json ... ```
    if text.startswith("```"):
        lines = text.splitlines()
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


class GeminiDetector:
    """Production adapter invoking Google Gemini multimodal API for garment detection."""

    def __init__(
        self,
        api_key: SecretStr | None = None,
        model: str | None = None,
        timeout_seconds: float = 30.0,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        client: httpx.Client | None = None,
        max_retries: int = 2,
        initial_backoff_seconds: float = 1.0,
        *,
        key_pool: GeminiKeyPool | None = None,
    ) -> None:
        if key_pool is not None:
            self.key_pool = key_pool
            self.api_key = key_pool.keys[0]
        elif api_key is not None:
            self.api_key = api_key
            self.key_pool = GeminiKeyPool([api_key])
        else:
            raise ValueError("GeminiDetector requires either api_key or key_pool.")

        if not model or not model.strip():
            from app.core.config import get_settings
            model = get_settings().get_detector_model()

        self.model = model
        self.timeout_seconds = timeout_seconds
        self.base_url = base_url
        self._client: httpx.Client = client or httpx.Client(
            timeout=self.timeout_seconds,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        self.max_retries = max_retries
        self.initial_backoff_seconds = initial_backoff_seconds

    def detect(self, image_bytes: bytes) -> DetectionResult:
        """Call Gemini to detect clothing items and determine scene classification."""
        url = f"{self.base_url}/models/{self.model}:generateContent"
        encoded_image = base64.b64encode(image_bytes).decode("ascii")
        image_mime_type = _detect_image_mime_type(image_bytes)

        prompt = (
            "Analyze this fashion image. Detect each distinct clothing/garment/accessory item with precise bounding boxes in "
            "native box_2d [y_min, x_min, y_max, x_max] format on a 0 to 1000 grid. "
            "For worn outfits or layered clothing, separate each layer into individual garments (e.g. outerwear, inner top, "
            "bottom, shoes/footwear) instead of grouping the entire outfit into a single full-body or full-image box. "
            "If the image contains a person wearing clothing, ALSO detect the person with a bounding box labeled 'person' covering the wearer's full visible body. "
            "Treat the matching left and right shoes of one pair as ONE wardrobe item with a box enclosing both. "
            "Keep different pairs separate. Do not duplicate the same garment region. "
            "Determine the scene input_kind: 'single_item', 'multi_item', 'worn_outfit', 'cluttered', or 'unknown'. "
            "Return a JSON object with keys: 'input_kind', 'boxes' (list of {box_2d, label, confidence}), and 'quality_warnings'."
        )

        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt},
                        {
                            "inline_data": {
                                "mime_type": image_mime_type,
                                "data": encoded_image,
                            }
                        },
                    ]
                }
            ],
            "generationConfig": {
                "response_mime_type": "application/json",
                "responseSchema": {
                    "type": "OBJECT",
                    "properties": {
                        "input_kind": {"type": "STRING", "enum": [kind.value for kind in InputKind]},
                        "boxes": {"type": "ARRAY", "items": {
                            "type": "OBJECT", "properties": {
                                "box_2d": {"type": "ARRAY", "items": {"type": "NUMBER", "minimum": 0, "maximum": 1000},
                                           "minItems": 4, "maxItems": 4,
                                           "description": "[y_min, x_min, y_max, x_max] on 0..1000 grid"},
                                "label": {"type": "STRING"},
                                "confidence": {"type": "NUMBER", "minimum": 0, "maximum": 1},
                            }, "required": ["box_2d", "label", "confidence"],
                        }},
                        "quality_warnings": {"type": "ARRAY", "items": {"type": "STRING"}},
                    }, "required": ["input_kind", "boxes", "quality_warnings"],
                },
            },
        }

        total_attempts = max(self.max_retries, self.key_pool.total_keys)
        for attempt in range(total_attempts + 1):
            try:
                current_key = self.key_pool.get_next_key()
                headers = {"x-goog-api-key": current_key.get_secret_value()}
                if self._client is not None:
                    resp = self._client.post(
                        url, headers=headers, json=payload, timeout=self.timeout_seconds
                    )
                else:
                    with httpx.Client(timeout=self.timeout_seconds) as client:
                        resp = client.post(url, headers=headers, json=payload)

                is_rate_limited = (
                    resp.status_code == 429
                    or (
                        resp.status_code in (400, 403, 503)
                        and any(sig in resp.text for sig in ("RESOURCE_EXHAUSTED", "Quota exceeded", "QUOTA_EXCEEDED"))
                    )
                )

                if is_rate_limited:
                    raw_k = current_key.get_secret_value()
                    masked = key_fingerprint(raw_k)
                    logger.warning(
                        "Gemini detector rate limit / 429 on key [%s] (status %d, attempt %d/%d). Marking key into cooldown and rotating...",
                        masked,
                        resp.status_code,
                        attempt + 1,
                        total_attempts + 1,
                    )
                    self.key_pool.mark_rate_limited(current_key)
                    if attempt < total_attempts:
                        if self.key_pool.active_keys_count > 0:
                            time.sleep(0.1)
                        else:
                            backoff = self.initial_backoff_seconds * (2 ** min(attempt, 3))
                            time.sleep(backoff)
                        continue
                    logger.error(
                        "Gemini detector rate limit error %d after %d attempts: %s",
                        resp.status_code,
                        total_attempts + 1,
                        resp.text,
                    )
                    raise ProviderError(
                        f"Dịch vụ AI phát hiện trang phục tạm thời không khả dụng: HTTP {resp.status_code}."
                    )

                if resp.status_code in TRANSIENT_HTTP_STATUS_CODES:
                    if attempt < total_attempts:
                        backoff = self.initial_backoff_seconds * (2 ** min(attempt, 3))
                        logger.warning(
                            "Gemini detector HTTP %d on attempt %d/%d; retrying in %.2fs...",
                            resp.status_code,
                            attempt + 1,
                            total_attempts + 1,
                            backoff,
                        )
                        time.sleep(backoff)
                        continue
                    logger.error(
                        "Gemini detector HTTP error %d after %d attempts: %s",
                        resp.status_code,
                        total_attempts + 1,
                        resp.text,
                    )
                    raise ProviderError(
                        f"Dịch vụ AI phát hiện trang phục tạm thời không khả dụng: HTTP {resp.status_code}."
                    )

                if resp.status_code >= 400:
                    logger.error("Gemini detector HTTP error %d: %s", resp.status_code, _safe_error_summary(resp))
                    raise ProviderError(
                        f"Dịch vụ AI phát hiện trang phục tạm thời không khả dụng: HTTP {resp.status_code}."
                    )

                data = resp.json()
                json_text = _extract_json_from_gemini_response(data)
                parsed_json = json.loads(json_text)
                validated = GeminiDetectorOutput.model_validate(parsed_json)

                domain_boxes: list[BoundingBoxDetection] = []
                for b in validated.boxes:
                    domain_boxes.append(
                        BoundingBoxDetection(
                            box=b.canonical_box(),
                            label=b.label,
                            confidence=ConfidenceValue(b.confidence),
                        )
                    )

                return DetectionResult(
                    input_kind=validated.input_kind,
                    boxes=domain_boxes,
                    quality_warnings=validated.quality_warnings,
                )

            except httpx.TimeoutException as err:
                logger.warning("Gemini detector request timed out: %s", err)
                raise TimeoutError("AI detector request timed out.") from err
            except httpx.TransportError as err:
                if attempt < self.max_retries:
                    backoff = self.initial_backoff_seconds * (2 ** attempt)
                    logger.warning(
                        "Gemini detector transport error (%s) on attempt %d/%d; retrying in %.2fs...",
                        err,
                        attempt + 1,
                        self.max_retries + 1,
                        backoff,
                    )
                    time.sleep(backoff)
                    continue
                logger.error("Gemini detector network error after %d attempts: %s", self.max_retries + 1, err)
                raise ProviderError(f"Không thể kết nối đến dịch vụ AI: {err}") from err
            except ProviderError:
                raise
            except (json.JSONDecodeError, ValidationError) as parse_err:
                logger.error("Failed to parse/validate Gemini detector response: %s", parse_err)
                raise ProviderError("Dữ liệu nhận diện từ dịch vụ AI không hợp lệ.") from parse_err
            except Exception as err:
                logger.error("Unexpected error in Gemini detector: %s", err)
                raise ProviderError("Dịch vụ AI phát hiện trang phục gặp sự cố ngoài dự kiến.") from err

        raise ProviderError("Dịch vụ AI phát hiện trang phục không phản hồi sau các lần thử lại.")


# Five-level formality scale given to the vision model. The anchors restate
# docs/03_domain/FASHION_KNOWLEDGE_BASE.md section 2.1, which the scoring agents use;
# a scale defined by its end points only made the model rate everyday wear one level low.
FORMALITY_SCALE_PROMPT = (
    "- formality_level: integer from 1 to 5 on this fixed scale (rate the garment itself):\n"
    "  * 1: At-home or sleepwear: pajamas, loungewear, undershirt-style tank tops, house slippers, flip-flops\n"
    "  * 2: Casual everyday: crew-neck t-shirts, sweatshirts, hoodies, jeans (including distressed), "
    "street shorts, casual mini skirts and day dresses, sneakers (canvas, knit or leather), caps and beanies\n"
    "  * 3: Smart casual: polo shirts, short-sleeve button shirts, blouses, chinos/khakis, midi skirts, "
    "fine-knit sweaters, loafers, ballet flats, tidy jackets and trench coats\n"
    "  * 4: Business casual / semi-formal: long-sleeve button-up dress shirts, tailored dress trousers, "
    "blazers, sheath and cocktail dresses, oxford/derby shoes, classic heels\n"
    "  * 5: Formal / black tie: full suits, tuxedos, evening gowns, ties and bow ties\n"
    "  A casual fabric or cut (flannel, athletic knit, heavy distressing) lowers the level by one; "
    "a sharply tailored cut can raise it by one.\n"
)


class GeminiVisionProvider:
    """Production adapter invoking Google Gemini multimodal API for attribute extraction."""

    def __init__(
        self,
        api_key: SecretStr | None = None,
        model: str | None = None,
        timeout_seconds: float = 30.0,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        client: httpx.Client | None = None,
        max_retries: int = 2,
        initial_backoff_seconds: float = 1.0,
        *,
        key_pool: GeminiKeyPool | None = None,
        fallback_model: str | None = None,
        primary_timeout_seconds: float = 8.0,
    ) -> None:
        if key_pool is not None:
            self.key_pool = key_pool
            self.api_key = key_pool.keys[0]
        elif api_key is not None:
            self.api_key = api_key
            self.key_pool = GeminiKeyPool([api_key])
        else:
            raise ValueError("GeminiVisionProvider requires either api_key or key_pool.")

        if not model or not model.strip():
            from app.core.config import get_settings
            model = get_settings().get_vision_model()

        self.model = model
        cleaned_fallback = (
            fallback_model.strip() if fallback_model and fallback_model.strip() else None
        )
        self.fallback_model: str | None = (
            cleaned_fallback if cleaned_fallback and cleaned_fallback != self.model else None
        )
        self.primary_timeout_seconds = float(primary_timeout_seconds)
        self.timeout_seconds = timeout_seconds
        self.base_url = base_url
        self._client: httpx.Client = client or httpx.Client(
            timeout=self.timeout_seconds,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        self.max_retries = max_retries
        self.initial_backoff_seconds = initial_backoff_seconds

    def extract_attributes(
        self,
        crop_bytes: bytes,
        spatial_context: dict[str, Any] | None = None,
    ) -> VisionExtractionResult:
        """Call Gemini to extract structured fashion attributes and per-field confidence scores."""
        encoded_crop = base64.b64encode(crop_bytes).decode("ascii")
        crop_mime_type = _detect_image_mime_type(crop_bytes)

        spatial_section = ""
        if spatial_context:
            box = spatial_context.get("box", [0.0, 0.0, 1.0, 1.0])
            ymin, ymax = box[1], box[3]
            rel_h = spatial_context.get("relative_height_percent", round((ymax - ymin) * 100, 1))
            rel_w = spatial_context.get("relative_width_percent", 0.0)
            aspect_ratio = spatial_context.get("aspect_ratio")
            shape_type = spatial_context.get("shape_type")
            body_zone = spatial_context.get("estimated_body_zone")
            scene_kind = spatial_context.get("scene_kind", "unknown")
            detected_label = spatial_context.get("detected_label", "clothing")
            person_relative = spatial_context.get("person_relative", False)
            flat_lay_rank = spatial_context.get("flat_lay_rank")

            extra_lines: list[str] = []
            if aspect_ratio is not None and shape_type is not None:
                extra_lines.append(f"- Garment proportion: aspect ratio {aspect_ratio} ({shape_type})")

            if person_relative and "person_relative_y_min" in spatial_context:
                py_min = spatial_context["person_relative_y_min"]
                py_max = spatial_context["person_relative_y_max"]
                py_span = spatial_context.get("person_relative_height_percent", 0.0)
                extra_lines.append(
                    f"- Wearer-relative vertical span: from {py_min*100:.1f}% to {py_max*100:.1f}% of person height (spans {py_span}% of wearer body)"
                )
                if body_zone and body_zone not in ("unknown", "not_applicable"):
                    extra_lines.append(f"- Anatomical/body position: {body_zone}")
                extra_lines.append(
                    "- SPATIAL REASONING GUIDANCE FOR ATTRIBUTES:\n"
                    "  * LENGTH: Correlate wearer-relative span and anatomy:\n"
                    "    - Upper body with span < 25% or ending above waist -> 'cropped' (crop-top)\n"
                    "    - Upper body ending around belt level -> 'waist'\n"
                    "    - Standard upper body extending to hips -> 'hip'\n"
                    "    - Lower body ending above knee -> 'cropped' (shorts/mini-skirt)\n"
                    "    - Lower body extending down to calf/ankle -> 'long' (trousers/maxi-skirt)\n"
                    "    - Continuous full body spanning from shoulder past knees (> 50% person height) -> dress or long outerwear\n"
                    "  * SILHOUETTE_LEVEL: Contrast garment width against wearer torso/limbs (1=skin-tight to 5=oversized/baggy)\n"
                    "  * CATEGORY: Use anatomical placement to resolve ambiguities (e.g. feet_footwear -> footwear, lower_body_legs -> bottom)\n"
                    "  * VISUAL PRIORITY PRINCIPLE: Use spatial context as structural guidance. If visible clothing construction (waistbands, hems, seams, silhouettes) clearly indicates a specific style or if the wearer is seated/posing dynamically, always prioritize visible clothing construction over bounding box coordinates."
                )
            elif body_zone and body_zone not in ("unknown", "not_applicable"):
                # Fallback worn outfit without person box
                extra_lines.append(f"- Anatomical/body position: {body_zone}")
                extra_lines.append(
                    "- SPATIAL REASONING GUIDANCE FOR ATTRIBUTES:\n"
                    "  * LENGTH: Correlate vertical coverage and span with human body anatomy:\n"
                    "    - 'cropped': small vertical span ending above normal waist/hip (e.g. crop-top, shorts, mini skirt, culottes)\n"
                    "    - 'waist': ends right at the waistline/belt level\n"
                    "    - 'hip': standard length covering hip/seat\n"
                    "    - 'long': extended vertical span covering thighs down to knees, calves, or ankles/floor\n"
                    "  * SILHOUETTE_LEVEL: Consider horizontal width relative to body zone (1=skin-tight to 5=baggy/oversized)\n"
                    "  * CATEGORY: Use anatomical position to resolve ambiguities (e.g. feet_footwear implies footwear, upper implies top/outerwear)\n"
                    "  * VISUAL PRIORITY PRINCIPLE: Use spatial context as structural guidance. If visible clothing construction (waistbands, hems, seams, silhouettes) clearly indicates a specific style or if the wearer is seated/posing dynamically, always prioritize visible clothing construction over bounding box coordinates."
                )
            elif flat_lay_rank:
                extra_lines.append(f"- Flat-lay arrangement layer: {flat_lay_rank} (items laid flat on surface)")
                extra_lines.append(
                    "- SPATIAL REASONING GUIDANCE FOR ATTRIBUTES:\n"
                    "  * Garment is laid flat: determine category and length from intrinsic garment proportion and geometry rather than wearer anatomy"
                )

            formatted_extras = "\n".join(extra_lines)
            if formatted_extras:
                formatted_extras = "\n" + formatted_extras

            spatial_section = (
                "\n\nSPATIAL CONTEXT FROM ORIGINAL FULL-FRAME IMAGE:\n"
                f"- Original frame scene kind: {scene_kind}\n"
                f"- Initial detected region label: {detected_label}\n"
                f"- Vertical coordinates on full frame: y_min={ymin:.2f}, y_max={ymax:.2f} (spans {rel_h}% of total frame height)\n"
                f"- Horizontal width: spans {rel_w}% of frame width"
                f"{formatted_extras}"
            )

        prompt = (
            "Analyze this cropped clothing item in high detail for a digital fashion stylist wardrobe. "
            "Extract fashion domain attributes strictly conforming to these specifications:\n"
            "- category: one of [top, bottom, footwear, outerwear, dress, accessory]\n"
            "- sub_category: specific item type (e.g., t-shirt, shirt, polo, hoodie, jeans, trousers, shorts, sneakers, loafers, boots, blazer, coat, jacket)\n"
            "- primary_color: dominant color name\n"
            "- secondary_color: secondary color name or null\n"
            "- pattern: pattern type (e.g., solid, striped, plaid, floral, graphic)\n"
            "- material: fabric composition (e.g., cotton, linen, wool, denim, silk, polyester, leather)\n"
            "- style: aesthetic style (e.g., casual, smart_casual, formal, streetwear, athletic, minimalist)\n"
            "- fit: silhouette fit descriptor (e.g., tight, slim, regular, relaxed, oversized)\n"
            f"{FORMALITY_SCALE_PROMPT}"
            "- comfort_level: integer from 1 to 5 evaluating fabric texture, breathability, softness, stretch and movement freedom:\n"
            "  * 1-2: Stiff, rigid, heavy, unbreathable, restrictive or tight (e.g., rigid raw denim, patent leather, stiff formal corsetry)\n"
            "  * 3: Moderate comfort, standard everyday weave (e.g., classic chino, standard poplin shirt)\n"
            "  * 4-5: Highly comfortable, soft, stretchable, breathable (e.g., soft combed cotton jersey, breathable linen, elastic knitwear, relaxed loungewear)\n"
            "- silhouette_level: integer from 1 to 5 quantifying cut volume and garment outline:\n"
            "  * 1: Extra slim / skin-tight / bodycon\n"
            "  * 2: Slim fit / fitted\n"
            "  * 3: Standard regular fit / straight cut\n"
            "  * 4: Relaxed / loose fit / wide leg\n"
            "  * 5: Oversized / baggy / exaggerated silhouette\n"
            "- length: garment length classification strictly one of: 'cropped' (waist/chest crop, culottes, mini/shorts), 'waist' (hits right at the belt line), 'hip' (standard hip/seat coverage), 'long' (extended, knee/ankle coverage, floor-length)\n"
            "- season: list of suitable seasons from [spring, summer, fall, winter, all_year]\n"
            "- weather_suitability: list of weather types from [hot, warm, mild, cool, cold, rainy, sunny]\n"
            "- functional_flags: list of applicable functional tags from [movement, outdoor, sun, rain, work, sport, protection, water_resistant, heavy, light]\n"
            "- free_text_tags: list of short descriptive tags\n"
            f"{spatial_section}\n"
            "Provide field_confidence: dictionary mapping field names to confidence scores between 0.0 and 1.0.\n"
            "Return a JSON object with keys: 'attributes', 'field_confidence', and 'quality_warnings'."
        )

        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt},
                        {
                            "inline_data": {
                                "mime_type": crop_mime_type,
                                "data": encoded_crop,
                            }
                        },
                    ]
                }
            ],
            "generationConfig": {
                "response_mime_type": "application/json",
            },
        }

        total_attempts = max(self.max_retries, self.key_pool.total_keys)
        active_model = self.model
        used_fallback = False
        for attempt in range(total_attempts + 1):
            try:
                url = f"{self.base_url}/models/{active_model}:generateContent"
                req_timeout = (
                    min(self.timeout_seconds, self.primary_timeout_seconds)
                    if self.fallback_model and not used_fallback
                    else self.timeout_seconds
                )
                current_key = self.key_pool.get_next_key()
                headers = {"x-goog-api-key": current_key.get_secret_value()}
                if self._client is not None:
                    resp = self._client.post(
                        url, headers=headers, json=payload, timeout=req_timeout
                    )
                else:
                    with httpx.Client(timeout=req_timeout) as client:
                        resp = client.post(url, headers=headers, json=payload)

                is_rate_limited = (
                    resp.status_code == 429
                    or (
                        resp.status_code in (400, 403, 503)
                        and any(sig in resp.text for sig in ("RESOURCE_EXHAUSTED", "Quota exceeded", "QUOTA_EXCEEDED"))
                    )
                )

                if is_rate_limited:
                    raw_k = current_key.get_secret_value()
                    masked = key_fingerprint(raw_k)
                    logger.warning(
                        "Gemini vision provider rate limit / 429 on key [%s] (status %d, attempt %d/%d). Marking key into cooldown and rotating...",
                        masked,
                        resp.status_code,
                        attempt + 1,
                        total_attempts + 1,
                    )
                    self.key_pool.mark_rate_limited(current_key)
                    if self.fallback_model and not used_fallback and attempt < total_attempts:
                        logger.warning(
                            "Primary vision model '%s' rate-limited/overloaded; falling back immediately to '%s'...",
                            active_model,
                            self.fallback_model,
                        )
                        active_model = self.fallback_model
                        used_fallback = True
                        continue
                    if attempt < total_attempts:
                        if self.key_pool.active_keys_count > 0:
                            time.sleep(0.1)
                        else:
                            backoff = self.initial_backoff_seconds * (2 ** min(attempt, 3))
                            time.sleep(backoff)
                        continue
                    logger.error(
                        "Gemini vision provider rate limit error %d after %d attempts: %s",
                        resp.status_code,
                        total_attempts + 1,
                        resp.text,
                    )
                    raise ProviderError(
                        f"Dịch vụ AI trích xuất thuộc tính tạm thời không khả dụng: HTTP {resp.status_code}."
                    )

                if resp.status_code in TRANSIENT_HTTP_STATUS_CODES:
                    if self.fallback_model and not used_fallback and attempt < total_attempts:
                        logger.warning(
                            "Primary vision model '%s' returned HTTP %d (high demand/unavailable); falling back immediately to '%s'...",
                            active_model,
                            resp.status_code,
                            self.fallback_model,
                        )
                        active_model = self.fallback_model
                        used_fallback = True
                        continue
                    if attempt < total_attempts:
                        backoff = self.initial_backoff_seconds * (2 ** min(attempt, 3))
                        logger.warning(
                            "Gemini vision provider HTTP %d on attempt %d/%d; retrying in %.2fs...",
                            resp.status_code,
                            attempt + 1,
                            total_attempts + 1,
                            backoff,
                        )
                        time.sleep(backoff)
                        continue
                    logger.error(
                        "Gemini vision provider HTTP error %d after %d attempts: %s",
                        resp.status_code,
                        total_attempts + 1,
                        resp.text,
                    )
                    raise ProviderError(
                        f"Dịch vụ AI trích xuất thuộc tính tạm thời không khả dụng: HTTP {resp.status_code}."
                    )

                if resp.status_code >= 400:
                    logger.error("Gemini vision provider HTTP error %d: %s", resp.status_code, _safe_error_summary(resp))
                    raise ProviderError(
                        f"Dịch vụ AI trích xuất thuộc tính tạm thời không khả dụng: HTTP {resp.status_code}."
                    )

                data = resp.json()
                json_text = _extract_json_from_gemini_response(data)
                parsed_json = json.loads(json_text)
                validated = GeminiVisionOutput.model_validate(parsed_json)

                # Normalize domain-specific attributes
                attrs = dict(validated.attributes)
                try:
                    c_val = int(attrs.get("comfort_level", 3))
                    attrs["comfort_level"] = max(1, min(5, c_val))
                except (ValueError, TypeError):
                    attrs["comfort_level"] = 3

                try:
                    s_val = int(attrs.get("silhouette_level", 3))
                    attrs["silhouette_level"] = max(1, min(5, s_val))
                except (ValueError, TypeError):
                    attrs["silhouette_level"] = 3

                raw_len = str(attrs.get("length", "hip")).strip().lower()
                attrs["length"] = raw_len if raw_len in VALID_LENGTH_VALUES else "hip"

                if "functional_flags" in attrs and isinstance(attrs["functional_flags"], list):
                    attrs["functional_flags"] = normalize_functional_flags(attrs["functional_flags"])[0]
                else:
                    attrs["functional_flags"] = []

                # Ensure confidence scores are bounded in [0.0, 1.0]
                bounded_conf: dict[str, ConfidenceValue] = {
                    k: ConfidenceValue(max(0.0, min(1.0, float(v))))
                    for k, v in validated.field_confidence.items()
                }
                for field_key in ("comfort_level", "silhouette_level", "length"):
                    if field_key not in bounded_conf:
                        bounded_conf[field_key] = ConfidenceValue(0.50)

                return VisionExtractionResult(
                    attributes=attrs,
                    field_confidence=bounded_conf,
                    quality_warnings=validated.quality_warnings,
                )

            except httpx.TimeoutException as err:
                if self.fallback_model and not used_fallback and attempt < total_attempts:
                    logger.warning(
                        "Primary vision model '%s' timed out (%s); falling back immediately to '%s'...",
                        active_model,
                        err,
                        self.fallback_model,
                    )
                    active_model = self.fallback_model
                    used_fallback = True
                    continue
                logger.warning("Gemini vision provider request timed out: %s", err)
                raise TimeoutError("AI vision provider timed out.") from err
            except httpx.TransportError as err:
                if attempt < self.max_retries:
                    backoff = self.initial_backoff_seconds * (2 ** attempt)
                    logger.warning(
                        "Gemini vision provider transport error (%s) on attempt %d/%d; retrying in %.2fs...",
                        err,
                        attempt + 1,
                        self.max_retries + 1,
                        backoff,
                    )
                    time.sleep(backoff)
                    continue
                logger.error("Gemini vision provider network error after %d attempts: %s", self.max_retries + 1, err)
                raise ProviderError(f"Không thể kết nối đến dịch vụ AI: {err}") from err
            except ProviderError:
                raise
            except (json.JSONDecodeError, ValidationError) as parse_err:
                logger.error("Failed to parse/validate Gemini vision response: %s", parse_err)
                raise ProviderError("Dữ liệu thuộc tính trả về từ AI không hợp lệ.") from parse_err
            except Exception as err:
                logger.error("Unexpected error in Gemini vision provider: %s", err)
                raise ProviderError("Dịch vụ AI trích xuất thuộc tính gặp sự cố ngoài dự kiến.") from err

        raise ProviderError("Dịch vụ AI trích xuất thuộc tính không phản hồi sau các lần thử lại.")
