from typing import Literal, Optional
from pydantic import BaseModel, Field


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
    tip_percent: float = Field(default=18.0, ge=0.0, le=100.0)


class OrderStatusUpdateRequest(BaseModel):
    status: Literal["CONFIRMED", "PREPARING", "SERVED"]


class ReservationCreateRequest(BaseModel):
    guest_name: str = Field(..., min_length=2, max_length=100)
    guest_email: str = Field(..., min_length=5, max_length=120)
    party_size: int = Field(..., ge=1, le=16)
    reservation_date: str = Field(..., min_length=8, max_length=20)
    reservation_time: str = Field(..., min_length=3, max_length=20)
    seating_preference: str = Field(default="Oak Dining Room", max_length=60)
    special_requests: str = Field(default="", max_length=300)
