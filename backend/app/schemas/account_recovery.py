from __future__ import annotations

from pydantic import BaseModel, EmailStr, Field


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(min_length=32, max_length=512)
    password: str = Field(min_length=10, max_length=128)


class PasswordResetRequestResponse(BaseModel):
    message: str


class AuthCapabilitiesResponse(BaseModel):
    password_reset_available: bool
