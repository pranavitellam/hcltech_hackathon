# SecureShield — submission checklist

Use Case 2, Insurance Marketplace. All data is synthetic.

| # | Deliverable | Where it is |
|---|-------------|-------------|
| 1 | Working application | `docker compose up -d`, then the seed. UI at http://localhost:5173, API docs at http://localhost:8000/docs. See the README |
| 2 | Source code | This repository. Layout and database notes are in the README |
| 3 | Design | `docs/DESIGN.md` (architecture, stack, AI pipelines, team split) |
| 4 | Seed / demo data | `db/seed/seed.py` + `db/seed/data/*.json`. Re-run any time to reset; `--live-claim` prepares scenario 12 |
| 5 | One-command start | `docker compose up -d` (the backend applies migrations on start) |
| 6 | AI pipelines | README, "AI gateway", "AI-A" and "AI-B" sections; code in `backend/app/ai_gateway`, `app/advisor`, `app/assistant`, `app/knowledge` |
| 7 | Guardrails and fallbacks | Field allow-list, PII redaction in and out, JSON-schema validation with one retry, 8-second timeout, deterministic fallback. Every call logged to `ai_interaction` with masked input |
| 8 | Audit trail | Hash-chained `audit_log`, append-only (the API role has no UPDATE/DELETE/TRUNCATE). Admin → Audit trail → **Verify the chain** |
| 9 | AI usage log | `docs/AI_USAGE_LOG.md` |
| 10 | Automated tests | `backend/tests/` — **211 tests, all passing**: premium calculation, underwriting rules, claim eligibility, payment idempotency, the AI response schema, retrieval and version freezing, and validation/error messages. See the README for how to run them |
| 11 | Agent audit log | AI-C was not built (stretch). The audit trail and the underwriter's referral queue show the approval route |
| 12 | Demo script | `docs/DEMO_SCRIPT.md` — five minutes, follows section 3.11, names who presents each part |
| 13 | Clean repository | No secrets (`.env` is git-ignored; `.env.example` holds placeholders only), no real personal data, no third-party product code |

## Non-functional requirements

| Area | How we meet it |
|------|----------------|
| Security | bcrypt passwords; every protected action authorised on the server, and every customer query filtered by `customer_id`, so one customer can never read another's quotes, proposals, policies or claims (tested); PAN encrypted at rest and shown masked; parameterised queries throughout; no secrets in the repository |
| Privacy | Synthetic data only; PAN, mobile and email masked in logs and in anything sent to the model; consent captured at registration |
| Data integrity | Money is `Decimal` in Python and `NUMERIC(12,2)` in the database — never a float; one premium engine on the server; the policy is issued in the same transaction as a successful payment; payments are idempotent; an issued policy changes only in status and its wording version never changes (enforced by a trigger) |
| Usability | Responsive to tablet width; plain-language validation; keyboard-usable forms; amounts in INR with Indian digit grouping (1,25,000) |
| Reliability | One seed script resets the demo; the app starts with one documented command |
| AI quality | Model output validated against a schema; answers grounded in plan data or retrieved documents with visible sources; premiums, underwriting and claim authority enforced in code; a friendly fallback when the model fails or has no evidence |
| Observability | Audit rows for proposals, payments, policy issue and claim decisions; every AI request logged with module, masked input, sources, output, confidence and latency |

## Known gaps

- **AI-C (claims agents)** was not built; it is the brief's stretch goal.
- **Motor insurance (SS-B6)** was not built; it is a "could".
- The **knowledge documents must be ingested once** before the AI-B demo:
  `cd backend; python ../db/knowledge/ingest.py`. It is idempotent.
- With no OpenAI key the AI features answer from their deterministic fallbacks. That is by
  design and the demo works that way, but set `OPENAI_API_KEY` and `AI_ENABLED=true` to
  show the model path.
- `docker compose` has not been run on this machine (no Docker here). The app was
  developed and tested against a local PostgreSQL 16 with pgvector, which is what the
  compose file provides. **Run it once on a machine with Docker before the demo.**
