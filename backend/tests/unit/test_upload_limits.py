from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image

from app.schemas.common import ValidationError
from app.services.upload_validation import MAX_STORED_DIMENSION, validate_image_bytes


def _encoded(size: tuple[int, int], fmt: str = "JPEG") -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, (120, 80, 60)).save(buffer, format=fmt)
    return buffer.getvalue()


def test_a_very_large_photo_is_downscaled_before_storage() -> None:
    validated = validate_image_bytes(_encoded((6000, 4000)))
    assert (validated.width, validated.height) == (MAX_STORED_DIMENSION, 2731)
    with Image.open(BytesIO(validated.raw_bytes)) as stored:
        assert stored.size == (MAX_STORED_DIMENSION, 2731)
        assert stored.format == "JPEG"
    assert validated.size_bytes == len(validated.raw_bytes)


def test_an_image_above_the_pixel_limit_is_rejected() -> None:
    with pytest.raises(ValidationError) as error:
        validate_image_bytes(_encoded((8100, 8100), "PNG"))
    assert error.value.details["max_pixels"] == 64_000_000


def test_a_normal_photo_is_kept_byte_for_byte() -> None:
    raw = _encoded((1600, 1200))
    assert validate_image_bytes(raw).raw_bytes == raw
