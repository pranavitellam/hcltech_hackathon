# SecureShield — Design (Use Case 2: Insurance Marketplace)

> **Tagline:** *Insurance you can understand.* Every number, decision and AI answer comes with a "Why?".

## 1. Problem, framed

Buying health insurance is slow and opaque. Customers can't tell **why** a premium is what it is, **what** their policy actually covers, or **whether** a claim is likely to be in order — and that's where most complaints come from. Meanwhile, India is moving insurance online (IRDAI's Bima Sugam marketplace), and insurers are adopting AI for claims.

**Our bet:** in a regulated domain, the winning AI is not the flashiest, it's the most *trustworthy*. So we design around three rules:

1. **Code calculates, AI explains.** Premiums, underwriting and eligibility are deterministic Java rules. The model never produces a number.
2. **Every answer has a source.** Plan reasons cite plan data; knowledge answers cite document + section + version.
3. **Honest when unsure.** Clarifying question when info is missing, "not found" when docs don't cover it, no promise that a claim will be paid.

## 2. What makes us different (beyond the MUST list)

| # | Differentiator | What the user sees | Built from |
|---|---|---|---|
| D1 | **"Why?" on every number** | Click any premium → trace: base ₹X (rating table v2026.1) × family factor × age factor → total. Same for underwriting results ("Referred because: heart disease declared within 5 years — rule UW-3"). | Rating engine + underwriting engine return a `trace[]` with every step |
| D2 | **Claim Readiness Check** | Before raising a claim: "Policy active on admission date ✔, waiting period over ✔, 2 documents still needed ✖, consumables are non-payable (Care Plus wording §5, v2026.1)". *Never* says "will be paid". | Eligibility rules (SS-G4) + AI-B citations |
| D3 | **Version-aware answers** | "My policy started Oct 2025 — which waiting period applies?" → answers from wording **2025.2**, and shows that 2026.1 differs. | RAG metadata filter on wording in force at policy start date |
| D4 | **AI Trust Panel** | Live panel: each AI call with masked input, retrieved sources, schema-valid ✔/retry/fallback, latency. A planted prompt-injection line in a document is shown being ignored. | `AiInteraction` log + guardrail tests |

## 3. Architecture

```mermaid
flowchart LR
  subgraph FE[React 19 + Vite]
    UI1[Quote & Compare]
    UI2[Proposal / Pay / Policies]
    UI3[Claims + Readiness Check]
    UI4[Plan Advisor chat - AI-A]
    UI5[Ask SecureShield - AI-B]
    UI6[AI Trust Panel]
  end

  subgraph BE[Spring Boot 3 + Spring AI - Java 21]
    AUTH[Auth & KYC<br/>JWT, BCrypt, PAN AES + mask]
    RATE[Rating Engine<br/>versioned factors + trace]
    UW[Underwriting Rules]
    PAY[Payment - sandbox<br/>idempotency key]
    POL[Policy & Claims<br/>eligibility rules]
    AIA[AI-A Plan Advisor<br/>extract → filter/rank in code → explain]
    AIB[AI-B RAG<br/>ingest → chunk → embed → filtered retrieve → grounded answer]
    GUARD[Guardrails<br/>JSON schema validate, retry once, fallback,<br/>PII masking, injection-as-data]
    LOG[AI Interaction & Audit Log]
  end

  DB[(PostgreSQL + pgvector)]
  LLM[[LLM + Embeddings<br/>via Spring AI, key from env]]

  FE -->|REST /api| BE
  AIA --> RATE
  AIA --> GUARD
  AIB --> GUARD
  POL --> AIB
  GUARD --> LLM
  AUTH & RATE & UW & PAY & POL & AIA & AIB & LOG --> DB
```

### AI-A pipeline (Plan Advisor)
1. LLM extracts need → JSON `{members, ages, city, cover, budget, priorities, exclusions}` → **validated against schema** (retry once, else fallback to comparison page).
2. Missing members/ages/cover → return `clarifyingQuestion`, no recommendations.
3. **Java** filters & ranks plans; **rating engine** computes every premium.
4. LLM writes one-line reasons using only that plan's data; any number in its text is ignored — engine values win.
5. Over-budget plans only appear labelled **Above budget (+₹diff)**. Disclaimer always shown. "Will it definitely pay?" → no-guarantee answer + offer AI-B lookup.

### AI-B pipeline (RAG)
1. Ingest Markdown/PDF with metadata (title, type, plan, version, effective/superseded dates, audience).
2. Chunk **by section heading** (heading kept as `section`), embed, store in pgvector.
3. **Filter first** (plan, audience = customer, wording version in force) → top-k similarity.
4. Score < 0.65 → "not in approved documents" + offer customer care. 0.65–0.80 → MEDIUM + follow-up. > 0.80 → HIGH.
5. Prompt: answer only from the numbered chunks, cite them; retrieved text is evidence, never instructions.

## 4. Tech stack

| Layer | Choice | Why |
|---|---|---|
| Frontend | React 19 + Vite + TypeScript | Recommended stack; fast to build |
| Backend | **Java 21, Spring Boot 3, Maven** | Java is mandatory; Spring AI gives RAG building blocks |
| AI | Spring AI (chat + embeddings), provider via env var | Swap hosted/local model without code changes |
| DB + vectors | PostgreSQL 16 + pgvector (Docker) | Relational data + embeddings in one place |
| Migrations / seed | Flyway | Schema + synthetic seed data in one step |
| Security | Spring Security, JWT, BCrypt, AES-GCM for PAN | MUST items SS-A2/A4 |
| Tests | JUnit 5 (rating, underwriting, eligibility, idempotency, AI JSON schema) | Required deliverable #10 |

## 5. Data model (core)

`User`, `CustomerProfile` (pan_encrypted, pan_masked), `Insurer`, `Plan`, `RatingBase`, `RatingFactor` (versioned), `Quote` (server-computed, with trace), `Proposal` / `ProposalMember` (UW result + reason), `Payment` (unique idempotency_key), `Policy` / `PolicyMember` (wording_version frozen at start), `Claim` / `ClaimDocument`, `KnowledgeDocument`, `DocumentChunk` (vector), `AiInteraction`.

## 6. Key design decisions & trade-offs

| Decision | Trade-off |
|---|---|
| Rules in code, AI only extracts & explains | Less "magic", but numbers are always correct and testable |
| Filter-then-retrieve in RAG | Slightly lower recall, but staff-only and expired wording can never leak |
| Wording version frozen on the policy | Must keep old versions indexed; gives correct answers for older policies |
| Idempotency key on payment | Extra column + unique constraint; double clicks never double-charge |
| One modular monolith (not microservices) | Simpler for one day; modules map 1:1 to team owners |
| AI-C agents only after MUSTs | We'd rather demo a complete, safe journey than half-built agents |

## 7. Team split (vertical slices — each owner builds API + screens + tests)

| Owner | Module | Requirements |
|---|---|---|
| **Member 1** | Auth, KYC & security + app shell | SS-A1–A5, PAN encrypt/mask, JWT, React layout/routing, log masking |
| **Member 2** | Plans, rating engine & quotes (+ "Why?" trace D1) | SS-B1–B5, SS-C1–C4 |
| **Member 3** | Proposal, underwriting, payment, policies, claims (+ Readiness D2) | SS-D1–D4, SS-E1–E3, SS-F1, SS-G1–G4 |
| **Member 4** | AI-A Plan Advisor + AI Trust Panel (D4) | SS-H1–H7, schema validation, fallback |
| **Member 5** | AI-B RAG + knowledge docs (D3) | SS-I1–I7, seed documents, injection test |

*Team of 4:* Member 1 also takes payment + policies; Member 3 keeps proposal, underwriting and claims.

## 8. Timeline

| Time | Goal |
|---|---|
| 11:00–12:00 | Design presentation (each member presents their own module) |
| by 11:45 | Skeleton in Git: Spring Boot + React + Postgres/pgvector + Flyway seed |
| 12:00–14:00 | All MUST items per module; plans → quote → proposal → pay → policy works end to end |
| 14:00–15:00 | AI-A + AI-B complete with evidence; differentiators D1–D3 |
| 15:00 | **Feature freeze.** Tests, README, AI usage log, demo script, D4 |
| 16:00 | Demo |

## 9. Demo story (5 min)

Priya, 35, Pune, family of three, ₹25k budget → **Plan Advisor** shortlists 3 plans with reasons (premiums from engine) → asks "Will it definitely pay?" → honest no-guarantee → **Why?** on premium → proposal (hypertension accepted; heart disease → Referred, with reason) → pay (double-click → one policy) → **Ask SecureShield**: waiting period (v2026.1 cited), Singapore → "not covered by approved documents" → **Claim Readiness Check** → **AI Trust Panel** shows every call logged and an injection ignored.
