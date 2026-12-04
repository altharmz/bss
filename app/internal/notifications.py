"""Operator message resend, with the same consent and quiet-hours rules as a new message."""

from fastapi import APIRouter, Request

from app.api.common import billing_tz, created, parse_id
from app.api.communication import message_body, message_href
from app.api.deps import ClockDep, Tx
from app.api.errors import conflict, not_found
from app.api.tmfjson import TmfJSONResponse
from app.internal.context import no_query
from app.notify import service
from app.repository import notifications as repo

BASE = "/internal/v1/notification"
router = APIRouter(prefix=BASE)


@router.post("/message/{message_id}/resend")
def resend_message(message_id: str, request: Request, tx: Tx, clock: ClockDep) -> TmfJSONResponse:
    no_query(request)
    with tx() as conn:
        row = repo.get(conn, parse_id("communicationMessage", message_id))
        if row is None:
            raise not_found("communicationMessage", message_id)
        if row["state"] in repo.OPEN:
            raise conflict("the message has not been sent yet: wait for it or cancel it")
        if row["receiver_email"] is None and row["receiver_phone"] is None:
            raise conflict("the message had no receiver address: nothing to send again")
        now = clock.now()
        copy = repo.insert(
            conn,
            event_type=row["event_type"],
            category=row["category"],
            channel=row["channel"],
            template=row["template"],
            state="initial",
            state_reason=None,
            receiver_name=row["receiver_name"],
            receiver_email=row["receiver_email"],
            receiver_phone=row["receiver_phone"],
            customer_id=row["customer_id"],
            billing_account_id=row["billing_account_id"],
            product_id=row["product_id"],
            subject=row["subject"],
            content=row["content"],
            now=now,
            scheduled_send_time=(
                service.quiet_until(now, billing_tz()) if row["channel"] == "sms" else None
            ),
            description=row["description"],
            priority=row["priority"],
            sender=row["sender"],
            resend_of=row["id"],
            customer_bill_id=row.get("customer_bill_id"),
            receiver_ip=row.get("receiver_ip"),
            receiver_app_user_id=row.get("receiver_app_user_id"),
        )
        assert copy is not None
        body = message_body(conn, copy)
    response = created(body)
    response.headers["Location"] = message_href(copy["id"])
    return response
