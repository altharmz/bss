"""The contract between the BSS and the payment gateway.

A charge has two steps, so that a repeated request never charges twice, however late it comes:

- `prepare` creates the charge at the gateway without taking money and returns the gateway's
  reference to it. The BSS stores the reference before it goes on. A prepare whose answer was
  lost is simply repeated: a charge that was prepared and never confirmed takes no money.
- `charge` confirms that one reference. The gateway takes the money of a reference at most
  once, whatever the number of calls.

`result` reads the charge by its reference. `prepare` and `charge` raise `PaymentDeclined`
when the gateway refuses for good and `PaymentTemporary` when the answer is not known. After a
`charge` without an answer the money may be taken: the BSS reads `result` and confirms the same
reference again only when that says `unconfirmed`.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol


class PaymentDeclined(Exception):
    """The card was declined: final. Nothing is charged, and the charge can never succeed later
    (a card that needs the customer present counts as declined; the adapter cancels it)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class PaymentTemporary(Exception):
    """A transport or temporary error: the answer is not known."""


class PaymentUnreachable(PaymentTemporary):
    """No answer at all (no connection, a timeout). Each one costs the caller the timeout, so
    the worker leaves the other charges for its next wake-up after a few in a row."""


class CardRejected(Exception):
    """The gateway does not know the token or will not keep the card: nothing is saved."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Card:
    """What the gateway tells about a token from its client-side form: never the number."""

    brand: str | None
    last_four: str | None
    expires: datetime | None = None


@dataclass(frozen=True)
class ChargeResult:
    """`unconfirmed`: the gateway has the charge, was not told to take the money, and has not."""

    status: Literal["succeeded", "declined", "unconfirmed"]
    reason: str | None = None


class PaymentAdapter(Protocol):
    def card(self, token: str) -> Card:
        """The card behind a token (TMF670 and self-care save a card from the token alone);
        raises CardRejected for a token the gateway does not accept."""
        ...

    def prepare(self, key: str, token: str, amount: Decimal, currency: str) -> str:
        """Create the charge of the command `key` without taking money; returns its reference.
        A repeated key may answer another reference: only a stored one is ever confirmed."""
        ...

    def charge(self, gateway_ref: str) -> None:
        """Take the money of a prepared charge, at most once per reference."""
        ...

    def result(self, gateway_ref: str) -> ChargeResult | None:
        """None while the gateway has not decided."""
        ...

    def refund(self, key: str, gateway_ref: str, amount: Decimal) -> str:
        """Refund (part of) a confirmed charge; returns the refund's reference."""
        ...
