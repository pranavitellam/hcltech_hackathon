"""Reset the database to the SecureShield demo data (Use Case 2, section 3.12).

Usage, from the repository root:
    python db/seed/seed.py               # all demo data, including the five claims
    python db/seed/seed.py --live-claim  # leave out CL-26-0388 so it can be raised live
                                         # (acceptance scenario 12); the next claim number
                                         # allocated is then CL-26-0388
In Docker:
    docker compose exec backend python db/seed/seed.py

Connects with MIGRATION_DATABASE_URL (the owner role), because a reset truncates
audit_log, which the API's role can never do. Everything runs in one transaction.
All values come from the JSON files in db/seed/data; nothing is rated here.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import shutil
import sys
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import bcrypt
import psycopg
from cryptography.fernet import Fernet
from psycopg.types.json import Jsonb

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(__file__).resolve().parent / "data"

# Every table, children first. TRUNCATE ... CASCADE handles order anyway; the list
# keeps the reset explicit and fails loudly if a table is renamed.
TABLES = [
    "agent_actions", "agent_run", "agent_control", "ai_interaction",
    "document_chunk", "knowledge_document",
    "notification", "claim_event", "claim_document", "claim", "claim_authority",
    "procedure_benchmark", "policy_member", "policy", "payment", "idempotency_key",
    "proposal_member", "proposal", "quote_addon", "quote",
    "addon", "rating_factor", "rating_base", "rating_version",
    "plan_wording", "plan", "insurer", "pin_region",
    "otp_challenge", "user_session", "customer_profile", "audit_log", "app_user",
]


def load_env() -> None:
    """Load the repository .env if present; real environment variables win."""
    env_file = REPO_ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"seed: {name} is not set (see .env.example)")
    return value


def read_json(name: str) -> dict:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


IST = timezone(timedelta(hours=5, minutes=30))   # fixed offset: no tz database needed in Postgres


def ist_midnight(day: str | None) -> datetime | None:
    return datetime.combine(date.fromisoformat(day), time(0, 0), IST) if day else None


def mask_pan(pan: str) -> str:
    return pan[:5] + "****" + pan[-1]


def placeholder_pdf(title: str) -> bytes:
    """A tiny valid one-page PDF so seeded 'received' documents have a real file."""
    text = title.replace("(", "[").replace(")", "]")
    stream = f"BT /F1 14 Tf 72 720 Td (Synthetic demo document: {text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def upload_dir() -> Path:
    raw = os.environ.get("UPLOAD_DIR", "./uploads")
    path = Path(raw)
    return path if path.is_absolute() else (REPO_ROOT / path).resolve()


def seed(live_claim: bool) -> None:
    load_env()
    db_url = require_env("MIGRATION_DATABASE_URL")
    fernet = Fernet(require_env("PAN_ENCRYPTION_KEY").encode())
    hmac_key = require_env("PAN_HMAC_KEY").encode()

    catalog = read_json("catalog.json")
    accounts = read_json("accounts.json")
    policies = read_json("policies.json")["policies"]
    claims = read_json("claims.json")["claims"]
    if live_claim:
        claims = [c for c in claims if c["claim_no"] != "CL-26-0388"]

    uploads = upload_dir()
    claim_files = uploads / "claims"

    with psycopg.connect(db_url) as conn, conn.cursor() as cur:
        # ---- reset -------------------------------------------------------
        cur.execute("SET LOCAL secureshield.allow_reset = 'on'")
        cur.execute("TRUNCATE " + ", ".join(TABLES) + " CASCADE")

        # ---- catalogue ---------------------------------------------------
        insurer_id = {}
        for ins in catalog["insurers"]:
            cur.execute("INSERT INTO insurer (code, name) VALUES (%s, %s) RETURNING id",
                        (ins["code"], ins["name"]))
            insurer_id[ins["code"]] = cur.fetchone()[0]

        plan_id = {}
        for p in catalog["plans"]:
            cur.execute(
                """INSERT INTO plan (code, short_code, insurer_id, product_line, name, room_rent_rule,
                                     copay_pct, ped_waiting_months, restoration, maternity_cover,
                                     maternity_covered, cashless_hospitals, claim_settlement_ratio,
                                     is_popular, display_order)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (p["code"], p["short_code"], insurer_id[p["insurer"]], p["product_line"], p["name"],
                 p["room_rent_rule"], Decimal(p["copay_pct"]), p["ped_waiting_months"], p["restoration"],
                 p["maternity_cover"], p["maternity_covered"], p["cashless_hospitals"],
                 Decimal(p["claim_settlement_ratio"]), p["is_popular"], p["display_order"]),
            )
            plan_id[p["code"]] = cur.fetchone()[0]

        for w in catalog["plan_wordings"]:
            cur.execute(
                """INSERT INTO plan_wording (plan_id, version, effective_from, effective_to,
                                             ped_waiting_months, initial_waiting_days, non_payable_items)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (plan_id[w["plan"]], w["version"], w["effective_from"], w["effective_to"],
                 w["ped_waiting_months"], w["initial_waiting_days"], Jsonb(w["non_payable_items"])),
            )

        rv = catalog["rating_version"]
        cur.execute(
            """INSERT INTO rating_version (version, online_discount_pct, tax_rate, quote_validity_days,
                                           max_rated_sum_insured, effective_from, is_active)
               VALUES (%s,%s,%s,%s,%s,%s,true)""",
            (rv["version"], Decimal(rv["online_discount_pct"]), Decimal(rv["tax_rate"]),
             rv["quote_validity_days"], Decimal(rv["max_rated_sum_insured"]), rv["effective_from"]),
        )
        version = rv["version"]

        for b in catalog["rating_base"]:
            cur.execute(
                "INSERT INTO rating_base (rating_version, plan_id, sum_insured, base_premium) VALUES (%s,%s,%s,%s)",
                (version, plan_id[b["plan"]], Decimal(b["sum_insured"]), Decimal(b["base_premium"])),
            )
        for f in catalog["family_factors"]:
            cur.execute(
                """INSERT INTO rating_factor (rating_version, factor_type, key, label, value, adults, children)
                   VALUES (%s,'family',%s,%s,%s,%s,%s)""",
                (version, f["key"], f["label"], Decimal(f["value"]), f["adults"], f["children"]),
            )
        for a in catalog["age_band_factors"]:
            cur.execute(
                """INSERT INTO rating_factor (rating_version, factor_type, key, label, value, min_age, max_age)
                   VALUES (%s,'age_band',%s,%s,%s,%s,%s)""",
                (version, a["key"], a["label"], Decimal(a["value"]), a["min_age"], a["max_age"]),
            )
        for a in catalog["addons"]:
            cur.execute("INSERT INTO addon (rating_version, code, name, price) VALUES (%s,%s,%s,%s)",
                        (version, a["code"], a["name"], Decimal(a["price"])))
        for c in catalog["claim_authority"]:
            limit = Decimal(c["max_claim_amount"]) if c["max_claim_amount"] else None
            cur.execute("INSERT INTO claim_authority (role, max_claim_amount) VALUES (%s,%s)", (c["role"], limit))
        for pr in catalog["pin_regions"]:
            cur.execute("INSERT INTO pin_region (prefix, city, state) VALUES (%s,%s,%s)",
                        (pr["prefix"], pr["city"], pr["state"]))
        for pb in catalog["procedure_benchmarks"]:
            cur.execute("INSERT INTO procedure_benchmark (procedure_name, city, median_amount) VALUES (%s,%s,%s)",
                        (pb["procedure_name"], pb["city"], Decimal(pb["median_amount"])))

        # ---- accounts ----------------------------------------------------
        password = accounts["password"].encode()
        user_id = {}
        policy_since = {p["customer"]: p["inception_date"] for p in policies}
        for c in accounts["customers"]:
            pw_hash = bcrypt.hashpw(password, bcrypt.gensalt(rounds=12)).decode()
            since = policy_since.get(c["email"])
            cur.execute(
                """INSERT INTO app_user (role, email, mobile, display_name, password_hash,
                                         mobile_verified_at, created_at)
                   VALUES ('customer', %s, %s, %s, %s,
                           coalesce(%s::timestamptz, now()), coalesce(%s::timestamptz, now()))
                   RETURNING id""",
                (c["email"], c["mobile"], c["full_name"], pw_hash, ist_midnight(since), ist_midnight(since)),
            )
            uid = cur.fetchone()[0]
            user_id[c["email"]] = uid
            pan = c["pan"].upper()
            cur.execute(
                """INSERT INTO customer_profile (user_id, full_name, dob, pan_encrypted, pan_masked,
                                                 pan_fingerprint, pin_code, city, state, address_line1,
                                                 kyc_status, kyc_verified_at, consent_terms_at,
                                                 consent_kyc_at, renewal_reminders_opt_in)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                           CASE WHEN %s = 'verified' THEN now() END, now(), now(), %s)""",
                (uid, c["full_name"], c["dob"], fernet.encrypt(pan.encode()).decode(), mask_pan(pan),
                 hmac.new(hmac_key, pan.encode(), hashlib.sha256).hexdigest(),
                 c["pin_code"], c["city"], c["state"], c["address_line1"], c["kyc_status"],
                 c["kyc_status"], c["renewal_reminders_opt_in"]),
            )
        for s in accounts["staff"]:
            pw_hash = bcrypt.hashpw(password, bcrypt.gensalt(rounds=12)).decode()
            cur.execute(
                """INSERT INTO app_user (role, email, display_name, password_hash)
                   VALUES (%s,%s,%s,%s) RETURNING id""",
                (s["role"], s["email"], s["display_name"], pw_hash),
            )
            user_id[s["email"]] = cur.fetchone()[0]

        # ---- existing policies -----------------------------------------
        policy_ids = {}
        member_ids = {}
        for p in policies:
            n = p["nominee"]
            cur.execute(
                """INSERT INTO policy (policy_no, customer_id, plan_id, sum_insured, premium_paid,
                                       inception_date, start_date, end_date, free_look_end,
                                       wording_version, status, nominee_name, nominee_relationship,
                                       nominee_share, issued_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s,%s,%s,%s)
                   RETURNING id""",
                (p["policy_no"], user_id[p["customer"]], plan_id[p["plan"]], Decimal(p["sum_insured"]),
                 Decimal(p["premium_paid"]), p["inception_date"], p["start_date"], p["end_date"],
                 p["free_look_end"], p["wording_version"], n["name"], n["relationship"],
                 Decimal(n["share"]), ist_midnight(p["inception_date"])),
            )
            pid = cur.fetchone()[0]
            policy_ids[p["policy_no"]] = (pid, user_id[p["customer"]])
            for m in p["members"]:
                cur.execute(
                    """INSERT INTO policy_member (policy_id, name, dob, relationship, declared_conditions)
                       VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                    (pid, m["name"], m["dob"], m["relationship"], Jsonb(m["declared_conditions"])),
                )
                member_ids[(p["policy_no"], m["name"])] = cur.fetchone()[0]

        # ---- claims ------------------------------------------------------
        if claim_files.exists():
            shutil.rmtree(claim_files)
        for c in claims:
            pid, cid = policy_ids[c["policy_no"]]
            billed = Decimal(c["billed_amount"]) if c.get("billed_amount") else None
            cur.execute(
                """INSERT INTO claim (claim_no, policy_id, customer_id, member_id, hospital_name,
                                      hospital_city, admission_date, discharge_date, mode, diagnosis,
                                      procedure_name, estimate_amount, billed_amount, bill_items,
                                      status, intimated_at, created_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (c["claim_no"], pid, cid, member_ids[(c["policy_no"], c["member"])], c["hospital_name"],
                 c["hospital_city"], c["admission_date"], c["discharge_date"], c["mode"], c.get("diagnosis"),
                 c.get("procedure_name"), Decimal(c["estimate_amount"]), billed, Jsonb(c["bill_items"]),
                 c["status"], c["intimated_at"], c["intimated_at"]),
            )
            claim_id = cur.fetchone()[0]
            for e in c["events"]:
                cur.execute(
                    "INSERT INTO claim_event (claim_id, step, status, occurred_at, note) VALUES (%s,%s,%s,%s,%s)",
                    (claim_id, e["step"], e["status"], e["at"], e.get("note")),
                )
            for d in c["documents"]:
                if d["status"] == "received":
                    rel = Path("claims") / c["claim_no"] / f"{d['doc_type']}.pdf"
                    body = placeholder_pdf(f"{c['claim_no']} {d['doc_type']}")
                    target = uploads / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(body)
                    cur.execute(
                        """INSERT INTO claim_document (claim_id, doc_type, status, file_path, original_filename,
                                                       content_type, size_bytes, sha256, uploaded_by, uploaded_at)
                           VALUES (%s,%s,'received',%s,%s,'application/pdf',%s,%s,%s,%s)""",
                        (claim_id, d["doc_type"], rel.as_posix(), f"{d['doc_type']}.pdf", len(body),
                         hashlib.sha256(body).hexdigest(), cid, c["intimated_at"]),
                    )
                else:
                    cur.execute("INSERT INTO claim_document (claim_id, doc_type, status) VALUES (%s,%s,%s)",
                                (claim_id, d["doc_type"], d["status"]))

        # ---- agents, sequences, audit -----------------------------------
        cur.execute("INSERT INTO agent_control (agent, paused) VALUES ('all', false)")
        cur.execute("SELECT setval('policy_no_seq', 4581, false)")
        cur.execute("SELECT setval('claim_no_seq', 388, false)")   # next_claim_no() skips taken numbers
        cur.execute("SELECT setval('proposal_no_seq', 1, false)")
        cur.execute("SELECT setval('audit_log_id_seq', 1, false)")

        summary = {
            "insurers": len(catalog["insurers"]), "plans": len(catalog["plans"]),
            "rating_base_rows": len(catalog["rating_base"]), "addons": len(catalog["addons"]),
            "customers": len(accounts["customers"]), "staff": len(accounts["staff"]),
            "policies": len(policies), "claims": [c["claim_no"] for c in claims],
            "live_claim_mode": live_claim,
        }
        cur.execute(
            """INSERT INTO audit_log (actor_role, action, entity, details)
               VALUES ('system', 'seed.reset', 'database', %s)""",
            (Jsonb(summary),),
        )

    print("Seeded SecureShield demo data:")
    for key, value in summary.items():
        print(f"  {key}: {value}")
    print(f"  claim files: {claim_files}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live-claim", action="store_true",
                        help="leave out CL-26-0388 so it can be raised live (scenario 12)")
    args = parser.parse_args()
    seed(args.live_claim)


if __name__ == "__main__":
    main()
