-- SecureShield schema, migration 0001.
-- Runs as the owner role (MIGRATION_DATABASE_URL), inside one transaction.
-- Conventions:
--   * Money is NUMERIC(12,2); rating factors NUMERIC(6,4); rates NUMERIC(5,4).
--   * Enumerations are TEXT + CHECK so they can be extended by a later migration.
--   * Customer-owned rows carry customer_id, and child rows reference the parent
--     with (id, customer_id) composite keys, so a row can never point at another
--     customer's parent.

CREATE EXTENSION IF NOT EXISTS vector;      -- pgvector: document_chunk.embedding

-- ---------------------------------------------------------------------------
-- Helpers
-- ---------------------------------------------------------------------------

CREATE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at := now();
  RETURN NEW;
END $$;

-- ---------------------------------------------------------------------------
-- Identity and sessions
-- ---------------------------------------------------------------------------

CREATE TABLE app_user (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  role                text NOT NULL CHECK (role IN
                        ('customer', 'claims_officer', 'senior_claims_manager', 'underwriter', 'admin')),
  email               text NOT NULL CHECK (email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
  mobile              text CHECK (mobile ~ '^[6-9][0-9]{9}$'),
  display_name        text NOT NULL,
  password_hash       text NOT NULL,          -- bcrypt
  status              text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'locked', 'disabled')),
  mobile_verified_at  timestamptz,
  failed_login_count  integer NOT NULL DEFAULT 0 CHECK (failed_login_count >= 0),
  last_login_at       timestamptz,
  created_at          timestamptz NOT NULL DEFAULT now(),
  updated_at          timestamptz NOT NULL DEFAULT now(),
  -- Every customer signs in with a mobile; staff may not have one.
  CHECK (role <> 'customer' OR mobile IS NOT NULL)
);
CREATE UNIQUE INDEX ux_app_user_email  ON app_user (lower(email));
CREATE UNIQUE INDEX ux_app_user_mobile ON app_user (mobile) WHERE mobile IS NOT NULL;
CREATE INDEX ix_app_user_role ON app_user (role);
CREATE TRIGGER trg_app_user_updated BEFORE UPDATE ON app_user
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Refresh-token sessions. The raw refresh token is never stored, only its SHA-256.
-- Each refresh rotates the token: the old row gets revoked_at + replaced_by.
-- Presenting an already-rotated token is reuse: revoke the whole family_id.
CREATE TABLE user_session (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             uuid NOT NULL REFERENCES app_user (id) ON DELETE CASCADE,
  family_id           uuid NOT NULL,
  refresh_token_hash  char(64) NOT NULL UNIQUE,
  replaced_by         uuid REFERENCES user_session (id),
  created_at          timestamptz NOT NULL DEFAULT now(),
  last_used_at        timestamptz,
  expires_at          timestamptz NOT NULL,
  revoked_at          timestamptz,
  revoked_reason      text CHECK (revoked_reason IN ('logout', 'rotated', 'reuse_detected', 'expired', 'admin')),
  user_agent          text,
  ip_address          inet,
  CHECK (expires_at > created_at),
  CHECK ((revoked_at IS NULL) = (revoked_reason IS NULL))
);
CREATE INDEX ix_user_session_user_active ON user_session (user_id) WHERE revoked_at IS NULL;
CREATE INDEX ix_user_session_family ON user_session (family_id);

-- Mock OTP challenges (the adapter decides success/fail; the code is stored hashed).
CREATE TABLE otp_challenge (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid REFERENCES app_user (id) ON DELETE CASCADE,
  mobile       text NOT NULL CHECK (mobile ~ '^[6-9][0-9]{9}$'),
  purpose      text NOT NULL CHECK (purpose IN ('register', 'mobile_verify', 'password_reset')),
  code_hash    char(64) NOT NULL,
  attempts     smallint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  max_attempts smallint NOT NULL DEFAULT 5,
  expires_at   timestamptz NOT NULL,
  verified_at  timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_otp_challenge_mobile ON otp_challenge (mobile, created_at DESC);

-- KYC profile. PAN is never stored in clear text:
--   pan_encrypted   Fernet token (key PAN_ENCRYPTION_KEY)
--   pan_masked      ABCDE****F, the only form ever returned by the API
--   pan_fingerprint HMAC-SHA256(PAN, PAN_HMAC_KEY) so a duplicate PAN can be
--                   rejected without decrypting anything.
CREATE TABLE customer_profile (
  user_id                   uuid PRIMARY KEY REFERENCES app_user (id) ON DELETE CASCADE,
  full_name                 text NOT NULL CHECK (char_length(full_name) BETWEEN 2 AND 120),
  dob                       date NOT NULL,
  pan_encrypted             text NOT NULL,
  pan_masked                char(10) NOT NULL CHECK (pan_masked ~ '^[A-Z]{5}\*{4}[A-Z]$'),
  pan_fingerprint           char(64) NOT NULL UNIQUE,
  pin_code                  char(6) NOT NULL CHECK (pin_code ~ '^[1-9][0-9]{5}$'),
  city                      text,
  address_line1             text,
  address_line2             text,
  state                     text,
  kyc_status                text NOT NULL DEFAULT 'pending' CHECK (kyc_status IN ('pending', 'verified')),
  kyc_verified_at           timestamptz,
  consent_terms_at          timestamptz NOT NULL,
  consent_kyc_at            timestamptz NOT NULL,
  renewal_reminders_opt_in  boolean NOT NULL DEFAULT false,
  created_at                timestamptz NOT NULL DEFAULT now(),
  updated_at                timestamptz NOT NULL DEFAULT now(),
  CHECK ((kyc_status = 'verified') = (kyc_verified_at IS NOT NULL))
);
CREATE TRIGGER trg_customer_profile_updated BEFORE UPDATE ON customer_profile
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ---------------------------------------------------------------------------
-- Catalogue
-- ---------------------------------------------------------------------------

CREATE TABLE insurer (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  code        text NOT NULL UNIQUE,
  name        text NOT NULL UNIQUE,
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE plan (
  id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  code                    text NOT NULL UNIQUE,          -- e.g. BG-FS
  short_code              text NOT NULL UNIQUE,          -- e.g. FS (used in quote references)
  insurer_id              uuid NOT NULL REFERENCES insurer (id),
  product_line            text NOT NULL CHECK (product_line IN ('health', 'motor')),
  name                    text NOT NULL,
  room_rent_rule          text NOT NULL,
  copay_pct               numeric(5,2) NOT NULL DEFAULT 0 CHECK (copay_pct BETWEEN 0 AND 100),
  -- Display value from the current wording. Claim eligibility must use
  -- plan_wording for the version frozen on the policy, never this column.
  ped_waiting_months      integer NOT NULL CHECK (ped_waiting_months >= 0),
  restoration             text NOT NULL,
  maternity_cover         text NOT NULL,                 -- display text
  maternity_covered       boolean NOT NULL DEFAULT false,-- filterable flag
  cashless_hospitals      integer NOT NULL CHECK (cashless_hospitals >= 0),
  claim_settlement_ratio  numeric(5,2) NOT NULL CHECK (claim_settlement_ratio BETWEEN 0 AND 100),
  is_popular              boolean NOT NULL DEFAULT false,
  display_order           integer NOT NULL DEFAULT 0,
  status                  text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
  created_at              timestamptz NOT NULL DEFAULT now(),
  updated_at              timestamptz NOT NULL DEFAULT now(),
  UNIQUE (insurer_id, name)
);
CREATE INDEX ix_plan_line_status ON plan (product_line, status);
CREATE TRIGGER trg_plan_updated BEFORE UPDATE ON plan
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Rule-bearing wording versions per plan (waiting periods etc. used in code).
-- A trigger guarantees at most one version is in force on any date, so "the wording
-- in force on the policy start date" is always unambiguous.
-- effective_to is the last start date the version applies to (inclusive).
CREATE TABLE plan_wording (
  id                        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  plan_id                   uuid NOT NULL REFERENCES plan (id),
  version                   text NOT NULL,
  effective_from            date NOT NULL,
  effective_to              date,
  ped_waiting_months        integer NOT NULL CHECK (ped_waiting_months >= 0),
  initial_waiting_days      integer NOT NULL CHECK (initial_waiting_days >= 0),
  initial_waiting_excludes_accidents boolean NOT NULL DEFAULT true,
  non_payable_items         jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_at                timestamptz NOT NULL DEFAULT now(),
  UNIQUE (plan_id, version),
  CHECK (effective_to IS NULL OR effective_to >= effective_from)
);

-- Overlap guards are triggers rather than EXCLUDE constraints so the schema needs no
-- btree_gist extension (not every managed Postgres offers it). The advisory lock
-- serialises concurrent writers to the same table.
CREATE FUNCTION plan_wording_no_overlap() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('secureshield.plan_wording'));
  IF EXISTS (
    SELECT 1 FROM plan_wording w
    WHERE w.plan_id = NEW.plan_id AND w.id <> NEW.id
      AND daterange(w.effective_from, w.effective_to, '[]')
          && daterange(NEW.effective_from, NEW.effective_to, '[]')
  ) THEN
    RAISE EXCEPTION 'wording % overlaps another version of the same plan', NEW.version
      USING ERRCODE = 'exclusion_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER trg_plan_wording_no_overlap BEFORE INSERT OR UPDATE ON plan_wording
  FOR EACH ROW EXECUTE FUNCTION plan_wording_no_overlap();

-- ---------------------------------------------------------------------------
-- Rating tables (all values come from seed data, never from code)
-- ---------------------------------------------------------------------------

CREATE TABLE rating_version (
  version              text PRIMARY KEY,
  online_discount_pct  numeric(5,4) NOT NULL CHECK (online_discount_pct BETWEEN 0 AND 1),
  tax_rate             numeric(5,4) NOT NULL CHECK (tax_rate BETWEEN 0 AND 1),
  quote_validity_days  integer NOT NULL DEFAULT 7 CHECK (quote_validity_days > 0),
  max_rated_sum_insured numeric(12,2) NOT NULL,   -- above this: not rated, underwriting referral
  effective_from       date NOT NULL,
  is_active            boolean NOT NULL DEFAULT false,
  created_at           timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ux_rating_version_one_active ON rating_version (is_active) WHERE is_active;

CREATE TABLE rating_base (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  rating_version  text NOT NULL REFERENCES rating_version (version),
  plan_id         uuid NOT NULL REFERENCES plan (id),
  sum_insured     numeric(12,2) NOT NULL CHECK (sum_insured > 0),
  base_premium    numeric(12,2) NOT NULL CHECK (base_premium > 0),
  UNIQUE (rating_version, plan_id, sum_insured)
);

-- factor_type 'family': key like 2A1C with adults/children set.
-- factor_type 'age_band': key like 31-35 with min_age/max_age (inclusive) set.
CREATE TABLE rating_factor (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  rating_version  text NOT NULL REFERENCES rating_version (version),
  factor_type     text NOT NULL CHECK (factor_type IN ('family', 'age_band')),
  key             text NOT NULL,
  label           text NOT NULL,
  value           numeric(6,4) NOT NULL CHECK (value > 0),
  adults          smallint,
  children        smallint,
  min_age         smallint,
  max_age         smallint,
  UNIQUE (rating_version, factor_type, key),
  CHECK (
    (factor_type = 'family'
       AND adults BETWEEN 1 AND 2 AND children BETWEEN 0 AND 2
       AND min_age IS NULL AND max_age IS NULL)
    OR
    (factor_type = 'age_band'
       AND min_age IS NOT NULL AND max_age IS NOT NULL AND min_age <= max_age
       AND adults IS NULL AND children IS NULL)
  )
);
CREATE UNIQUE INDEX ux_rating_factor_family_shape
  ON rating_factor (rating_version, adults, children) WHERE factor_type = 'family';

-- Age bands of one rating version may not overlap.
CREATE FUNCTION rating_factor_no_band_overlap() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.factor_type <> 'age_band' THEN
    RETURN NEW;
  END IF;
  PERFORM pg_advisory_xact_lock(hashtext('secureshield.rating_factor'));
  IF EXISTS (
    SELECT 1 FROM rating_factor f
    WHERE f.rating_version = NEW.rating_version AND f.factor_type = 'age_band' AND f.id <> NEW.id
      AND int4range(f.min_age, f.max_age, '[]') && int4range(NEW.min_age, NEW.max_age, '[]')
  ) THEN
    RAISE EXCEPTION 'age band % overlaps another band of rating version %', NEW.key, NEW.rating_version
      USING ERRCODE = 'exclusion_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER trg_rating_factor_no_band_overlap BEFORE INSERT OR UPDATE ON rating_factor
  FOR EACH ROW EXECUTE FUNCTION rating_factor_no_band_overlap();

CREATE TABLE addon (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  rating_version  text NOT NULL REFERENCES rating_version (version),
  code            text NOT NULL,
  name            text NOT NULL,
  price           numeric(12,2) NOT NULL CHECK (price >= 0),
  status          text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
  UNIQUE (rating_version, code)
);

-- ---------------------------------------------------------------------------
-- Quotes, proposals, underwriting
-- ---------------------------------------------------------------------------

-- Created only by the pricing engine on the server; every number is the engine's.
CREATE TABLE quote (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  quote_ref           text NOT NULL UNIQUE,
  customer_id         uuid NOT NULL REFERENCES app_user (id),
  plan_id             uuid NOT NULL REFERENCES plan (id),
  rating_version      text NOT NULL REFERENCES rating_version (version),
  sum_insured         numeric(12,2) NOT NULL CHECK (sum_insured > 0),
  members             jsonb NOT NULL,          -- [{"relationship":"self","age":35}, ...]
  family_type         text NOT NULL,           -- rating_factor key, e.g. 2A1C
  eldest_age          smallint NOT NULL,
  pin_code            char(6) CHECK (pin_code ~ '^[1-9][0-9]{5}$'),
  base_premium        numeric(12,2) NOT NULL,
  family_factor       numeric(6,4) NOT NULL,
  age_factor          numeric(6,4) NOT NULL,
  plan_premium        numeric(12,2) NOT NULL,
  discount            numeric(12,2) NOT NULL,
  addons_total        numeric(12,2) NOT NULL DEFAULT 0,
  tax_rate            numeric(5,4) NOT NULL,
  taxes               numeric(12,2) NOT NULL,
  total               numeric(12,2) NOT NULL,
  monthly_equivalent  numeric(12,2) NOT NULL,
  valid_till          date NOT NULL,
  created_at          timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, customer_id),
  CHECK (total = plan_premium - discount + addons_total + taxes),
  CHECK (jsonb_typeof(members) = 'array' AND jsonb_array_length(members) BETWEEN 1 AND 4)
);
CREATE INDEX ix_quote_customer ON quote (customer_id, created_at DESC);

CREATE TABLE quote_addon (
  quote_id  uuid NOT NULL REFERENCES quote (id) ON DELETE CASCADE,
  addon_id  uuid NOT NULL REFERENCES addon (id),
  price     numeric(12,2) NOT NULL CHECK (price >= 0),   -- price frozen at quote time
  PRIMARY KEY (quote_id, addon_id)
);

CREATE SEQUENCE proposal_no_seq START 1;

CREATE TABLE proposal (
  id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  proposal_no             text NOT NULL UNIQUE,
  quote_id                uuid NOT NULL,
  customer_id             uuid NOT NULL REFERENCES app_user (id),
  -- draft -> accepted | referred | declined (underwriting) -> paid
  -- referred -> accepted | declined (underwriter review)
  status                  text NOT NULL DEFAULT 'draft' CHECK (status IN
                            ('draft', 'accepted', 'referred', 'declined', 'paid', 'withdrawn')),
  uw_reasons              jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{rule, member, result, reason}]
  uw_checked_at           timestamptz,
  nominee_name            text,
  nominee_relationship    text,
  nominee_share           numeric(5,2) CHECK (nominee_share > 0 AND nominee_share <= 100),
  address_line1           text,
  address_line2           text,
  city                    text,
  state                   text,
  pin_code                char(6) CHECK (pin_code ~ '^[1-9][0-9]{5}$'),
  declaration_accepted_at timestamptz,
  wording_read_at         timestamptz,
  reviewed_by             uuid REFERENCES app_user (id),
  reviewed_at             timestamptz,
  review_note             text,
  created_at              timestamptz NOT NULL DEFAULT now(),
  updated_at              timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, customer_id),
  FOREIGN KEY (quote_id, customer_id) REFERENCES quote (id, customer_id),
  CHECK (status IN ('draft', 'withdrawn') OR uw_checked_at IS NOT NULL)
);
-- One live proposal per quote.
CREATE UNIQUE INDEX ux_proposal_quote_live ON proposal (quote_id) WHERE status <> 'withdrawn';
CREATE INDEX ix_proposal_customer ON proposal (customer_id, created_at DESC);
CREATE INDEX ix_proposal_referred ON proposal (status, created_at) WHERE status = 'referred';
CREATE TRIGGER trg_proposal_updated BEFORE UPDATE ON proposal
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE proposal_member (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  proposal_id         uuid NOT NULL REFERENCES proposal (id) ON DELETE CASCADE,
  name                text NOT NULL,
  dob                 date NOT NULL,
  relationship        text NOT NULL CHECK (relationship IN ('self', 'spouse', 'son', 'daughter')),
  has_condition       boolean NOT NULL DEFAULT false,
  declared_conditions jsonb NOT NULL DEFAULT '[]'::jsonb,  -- [{"condition":"hypertension","since":"2023"}]
  uw_result           text CHECK (uw_result IN ('accepted', 'referred', 'declined')),
  uw_reason           text,
  CHECK (has_condition OR declared_conditions = '[]'::jsonb)
);
CREATE INDEX ix_proposal_member_proposal ON proposal_member (proposal_id);

-- ---------------------------------------------------------------------------
-- Payments (idempotent) and policies
-- ---------------------------------------------------------------------------

-- Claimed with INSERT before the gateway is called. A second request with the same
-- key hits the primary key and replays the stored response instead of charging again.
CREATE TABLE idempotency_key (
  customer_id      uuid NOT NULL REFERENCES app_user (id),
  scope            text NOT NULL DEFAULT 'payment' CHECK (scope IN ('payment')),
  key              text NOT NULL CHECK (char_length(key) BETWEEN 8 AND 128),
  request_hash     char(64) NOT NULL,   -- same key + different body is rejected
  status           text NOT NULL DEFAULT 'in_progress' CHECK (status IN ('in_progress', 'completed', 'failed')),
  response_status  smallint,
  response_body    jsonb,
  created_at       timestamptz NOT NULL DEFAULT now(),
  completed_at     timestamptz,
  PRIMARY KEY (customer_id, scope, key),
  CHECK ((status = 'in_progress') = (completed_at IS NULL))
);

CREATE TABLE payment (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  proposal_id        uuid NOT NULL,
  customer_id        uuid NOT NULL REFERENCES app_user (id),
  idempotency_scope  text NOT NULL DEFAULT 'payment' CHECK (idempotency_scope = 'payment'),
  idempotency_key    text NOT NULL,
  method             text NOT NULL CHECK (method IN ('upi', 'card', 'netbanking')),
  payer_ref_masked   text,               -- e.g. ne***@okbank; never a full card number
  amount             numeric(12,2) NOT NULL CHECK (amount > 0),
  currency           char(3) NOT NULL DEFAULT 'INR',
  status             text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'succeeded', 'failed')),
  gateway_ref        text UNIQUE,
  failure_reason     text,
  created_at         timestamptz NOT NULL DEFAULT now(),
  completed_at       timestamptz,
  UNIQUE (customer_id, idempotency_key),
  UNIQUE (id, customer_id),
  FOREIGN KEY (proposal_id, customer_id) REFERENCES proposal (id, customer_id),
  FOREIGN KEY (customer_id, idempotency_scope, idempotency_key)
    REFERENCES idempotency_key (customer_id, scope, key)
);
-- At most one successful payment per proposal, whatever the keys.
CREATE UNIQUE INDEX ux_payment_one_success ON payment (proposal_id) WHERE status = 'succeeded';
CREATE INDEX ix_payment_customer ON payment (customer_id, created_at DESC);

CREATE SEQUENCE policy_no_seq START 4581;   -- next issued: POL-HF-26-004581 (brief, scenario 11)

CREATE TABLE policy (
  id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  policy_no             text NOT NULL UNIQUE,
  customer_id           uuid NOT NULL REFERENCES app_user (id),
  plan_id               uuid NOT NULL REFERENCES plan (id),
  proposal_id           uuid UNIQUE,      -- NULL only for seeded legacy policies
  payment_id            uuid UNIQUE,
  sum_insured           numeric(12,2) NOT NULL CHECK (sum_insured > 0),
  premium_paid          numeric(12,2) NOT NULL CHECK (premium_paid >= 0),
  inception_date        date NOT NULL,    -- start of continuous cover; waiting periods count from here
  start_date            date NOT NULL,    -- current policy term
  end_date              date NOT NULL,
  free_look_end         date NOT NULL,
  wording_version       text NOT NULL,    -- frozen at issue (trigger below)
  status                text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'cancelled', 'expired')),
  nominee_name          text,
  nominee_relationship  text,
  nominee_share         numeric(5,2) CHECK (nominee_share > 0 AND nominee_share <= 100),
  cancelled_at          timestamptz,
  cancel_reason         text,
  refund_amount         numeric(12,2) CHECK (refund_amount >= 0),
  issued_at             timestamptz NOT NULL DEFAULT now(),
  updated_at            timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, customer_id),
  FOREIGN KEY (proposal_id, customer_id) REFERENCES proposal (id, customer_id),
  FOREIGN KEY (payment_id, customer_id)  REFERENCES payment (id, customer_id),
  FOREIGN KEY (plan_id, wording_version) REFERENCES plan_wording (plan_id, version),
  CHECK (end_date > start_date),
  CHECK (inception_date <= start_date),
  CHECK ((proposal_id IS NULL) = (payment_id IS NULL)),
  CHECK ((status = 'cancelled') = (cancelled_at IS NOT NULL))
);
CREATE INDEX ix_policy_customer ON policy (customer_id, start_date DESC);
CREATE INDEX ix_policy_end_date ON policy (end_date) WHERE status = 'active';   -- renewal reminders

-- An issued policy changes only in status (and its cancellation fields).
CREATE FUNCTION policy_guard_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.policy_no, NEW.customer_id, NEW.plan_id, NEW.proposal_id, NEW.payment_id,
      NEW.sum_insured, NEW.premium_paid, NEW.inception_date, NEW.start_date, NEW.end_date,
      NEW.free_look_end, NEW.wording_version, NEW.issued_at)
     IS DISTINCT FROM
     (OLD.policy_no, OLD.customer_id, OLD.plan_id, OLD.proposal_id, OLD.payment_id,
      OLD.sum_insured, OLD.premium_paid, OLD.inception_date, OLD.start_date, OLD.end_date,
      OLD.free_look_end, OLD.wording_version, OLD.issued_at) THEN
    RAISE EXCEPTION 'policy % is issued: only status and cancellation fields may change', OLD.policy_no
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  NEW.updated_at := now();
  RETURN NEW;
END $$;
CREATE TRIGGER trg_policy_immutable BEFORE UPDATE ON policy
  FOR EACH ROW EXECUTE FUNCTION policy_guard_immutable();

CREATE TABLE policy_member (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  policy_id           uuid NOT NULL REFERENCES policy (id) ON DELETE CASCADE,
  name                text NOT NULL,
  dob                 date NOT NULL,
  relationship        text NOT NULL CHECK (relationship IN ('self', 'spouse', 'son', 'daughter')),
  declared_conditions jsonb NOT NULL DEFAULT '[]'::jsonb,
  UNIQUE (id, policy_id)
);
CREATE INDEX ix_policy_member_policy ON policy_member (policy_id);

-- Allocate POL-HF-YY-NNNNNN, skipping any number already taken (e.g. by seed data).
CREATE FUNCTION next_policy_no(p_on date) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  candidate text;
BEGIN
  LOOP
    candidate := 'POL-HF-' || to_char(p_on, 'YY') || '-' || lpad(nextval('policy_no_seq')::text, 6, '0');
    EXIT WHEN NOT EXISTS (SELECT 1 FROM policy WHERE policy_no = candidate);
  END LOOP;
  RETURN candidate;
END $$;

-- ---------------------------------------------------------------------------
-- Claims
-- ---------------------------------------------------------------------------

CREATE SEQUENCE claim_no_seq START 388;   -- next raised: CL-26-0388 (brief, scenario 12)

-- Officer / manager authority, as configuration (seeded).
CREATE TABLE claim_authority (
  role              text PRIMARY KEY CHECK (role IN ('claims_officer', 'senior_claims_manager')),
  max_claim_amount  numeric(12,2)   -- NULL = no upper limit
);

CREATE TABLE claim (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  claim_no            text NOT NULL UNIQUE,
  policy_id           uuid NOT NULL,
  customer_id         uuid NOT NULL REFERENCES app_user (id),
  member_id           uuid NOT NULL,
  hospital_name       text NOT NULL,
  hospital_city       text,
  admission_date      date NOT NULL,
  discharge_date      date,
  mode                text NOT NULL CHECK (mode IN ('cashless', 'reimbursement')),
  diagnosis           text,
  procedure_name      text,               -- matched against procedure_benchmark
  estimate_amount     numeric(12,2) NOT NULL CHECK (estimate_amount > 0),
  billed_amount       numeric(12,2) CHECK (billed_amount > 0),
  bill_items          jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{"item","category","amount"}]
  status              text NOT NULL DEFAULT 'intimated' CHECK (status IN
                        ('intimated', 'documents_complete', 'eligibility_check', 'decided')),
  decision            text CHECK (decision IN ('approved', 'partially_approved', 'rejected')),
  approved_amount     numeric(12,2) CHECK (approved_amount >= 0),
  decision_reason     text,
  decided_by          uuid REFERENCES app_user (id),
  decided_at          timestamptz,
  intimated_at        timestamptz NOT NULL DEFAULT now(),
  created_at          timestamptz NOT NULL DEFAULT now(),
  updated_at          timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, customer_id),
  FOREIGN KEY (policy_id, customer_id) REFERENCES policy (id, customer_id),
  FOREIGN KEY (member_id, policy_id)   REFERENCES policy_member (id, policy_id),
  CHECK (discharge_date IS NULL OR discharge_date >= admission_date),
  CHECK ((status = 'decided') = (decision IS NOT NULL)),
  CHECK ((decision IS NULL) = (decided_by IS NULL) AND (decision IS NULL) = (decided_at IS NULL)),
  CHECK (decision IS DISTINCT FROM 'rejected' OR coalesce(approved_amount, 0) = 0)
);
CREATE INDEX ix_claim_customer ON claim (customer_id, created_at DESC);
CREATE INDEX ix_claim_policy ON claim (policy_id);
CREATE INDEX ix_claim_queue ON claim (status, created_at) WHERE status <> 'decided';
CREATE TRIGGER trg_claim_updated BEFORE UPDATE ON claim
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Tracker history: one row per step transition.
CREATE TABLE claim_event (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  claim_id    uuid NOT NULL REFERENCES claim (id) ON DELETE CASCADE,
  step        text NOT NULL CHECK (step IN ('intimated', 'documents_complete', 'eligibility_check', 'decision')),
  status      text NOT NULL CHECK (status IN ('done', 'in_progress', 'pending')),
  occurred_at timestamptz NOT NULL DEFAULT now(),
  note        text,
  actor_id    uuid REFERENCES app_user (id)
);
CREATE INDEX ix_claim_event_claim ON claim_event (claim_id, occurred_at);

-- Files live in UPLOAD_DIR; the DB keeps metadata. One requirement row per document type.
CREATE TABLE claim_document (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  claim_id           uuid NOT NULL REFERENCES claim (id) ON DELETE CASCADE,
  doc_type           text NOT NULL CHECK (doc_type IN
                       ('id_card', 'doctors_advice', 'cost_estimate', 'discharge_summary', 'final_bill')),
  status             text NOT NULL DEFAULT 'due' CHECK (status IN ('due', 'due_after_discharge', 'received', 'rejected')),
  file_path          text,              -- relative to UPLOAD_DIR
  original_filename  text,
  content_type       text CHECK (content_type IN ('application/pdf', 'image/jpeg', 'image/png')),
  size_bytes         integer CHECK (size_bytes > 0 AND size_bytes <= 10485760),
  sha256             char(64),
  uploaded_by        uuid REFERENCES app_user (id),
  uploaded_at        timestamptz,
  created_at         timestamptz NOT NULL DEFAULT now(),
  UNIQUE (claim_id, doc_type),
  CHECK (status <> 'received'
         OR (file_path IS NOT NULL AND content_type IS NOT NULL AND size_bytes IS NOT NULL AND uploaded_at IS NOT NULL))
);

-- Regional median cost per procedure (AI-C unusual-claim flag).
CREATE TABLE procedure_benchmark (
  procedure_name  text NOT NULL,
  city            text NOT NULL,
  median_amount   numeric(12,2) NOT NULL CHECK (median_amount > 0),
  PRIMARY KEY (procedure_name, city)
);

-- Allocate CL-YY-NNNN, skipping numbers already taken (seed data holds 0389-0392).
CREATE FUNCTION next_claim_no(p_on date) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  candidate text;
BEGIN
  LOOP
    candidate := 'CL-' || to_char(p_on, 'YY') || '-' || lpad(nextval('claim_no_seq')::text, 4, '0');
    EXIT WHEN NOT EXISTS (SELECT 1 FROM claim WHERE claim_no = candidate);
  END LOOP;
  RETURN candidate;
END $$;

-- ---------------------------------------------------------------------------
-- Knowledge base (AI-B)
-- ---------------------------------------------------------------------------

-- One row per document version. superseded_on is the last date the version
-- applies to (inclusive); superseded wording stays for policies that started under it.
CREATE TABLE knowledge_document (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  title            text NOT NULL,
  doc_type         text NOT NULL CHECK (doc_type IN ('policy_wording', 'guide', 'procedure', 'policy')),
  product_line     text NOT NULL CHECK (product_line IN ('health', 'motor', 'all')),
  plan_id          uuid REFERENCES plan (id),
  version          text NOT NULL,
  effective_date   date NOT NULL,
  superseded_on    date,
  audience         text NOT NULL CHECK (audience IN ('customer', 'staff')),
  status           text NOT NULL DEFAULT 'uploaded' CHECK (status IN ('uploaded', 'indexing', 'indexed', 'failed', 'retired')),
  source_file      text NOT NULL,
  content_sha256   char(64),
  chunk_count      integer NOT NULL DEFAULT 0,
  embedding_model  text,
  indexed_at       timestamptz,
  last_error       text,
  uploaded_by      uuid REFERENCES app_user (id),
  created_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (title, version),
  CHECK (superseded_on IS NULL OR superseded_on >= effective_date),
  -- A policy wording must name its plan, so the version-in-force lookup works.
  CHECK (doc_type <> 'policy_wording' OR plan_id IS NOT NULL)
);
CREATE INDEX ix_knowledge_document_filter
  ON knowledge_document (audience, plan_id, effective_date) WHERE status = 'indexed';

CREATE TABLE document_chunk (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  document_id  uuid NOT NULL REFERENCES knowledge_document (id) ON DELETE CASCADE,
  chunk_index  integer NOT NULL CHECK (chunk_index >= 0),
  section      text NOT NULL,
  chunk_text   text NOT NULL,
  token_count  integer NOT NULL CHECK (token_count > 0),
  tsv          tsvector GENERATED ALWAYS AS (
                 setweight(to_tsvector('english', section), 'A') ||
                 setweight(to_tsvector('english', chunk_text), 'B')
               ) STORED,
  embedding    vector(1536),
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (document_id, chunk_index)
);
CREATE INDEX ix_document_chunk_tsv ON document_chunk USING gin (tsv);
CREATE INDEX ix_document_chunk_document ON document_chunk (document_id);
-- Deliberately no ANN (HNSW/IVFFlat) index: after metadata filtering the candidate set
-- is small, and exact cosine search gives deterministic, explainable scores.

-- ---------------------------------------------------------------------------
-- AI and agents
-- ---------------------------------------------------------------------------

-- Written by app/ai_gateway for every model call. Input is stored redacted only.
CREATE TABLE ai_interaction (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id          uuid REFERENCES app_user (id),
  module           text NOT NULL CHECK (module IN ('AI-A', 'AI-B', 'AI-C')),
  purpose          text NOT NULL,           -- e.g. extract_needs, write_reasons, answer, embed
  question_masked  text NOT NULL,
  request_fields   jsonb NOT NULL DEFAULT '[]'::jsonb,   -- names of allow-listed fields sent
  response_json    jsonb,
  sources          jsonb NOT NULL DEFAULT '[]'::jsonb,
  confidence       text CHECK (confidence IN ('HIGH', 'MEDIUM', 'LOW', 'NOT_FOUND')),
  model            text,
  outcome          text NOT NULL CHECK (outcome IN
                     ('ok', 'retried_ok', 'invalid', 'timeout', 'error', 'disabled', 'not_found', 'blocked')),
  fallback_used    boolean NOT NULL DEFAULT false,
  retry_count      smallint NOT NULL DEFAULT 0 CHECK (retry_count BETWEEN 0 AND 1),
  latency_ms       integer CHECK (latency_ms >= 0),
  created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_ai_interaction_user ON ai_interaction (user_id, created_at DESC);
CREATE INDEX ix_ai_interaction_module ON ai_interaction (module, created_at DESC);

CREATE TABLE agent_run (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  goal          text NOT NULL,
  trigger_event text,
  claim_id      uuid REFERENCES claim (id),
  policy_id     uuid REFERENCES policy (id),
  status        text NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'completed', 'stopped', 'failed')),
  step_count    smallint NOT NULL DEFAULT 0 CHECK (step_count BETWEEN 0 AND 6),   -- G3
  started_by    uuid REFERENCES app_user (id),
  started_at    timestamptz NOT NULL DEFAULT now(),
  ended_at      timestamptz
);

CREATE TABLE agent_actions (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id         uuid REFERENCES agent_run (id),
  step_no        smallint CHECK (step_no BETWEEN 1 AND 6),
  agent          text NOT NULL CHECK (agent IN ('orchestrator', 'claims_intake', 'eligibility', 'renewal', 'service')),
  tool           text NOT NULL,
  input          jsonb NOT NULL DEFAULT '{}'::jsonb,
  output         jsonb,
  reason         text,
  sources        jsonb NOT NULL DEFAULT '[]'::jsonb,
  confidence     numeric(3,2) CHECK (confidence BETWEEN 0 AND 1),
  status         text NOT NULL CHECK (status IN ('proposed', 'approved', 'rejected', 'executed', 'blocked')),
  guardrail_ref  text CHECK (guardrail_ref ~ '^G[1-8]$'),
  claim_id       uuid REFERENCES claim (id),
  policy_id      uuid REFERENCES policy (id),
  amount         numeric(12,2) CHECK (amount >= 0),
  required_role  text CHECK (required_role IN ('claims_officer', 'senior_claims_manager', 'underwriter', 'admin')),
  approver_id    uuid REFERENCES app_user (id),
  decided_at     timestamptz,
  decision_note  text,
  created_at     timestamptz NOT NULL DEFAULT now(),
  CHECK (status <> 'blocked' OR guardrail_ref IS NOT NULL),
  CHECK (status NOT IN ('approved', 'rejected') OR (approver_id IS NOT NULL AND decided_at IS NOT NULL))
);
CREATE INDEX ix_agent_actions_status ON agent_actions (status, created_at DESC);
CREATE INDEX ix_agent_actions_claim ON agent_actions (claim_id);
CREATE INDEX ix_agent_actions_run ON agent_actions (run_id, step_no);

-- Kill switch (G8). agent = 'all' pauses every agent.
CREATE TABLE agent_control (
  agent      text PRIMARY KEY CHECK (agent IN ('all', 'claims_intake', 'eligibility', 'renewal', 'service')),
  paused     boolean NOT NULL DEFAULT false,
  paused_by  uuid REFERENCES app_user (id),
  paused_at  timestamptz,
  CHECK (NOT paused OR (paused_by IS NOT NULL AND paused_at IS NOT NULL))
);

-- ---------------------------------------------------------------------------
-- Notifications
-- ---------------------------------------------------------------------------

CREATE TABLE notification (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES app_user (id) ON DELETE CASCADE,
  channel     text NOT NULL CHECK (channel IN ('in_app', 'email')),
  template    text NOT NULL,
  subject     text NOT NULL,
  body        text NOT NULL,
  entity      text,
  entity_id   uuid,
  status      text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'sent', 'failed', 'read')),
  created_at  timestamptz NOT NULL DEFAULT now(),
  sent_at     timestamptz,
  read_at     timestamptz
);
CREATE INDEX ix_notification_user ON notification (user_id, created_at DESC);
CREATE INDEX ix_notification_unread ON notification (user_id) WHERE read_at IS NULL;

-- ---------------------------------------------------------------------------
-- Audit log: append-only and hash-chained
-- ---------------------------------------------------------------------------
-- row_hash = sha256(prev_hash | id | at | actor_id | actor_role | action | entity | entity_id | details)
-- The BEFORE INSERT trigger takes a transaction-scoped advisory lock, assigns the id
-- from the sequence *after* the lock, and links to the latest row. Because the lock is
-- held until commit, id order = commit order = chain order. Requires READ COMMITTED
-- (the default) so the trigger sees the row committed by the previous holder.

CREATE SEQUENCE audit_log_id_seq;

CREATE TABLE audit_log (
  id          bigint PRIMARY KEY,
  at          timestamptz NOT NULL,
  actor_id    uuid REFERENCES app_user (id),
  actor_role  text,
  action      text NOT NULL,          -- e.g. proposal.submitted, payment.succeeded, policy.issued
  entity      text NOT NULL,
  entity_id   text,
  details     jsonb NOT NULL DEFAULT '{}'::jsonb,
  prev_hash   char(64) NOT NULL,
  row_hash    char(64) NOT NULL UNIQUE
);
ALTER SEQUENCE audit_log_id_seq OWNED BY audit_log.id;
CREATE INDEX ix_audit_log_entity ON audit_log (entity, entity_id);
CREATE INDEX ix_audit_log_actor ON audit_log (actor_id, at DESC);

CREATE FUNCTION audit_log_row_hash(
  p_prev_hash text, p_id bigint, p_at timestamptz, p_actor_id uuid, p_actor_role text,
  p_action text, p_entity text, p_entity_id text, p_details jsonb
) RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT encode(sha256(convert_to(concat_ws('|',
           p_prev_hash,
           p_id::text,
           to_char(p_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
           coalesce(p_actor_id::text, ''),
           coalesce(p_actor_role, ''),
           p_action,
           p_entity,
           coalesce(p_entity_id, ''),
           p_details::text), 'UTF8')), 'hex')
$$;

CREATE FUNCTION audit_log_chain() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  last_hash text;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('secureshield.audit_log'));
  SELECT row_hash INTO last_hash FROM audit_log ORDER BY id DESC LIMIT 1;
  NEW.id        := nextval('audit_log_id_seq');
  NEW.at        := clock_timestamp();            -- callers cannot back-date entries
  NEW.details   := coalesce(NEW.details, '{}'::jsonb);
  NEW.prev_hash := coalesce(last_hash, repeat('0', 64));
  NEW.row_hash  := audit_log_row_hash(NEW.prev_hash, NEW.id, NEW.at, NEW.actor_id, NEW.actor_role,
                                      NEW.action, NEW.entity, NEW.entity_id, NEW.details);
  RETURN NEW;
END $$;
CREATE TRIGGER trg_audit_log_chain BEFORE INSERT ON audit_log
  FOR EACH ROW EXECUTE FUNCTION audit_log_chain();

-- Belt and braces: the app role has no UPDATE/DELETE grant, and even the owner is stopped here.
CREATE FUNCTION audit_log_reject_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'audit_log is append-only (% refused)', TG_OP
    USING ERRCODE = 'insufficient_privilege';
END $$;
CREATE TRIGGER trg_audit_log_no_update BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION audit_log_reject_change();

-- TRUNCATE is allowed only for the seed's demo reset, which sets secureshield.allow_reset.
CREATE FUNCTION audit_log_guard_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF coalesce(current_setting('secureshield.allow_reset', true), '') <> 'on' THEN
    RAISE EXCEPTION 'audit_log is append-only (TRUNCATE refused)'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER trg_audit_log_no_truncate BEFORE TRUNCATE ON audit_log
  FOR EACH STATEMENT EXECUTE FUNCTION audit_log_guard_truncate();

-- Walks the chain in id order. ok = false names the first broken row.
CREATE FUNCTION audit_log_verify()
RETURNS TABLE (ok boolean, rows_checked bigint, first_bad_id bigint, problem text)
LANGUAGE plpgsql STABLE AS $$
DECLARE
  r audit_log%ROWTYPE;
  expected_prev text := repeat('0', 64);
  n bigint := 0;
BEGIN
  FOR r IN SELECT * FROM audit_log ORDER BY id LOOP
    n := n + 1;
    IF r.prev_hash <> expected_prev THEN
      RETURN QUERY SELECT false, n, r.id, 'prev_hash does not match the previous row'::text;
      RETURN;
    END IF;
    IF r.row_hash <> audit_log_row_hash(r.prev_hash, r.id, r.at, r.actor_id, r.actor_role,
                                        r.action, r.entity, r.entity_id, r.details) THEN
      RETURN QUERY SELECT false, n, r.id, 'row_hash does not match the row contents'::text;
      RETURN;
    END IF;
    expected_prev := r.row_hash;
  END LOOP;
  RETURN QUERY SELECT true, n, NULL::bigint, NULL::text;
END $$;

-- ---------------------------------------------------------------------------
-- Grants for the API's login role (created by db/init/01-app-role.sh)
-- ---------------------------------------------------------------------------
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'secureshield_app') THEN
    GRANT USAGE ON SCHEMA public TO secureshield_app;
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO secureshield_app;
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO secureshield_app;
    GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO secureshield_app;
    -- Tables and sequences added by later migrations get the same grants.
    ALTER DEFAULT PRIVILEGES IN SCHEMA public
      GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO secureshield_app;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public
      GRANT USAGE, SELECT ON SEQUENCES TO secureshield_app;
    -- Append-only: the API may read and insert audit rows, nothing else.
    REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM secureshield_app;
    -- schema_migrations belongs to the migration runner only.
    REVOKE ALL ON schema_migrations FROM secureshield_app;
  ELSE
    RAISE NOTICE 'role secureshield_app not found: grants skipped (create it, then re-run grants)';
  END IF;
END $$;
