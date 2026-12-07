# AI usage log

Which AI tools we used to build SecureShield, what we asked for, and what we accepted,
changed or rejected. (This is about building the solution. The AI *inside* the product —
AI-A, AI-B and the gateway — is described in the README and `docs/DESIGN.md`.)

## Tool

**Claude Code (Anthropic)**, driven by the team, working directly in this repository.
No other code-generating AI was used. No third-party product code was copied.

## What we asked for, step by step

| Step | What we asked | What we accepted | What we changed or rejected |
|------|---------------|------------------|-----------------------------|
| 1. Foundations | Docker Compose, the full schema, a seed script and `/health` | The two-role database split (owner for migrations, a restricted role for the API), the hash-chained audit log, composite foreign keys so a child row cannot point at another customer's parent | **Rejected** `EXCLUDE` constraints for the date-range overlap checks: they need the `btree_gist` extension, which not every managed Postgres offers. Replaced with triggers. **Changed** the IST timestamps in the seed to a fixed +05:30 offset after the container turned out to have no time-zone database |
| 2. Auth | Sign-up with OTP, sign-in, sessions, role guards | Rotating refresh tokens with reuse detection, the generic sign-in error, a dummy bcrypt check so an unknown account takes the same time as a wrong password, PAN encrypted with an HMAC fingerprint for duplicate checks | **Changed** the guard design to router level, so a new module cannot forget the role check |
| 3. Catalogue and pricing | One pricing engine driven by the rating tables | `Decimal` everywhere, half-up rounding, the "Why this price?" trace naming its source table | **Rejected** inventing a price for ages over 50: the brief's bands stop there, so the engine answers "not rated" with a reason. Added rule UW-6 later to keep that honest |
| 4. Proposal and underwriting | Rules UW-1 to UW-6 in code | The pure rule function, the panel listing every check (pass or fail), declined outranking referred | **Changed** the first draft, which only reported failures; the brief's screen shows what was checked, which is the more useful thing |
| 5–7. Payment, policy, claims, audit | Idempotent payment, policy issue in one transaction, claims with a readiness check, the audit endpoints | Claiming the idempotency key with an insert *before* charging; the policy issued in the same transaction as the payment | — |
| 8–10. AI | The gateway, AI-B and AI-A | The field allow-list, PII redaction in **and** out, schema validation with one retry, an 8-second timeout and a fallback, and a masked `ai_interaction` row per call | **Rejected** letting the model produce any number. It extracts the need as JSON; filtering, ranking and every premium come from code. A premium in a model reply is discarded in favour of the engine's |

## What we checked ourselves

Everything the AI wrote was reviewed before it was committed, and the numbers that matter
are pinned by tests rather than trusted: the four premiums, the half-up rounding at
20 lakh, the full breakdown, the entry-age boundaries, the five-year look-back, payment
idempotency, the policy dates and the audit chain. The suite runs against a real
PostgreSQL 16 with pgvector, not a mock.

Two things the AI got wrong that the tests caught: a Postgres parameter that could not be
type-inferred in `WHERE $1 IS NULL`, and an endpoint written against the wrong signature
of `audit_log_verify()`. Both were found by running the tests, not by reading the code.

## Honesty note

Everything in the demo is synthetic: the insurers, plans, people, policies, claims and
policy wordings are all invented for this exercise, as the brief requires. No real
personal data, and no secrets, are in this repository.
