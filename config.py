"""Centralized business and runtime configuration for Maison Bistro.

Unverified real-world business details use explicit placeholders or environment
variables rather than invented claims.
"""

import os
from dataclasses import dataclass
from datetime import timezone, tzinfo
from zoneinfo import ZoneInfo


def _parse_hhmm(value: str, fallback: tuple[int, int]) -> tuple[int, int]:
    try:
        hh, mm = map(int, value.strip().split(":"))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh, mm
    except Exception:
        pass
    return fallback


@dataclass(frozen=True)
class BusinessConfig:
    brand_name: str = os.getenv("MAISON_BRAND_NAME", "Maison Bistro")
    tagline: str = os.getenv(
        "MAISON_TAGLINE", "3D Interactive Dining & Artisan Bakery"
    )
    address: str = os.getenv(
        "MAISON_ADDRESS", "Address pending verification (set MAISON_ADDRESS)"
    )
    country: str = os.getenv("MAISON_COUNTRY", "IN")
    timezone_name: str = os.getenv("MAISON_TIMEZONE", "Asia/Kolkata")
    currency_code: str = os.getenv("MAISON_CURRENCY", "INR")
    currency_symbol: str = os.getenv("MAISON_CURRENCY_SYMBOL", "₹")
    tax_rate: float = float(os.getenv("MAISON_TAX_RATE", "0.05"))
    tax_label: str = os.getenv("MAISON_TAX_LABEL", "Tax (GST 5%)")
    open_time: str = os.getenv("MAISON_OPEN_TIME", "08:00")
    close_time: str = os.getenv("MAISON_CLOSE_TIME", "22:30")
    reservation_duration_minutes: int = int(
        os.getenv("MAISON_RESERVATION_DURATION_MIN", "90")
    )
    opening_hours: str = os.getenv("MAISON_HOURS", "")
    phone_display: str = os.getenv(
        "MAISON_PHONE_DISPLAY", "Phone pending verification (set MAISON_PHONE_DISPLAY)"
    )
    whatsapp_number: str = os.getenv("MAISON_WHATSAPP_NUMBER", "")
    allowed_origins: str = os.getenv("MAISON_ALLOWED_ORIGINS", "")
    trust_proxy: bool = os.getenv("MAISON_TRUST_PROXY", "false").lower() == "true"
    env: str = os.getenv("MAISON_ENV", "development").lower()
    cookie_secure: bool = os.getenv("MAISON_COOKIE_SECURE", "auto").lower() == "true"
    # Pay-at-table is the only active mode unless a verified gateway is integrated
    payment_provider: str = "pay_at_table"

    @property
    def hours_display(self) -> str:
        if self.opening_hours:
            return self.opening_hours
        return f"{self.open_time} – {self.close_time} Daily"

    @property
    def open_minutes(self) -> int:
        hh, mm = _parse_hhmm(self.open_time, (8, 0))
        return hh * 60 + mm

    @property
    def close_minutes(self) -> int:
        hh, mm = _parse_hhmm(self.close_time, (22, 30))
        return hh * 60 + mm

    @property
    def tz(self) -> tzinfo:
        try:
            return ZoneInfo(self.timezone_name)
        except Exception:
            return timezone.utc

    @property
    def whatsapp_configured(self) -> bool:
        digits = "".join(ch for ch in self.whatsapp_number if ch.isdigit())
        return len(digits) >= 10

    @property
    def whatsapp_digits(self) -> str:
        return "".join(ch for ch in self.whatsapp_number if ch.isdigit())

    def public_dict(self) -> dict:
        return {
            "brand_name": self.brand_name,
            "tagline": self.tagline,
            "address": self.address,
            "country": self.country,
            "timezone": self.timezone_name,
            "currency_code": self.currency_code,
            "currency_symbol": self.currency_symbol,
            "tax_rate": self.tax_rate,
            "tax_label": self.tax_label,
            "open_time": self.open_time,
            "close_time": self.close_time,
            "reservation_duration_minutes": self.reservation_duration_minutes,
            "opening_hours": self.hours_display,
            "phone_display": self.phone_display,
            "whatsapp_configured": self.whatsapp_configured,
            "whatsapp_number": self.whatsapp_digits if self.whatsapp_configured else "",
            "payment_mode": "pay_at_table",
            "online_payment_configured": False,
        }


CONFIG = BusinessConfig()
