"""Pydantic schemas for request validation and typed API responses."""

from datetime import date, datetime
import re
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,64}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
VALID_ROLES = ("admin", "marketing_manager", "inventory_manager", "campaign_approver", "business_analyst")


def _validate_strong_password(v: str) -> str:
    if len(v) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if not any(c.isupper() for c in v) or not any(c.islower() for c in v) or not any(c.isdigit() for c in v):
        raise ValueError("Password must include at least one uppercase letter, one lowercase letter, and one digit.")
    return v


class LoginRequest(BaseModel):
    username: str = Field(min_length=2, max_length=160)
    password: str = Field(min_length=4, max_length=128)


class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=2, max_length=120)
    username: str = Field(min_length=3, max_length=64)
    email: str = Field(min_length=5, max_length=160)
    password: str = Field(min_length=8, max_length=128)
    confirm_password: str | None = Field(default=None, max_length=128)
    requested_role: Literal["business_analyst", "marketing_manager", "inventory_manager", "campaign_approver"] = "business_analyst"

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, v: str) -> str:
        cleaned = " ".join(v.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Full name must be at least 2 characters.")
        return cleaned

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if not USERNAME_RE.match(cleaned):
            raise ValueError("Username must be 3-64 characters using letters, numbers, '.', '_', or '-'.")
        return cleaned

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if not EMAIL_RE.match(cleaned):
            raise ValueError("Please enter a valid email address.")
        return cleaned

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        return _validate_strong_password(v)

    @model_validator(mode="after")
    def validate_confirm_password(self):
        if self.confirm_password is not None and self.password != self.confirm_password:
            raise ValueError("Password and confirmation password do not match.")
        return self


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=4, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)
    confirm_new_password: str | None = Field(default=None, max_length=128)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, v: str) -> str:
        return _validate_strong_password(v)

    @model_validator(mode="after")
    def validate_passwords_match_and_differ(self):
        if self.confirm_new_password is not None and self.new_password != self.confirm_new_password:
            raise ValueError("New password and confirmation password do not match.")
        if self.new_password == self.current_password:
            raise ValueError("New password must be different from your current password.")
        return self


class DemoLoginRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)


class AdminCreateUserRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    username: str = Field(min_length=3, max_length=64)
    email: str = Field(min_length=5, max_length=160)
    role: Literal["admin", "marketing_manager", "inventory_manager", "campaign_approver", "business_analyst"]
    temporary_password: str = Field(min_length=8, max_length=128)
    must_change_password: bool = True

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, v: str) -> str:
        cleaned = " ".join(v.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Full name must be at least 2 characters.")
        return cleaned

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if not USERNAME_RE.match(cleaned):
            raise ValueError("Username must be 3-64 characters using letters, numbers, '.', '_', or '-'.")
        return cleaned

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if not EMAIL_RE.match(cleaned):
            raise ValueError("Please enter a valid email address.")
        return cleaned

    @field_validator("temporary_password")
    @classmethod
    def validate_temp_pw(cls, v: str) -> str:
        return _validate_strong_password(v)


class AdminUserUpdateRequest(BaseModel):
    role: Literal["admin", "marketing_manager", "inventory_manager", "campaign_approver", "business_analyst"]
    is_active: bool | None = None
    unlock_account: bool = False


class AdminResetAccessRequest(BaseModel):
    new_temporary_password: str = Field(min_length=8, max_length=128)
    must_change_password: bool = True

    @field_validator("new_temporary_password")
    @classmethod
    def validate_reset_pw(cls, v: str) -> str:
        return _validate_strong_password(v)


class UserResponse(BaseModel):
    id: int
    username: str
    email: str | None = None
    full_name: str
    role: str
    requested_role: str | None = None
    is_active: bool
    must_change_password: bool = False
    failed_login_attempts: int = 0
    is_locked: bool = False
    created_at: datetime | None = None


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    user: UserResponse


class OptimizeRequest(BaseModel):
    product_id: int = Field(gt=0)
    region_id: int = Field(gt=0)
    segment_id: int = Field(gt=0)
    season_name: str = Field(default="Festive Shopping", min_length=2, max_length=40)
    marketing_cost: float = Field(default=2500.0, ge=0.0, le=500000.0)
    start_date: date | None = None
    allow_clearance: bool = False
    persist_recommendation: bool = True


class CampaignCreateRequest(BaseModel):
    name: str = Field(min_length=3, max_length=160)
    product_id: int = Field(gt=0)
    region_id: int = Field(gt=0)
    segment_id: int = Field(gt=0)
    season_name: str = Field(default="Festive Shopping", min_length=2, max_length=40)
    discount_pct: float = Field(ge=0.0, le=50.0)
    marketing_cost: float = Field(default=2500.0, ge=0.0, le=500000.0)
    start_date: date
    end_date: date | None = None
    allow_clearance: bool = False
    rationale: str = Field(default="", max_length=500)

    @field_validator("discount_pct")
    @classmethod
    def check_discount_step(cls, v: float) -> float:
        if v < 0 or v > 50:
            raise ValueError("Discount must be between 0% and 50%.")
        return round(float(v), 2)


class CampaignDecisionRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class InventoryUpdateRequest(BaseModel):
    physical_stock: int = Field(ge=0, le=1000000)
    safety_stock: int | None = Field(default=None, ge=0, le=100000)
    expected_version: int = Field(ge=1)
    note: str = Field(default="Manual inventory adjustment", max_length=240)


class DemandSignalUpdateRequest(BaseModel):
    region_id: int = Field(gt=0)
    category: str = Field(min_length=2, max_length=64)
    demand_index: float = Field(ge=0.2, le=3.5)
    seasonal_multiplier: float = Field(ge=0.5, le=3.0)
    season_name: str = Field(default="Festive Shopping", min_length=2, max_length=40)
    trend_note: str = Field(default="Updated regional demand signal", max_length=240)


class AssistantQueryRequest(BaseModel):
    query: str = Field(min_length=2, max_length=1000)
    product_id: int | None = Field(default=None, gt=0)
    region_id: int | None = Field(default=None, gt=0)
    segment_id: int | None = Field(default=None, gt=0)
    top_k: int = Field(default=4, ge=1, le=8)


class DevResetRequest(BaseModel):
    confirm_reset: bool = False
    reason: str = Field(default="Developer demo reset", max_length=200)


class GenericMessage(BaseModel):
    status: str
    message: str
    data: dict[str, Any] | None = None
