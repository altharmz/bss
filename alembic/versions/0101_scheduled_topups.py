"""Single-use prepaid vouchers and scheduled card top-ups (#550)."""

from alembic import op

revision = "0101"
down_revision = "0100"
branch_labels = None
depends_on = None


def _action_kinds(*, schedules: bool) -> None:
    schedule_kind = ", 'topup_schedule'" if schedules else ""
    schedule_rule = (
        """WHEN 'topup_schedule' THEN amount > 0
                AND num_nonnulls(transfer_cost, cost_owner, receiver_bucket_id,
                                 payment_id, hold_id, command_id) = 0"""
        if schedules
        else ""
    )
    op.execute(f"""
        ALTER TABLE balance_action
            DROP CONSTRAINT balance_action_kind_check,
            DROP CONSTRAINT balance_action_kind_fields,
            ADD CONSTRAINT balance_action_kind_check
                CHECK (kind IN ('topup', 'reservation', 'adjustment', 'transfer'{schedule_kind})),
            ADD CONSTRAINT balance_action_kind_fields CHECK (CASE kind
                WHEN 'topup' THEN amount > 0 AND status <> 'created'
                    AND (status = 'failed') = (payment_id IS NULL)
                    AND num_nonnulls(transfer_cost, cost_owner, receiver_bucket_id, hold_id, command_id) = 0
                {schedule_rule}
                WHEN 'adjustment' THEN amount <> 0 AND status <> 'created'
                    AND num_nonnulls(transfer_cost, cost_owner, receiver_bucket_id,
                                     payment_id, hold_id, command_id) = 0
                WHEN 'reservation' THEN amount >= 0 AND (status = 'failed' OR hold_id IS NOT NULL)
                    AND num_nonnulls(transfer_cost, cost_owner, receiver_bucket_id, payment_id) = 0
                ELSE amount > 0 AND status <> 'cancelled' AND payment_id IS NULL
                    AND transfer_cost IS NOT NULL AND cost_owner IS NOT NULL
                    AND (cost_owner = 'originator' OR transfer_cost <= amount)
                    AND (status = 'failed' OR (
                        num_nonnulls(hold_id, command_id, receiver_bucket_id) = 3
                        AND receiver_currency = currency AND receiver_bucket_id <> bucket_id))
                END);
    """)  # noqa: S608 - fixed SQL fragments


def upgrade() -> None:
    _action_kinds(schedules=True)
    op.execute("""
        CREATE TABLE prepaid_voucher (
            code text PRIMARY KEY CHECK (code ~ '^[A-Za-z0-9_-]{1,128}$'),
            amount numeric(12,2) NOT NULL CHECK (amount > 0 AND amount <> 'NaN'::numeric),
            currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
            issued_at timestamptz NOT NULL CHECK (isfinite(issued_at)),
            redeemed_action_id uuid UNIQUE REFERENCES balance_action(id)
        );
        COMMENT ON TABLE prepaid_voucher IS
            'Single-use prepaid voucher inventory issued by a trusted operator. Redemption links the completed TMF654 receipt.';
        COMMENT ON COLUMN prepaid_voucher.redeemed_action_id IS
            'Set atomically with the payment and receipt. Reversing the receipt does not reissue the voucher.';

        CREATE TABLE prepaid_topup_schedule (
            action_id uuid PRIMARY KEY REFERENCES balance_action(id),
            payment_method_id uuid NOT NULL REFERENCES payment_method(id),
            installment integer NOT NULL DEFAULT 1 CHECK (installment > 0),
            next_due_at timestamptz CHECK (isfinite(next_due_at))
        );
        CREATE INDEX prepaid_topup_schedule_due_idx
            ON prepaid_topup_schedule (next_due_at, action_id) WHERE next_due_at IS NOT NULL;
        COMMENT ON TABLE prepaid_topup_schedule IS
            'Recurring TMF654 top-up instructions. Each installment has its own payment command and, on success, its own ledger receipt.';
        COMMENT ON COLUMN prepaid_topup_schedule.installment IS
            'One-based ordinal of the next or currently outstanding installment.';
        COMMENT ON COLUMN prepaid_topup_schedule.next_due_at IS
            'Due instant; null while a charge is outstanding or after the schedule stops.';

        ALTER TABLE idempotency_key ADD COLUMN retained boolean NOT NULL DEFAULT false;
        COMMENT ON COLUMN idempotency_key.retained IS
            'Keep keys for scheduled top-up instructions so even a late replay cannot start another schedule.';

        ALTER TABLE payment_command
            DROP CONSTRAINT payment_command_purpose_check,
            ADD CONSTRAINT payment_command_purpose_check
                CHECK (purpose IN ('topup', 'auto_topup', 'renewal', 'scheduled_topup')),
            ADD COLUMN topup_schedule_id uuid REFERENCES prepaid_topup_schedule(action_id),
            ADD COLUMN topup_installment integer CHECK (topup_installment > 0),
            ADD CONSTRAINT payment_command_schedule_fields CHECK (
                CASE WHEN purpose = 'scheduled_topup'
                     THEN num_nonnulls(topup_schedule_id, topup_installment) = 2
                     ELSE num_nonnulls(topup_schedule_id, topup_installment) = 0 END),
            ADD CONSTRAINT payment_command_schedule_installment
                UNIQUE (topup_schedule_id, topup_installment);
        COMMENT ON COLUMN payment_command.topup_schedule_id IS
            'The TMF654 recurring instruction that authorized this installment.';
        COMMENT ON COLUMN payment_command.topup_installment IS
            'Ordinal within the schedule. Retries reuse this command and its gateway key.';
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM prepaid_voucher)
                OR EXISTS (SELECT FROM balance_action WHERE kind = 'topup_schedule') THEN
                RAISE EXCEPTION 'voucher inventory and scheduled top-up history must be retained';
            END IF;
        END $$;
        ALTER TABLE payment_command
            DROP CONSTRAINT payment_command_schedule_installment,
            DROP CONSTRAINT payment_command_schedule_fields,
            DROP COLUMN topup_schedule_id,
            DROP COLUMN topup_installment,
            DROP CONSTRAINT payment_command_purpose_check,
            ADD CONSTRAINT payment_command_purpose_check
                CHECK (purpose IN ('topup', 'auto_topup', 'renewal'));
        DROP TABLE prepaid_topup_schedule;
        DROP TABLE prepaid_voucher;
        ALTER TABLE idempotency_key DROP COLUMN retained;
    """)
    _action_kinds(schedules=False)
