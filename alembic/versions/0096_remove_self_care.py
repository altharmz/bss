"""Remove the customer self-care built into the BSS (#525).

Revision ID: 0096
Revises: 0095

docs/decisions/self-care.md. Customer self-care is the separate application
`altharmz/selfcare`, which reaches the BSS through its TMF APIs under the `selfcare`
credential (#521). The built-in self-care goes:

- the tables `customer_login`, `customer_session`, `customer_login_code` (0081),
  `care_signup` and `identity_check` (0088), with their rows;
- the audit actions of the built-in self-care (`care_sign_in`, `care_locked`,
  `care_password_changed` of 0081, `care_top_up`, `care_card_saved`, `care_card_removed`,
  `care_auto_top_up`, `care_add_on` of 0087) and its verifications (`password+code`, `code`,
  `session`). Their audit entries are deleted with the logins they name: the CHECKs could
  not hold otherwise. `selfcare_tmf_write` (0094) is the external app's and stays.

The downgrade brings the tables and the values back empty: the data is gone.
"""

from alembic import op

revision = "0096"
down_revision = "0095"
branch_labels = None
depends_on = None

KEPT_ACTIONS = (
    "'sim_swap', 'number_change', 'number_transfer_pin', 'contact_change',"
    " 'port_out', 'pin_set', 'pin_reset', 'lock_set', 'lock_cleared',"
    " 'pin_lockout', 'interaction_logged', 'ticket_opened', 'ticket_status_changed',"
    " 'care_note_added', 'e911_changed', 'dunning_exemption', 'selfcare_tmf_write'"
)
REMOVED_ACTIONS = (
    "'care_sign_in', 'care_locked', 'care_password_changed',"
    " 'care_top_up', 'care_card_saved', 'care_card_removed', 'care_auto_top_up', 'care_add_on'"
)
KEPT_VERIFICATIONS = "'pin', 'notRequired', 'none'"
REMOVED_VERIFICATIONS = "'password+code', 'code', 'session'"

ACTION_COMMENT = (
    "sim_swap, number_change, number_transfer_pin, contact_change, port_out, pin_set, pin_reset,"
    " lock_set, lock_cleared, pin_lockout, and the care work of issue 199: interaction_logged,"
    " ticket_opened, ticket_status_changed, care_note_added, and the E911 address change of"
    " issue 201: e911_changed, and the dunning exemption of issue 385: dunning_exemption, and"
    " the external self-care writes of issue 521: selfcare_tmf_write."
)
VERIFICATION_COMMENT = (
    "pin (a valid PIN was sent), notRequired (the switch is off), none (no PIN was needed or sent)."
)
# 0094's comments, restored by the downgrade
OLD_ACTION_COMMENT = (
    "sim_swap, number_change, number_transfer_pin, contact_change, port_out, pin_set, pin_reset,"
    " lock_set, lock_cleared, pin_lockout, and the care work of issue 199: interaction_logged,"
    " ticket_opened, ticket_status_changed, care_note_added, and self-care of issue 195:"
    " care_sign_in, care_locked, care_password_changed, and the E911 address change of issue"
    " 201: e911_changed, and the self-care writes of issue 376: care_top_up, care_card_saved,"
    " care_card_removed, care_auto_top_up, care_add_on, and the dunning exemption of issue 385:"
    " dunning_exemption, and the external self-care writes of issue 521: selfcare_tmf_write."
)
OLD_VERIFICATION_COMMENT = (
    "pin (a valid PIN was sent), notRequired (the switch is off), none (no PIN was needed or"
    " sent); for self-care password+code (a sign-in) or code (a password set with an emailed"
    " link code), or session (a write in a signed-in self-care session)."
)
SIGNUP_STATES = (
    "'started', 'identityPending', 'identityPassed', 'identityFailed', 'identityReview',"
    " 'paid', 'activating', 'active', 'failed', 'expired'"
)


def upgrade() -> None:
    op.execute(f"""
        ALTER TABLE care_signup DROP CONSTRAINT care_signup_identity_check_id_fkey;
        DROP TABLE identity_check;
        DROP TABLE care_signup;
        DROP TABLE customer_login_code;
        DROP TABLE customer_session;
        DROP TABLE customer_login;

        ALTER TABLE account_audit DISABLE TRIGGER account_audit_immutable;
        DELETE FROM account_audit
            WHERE action IN ({REMOVED_ACTIONS}) OR verification IN ({REMOVED_VERIFICATIONS});
        ALTER TABLE account_audit ENABLE TRIGGER account_audit_immutable;
        ALTER TABLE account_audit DROP CONSTRAINT account_audit_action_check;
        ALTER TABLE account_audit ADD CONSTRAINT account_audit_action_check
            CHECK (action IN ({KEPT_ACTIONS}));
        ALTER TABLE account_audit DROP CONSTRAINT account_audit_verification_check;
        ALTER TABLE account_audit ADD CONSTRAINT account_audit_verification_check
            CHECK (verification IN ({KEPT_VERIFICATIONS}));
        COMMENT ON COLUMN account_audit.action IS '{ACTION_COMMENT}';
        COMMENT ON COLUMN account_audit.verification IS '{VERIFICATION_COMMENT}';
    """)


def downgrade() -> None:
    # 0081's and 0088's tables as they were, empty
    op.execute(f"""
        ALTER TABLE account_audit DROP CONSTRAINT account_audit_action_check;
        ALTER TABLE account_audit ADD CONSTRAINT account_audit_action_check
            CHECK (action IN ({KEPT_ACTIONS}, {REMOVED_ACTIONS}));
        ALTER TABLE account_audit DROP CONSTRAINT account_audit_verification_check;
        ALTER TABLE account_audit ADD CONSTRAINT account_audit_verification_check
            CHECK (verification IN ({KEPT_VERIFICATIONS}, {REMOVED_VERIFICATIONS}));
        COMMENT ON COLUMN account_audit.action IS '{OLD_ACTION_COMMENT}';
        COMMENT ON COLUMN account_audit.verification IS '{OLD_VERIFICATION_COMMENT}';

        CREATE TABLE customer_login (
            id uuid PRIMARY KEY,
            customer_id uuid NOT NULL UNIQUE REFERENCES customer(id),
            email text NOT NULL UNIQUE
                CHECK (email = lower(email) AND email ~ '^[^@[:space:]]+@[^@[:space:]]+$'),
            password_hash text CHECK (password_hash <> ''),
            email_verified_at timestamptz,
            disabled_at timestamptz,
            failed_attempts integer NOT NULL DEFAULT 0 CHECK (failed_attempts >= 0),
            locked_until timestamptz,
            created_by text NOT NULL CHECK (created_by <> ''),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            CHECK (password_hash IS NULL OR email_verified_at IS NOT NULL)
        );
        COMMENT ON TABLE customer_login IS
            'The self-care login of a customer (at most one): email, password and the lockout. Never an app_user: it reaches only /self-care/v1 and only its own customer.';
        COMMENT ON COLUMN customer_login.email IS 'The sign-in name and where the codes go, lower case (unique whatever the case was typed in).';
        COMMENT ON COLUMN customer_login.password_hash IS 'scrypt hash (the format of app_user.password_hash); NULL until the customer sets a password with the emailed link code.';
        COMMENT ON COLUMN customer_login.email_verified_at IS 'When a link code sent to the email was used; a password needs it.';
        COMMENT ON COLUMN customer_login.disabled_at IS 'Set by an operator: no sign-in, every session revoked. A login is disabled, never deleted.';
        COMMENT ON COLUMN customer_login.failed_attempts IS 'Consecutive wrong passwords; a right one resets it, the lockout starts at 10.';
        COMMENT ON COLUMN customer_login.locked_until IS 'While in the future, sign-in is refused even with the right password.';
        COMMENT ON COLUMN customer_login.created_by IS 'The operator who invited the customer, or the signup that created it.';

        CREATE TABLE customer_session (
            token_hash text PRIMARY KEY CHECK (token_hash ~ '^[0-9a-f]{{64}}$'),
            customer_login_id uuid NOT NULL REFERENCES customer_login(id),
            created_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            CHECK (expires_at > created_at)
        );
        CREATE INDEX customer_session_login_idx ON customer_session (customer_login_id)
            WHERE revoked_at IS NULL;
        CREATE INDEX customer_session_expires_idx ON customer_session (expires_at);
        COMMENT ON TABLE customer_session IS
            'A signed-in self-care session (cookie bss_care_session). Only the SHA-256 of the random token is stored.';
        COMMENT ON COLUMN customer_session.last_seen_at IS 'Refreshed at most once a minute; the idle expiry counts from it.';
        COMMENT ON COLUMN customer_session.expires_at IS 'The absolute end of the session.';
        COMMENT ON COLUMN customer_session.revoked_at IS 'Signed out, or ended by a password change or a disabled login.';

        CREATE TABLE customer_login_code (
            id uuid PRIMARY KEY,
            customer_login_id uuid NOT NULL REFERENCES customer_login(id),
            purpose text NOT NULL CHECK (purpose IN ('sign_in', 'verify_email', 'reset_password')),
            code_hash text NOT NULL CHECK (code_hash <> ''),
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            used_at timestamptz,
            attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            CHECK (expires_at > created_at)
        );
        CREATE INDEX customer_login_code_login_idx
            ON customer_login_code (customer_login_id, purpose, created_at DESC)
            WHERE used_at IS NULL;
        CREATE UNIQUE INDEX customer_login_code_link_idx ON customer_login_code (code_hash)
            WHERE purpose <> 'sign_in';
        COMMENT ON TABLE customer_login_code IS
            'One-time codes sent by email: a 6-digit sign-in code (10 minutes, 5 attempts) or a link code that sets a password (verify_email 24 hours, reset_password 1 hour). Only hashes are stored; a new code of a purpose ends the older ones.';
        COMMENT ON COLUMN customer_login_code.code_hash IS 'sign_in: scrypt of the 6 digits; a link code: SHA-256 of its random token (looked up by it).';
        COMMENT ON COLUMN customer_login_code.used_at IS 'When it was used, or superseded by a newer code of the purpose.';
        COMMENT ON COLUMN customer_login_code.attempts IS 'Wrong codes tried against it; at 5 it is spent.';

        CREATE TABLE care_signup (
            id uuid PRIMARY KEY,
            email text NOT NULL CHECK (email <> '' AND email = lower(email)),
            state text NOT NULL DEFAULT 'started' CHECK (state IN ({SIGNUP_STATES})),
            product_offering_id uuid NOT NULL REFERENCES product_offering(id),
            client_address text NOT NULL,
            email_code_hash text NOT NULL,
            email_code_expires_at timestamptz NOT NULL,
            email_code_attempts integer NOT NULL DEFAULT 0 CHECK (email_code_attempts >= 0),
            email_verified_at timestamptz,
            given_name text,
            family_name text,
            birth_date date,
            service_address jsonb CHECK (jsonb_typeof(service_address) = 'object'),
            identity_check_id uuid,
            identity_reason text,
            decided_by text,
            decided_at timestamptz,
            payment_method_id uuid REFERENCES payment_method(id),
            payment_command_id uuid REFERENCES payment_command(id),
            payment_error text,
            party_id uuid REFERENCES party(id),
            customer_id uuid REFERENCES customer(id),
            billing_account_id uuid REFERENCES billing_account(id),
            customer_login_id uuid REFERENCES customer_login(id),
            product_order_id uuid REFERENCES product_order(id),
            product_id uuid REFERENCES product(id),
            failure_code text,
            failure_reason text,
            activation_shown_at timestamptz,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            CHECK ((state = 'failed') = (failure_code IS NOT NULL)),
            CHECK (state IN ('started', 'expired') OR email_verified_at IS NOT NULL),
            CHECK (state NOT IN ('paid', 'activating', 'active') OR billing_account_id IS NOT NULL),
            CHECK (state NOT IN ('activating', 'active') OR product_order_id IS NOT NULL)
        );
        CREATE INDEX care_signup_email_idx ON care_signup (email, created_at);
        CREATE INDEX care_signup_address_idx ON care_signup (client_address, created_at);
        CREATE INDEX care_signup_open_idx ON care_signup (state, updated_at)
            WHERE state NOT IN ('active', 'failed', 'expired', 'identityFailed');
        CREATE INDEX care_signup_created_idx ON care_signup (created_at DESC, id);

        CREATE TABLE identity_check (
            id uuid PRIMARY KEY,
            care_signup_id uuid NOT NULL REFERENCES care_signup(id),
            state text NOT NULL DEFAULT 'pending' CHECK (state IN
                ('pending', 'sent', 'passed', 'failed', 'review', 'exhausted')),
            request jsonb NOT NULL CHECK (jsonb_typeof(request) = 'object'),
            attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            next_attempt_at timestamptz,
            last_error text,
            reason text,
            created_at timestamptz NOT NULL,
            attempted_at timestamptz,
            decided_at timestamptz,
            CHECK ((state IN ('passed', 'failed', 'review')) = (decided_at IS NOT NULL))
        );
        CREATE INDEX identity_check_signup_idx ON identity_check (care_signup_id);
        CREATE INDEX identity_check_open_idx ON identity_check (created_at, id)
            WHERE state IN ('pending', 'sent');
        ALTER TABLE care_signup ADD CONSTRAINT care_signup_identity_check_id_fkey
            FOREIGN KEY (identity_check_id) REFERENCES identity_check(id);

        COMMENT ON TABLE care_signup IS
            'One online signup (self-care, issue 377): email verified with a code, the person and service address, the identity check, the first payment and the eSIM line; resumable, it keeps the ids of what it created.';
        COMMENT ON COLUMN care_signup.email IS
            'The email the signup started with, lower case; the self-care login gets it.';
        COMMENT ON COLUMN care_signup.state IS
            'started (email not verified), identityPending (the check is with the adapter), identityPassed (pay; a declined card stays here), identityFailed, identityReview (an operator decides), paid (the first top-up is confirmed), activating (the order waits for the network), active, failed (failure_code says why), expired (24 hours without progress before payment).';
        COMMENT ON COLUMN care_signup.client_address IS
            'The address the signup came from: the limit of 10 signups an hour per address.';
        COMMENT ON COLUMN care_signup.email_code_hash IS
            'scrypt hash of the 6-digit verify_email code; 30 minutes, 5 attempts.';
        COMMENT ON COLUMN care_signup.service_address IS
            'The normalized US service address (taxes.md); the billing account gets it.';
        COMMENT ON COLUMN care_signup.identity_reason IS
            'The adapter''s reason for a failed or in-review check, or the operator''s for a decision.';
        COMMENT ON COLUMN care_signup.decided_by IS
            'The operator who approved or rejected a signup in review.';
        COMMENT ON COLUMN care_signup.payment_command_id IS
            'The first-charge card top-up in flight; cleared when the gateway declines it (the customer pays again).';
        COMMENT ON COLUMN care_signup.payment_error IS
            'Why the last first-charge top-up was declined.';
        COMMENT ON COLUMN care_signup.failure_code IS
            'Why the signup failed: the order''s error code (numberUnavailable, simUnavailable, ...).';
        COMMENT ON COLUMN care_signup.activation_shown_at IS
            'When GET returned the eSIM activation code (it is returned once).';
        COMMENT ON COLUMN care_signup.updated_at IS
            'The last progress: a signup before payment expires 24 hours after it.';

        COMMENT ON TABLE identity_check IS
            'Durable outbound identity check of a signup; sent and polled by the billing worker through the identity adapter, never inside a request.';
        COMMENT ON COLUMN identity_check.id IS
            'Idempotency key sent to the identity service.';
        COMMENT ON COLUMN identity_check.state IS
            'pending (to send, or retried after a temporary error), sent (the service has it and has not decided), passed, failed, review (a person must look), exhausted (temporary errors used up the attempts: the signup goes to an operator).';
        COMMENT ON COLUMN identity_check.request IS
            'What is sent: the person and the address; every retry sends it unchanged.';
        COMMENT ON COLUMN identity_check.reason IS
            'The service''s reason for a failed or review verdict.';
    """)
