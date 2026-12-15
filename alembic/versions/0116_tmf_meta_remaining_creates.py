"""`@baseType` and `@schemaLocation` on the last client-created resources (#744).

- `base_type`, `schema_location` on `payment_method` (TMF670), `notification_consent`
  (TMF644 partyPrivacyAgreement), `notification_message` (TMF681 communicationMessage) and
  `usage_record` (TMF635 productUsage), as 0021 added them elsewhere: these four answered
  201 and dropped both. Nullable without a default, so adding them to the partitioned
  `usage_record` rewrites nothing; the network's own records leave them null.
- `balance_action_retained` lets a PATCH change the two meta keys of `request` (the
  TMF654 v4 _Update schemas carry them); money, references and the rest of the request stay
  immutable.

Revision ID: 0116
Revises: 0115
"""

from alembic import op

revision = "0116"
down_revision = "0115"
branch_labels = None
depends_on = None

META_TABLES = ("payment_method", "notification_consent", "notification_message", "usage_record")
MUTABLE = "'{status,reason,description,failure_reason,confirmed_at,cancelled_at}'::text[]"


def _retained(request: str) -> str:
    """balance_action_retained, comparing `request` as `request` gives it."""
    return f"""
        CREATE OR REPLACE FUNCTION balance_action_retained() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                IF OLD.status = 'failed' THEN RETURN OLD; END IF;
                RAISE EXCEPTION 'only failed balance actions may be deleted' USING ERRCODE = '23514';
            END IF;
            IF ((to_jsonb(NEW) - {MUTABLE}) || jsonb_build_object('request', {request.format(row="NEW")}))
                   <> ((to_jsonb(OLD) - {MUTABLE}) || jsonb_build_object('request', {request.format(row="OLD")}))
               OR (OLD.confirmed_at IS NOT NULL AND NEW.confirmed_at IS DISTINCT FROM OLD.confirmed_at)
               OR (OLD.cancelled_at IS NOT NULL AND NEW.cancelled_at IS DISTINCT FROM OLD.cancelled_at)
               OR (OLD.failure_reason IS NOT NULL AND NEW.failure_reason IS DISTINCT FROM OLD.failure_reason)
               OR NOT (NEW.status = OLD.status OR OLD.status = 'created'
                       OR (OLD.status = 'completed' AND NEW.status = 'cancelled'
                           AND OLD.kind IN ('topup', 'adjustment'))) THEN
                RAISE EXCEPTION 'balance action money, references and final status are immutable'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
    """


def upgrade() -> None:
    for table in META_TABLES:
        op.execute(f"""
            ALTER TABLE {table}
                ADD COLUMN base_type text CHECK (length(base_type) > 0),
                ADD COLUMN schema_location text CHECK (length(schema_location) > 0);
            COMMENT ON COLUMN {table}.base_type IS
                'TMF @baseType as the client sent it (the super-class when sub-classing).';
            COMMENT ON COLUMN {table}.schema_location IS
                'TMF @schemaLocation as the client sent it (a JSON Schema URI).';
        """)
    op.execute(_retained("{row}.request - '{{@baseType,@schemaLocation}}'::text[]"))
    op.execute("""
        COMMENT ON COLUMN balance_action.request IS
            'Original checked request document, retained unchanged but for @baseType and'
            ' @schemaLocation, which a PATCH may change; money as exact Decimal JSON.';
    """)


def downgrade() -> None:
    op.execute(_retained("{row}.request"))
    op.execute("""
        COMMENT ON COLUMN balance_action.request IS
            'Original checked request document, retained unchanged; money as exact Decimal JSON.';
    """)
    for table in reversed(META_TABLES):
        op.execute(f"ALTER TABLE {table} DROP COLUMN base_type, DROP COLUMN schema_location")
