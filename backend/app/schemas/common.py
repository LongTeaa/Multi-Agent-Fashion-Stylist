from __future__ import annotations

from typing import Any, Generic, TypeVar
from pydantic import BaseModel, Field

DataT = TypeVar("DataT")


class SuccessResponse(BaseModel, Generic[DataT]):
    success: bool = True
    data: DataT


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: Any = None


class ErrorResponse(BaseModel):
    success: bool = False
    error: ErrorDetail


class AppException(Exception):
    """Base application exception mapping to standard API error envelopes."""

    status_code: int = 400
    code: str = "APPLICATION_ERROR"
    message: str = "Đã xảy ra lỗi trong quá trình xử lý."

    def __init__(
        self,
        message: str | None = None,
        code: str | None = None,
        status_code: int | None = None,
        details: Any = None,
    ) -> None:
        if message is not None:
            self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        self.details = details
        super().__init__(self.message)


class ValidationError(AppException):
    status_code: int = 422
    code: str = "VALIDATION_ERROR"
    message: str = "Dữ liệu không hợp lệ. Vui lòng kiểm tra lại."


class ForbiddenAssetError(AppException):
    status_code: int = 403
    code: str = "FORBIDDEN_ASSET"
    message: str = "Bạn không có quyền truy cập ảnh này."


class IngestionNotReadyError(AppException):
    status_code: int = 409
    code: str = "INGESTION_NOT_READY"
    message: str = "Ảnh vẫn đang được xử lý. Vui lòng thử lại sau."


class ItemNotFoundError(AppException):
    status_code: int = 404
    code: str = "ITEM_NOT_FOUND"
    message: str = "Không tìm thấy món đồ này."


class ProviderError(AppException):
    status_code: int = 502
    code: str = "PROVIDER_ERROR"
    message: str = "Dịch vụ tạm thời không khả dụng. Vui lòng thử lại sau."


class TryOnFailedError(AppException):
    status_code: int = 504
    code: str = "TRYON_FAILED"
    message: str = "Không thể tạo ảnh minh họa lúc này. Vui lòng thử lại sau."


class WardrobeEmptyError(AppException):
    status_code: int = 404
    code: str = "WARDROBE_EMPTY"
    message: str = "Tủ đồ của bạn chưa có trang phục. Hãy thêm quần áo trước nhé."


class NoCompleteOutfitError(AppException):
    status_code: int = 422
    code: str = "NO_COMPLETE_OUTFIT"
    message: str = "Tủ đồ hiện chưa đủ món để tạo một bộ trang phục hoàn chỉnh."


class OutfitNotFoundError(AppException):
    status_code: int = 404
    code: str = "OUTFIT_NOT_FOUND"
    message: str = "Không tìm thấy bộ trang phục này."


class IdempotencyConflictError(AppException):
    status_code: int = 409
    code: str = "IDEMPOTENCY_CONFLICT"
    message: str = "Idempotency key đã được sử dụng cho một yêu cầu khác."


class NotImplementedAppError(AppException):
    status_code: int = 501
    code: str = "NOT_IMPLEMENTED"
    message: str = "Chức năng đang được phát triển trong task tiếp theo."


class AuthenticationRequiredError(AppException):
    status_code: int = 401
    code: str = "UNAUTHENTICATED"
    message: str = "Vui lòng đăng nhập để tiếp tục."


class InvalidCredentialsError(AppException):
    status_code: int = 401
    code: str = "INVALID_CREDENTIALS"
    message: str = "Email hoặc mật khẩu không đúng."


class InvalidInviteCodeError(AppException):
    status_code: int = 422
    code: str = "INVALID_INVITE_CODE"
    message: str = "Mã mời không hợp lệ hoặc đã hết lượt dùng."


class EmailUnavailableError(AppException):
    status_code: int = 409
    code: str = "EMAIL_UNAVAILABLE"
    message: str = "Email này không dùng được để đăng ký. Vui lòng dùng email khác."


class TooManyLoginAttemptsError(AppException):
    status_code: int = 429
    code: str = "TOO_MANY_LOGIN_ATTEMPTS"
    message: str = "Bạn đã thử đăng nhập quá nhiều lần. Vui lòng thử lại sau ít phút."


class CrossSiteRequestError(AppException):
    status_code: int = 403
    code: str = "CROSS_SITE_REQUEST"
    message: str = "Yêu cầu không hợp lệ. Vui lòng tải lại trang và thử lại."


class QuotaExceededError(AppException):
    status_code: int = 429
    code: str = "QUOTA_EXCEEDED"
    message: str = "Bạn đã dùng hết lượt cho hôm nay. Vui lòng quay lại vào ngày mai."


class AvatarCheckUnavailableError(AppException):
    status_code: int = 503
    code: str = "AVATAR_CHECK_UNAVAILABLE"
    message: str = "Chưa kiểm tra được ảnh lúc này nên ảnh chưa được lưu. Vui lòng thử lại sau."
