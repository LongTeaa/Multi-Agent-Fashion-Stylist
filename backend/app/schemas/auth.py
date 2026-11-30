from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


def _check_email(value: str) -> str:
    trimmed = value.strip()
    local, _, domain = trimmed.partition("@")
    if not local or "." not in domain or " " in trimmed:
        raise ValueError("Email không hợp lệ.")
    return trimmed


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)
    # Required only when REGISTRATION_MODE=invite.
    invite_code: str | None = Field(default=None, max_length=128)
    full_name: str | None = Field(default=None, max_length=200)

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: str) -> str:
        return _check_email(value)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: str) -> str:
        return _check_email(value)


class AccountResponseData(BaseModel):
    user_id: str
    email: str | None
    full_name: str | None
    auth_mode: Literal["header", "session"]
    email_verified: bool = False


class RegisterResponseData(AccountResponseData):
    # True: no session yet; the account is signed in after the emailed link is opened.
    verification_required: bool


class AuthConfigResponseData(BaseModel):
    registration_mode: Literal["invite", "open"]
    email_verification_required: bool


class EmailRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: str) -> str:
        return _check_email(value)


class TokenRequest(BaseModel):
    token: str = Field(min_length=10, max_length=128)


class PasswordResetRequest(TokenRequest):
    password: str = Field(min_length=1, max_length=128)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class AccountDeletionRequest(BaseModel):
    password: str = Field(min_length=1, max_length=128)


class AcceptedResponseData(BaseModel):
    # Always true: the response does not reveal whether an email was sent.
    accepted: bool = True


class SignOutResponseData(BaseModel):
    signed_out: bool = True
