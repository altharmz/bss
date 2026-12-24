"""Every unbounded B-tree text column needs a documented reason."""

INDEXED_TEXT = """
SELECT DISTINCT t.relname || '.' || a.attname
FROM pg_index i
JOIN pg_class t ON t.oid = i.indrelid
JOIN pg_class x ON x.oid = i.indexrelid
JOIN pg_am m ON m.oid = x.relam
JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY(i.indkey)
WHERE t.relnamespace = 'public'::regnamespace AND m.amname = 'btree'
  AND a.atttypid IN ('text'::regtype, 'varchar'::regtype)
  AND NOT EXISTS (
    SELECT FROM pg_constraint c
    WHERE c.conrelid = t.oid AND c.contype = 'c' AND c.convalidated
      AND a.attnum = ANY(c.conkey)
      AND pg_get_expr(c.conbin, c.conrelid) = '(length(' || a.attname || ') <= 255)'
  )
ORDER BY 1
"""


EXEMPT = {
    "alembic_version.version_num": "Alembic revision identifier",
    "app_session.token_hash": "server-generated digest",
    "balance_action.currency": "ISO currency code",
    "balance_action.kind": "balance action enum",
    "bill_format.name": "JSON detailed or JSON summary",
    "billing_account.rating_type": "rating type enum",
    "dunning_step.step": "dunning policy step",
    "event.resource": "TMF resource name from the code (#731)",
    "event.resource_id": "id of the resource, server-generated or TMF id (#731)",
    "event_subscription.api": "registered API identifier",
    "idempotency_key.location": "server-generated resource URL",
    "idempotency_key.method": "HTTP method",
    "idempotency_key.operator": "authenticated principal",
    "idempotency_key.route": "API route with resource IDs",
    "network_command.purpose": "command purpose enum",
    "notification_consent.category": "notification category enum",
    "notification_consent.channel": "notification channel enum",
    "notification_message.channel": "notification channel enum",
    "notification_message.dedupe_key": "server-generated event key",
    "port_request.direction": "in or out",
    "port_request.state": "port state enum",
    "prepaid_bucket.currency": "ISO currency code",
    "prepaid_command.kind": "prepaid command enum",
    "prepaid_lifecycle_event.action": "lifecycle action enum",
    "product_offering_qualification.kind": "qualification kind enum",
    "sign_in_attempt.key": "server-generated rate limit key",
    "subscriber_number.resource_specification_id": "number specification enum",
    "subscriber_number.sim_type": "SIM type enum",
    "usage_threshold.allowance": "allowance kind enum",
    "usage_threshold.zone": "usage zone enum",
    "wholesale_discrepancy.kind": "discrepancy kind enum",
}


def test_indexed_text(db_conn):
    found = {row[0] for row in db_conn.execute(INDEXED_TEXT)}
    assert found == set(EXEMPT)
    assert all(reason.strip() for reason in EXEMPT.values())
