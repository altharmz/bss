"""Deterministic stand-in for the payment gateway.

Test values (the card token): `tok_decline` is declined, `tok_fail` cannot be prepared (a
temporary error) until `recover()` is called for it; any other token succeeds.
Saving a card from a token alone (`card`: TMF670 and self-care) knows only the documented test
tokens of `CARDS`: `tok_visa`, `tok_mastercard`, `tok_decline` and `tok_fail`; any other token
is rejected. A test token followed by `_` and any suffix (`tok_visa_7f3a`) is another token for
the same test card, as a real gateway issues a new token each time a card is entered (#523).
A repeated key gets the
first reference, and a reference charged again counts as one charge in `charges`. The
reference itself says whether the card is declined, so a charge prepared before the process
restarted is still answered. A reference that is not the stub's (a charge sent to Stripe before
a switch back) is never answered: the stub knows nothing about that money (#924). The BSS reads
`result` on the worker's next wake-up after the charge was confirmed.
"""

from decimal import Decimal

from app.integrations.payment.interface import Card, CardRejected, ChargeResult, PaymentTemporary

DECLINE_TOKEN = "tok_decline"  # noqa: S105
FAIL_TOKEN = "tok_fail"  # noqa: S105
# the test cards a token stands for (no expiry: the stub's cards never expire)
CARDS = {
    "tok_visa": Card("visa", "4242"),
    "tok_mastercard": Card("mastercard", "4444"),
    DECLINE_TOKEN: Card("visa", "0002"),
    FAIL_TOKEN: Card("visa", "0341"),
}


def base_token(token: str) -> str:
    """The documented test token a token stands for (itself when it has no known prefix)."""
    return next((known for known in CARDS if token.startswith(f"{known}_")), token)


REF = "stub_ch_"
DECLINED_REF = "_declined"


class StubPayment:
    def __init__(self) -> None:
        self.prepared: dict[str, tuple[str, Decimal, str]] = {}  # by reference
        # by command, once the money is taken; None: prepared before the process restarted
        self.charges: dict[str, tuple[str, Decimal, str] | None] = {}
        self.attempts: list[str] = []  # every call to prepare, repeated keys included
        self.refunds: dict[str, tuple[str, Decimal]] = {}
        self.recovered: set[str] = set()

    def reset(self) -> None:
        self.prepared.clear()
        self.charges.clear()
        self.attempts.clear()
        self.refunds.clear()
        self.recovered.clear()

    def recover(self, token: str) -> None:
        self.recovered.add(token)

    def card(self, token: str) -> Card:
        if base_token(token) not in CARDS:
            raise CardRejected("stub: unknown test token")
        return CARDS[base_token(token)]

    def prepare(self, key: str, token: str, amount: Decimal, currency: str) -> str:
        self.attempts.append(key)
        if base_token(token) == FAIL_TOKEN and token not in self.recovered:
            raise PaymentTemporary(f"stub: the gateway is unavailable for {token}")
        first = next((ref for ref in self.prepared if self._key(ref) == key), None)
        if first is not None:
            return first
        ref = f"{REF}{key}{DECLINED_REF if base_token(token) == DECLINE_TOKEN else ''}"
        self.prepared[ref] = (token, amount, currency)
        return ref

    def charge(self, gateway_ref: str) -> None:
        self._ours(gateway_ref)
        self.charges.setdefault(self._key(gateway_ref), self.prepared.get(gateway_ref))

    def result(self, gateway_ref: str) -> ChargeResult | None:
        self._ours(gateway_ref)
        if self._key(gateway_ref) not in self.charges:
            return ChargeResult("unconfirmed")
        if gateway_ref.endswith(DECLINED_REF):
            return ChargeResult("declined", reason="card_declined: the card was declined")
        return ChargeResult("succeeded")

    @staticmethod
    def _ours(gateway_ref: str) -> None:
        if not gateway_ref.startswith(REF):
            raise PaymentTemporary(f"stub: {gateway_ref} is a charge of another gateway")

    @staticmethod
    def _key(gateway_ref: str) -> str:
        return gateway_ref.removeprefix(REF).removesuffix(DECLINED_REF)

    def refund(self, key: str, gateway_ref: str, amount: Decimal) -> str:
        self.refunds.setdefault(key, (gateway_ref, amount))
        return f"stub_re_{key}"
