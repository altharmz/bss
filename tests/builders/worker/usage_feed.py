"""A record of the network's usage feed as the worker stores it, arrived at a given time
(#721: the metrics' feed age reads `created_at`). Rejected (no line), so nothing else is
needed; the event is today's, so it lands in this month's partition."""

from datetime import datetime


def arrived(conn, at: datetime, record_id: str = "feed-1") -> None:
    conn.execute(
        "INSERT INTO usage_record (id, network_record_id, kind, quantity, msisdn, event_at,"
        " event_date, status, rejection_reason, created_at)"
        " VALUES (gen_random_uuid(), %s, 'sms', 1, '79990000001', now(), current_date,"
        " 'rejected', 'noLine', %s)",
        (record_id, at),
    )
