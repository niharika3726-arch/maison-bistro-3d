"""Pydantic request validation models for Maison Bistro."""

import re
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from config import CONFIG

PHONE_RE = re.compile(r"^\+?[0-9\s\-()]{10,18}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,40}$")

OrderStatus = Literal[
    "PENDING",
    "CONFIRMED",
    "PREPARING",
    "READY",
    "COMPLETED",
    "CANCELLED",
]

PaymentStatus = Literal[
    "PAY_AT_TABLE",
    "PAID",
    "REFUNDED",
]

StaffRole = Literal["admin", "kitchen"]

SeatingArea = Literal[
    "Oak Dining Room",
    "Sunset Terrace",
    "Chef's Wood-Fired Counter",
]


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(..., min_length=4, max_length=128)


class StaffUserCreateRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=40)
    display_name: str = Field(..., min_length=2, max_length=80)
    role: StaffRole
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        v = v.strip().lower()
        if not USERNAME_RE.match(v):
            raise ValueError("Username must be 3–40 letters, digits, dots, underscores, or hyphens")
        return v


class StaffUserStatusUpdate(BaseModel):
    is_active: bool


class CartAddRequest(BaseModel):
    session_id: str = Field(..., min_length=3, max_length=80)
    menu_item_id: int = Field(..., gt=0)
    quantity: int = Field(default=1, ge=1, le=20)
    notes: str = Field(default="", max_length=200)


class CartUpdateRequest(BaseModel):
    quantity: int = Field(..., ge=0, le=20)
    notes: Optional[str] = Field(default=None, max_length=200)


class OrderCreateRequest(BaseModel):
    session_id: str = Field(..., min_length=3, max_length=80)
    table_number: Optional[str] = Field(default=None, max_length=32)
    tip_percent: float = Field(default=0.0, ge=0.0, le=50.0)
    idempotency_key: Optional[str] = Field(default=None, min_length=8, max_length=80)


class OrderStatusUpdateRequest(BaseModel):
    status: OrderStatus


class OrderPaymentUpdateRequest(BaseModel):
    payment_status: PaymentStatus


class MenuAvailabilityUpdate(BaseModel):
    is_available: bool


class MenuItemEditRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    description: Optional[str] = Field(default=None, min_length=4, max_length=400)
    price: Optional[float] = Field(default=None, gt=0, le=500000)
    price_minor: Optional[int] = Field(default=None, ge=100, le=10_000_000)
    is_veg: Optional[bool] = None
    allergens: Optional[str] = Field(default=None, max_length=200)
    is_available: Optional[bool] = None


class ReservationCreateRequest(BaseModel):
    guest_name: str = Field(..., min_length=2, max_length=100)
    guest_phone: str = Field(..., min_length=10, max_length=20)
    party_size: int = Field(..., ge=1, le=16)
    reservation_date: str = Field(..., min_length=10, max_length=10)
    reservation_time: str = Field(..., min_length=5, max_length=5)
    seating_preference: SeatingArea = Field(default="Oak Dining Room")
    special_requests: str = Field(default="", max_length=300)

    @field_validator("guest_name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        cleaned = " ".join(v.split())
        if len(cleaned) < 2:
            raise ValueError("Please enter a valid guest name")
        return cleaned

    @field_validator("guest_phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        v = v.strip()
        if not PHONE_RE.match(v):
            raise ValueError("Enter a valid phone number (10–15 digits, optional +country code)")
        digits = "".join(ch for ch in v if ch.isdigit())
        if len(digits) < 10 or len(digits) > 15:
            raise ValueError("Phone number must contain between 10 and 15 digits")
        return v

    @field_validator("reservation_date")
    @classmethod
    def validate_date(cls, v: str) -> str:
        try:
            d = datetime.strptime(v, "%Y-%m-%d").date()
        except ValueError:
            raise ValueError("Date must use YYYY-MM-DD format")
        today = datetime.now(CONFIG.tz).date()
        if d < today:
            raise ValueError("Reservations cannot be made for past dates")
        return v

    @field_validator("reservation_time")
    @classmethod
    def validate_time(cls, v: str) -> str:
        if not TIME_RE.match(v):
            raise ValueError("Time must use 24-hour HH:MM format")
        hh, mm = map(int, v.split(":"))
        mins = hh * 60 + mm
        if mins < CONFIG.open_minutes or mins > CONFIG.close_minutes:
            raise ValueError(
                f"Reservations are available between {CONFIG.open_time} and {CONFIG.close_time}"
            )
        return v

    @model_validator(mode="after")
    def validate_not_past_datetime(self) -> "ReservationCreateRequest":
        now = datetime.now(CONFIG.tz)
        dt = datetime.strptime(
            f"{self.reservation_date} {self.reservation_time}", "%Y-%m-%d %H:%M"
        ).replace(tzinfo=CONFIG.tz)
        if dt <= now:
            raise ValueError("Selected reservation time has already passed today")
        return self


class ReservationCancelRequest(BaseModel):
    guest_phone: Optional[str] = Field(default=None, max_length=20)
