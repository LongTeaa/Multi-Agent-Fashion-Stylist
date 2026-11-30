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
    invite_code: str = Field(min_length=1, max_length=128)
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


class SignOutResponseData(BaseModel):
    signed_out: bool = True
