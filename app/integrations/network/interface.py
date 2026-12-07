"""The contract between the BSS and the network.

A command is sent with an idempotency key (the id of the BSS command): the network must
answer a repeated key with the first answer. `send` returns a `CommandStatus`: `completed`
when the network confirms at once, or an open TMF641 state (`acknowledged`, ...) with the
network's reference when it accepts the command and finishes later; the BSS then asks
`command_status` until it is `completed` or `failed`. `NetworkRefused` is a refusal (final)
and `NetworkTemporary` means the answer is not known or the network could not be reached
(the BSS sends again with the same key, or asks again; it never resends an accepted one).
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

COMMANDS = (
    "activate",
    "suspend",
    "restore",
    "deactivate",
    "change_profile",
    "swap_sim",
    "update_e911",
)


@dataclass(frozen=True)
class EsimProfile:
    """A generated eSIM profile: identities and activation code parts. Never Ki or OPc."""

    iccid: str
    imsi: str
    smdp_address: str
    matching_id: str


# TMF641 v4.2.0 ServiceOrderStateType: what the network may say of an accepted command.
SERVICE_ORDER_STATES = (
    "acknowledged",
    "rejected",
    "pending",
    "held",
    "inProgress",
    "cancelled",
    "completed",
    "failed",
    "partial",
    "assessingCancellation",
    "pendingCancellation",
)
# The answer is final only when `completed` or `failed`; an adapter maps the provider's other
# final states (rejected, cancelled, partial) to `failed`.
FINAL_STATES = ("completed", "failed")
OPEN_STATES = ("acknowledged", "pending", "held", "inProgress", "assessingCancellation",
               "pendingCancellation")  # fmt: skip


@dataclass(frozen=True)
class CommandStatus:
    """The network's answer to a command: `completed` (confirmed), `failed` (refused: `code`,
    `reason`) or an open state of OPEN_STATES (accepted, not finished: `reference` names the
    command at the network for `command_status`)."""

    state: str
    reference: str | None = None
    code: str | None = None
    reason: str | None = None


COMPLETED = CommandStatus("completed")


@dataclass(frozen=True)
class PortStatus:
    """The carrier's view of a port-in: `pending`, `completed` or `rejected` (code, reason)."""

    state: str
    reference: str | None = None
    code: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class PortOutRequest:
    """A port-out the carrier reports: its own reference, the number and the PIN given."""

    reference: str
    msisdn: str
    pin: str


@dataclass(frozen=True)
class UsageRecord:
    """One usage record of the network's feed. `id` is the network's own record id (the
    BSS stores it once); `kind` is data (quantity in bytes), voice (seconds) or sms
    (messages); the line is named by its MSISDN and/or IMSI."""

    id: str
    kind: str
    quantity: int
    event_at: datetime
    msisdn: str | None = None
    imsi: str | None = None
    roaming: bool = False
    throttled: bool = False
    international: bool = False  # voice or SMS to a non-US destination (#200)


@dataclass(frozen=True)
class DeviceCheck:
    """The network's verdict on a device: `compatible`, `incompatible` or `unknown`, with
    the reasons (bands, lock, VoLTE) as short sentences."""

    result: str
    reasons: tuple[str, ...] = ()


class NumberPoolExhausted(Exception):
    """The carrier has no more numbers for the area code."""


class NetworkRefused(Exception):
    """The network refused the command: final, the order item fails."""

    def __init__(self, reason: str, code: str = "networkRefused"):
        super().__init__(reason)
        self.reason = reason
        self.code = code


class NetworkTemporary(Exception):
    """A transport or temporary error: the same command is sent again later."""


class NetworkAdapter(Protocol):
    def send(self, key: str, command: str, request: dict[str, Any]) -> CommandStatus:
        """Send a command (idempotent on `key`): `completed`, or an open state with the
        network's reference when it finishes later."""
        ...

    def command_status(self, key: str, reference: str) -> CommandStatus:
        """The state of an accepted command: `completed`, `failed` or still open. A read: it
        may be asked again. Raises `NetworkTemporary` when the network cannot answer."""
        ...

    def generate_esim_profiles(self, batch: str, count: int) -> list[EsimProfile]:
        """Ask the network for `count` fresh eSIM profiles (an operator request: nothing
        of a line changes; a real adapter may later make this asynchronous)."""
        ...

    def request_numbers(self, area_code: str, count: int) -> list[str]:
        """Ask the carrier for `count` numbers of the area code (E.164 digits, with the
        country code). Raises `NumberPoolExhausted`, or `NetworkTemporary` when unavailable."""
        ...

    def submit_port_in(self, key: str, request: dict[str, Any]) -> PortStatus:
        """Submit a port-in (idempotent on `key`); the answer is usually `pending`."""
        ...

    def port_in_status(self, reference: str) -> PortStatus: ...

    def port_out_requests(self) -> list[PortOutRequest]:
        """New port-outs the carrier reports (each is returned until `answer_port_out`
        acknowledges it; the BSS ignores a reference it already recorded)."""
        ...

    def answer_port_out(
        self, key: str, reference: str, approved: bool, reason: str | None = None
    ) -> None:
        """Our answer to a port-out request, idempotent on `key`."""
        ...

    def check_device(self, imei: str) -> DeviceCheck:
        """Whether the device works on the network. A read-only question: it may be asked
        again. Raises `NetworkTemporary` when the network cannot answer (the BSS treats
        that as `unknown`)."""
        ...

    def usage_records(self, limit: int) -> list[UsageRecord]:
        """Up to `limit` records of the usage feed that the BSS has not acknowledged (the
        same record may come again until `ack_usage`; the BSS stores each id once)."""
        ...

    def ack_usage(self, ids: list[str]) -> None:
        """The BSS has stored these records: the network need not send them again."""
        ...
