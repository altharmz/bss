"""Shared validation and request construction for saved-card charges."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from app.repository._sql import Row


def charge_request(method: Row, amount: Decimal, currency: str, purpose: str) -> dict[str, Any]:
    """What is sent to the gateway, built once and kept; every retry resends it unchanged."""
    return {
        "token": method["gateway_token"],
        "amount": amount,
        "currency": currency,
        "paymentMethodId": str(method["id"]),
        "purpose": purpose,
    }


def usable(method: Row | None, now: datetime) -> str | None:
    """Why this card cannot be charged, or None."""
    if method is None or method["status"] != "active":
        return "the payment method does not exist or was removed"
    if method["expiration_date"] is not None and method["expiration_date"] <= now:
        return "the card has expired"
    return None
