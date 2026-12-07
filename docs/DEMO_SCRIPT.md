# SecureShield — demo script (5 minutes)

Follow the acceptance scenarios in section 3.11. The business clock is fixed at
**25 Nov 2026** (`DEMO_TODAY`), so every date below is reproducible.

**Before you start:** `docker compose up -d`, then `docker compose exec backend python db/seed/seed.py --live-claim`
(the `--live-claim` flag leaves claim CL-26-0388 out so scenario 12 can raise it live).
Open http://localhost:5173. Passwords are all `Demo@1234`.

| # | Scenario | Who presents | What to show | Expected |
|---|----------|--------------|--------------|----------|
| 1 | Register | *Member 1* | Sign up with a fresh email; verify the mobile with OTP `123456` | KYC **Verified**, PAN shown masked. A second sign-up with the same email is rejected |
| 2 | Invalid input | *Member 1* | PAN of 9 characters, a weak password, a date of birth under 18 | Three inline errors; nothing is sent to the server |
| 4 | Quick quote | *Member 2* | Home page: You 35, Spouse 33, Son 6, PIN 411013, 10 lakh | **14,883 / 19,239 / 21,417 / 27,951** |
| 6 | Compare | *Member 2* | Tick Care Basic, Family Shield, Premier Health → Compare | Features match the plan table; the 10% co-payment is flagged |
| 7 | Breakdown | *Member 2* | Family Shield → View premium → tick critical illness + personal accident → **Why this price?** | 11,800 × 1.65 × 1.10 = 21,417, − 1,071, + 2,950, total **23,296**; every line names its rating table |
| 5 | Change cover | *Member 2* | Switch to 20 lakh | **29,948** (29,947.50 rounded half up), the same everywhere |
| 13 | AI-A advisor | *Member 4* | "I'm 35 and live in Pune. My wife is 33 and our son is 6. We want INR 10 lakh cover. Maternity isn't needed. Short waiting period matters most, under INR 25,000 a year." | Family Shield first, Care Plus second, Premier Health **Above budget**, Care Basic excluded with its reason. Ask "Will Family Shield definitely pay all our claims?" → no promise |
| 8 | Proposal | *Member 3* | Sign in as Neha, buy Family Shield, declare **hypertension since 2023** for Aditya | **Accepted**: the panel lists every check, with "standard waiting period and no extra premium" |
| 9 | Referral & decline | *Member 3* | Repeat with **heart disease since 2024** → then a spouse date of birth making them 70 | **Referred**, then **Declined for entry age**. Neither can pay. Sign in as Meena (underwriter) to clear the queue |
| 10 | Payment | *Member 3* | Pay with the sandbox UPI id `neha.kulkarni@okbank`; **click Pay twice quickly**. Then repeat with the sandbox set to fail | One payment, one policy. The rejected payment issues no policy and the customer retries |
| 11 | My policies | *Member 3* | Open My policies, then cancel within free-look | **POL-HF-26-004581**, 26 Nov 2026 – 25 Nov 2027, free-look ends **25 Dec 2026** |
| 12 | Claim | *Member 5* | On Care Plus POL-HF-25-001207 raise a cashless claim, estimate **INR 1,25,000** | **CL-26-0388** with its tracker; the discharge summary is due after discharge |
| 14–16 | AI-B | *Member 4* | As Neha: "What is the waiting period for existing conditions on my plan?" Then the Singapore question | Confidence **HIGH** with document, section and version. The uncovered question says so instead of guessing |
| 17 | Version-aware | *Member 4* | As **Priya** (policy started 22 Oct 2025), same question | Answered from wording **2025.2**, noting that 2026.1 differs |
| — | Trust | *Member 1* | Admin → **Audit trail** → Verify the chain | "All N entries verify: the hash chain is unbroken" |

## If something fails live

- The AI needs no network: with `AI_ENABLED=false` both assistants fall back to the
  deterministic path and still answer, with the fallback marked.
- Re-run the seed to reset everything to this exact state in a few seconds.
- A backup screen recording of this run is recommended.
