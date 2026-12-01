"""TMF679 qualification lifecycle: an acknowledged question and an answer that PATCH renews (#556).

Revision ID: 0102
Revises: 0101

docs/decisions/qualification.md. A check posted without items, or a query without searchCriteria,
is stored `acknowledged`: no account, no result, no answer yet. A PATCH that sends the question
answers it again (a dry run of the order engine, as a POST), so the answer has its own time,
`answered_at`, distinct from the row's creation. Existing rows were answered when created.
"""

from alembic import op

revision = "0102"
down_revision = "0101"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE product_offering_qualification ADD COLUMN answered_at timestamptz;
        UPDATE product_offering_qualification SET answered_at = created_at;
        ALTER TABLE product_offering_qualification
            ALTER COLUMN billing_account_id DROP NOT NULL,
            ALTER COLUMN qualification_date DROP NOT NULL,
            DROP CONSTRAINT product_offering_qualification_state_check,
            DROP CONSTRAINT product_offering_qualification_check,
            ADD CONSTRAINT product_offering_qualification_state_check
                CHECK (state IN ('acknowledged', 'done')),
            ADD CONSTRAINT product_offering_qualification_result_check
                CHECK ((kind = 'check' AND state = 'done') = (qualification_result IS NOT NULL)),
            ADD CONSTRAINT product_offering_qualification_answer_check
                CHECK (num_nonnulls(billing_account_id, qualification_date, answered_at)
                       = CASE state WHEN 'done' THEN 3 ELSE 0 END),
            ADD CONSTRAINT product_offering_qualification_unanswered_items_check
                CHECK (state = 'done' OR items = '[]'::jsonb);
        COMMENT ON COLUMN product_offering_qualification.billing_account_id IS
            'The billing account qualified (from the items or the search criteria); NULL while acknowledged. No foreign key: it never blocks deleting the account.';
        COMMENT ON COLUMN product_offering_qualification.state IS
            'TMF679 TaskStateType: acknowledged (posted without items or searchCriteria: nothing to answer yet) or done (answered synchronously).';
        COMMENT ON COLUMN product_offering_qualification.qualification_result IS
            'An answered check: qualified when every item is, else unqualified. NULL for a query and while acknowledged.';
        COMMENT ON COLUMN product_offering_qualification.qualification_date IS
            'The BILLING_TZ day the items were qualified for (an order placed that day); NULL while acknowledged.';
        COMMENT ON COLUMN product_offering_qualification.answered_at IS
            'When the current answer was given (effectiveQualificationDate): the POST, or the last PATCH that sent the question. NULL while acknowledged.';
        COMMENT ON COLUMN product_offering_qualification.expires_at IS
            'expirationDate: the end of the day of the answer (or of the creation, while acknowledged); prices, funds and numbers move after it.';
        COMMENT ON COLUMN product_offering_qualification.items IS
            'checkProductOfferingQualificationItem or qualifiedProductOfferingItem, as answered; empty while acknowledged.';
        COMMENT ON COLUMN product_offering_qualification.details IS
            'What the client sent that has no behaviour, as sent: description, channel, note, relatedParty, requestedQualificationCompletionDate, the provide* flags, the question as sent (question: the items or the searchCriteria, which a PATCH answers again) and a query''s searchCriteria as answered.';
    """)


def downgrade() -> None:
    op.execute("""
        DELETE FROM product_offering_qualification WHERE state <> 'done';
        ALTER TABLE product_offering_qualification
            DROP CONSTRAINT product_offering_qualification_unanswered_items_check,
            DROP CONSTRAINT product_offering_qualification_answer_check,
            DROP CONSTRAINT product_offering_qualification_result_check,
            DROP CONSTRAINT product_offering_qualification_state_check,
            ADD CONSTRAINT product_offering_qualification_state_check CHECK (state = 'done'),
            ADD CONSTRAINT product_offering_qualification_check
                CHECK ((kind = 'check') = (qualification_result IS NOT NULL)),
            ALTER COLUMN billing_account_id SET NOT NULL,
            ALTER COLUMN qualification_date SET NOT NULL,
            DROP COLUMN answered_at;
    """)
