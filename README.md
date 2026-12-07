# SecureShield

Health-insurance marketplace for the HCLTech AI Commerce Hackathon, Use Case 2.
Quote, compare, buy, manage policies and claims, with two AI assistants (plan advisor
AI-A, knowledge assistant AI-B) and optional claims agents (AI-C).

All plans, insurers, people and policy terms are fictional and synthetic.

## Stack

| Layer    | Technology |
|----------|------------|
| Frontend | React 19 + Vite, one app with three role layouts (customer, staff, admin) |
| Backend  | FastAPI on Python 3.12 |
| Database | PostgreSQL 16 + pgvector (`pgvector/pgvector:0.8.0-pg16`) |
| AI       | OpenAI chat model and `text-embedding-3-small` (1536 dimensions), called only from `backend/app/ai_gateway` |

## Run it

Prerequisites: Docker Desktop (with Compose v2). Python is only needed to generate secrets.

### 1. Create `.env`

```powershell
Copy-Item .env.example .env
```

Fill in `POSTGRES_PASSWORD`, `APP_DB_PASSWORD`, `PAN_ENCRYPTION_KEY`, `PAN_HMAC_KEY`,
`JWT_SECRET` and (for the AI steps) `OPENAI_API_KEY`. Generate the keys with:

```powershell
python -c "from cryptography.fernet import Fernet; print('PAN_ENCRYPTION_KEY=' + Fernet.generate_key().decode())"
```

```powershell
python -c "import secrets; print('PAN_HMAC_KEY=' + secrets.token_urlsafe(48)); print('JWT_SECRET=' + secrets.token_urlsafe(48))"
```

If you change `APP_DB_PASSWORD` in `DATABASE_URL`, keep the two values the same.

### 2. Start the database and API

```powershell
docker compose up --build -d
```

The backend container applies `backend/migrations/*.sql` on start, then serves on port 8000.

### 3. Load the demo data

```powershell
docker compose exec backend python db/seed/seed.py
```

Re-run it any time to reset everything to the demo state. Use `--live-claim` to leave
out claim CL-26-0388 so you can raise it live in acceptance scenario 12 (the next claim
number allocated is then CL-26-0388).

### 4. Check it is up

```powershell
Invoke-RestMethod http://localhost:8000/health
```

Expected: `status: ok`, `database: ok`, a `pgvector` version, `active_plans: 4` and
`business_date: 2026-11-25`. API docs: http://localhost:8000/docs

### 5. Open the app

http://localhost:5173 (the `frontend` service runs Vite and proxies `/api` and `/health`
to the backend, so the browser sees one origin and the refresh cookie just works).
Change the port with `FRONTEND_PORT`.

Without Docker: `uvicorn app.main:app --port 8000` in `backend/`, then `npm install` and
`npm run dev` in `frontend/` (`API_PROXY_TARGET` defaults to http://localhost:8000).

## Demo accounts

All passwords are `Demo@1234`.

| Role | Login | Notes |
|------|-------|-------|
| Customer | neha.kulkarni@example.com | Main demo user, born 14 Mar 1991, Pune 411013. Holds Care Plus POL-HF-25-001207 (renewal due in 49 days) |
| Customer | priya.nair@example.com | Holds Family Shield POL-HF-25-003108, started 22 Oct 2025, so wording 2025.2 applies |
| Claims officer | sunil.pawar@secureshield.example | Decides claims up to INR 1,00,000 |
| Senior claims manager | rahul.verma@secureshield.example | Decides above INR 1,00,000; approves agent proposals |
| Underwriter | meena.iyer@secureshield.example | Reviews referred proposals |
| Admin | admin@secureshield.example | Plans, rating tables, knowledge documents |

Staff accounts exist only through the seed script or the admin; public sign-up always
creates a customer.

## Sign-in and sessions

| Endpoint | Who | What |
|----------|-----|------|
| `POST /api/auth/otp/send`, `/otp/verify` | anyone | Mobile OTP. Sandbox code is `MOCK_OTP_CODE` (default `123456`); `OTP_ADAPTER_MODE=fail` simulates an SMS outage |
| `POST /api/auth/register` | anyone | Always creates a **customer**; a `role` field is rejected. KYC shows *Verified* when the mobile was OTP-verified, otherwise *Pending* |
| `POST /api/auth/login` | anyone | Email or mobile + password. One generic error for every failure; 5 failures lock the account for 15 minutes |
| `POST /api/auth/refresh`, `/logout` | cookie | Rotate or end the session |
| `GET /api/customer/me`, `POST /api/customer/me/mobile/verify`, `PATCH /api/customer/me/preferences` | customer | Profile (PAN only as `pan_masked`) |
| `GET /api/staff/me` | staff roles | |
| `POST /api/admin/staff`, `GET /api/admin/users` | admin | Create staff accounts, list users |

- **Access token:** JWT, 15 minutes, kept in memory only (never localStorage).
- **Refresh token:** opaque, httpOnly cookie `ss_refresh` scoped to `/api/auth`, 7 days,
  rotated on every refresh. Re-using a rotated token after `REFRESH_REUSE_GRACE_SECONDS`
  revokes the whole session family (and its access tokens).
- **Every request** re-reads role and status from the database, so a disabled user or a
  revoked session stops working at once.
- **PAN** is stored Fernet-encrypted plus an HMAC fingerprint for duplicate checks.
- New `.env` settings: `FRONTEND_PORT`, `REFRESH_REUSE_GRACE_SECONDS`,
  `LOGIN_MAX_FAILURES`, `LOGIN_LOCK_MINUTES`. The API refuses to start if
  `JWT_SECRET` is shorter than 32 characters or the PAN keys are missing.

## Plans, quotes and pricing

One engine, `backend/app/pricing/engine.py` `quote()`, prices every screen, saved quotes,
proposals (step 4) and the AI advisor (step 10). It is a pure function over the rating
tables, which are loaded from the database (seeded from `db/seed/data/catalog.json`).

```
plan premium = base(plan, cover) x family-type factor x age-band factor of the eldest   -> rupee, half up
discount     = online discount % x plan premium                                          -> rupee, half up
total        = plan premium - discount + add-ons + taxes (tax rate from config, 0% in demo)
```

Money is `Decimal` in Python and `NUMERIC(12,2)` in the database. Every result carries a
`trace` (the "Why this price?" list), each step naming its source rating table.

**Not rated, on purpose.** The engine returns `rated: false` with a reason instead of
inventing a price when: the eldest member is over 50 (the brief's age bands stop at 50;
underwriting decides older members in step 4), the family shape is not in the table (for
example 1 adult + 1 child), the plan is not offered at that cover (Premier Health at
5 lakh), or the cover is above INR 20 lakh (needs underwriting).

| Endpoint | Who | What |
|----------|-----|------|
| `GET /api/plans?members=self:35,spouse:33,son:6&cover=1000000&pin=411013` | anyone | Plans with premiums. Filters `no_copay`, `maternity`, `max_waiting_months`, `max_premium`; `sort=recommended,premium,waiting,hospitals` |
| `GET /api/plans/compare?ids=OR-CB,BG-FS,HL-PH` (+ members, cover) | anyone | Up to 3 plans side by side, with the best value per row |
| `GET /api/plans/{code}` | anyone | One plan |
| `POST /api/quotes/preview` | anyone | Full breakdown and trace. The request has no price fields; extra fields are rejected |
| `POST /api/customer/quotes`, `GET /api/customer/quotes[/{ref}]` | customer | Save a quote (reference like `FS-10L-2026-1125`, valid 7 days, "emailed" through the mock channel), list and read your own |

In the UI: quick quote on the home page, then **Plans** (filter, sort, tick up to 3 to
compare), **Compare**, and **View premium** (cover selector, add-ons, "Why this price?",
Save quote). Choices are kept in `sessionStorage` while you move around, sign in or sign up.

## Proposal and underwriting

The proposal turns a saved quote into an application: a health declaration per member,
the nominee, the communication address and two declarations. It can be saved and resumed
(SS-D5). Submitting runs the rules in `backend/app/underwriting/engine.py` — a pure
function, no model involved — and stores the result with the proposal in one transaction.

| Rule | Check | Outcome |
|------|-------|---------|
| UW-1 | Adult entry age 18 to 65 | Outside: **Declined** |
| UW-2 | Child entry age 91 days to 25 years | Outside: **Declined** |
| UW-3 | Cancer, heart disease, kidney disease or HIV declared within the last 5 years | **Referred** |
| UW-4 | Cover above INR 20 lakh | **Referred** (medical tests) |
| UW-5 | Any other condition, for example hypertension | **Accepted**, standard waiting period, no loading |
| UW-6 | A date of birth that contradicts the age the quote was priced on | **Referred** for re-rating |

Declined outranks Referred, which outranks Accepted. Every rule that ran is shown to the
customer, pass or fail, so they see what was checked. **Only an Accepted proposal can go
to payment**; the API refuses the rest, not just the screen.

| Endpoint | Who | What |
|----------|-----|------|
| `GET /api/underwriting/conditions` | anyone | The conditions the form offers |
| `POST /api/customer/proposals` `{quote_ref}` | customer | Start, or resume, the draft for a quote |
| `PATCH /api/customer/proposals/{no}` | customer | Save any part of the form |
| `POST /api/customer/proposals/{no}/submit` | customer | Run underwriting and store the result |
| `POST /api/customer/proposals/{no}/withdraw` | customer | Withdraw, freeing the quote for a new proposal |
| `GET /api/staff/underwriting/referred` | underwriter | The referral queue (no PAN, no contact details) |
| `POST /api/staff/underwriting/referred/{no}/decision` | underwriter | Accept or decline, with a note the customer sees |

The people covered must match the quote, so the premium cannot drift. Cover starts the day
after purchase, and entry ages are worked out on that date.

## Payment and the policy

Payment is the only step that can issue a policy, and it is written to survive a double
click, a refresh or a flaky network.

- The browser sends an **`Idempotency-Key`** header. The server claims that key with a
  unique insert *before* it charges anything. A replay of a completed key returns the
  original result (one payment row, one policy); the same key with a different body is
  refused with `idempotency_conflict`; a key still in flight gets `payment_in_progress`.
- The charge, the policy, the audit rows and the notification all happen in **one
  transaction**. A decline (`PAYMENT_ADAPTER_MODE=fail`) writes the failed attempt and its
  audit row, leaves the proposal payable, and the screen retries with a fresh key.
- The policy freezes `wording_version` at issue, so later wording changes cannot alter a
  policy already sold. A database trigger enforces it.
- Only an **Accepted** proposal can be paid; Referred and Declined are refused by the API.

| Endpoint | Who | What |
|----------|-----|------|
| `POST /api/customer/payments` | customer | Pay for an accepted proposal and issue the policy (needs `Idempotency-Key`) |
| `GET /api/customer/policies[/{policy_no}]` | customer | The policies you own, with the certificate detail |
| `POST /api/customer/policies/{policy_no}/cancel` | customer | Free-look cancellation with the refund |
| `GET /api/payments/sandbox` | anyone | The sandbox banner text and test payer details |

The demo buys Family Shield at 10 lakh with critical illness and personal accident for
**INR 23,296.00**, issuing **POL-HF-26-004581**, 26 Nov 2026 to 25 Nov 2027, free-look
until 25 Dec 2026 (30 days counted from the start date inclusive).

## The AI gateway

`backend/app/ai_gateway/` is the **only** module allowed to call OpenAI. Every AI feature
goes through `ask_model(...)`, which applies, in this order:

1. a **field allow-list** per task — nothing outside it is ever sent;
2. **redaction both ways** — PAN, Indian mobile, email and Aadhaar are masked on the way
   out and on the way back (Aadhaar is matched before mobile so a 12-digit number is never
   split);
3. a hard **`AI_TIMEOUT_SECONDS` wall-clock timeout**;
4. a **Pydantic schema check with exactly one retry**;
5. a **deterministic fallback** if anything above fails.

Every call writes one masked `ai_interactions` row — the task, the allow-listed field
names, the sources, the confidence, the latency and the outcome (`ok`, `retried_ok`,
`invalid`, `timeout`, `error`, `disabled`). With `AI_ENABLED=false` or no key, every
feature still answers from its fallback, so the demo never depends on the network.

## The policy assistant (AI-B)

`POST /api/customer/assistant/ask` answers questions about **your own** policy wording.

- **Filter first, search second.** The query is narrowed to the customer's plan, audience
  and the `wording_version` frozen on their policy *before* any search runs.
- **Hybrid retrieval**: Postgres full-text search (tsvector + GIN) and exact pgvector
  cosine search, merged with Reciprocal Rank Fusion.
- **Confidence**: above 0.80 HIGH, 0.65–0.80 MEDIUM, below that it says it could not find
  the answer and flags a follow-up with a human instead of guessing.
- Answers cite the document, section, version and effective date.
- Priya's policy is pinned to wording **2025.2**, so she is told the 36-month waiting
  period her policy actually carries, with a note that 2026.1 (24 months) is now current.
- Document text is sanitised before it reaches the model and passed as delimited untrusted
  data, so a document that tries to give instructions is ignored. There is a test for it.

Admins load and re-index documents at `POST/GET /api/admin/knowledge/documents`. To load
the four sample wordings:

```powershell
cd backend; python ../db/knowledge/ingest.py
```

## The plan advisor (AI-A)

`POST /api/advisor/ask` (also available signed in at `/api/customer/advisor/ask`) takes a
sentence like *"I need coverage for my family of 4, parents are 60+, budget around 20,000
per year"* and returns ranked plans.

**The model never prices anything.** It is asked for one thing only — the need, as JSON
(members, cover, budget, priorities) — and the schema drops any price-shaped key it tries
to return. Filtering, ranking, every rupee and every reason come from
`catalog.service` and `pricing.engine`. A plan over budget is shown as *Above budget* with
the shortfall, and an excluded plan says why (for example a 10% co-payment, or a 3-year
waiting period). With `AI_ENABLED=false` or no API key the advisor falls back to a
deterministic reader, so the demo works offline. Every ask writes a masked
`ai_interactions` row and an `advisor.ask` audit entry.

## Claims

| Endpoint | Who | What |
|----------|-----|------|
| `POST /api/customer/claims`, `GET /api/customer/claims[/{no}]` | customer | Raise and track a claim on your own active policy, with its event tracker |
| `GET /api/customer/claims/{no}/readiness` | customer | **Claim Readiness Check**: policy active on the admission date, waiting periods, documents still due, and non-payable items read from the wording version frozen on the policy. It never says a claim will be paid |
| `POST /api/customer/claims/{no}/documents` | customer | Upload to `UPLOAD_DIR/claims/<claim_no>/`, limited by `MAX_UPLOAD_MB` and `ALLOWED_UPLOAD_TYPES` |
| `GET /api/staff/claims`, `POST /api/staff/claims/{no}/decision` | claims officer, senior manager | The queue and the decision. A claims officer may decide up to `claim_authority.max_claim_amount` (INR 1,00,000 in the seed) and must escalate above it |

## Audit trail

`audit_log` is append-only and hash-chained: each row's hash covers the row before it, and
the API's database role has no UPDATE, DELETE or TRUNCATE on it. Rows are written in the
same transaction as the action they record, so the log and the data can never disagree.

- `GET /api/admin/audit` — read the trail, filtered by action or entity.
- `GET /api/admin/audit/verify` — re-walk the whole chain. In the UI: **Admin → Audit trail
  → Verify the chain**. A test proves that editing a row (even with the trigger disabled)
  makes verification fail and names the broken entry.

## Demo clock

The brief's demo takes place on **25 Nov 2026** (the new policy starts 26 Nov 2026, the
Care Plus renewal is due in 49 days). `DEMO_TODAY=2026-11-25` in `.env` makes every
date calculation use that day. Empty it to use the real date (Asia/Kolkata).

## Tests

The suite is 211 tests and must be run serially against one database (several pytest
processes sharing a database deadlock each other). Database tests reset a throwaway
database with the seed, so they never use your demo database. With Docker running:

```powershell
docker compose exec db psql -U secureshield_owner -d secureshield -c "CREATE DATABASE secureshield_test"
```

```powershell
docker compose exec -e TEST_MIGRATION_DATABASE_URL=postgresql://secureshield_owner:<POSTGRES_PASSWORD>@db:5432/secureshield_test -e TEST_DATABASE_URL=postgresql://secureshield_app:<APP_DB_PASSWORD>@db:5432/secureshield_test backend pytest -q
```

Replace the two `<...>` placeholders with the values from your `.env`.

## Repository layout

```
backend/
  app/
    core/          config, database, business clock, migration runner, /health
    auth/          sign-up, login, sessions, role guards                (step 2)
    catalog/       plans, filters and comparison                        (step 3)
    pricing/       the one quote() engine                               (step 3)
    underwriting/  proposal rules                                       (step 4)
    payments/      idempotent mock payment                              (step 5)
    policies/      issue, list, cancel within free-look                 (step 5)
    claims/        raise, upload, track, decide                         (step 6)
    audit/         hash-chained audit log and verify endpoint           (step 7)
    ai_gateway/    the only module that calls OpenAI                    (step 8)
    knowledge/     document ingest, chunking, hybrid retrieval          (step 9)
    assistant/     AI-B answers                                         (step 9)
    advisor/       AI-A plan advisor                                    (step 10)
    agents/        AI-C claims and renewal agents                       (step 11)
    notifications/ in-app and mock email
  migrations/      numbered SQL migrations (0001_init.sql = full schema)
  tests/
frontend/src/{customer,staff,admin,shared}
db/
  init/            first-start script that creates the app's database role
  seed/            seed.py + data/*.json (all demo data, rating tables included)
  knowledge/       approved knowledge documents for AI-B                (step 9)
docs/              submission documents                                 (step 12)
uploads/           claim files (not committed)
```

## Database notes

- **Two roles.** Migrations and the seed run as the owner (`MIGRATION_DATABASE_URL`).
  The API connects as `secureshield_app`, which has no UPDATE, DELETE or TRUNCATE on
  `audit_log`.
- **Money** is `NUMERIC(12,2)` everywhere; rating factors are `NUMERIC(6,4)`.
- **Rating tables, add-ons, tax rate and discount** live in `db/seed/data/catalog.json`
  and the `rating_*` and `addon` tables, never in code.
- **Ownership.** Customer rows carry `customer_id`, and children reference their parent
  by `(id, customer_id)`, so a claim can never point at another customer's policy.
- **Wording versions.** `plan_wording` holds the rule-bearing versions per plan, and a
  trigger allows only one version in force on any date. `policy.wording_version` is set
  at issue, and a trigger stops it (or any other term) from changing later.
- **Payments.** `idempotency_key` is claimed with an INSERT before charging; a partial
  unique index allows only one successful payment per proposal.
- **Audit log** is append-only and hash-chained (`prev_hash`, `row_hash` set by a BEFORE
  INSERT trigger). `SELECT * FROM audit_log_verify()` walks the chain.
- **Numbers.** `next_policy_no()` and `next_claim_no()` allocate POL-HF-26-004581 and
  CL-26-0388 onwards, skipping numbers the seed already used.
