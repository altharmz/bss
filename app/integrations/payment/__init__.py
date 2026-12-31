"""The payment gateway adapter: the interface, its stub and Stripe in test mode.

`BSS_PAYMENT_ADAPTER` selects the implementation at startup (`stub`, the default, or
`stripe`, #922); an unknown value fails startup (app/config.py) and `adapter()`.
docs/decisions/payments.md.
"""

from app.config import settings
from app.integrations.payment.interface import (
    Card,
    CardRejected,
    ChargeResult,
    PaymentAdapter,
    PaymentDeclined,
    PaymentTemporary,
    PaymentUnreachable,
)

__all__ = [
    "Card",
    "CardRejected",
    "ChargeResult",
    "PaymentAdapter",
    "PaymentDeclined",
    "PaymentTemporary",
    "PaymentUnreachable",
    "adapter",
]

_ADAPTERS: dict[str, PaymentAdapter] = {}


def adapter() -> PaymentAdapter:
    name = settings.payment_adapter
    if name not in _ADAPTERS:
        if name == "stub":
            from app.integrations.payment.stub import StubPayment

            _ADAPTERS[name] = StubPayment()
        elif name == "stripe":
            from app.integrations.payment.stripe import StripePayment

            _ADAPTERS[name] = StripePayment(
                settings.stripe_secret_key, timeout=settings.stripe_timeout
            )
        else:
            raise ValueError(f"unknown BSS_PAYMENT_ADAPTER {name!r}")
    return _ADAPTERS[name]
