"""Pydantic request validation models for Maison Bistro."""

import re
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from config import CONFIG

PHONE_RE = re.compile(r"^\+?[0-9\s\-()]{10,18}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

OrderStatus = Literal[
    "PENDING",
    "CONFIRMED",
    "PREPARING",
    "READY",
    "COMPLETED",
    "CANCELLED",
]


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(..., min_length=4, max_length=128)


class CartAddRequest(BaseModel):
    session_id: str = Field(default="table-14", min_length=1, max_length=64)
    menu_item_id: int = Field(..., gt=0)
    quantity: int = Field(default=1, ge=1, le=20)
    notes: str = Field(default="", max_length=200)


class CartUpdateRequest(BaseModel):
    quantity: int = Field(..., ge=0, le=20)
    notes: Optional[str] = Field(default=None, max_length=200)


class OrderCreateRequest(BaseModel):
    session_id: str = Field(default="table-14", min_length=1, max_length=64)
    table_number: str = Field(default="Table 14", min_length=1, max_length=32)
    tip_percent: float = Field(default=0.0, ge=0.0, le=50.0)
    idempotency_key: Optional[str] = Field(default=None, min_length=8, max_length=80)


class OrderStatusUpdateRequest(BaseModel):
    status: OrderStatus


class MenuAvailabilityUpdate(BaseModel):
    is_available: bool


class ReservationCreateRequest(BaseModel):
    guest_name: str = Field(..., min_length=2, max_length=100)
    guest_phone: str = Field(..., min_length=10, max_length=20)
    party_size: int = Field(..., ge=1, le=16)
    reservation_date: str = Field(..., min_length=10, max_length=10)
    reservation_time: str = Field(..., min_length=5, max_length=5)
    seating_preference: str = Field(default="Oak Dining Room", max_length=60)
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
        if hh < 8 or (hh == 22 and mm > 30) or hh > 22:
            raise ValueError("Reservations are available between 08:00 and 22:30")
        return v
