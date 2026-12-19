"""Centralized business and runtime configuration for Maison Bistro.

Unverified real-world business details use explicit placeholders or environment
variables rather than invented claims. Set these variables in your `.env` file
or Render dashboard before going live.
"""

import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo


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
    # Default tax rate as percentage basis points (e.g., 5.0% GST = 0.05)
    tax_rate: float = float(os.getenv("MAISON_TAX_RATE", "0.05"))
    tax_label: str = os.getenv("MAISON_TAX_LABEL", "Tax (GST 5%)")
    opening_hours: str = os.getenv("MAISON_HOURS", "08:00 – 22:30 Daily")
    phone_display: str = os.getenv(
        "MAISON_PHONE_DISPLAY", "Set MAISON_PHONE_DISPLAY"
    )
    whatsapp_number: str = os.getenv("MAISON_WHATSAPP_NUMBER", "")
    # Comma-separated allowed CORS origins in production
    allowed_origins: str = os.getenv("MAISON_ALLOWED_ORIGINS", "")
    # Security flags
    env: str = os.getenv("MAISON_ENV", "development")
    cookie_secure: bool = os.getenv("MAISON_COOKIE_SECURE", "auto") == "true"
    # Optional payment gateway credentials (never exposed to frontend)
    payment_provider: str = os.getenv("MAISON_PAYMENT_PROVIDER", "pay_at_table")
    razorpay_key_id: str = os.getenv("RAZORPAY_KEY_ID", "")
    razorpay_key_secret: str = os.getenv("RAZORPAY_KEY_SECRET", "")
    stripe_secret_key: str = os.getenv("STRIPE_SECRET_KEY", "")
    stripe_webhook_secret: str = os.getenv("STRIPE_WEBHOOK_SECRET", "")

    @property
    def tz(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.timezone_name)
        except Exception:
            return ZoneInfo("UTC")

    @property
    def whatsapp_configured(self) -> bool:
        digits = "".join(ch for ch in self.whatsapp_number if ch.isdigit())
        return len(digits) >= 10

    @property
    def whatsapp_digits(self) -> str:
        return "".join(ch for ch in self.whatsapp_number if ch.isdigit())

    @property
    def online_payment_configured(self) -> bool:
        if self.payment_provider == "razorpay":
            return bool(self.razorpay_key_id and self.razorpay_key_secret)
        if self.payment_provider == "stripe":
            return bool(self.stripe_secret_key)
        return False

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
            "opening_hours": self.opening_hours,
            "phone_display": self.phone_display,
            "whatsapp_configured": self.whatsapp_configured,
            "whatsapp_number": self.whatsapp_digits if self.whatsapp_configured else "",
            "payment_mode": (
                self.payment_provider if self.online_payment_configured else "pay_at_table"
            ),
            "online_payment_configured": self.online_payment_configured,
        }


CONFIG = BusinessConfig()
