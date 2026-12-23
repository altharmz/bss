"""TMF641 v4.2.0 service ordering client: the network partner (or an MVNE in front of it) as a
TMF641 provider, `BSS_NETWORK_ADAPTER=tmf641` (#661, docs/decisions/network.md).

`send` posts a `ServiceOrder_Create` built from the retained request: `externalId` = the
command key, `requestedStartDate` = the command's due date (00:00 in BILLING_TZ, sent as
UTC), `serviceOrderItem` = the retained item with the line identifiers added to its
`serviceCharacteristic` (the profile is already there); the adapter's envelope (`msisdn`,
`profile`, ...) is not sent. The body is checked against the vendored schema first: one that
does not conform is a BSS bug and is never sent (`ValueError`, an unknown outcome to the
worker).

TMF641 has no idempotency key, and the adapter cannot tell a first send from a resend after
a lost answer, so every send first asks `GET /serviceOrder?externalId=<key>` and adopts an
order found instead of posting a second one. `command_status` reads
`GET /serviceOrder/{id}`.

States: `completed` -> completed; `failed` and `rejected` -> failed with the code of the
first `errorMessage` (else `networkRefused`), as is a 400 or 422 answer to the POST;
`cancelled` and `partial` (one item per order: should not happen) -> failed with that state
as the code; the open states stay open. A transport error, a timeout, a 5xx or any other
answer is `NetworkTemporary`.

Service ordering is all a TMF641 partner offers: numbers, porting, eSIM profiles and the
device check are refused as temporary (`NetworkTemporary`: the BSS records the device as
unknown, and retries the rest until an operator steps in), and the usage and port-out feeds
are empty, until the partner's own interfaces are known (#203).
"""

import http.client
import json
import ssl
from datetime import date, datetime, time
from typing import Any
from urllib.parse import quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from app.api import specschema
from app.integrations.network.interface import (
    OPEN_STATES,
    CommandStatus,
    DeviceCheck,
    EsimProfile,
    NetworkRefused,
    NetworkTemporary,
    PortOutRequest,
    PortStatus,
    UsageRecord,
)

API = "TMF641"
# The line identifiers of the TMF633 mobileLine specification (app/api/service_catalog.py
# LINE_IDENTIFIERS) the request carries outside its item; a SIM swap names the SIM the
# line moves to, as the service will be.
IDENTIFIERS = (("msisdn", "msisdn"), ("imsi", "imsi"), ("iccid", "iccid"))
SWAP_IDENTIFIERS = (("msisdn", "msisdn"), ("imsi", "newImsi"), ("iccid", "newIccid"))
REFUSED_STATES = ("failed", "rejected")
CODED_STATES = ("cancelled", "partial")  # refused with the state as the code
NOT_OFFERED = "a TMF641 network partner offers service ordering only (#203)"


def service_order(key: str, command: str, request: dict[str, Any], tz: ZoneInfo) -> dict[str, Any]:
    """The ServiceOrder_Create of a command: its key, due date and retained item."""
    item = dict(request["serviceOrderItem"])
    service = dict(item["service"])
    characteristics = list(service.get("serviceCharacteristic") or [])
    named = {c["name"] for c in characteristics}
    pairs = SWAP_IDENTIFIERS if command == "swap_sim" else IDENTIFIERS
    for name, field in pairs:
        if request.get(field) is not None and name not in named:
            characteristics.append({"name": name, "value": request[field]})
    service["serviceCharacteristic"] = characteristics
    item["service"] = service
    body: dict[str, Any] = {"externalId": key, "serviceOrderItem": [item]}
    if request.get("dueDate"):
        start = datetime.combine(date.fromisoformat(request["dueDate"]), time(), tzinfo=tz)
        body["requestedStartDate"] = start.isoformat()
    return body


def checked(body: dict[str, Any]) -> dict[str, Any]:
    """The body as the vendored ServiceOrder_Create reads it (date-times in UTC); raises
    ValueError naming every problem."""
    value, problems = specschema.check_document(API, "ServiceOrder_Create", body)
    if problems:
        listed = "; ".join(f"{path or '<root>'}: {message}" for path, message, _ in problems)
        raise ValueError(f"the TMF641 service order does not conform: {listed}")
    return value


def _first_error(order: dict[str, Any]) -> dict[str, Any]:
    errors = order.get("errorMessage")
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        return errors[0]
    return {}


def status_of(order: Any) -> CommandStatus:
    """The CommandStatus of a provider's ServiceOrder; NetworkTemporary for an answer that
    is not one (no id, an unknown state)."""
    if not isinstance(order, dict):
        raise NetworkTemporary("TMF641: the answer is not a service order")
    reference, state = order.get("id"), order.get("state")
    if not isinstance(reference, str) or not reference:
        raise NetworkTemporary("TMF641: the service order has no id")
    if state == "completed":
        return CommandStatus("completed", reference)
    if state in OPEN_STATES:
        return CommandStatus(state, reference)
    if state in REFUSED_STATES or state in CODED_STATES:
        error = _first_error(order)
        code = state if state in CODED_STATES else error.get("code") or "networkRefused"
        reason = error.get("reason") or error.get("message") or f"the service order is {state}"
        return CommandStatus("failed", reference, str(code), str(reason))
    raise NetworkTemporary(f"TMF641: unknown service order state {state!r}")


class Tmf641Network:
    def __init__(
        self, url: str, *, token: str = "", timeout: float = 10.0, tz: ZoneInfo | None = None
    ) -> None:
        parts = urlsplit(url)
        self.https = parts.scheme == "https"
        self.host = parts.hostname or ""
        self.port = parts.port or (443 if self.https else 80)
        self.root = parts.path.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.tz = tz or ZoneInfo("UTC")

    # -- HTTP --------------------------------------------------------------------------

    def _call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        """(status, the parsed JSON answer or None); NetworkTemporary when there is none."""
        headers = {"Accept": "application/json"}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        connection: http.client.HTTPConnection
        if self.https:
            connection = http.client.HTTPSConnection(
                self.host, self.port, timeout=self.timeout, context=ssl.create_default_context()
            )
        else:
            connection = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            connection.request(method, self.root + path, body=payload, headers=headers)
            response = connection.getresponse()
            status, raw = response.status, response.read()
        except (OSError, http.client.HTTPException) as error:
            raise NetworkTemporary(
                f"TMF641 {method} {path}: {error or type(error).__name__}"
            ) from error
        finally:
            connection.close()
        if status >= 500:
            raise NetworkTemporary(f"TMF641 {method} {path}: HTTP {status}")
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            raise NetworkTemporary(f"TMF641 {method} {path}: HTTP {status}, not JSON") from None

    def _find(self, key: str) -> dict[str, Any] | None:
        """The order the partner holds for this key, if a send before this one reached it."""
        status, answer = self._call("GET", "/serviceOrder?" + urlencode({"externalId": key}))
        if status != 200 or not isinstance(answer, list):
            raise NetworkTemporary(f"TMF641 GET /serviceOrder?externalId: HTTP {status}")
        # a provider that ignores the filter answers every order: only ours count
        found = [o for o in answer if isinstance(o, dict) and o.get("externalId") == key]
        return found[0] if found else None

    # -- service ordering --------------------------------------------------------------

    def send(self, key: str, command: str, request: dict[str, Any]) -> CommandStatus:
        body = checked(service_order(key, command, request, self.tz))
        order = self._find(key)
        if order is None:
            status, order = self._call("POST", "/serviceOrder", body)
            if status in (400, 422):
                error = order if isinstance(order, dict) else {}
                raise NetworkRefused(
                    str(error.get("reason") or error.get("message") or f"HTTP {status}"),
                    str(error.get("code") or "networkRefused"),
                )
            if status not in (200, 201):
                raise NetworkTemporary(f"TMF641 POST /serviceOrder: HTTP {status}")
        return status_of(order)

    def command_status(self, key: str, reference: str) -> CommandStatus:
        status, order = self._call("GET", f"/serviceOrder/{quote(reference, safe='')}")
        if status != 200:
            raise NetworkTemporary(f"TMF641 GET /serviceOrder/{reference}: HTTP {status}")
        return status_of(order)

    # -- not offered by a TMF641 partner ------------------------------------------------

    def generate_esim_profiles(self, batch: str, count: int) -> list[EsimProfile]:
        raise NetworkTemporary(NOT_OFFERED)

    def request_numbers(self, area_code: str, count: int) -> list[str]:
        raise NetworkTemporary(NOT_OFFERED)

    def submit_port_in(self, key: str, request: dict[str, Any]) -> PortStatus:
        raise NetworkTemporary(NOT_OFFERED)

    def port_in_status(self, reference: str) -> PortStatus:
        raise NetworkTemporary(NOT_OFFERED)

    def port_out_requests(self) -> list[PortOutRequest]:
        return []

    def answer_port_out(
        self, key: str, reference: str, approved: bool, reason: str | None = None
    ) -> None:
        raise NetworkTemporary(NOT_OFFERED)

    def check_device(self, imei: str) -> DeviceCheck:
        raise NetworkTemporary(NOT_OFFERED)

    def usage_records(self, limit: int) -> list[UsageRecord]:
        return []

    def ack_usage(self, ids: list[str]) -> None:
        return None
