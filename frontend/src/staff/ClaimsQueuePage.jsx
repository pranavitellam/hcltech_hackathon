import { useEffect, useState } from "react";
import { api } from "../shared/api.js";
import { formatDate, inr } from "../shared/money.js";
import "./ClaimsQueuePage.css";

const STATUSES = [
  ["", "Everything still open"],
  ["intimated", "Intimated"],
  ["documents_complete", "Documents complete"],
  ["eligibility_check", "Eligibility check"],
  ["decided", "Decided"],
];

const STATUS_TONE = {
  intimated: "", documents_complete: "info", eligibility_check: "warning", decided: "success",
};

// The claims queue. A claims officer can only decide up to their authority limit;
// anything above it has to go to a senior claims manager, and the server refuses it
// with code "beyond_authority" even if this page were to try.
export default function ClaimsQueuePage() {
  const [queue, setQueue] = useState(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState(null);
  const [done, setDone] = useState(null);
  const [drafts, setDrafts] = useState({});
  const [busy, setBusy] = useState(null);

  const load = (next = status) => api(`/api/staff/claims${next ? `?status=${next}` : ""}`)
    .then(setQueue).catch((e) => { setError(e.message); setQueue({ claims: [] }); });

  useEffect(() => { load(status); }, [status]);

  const draft = (no) => drafts[no] || { decision: "approve", amount: "", reason: "" };
  const edit = (no, patch) => setDrafts({ ...drafts, [no]: { ...draft(no), ...patch } });

  async function decide(row) {
    const d = draft(row.claim_no);
    if (d.reason.trim().length < 3) {
      setError("Write a short reason, so the decision can be explained to the customer later.");
      return;
    }
    setBusy(row.claim_no);
    setError(null);
    setDone(null);
    try {
      const body = { decision: d.decision, reason: d.reason.trim() };
      if (d.decision === "approve") body.amount = d.amount;
      const claim = await api(`/api/staff/claims/${row.claim_no}/decision`,
        { method: "POST", body });
      setDone(d.decision === "query"
        ? `${row.claim_no}: query noted on the file.`
        : `${row.claim_no} ${claim.decision.replace("_", " ")}.`);
      await load(status);
    } catch (e) {
      setError(e.code === "beyond_authority" ? `${e.message}` : e.message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      <h1>Claims queue</h1>
      {queue && (
        <p className="banner authority" role="note">
          {queue.authority_note}
          {queue.max_claim_amount && <> Your limit is <strong>{inr(queue.max_claim_amount)}</strong>.</>}
        </p>
      )}
      {done && <p className="banner success" role="status">{done}</p>}
      {error && <p className="banner error" role="alert">{error}</p>}

      <div className="row">
        <div className="field">
          <label htmlFor="status">Show</label>
          <select id="status" value={status} onChange={(e) => setStatus(e.target.value)}>
            {STATUSES.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
          </select>
        </div>
      </div>

      {queue === null && <p className="muted">Loading…</p>}
      {queue?.claims?.length === 0 && !error && <p>Nothing waiting. The queue is empty.</p>}

      {queue?.claims?.map((c) => {
        const d = draft(c.claim_no);
        return (
          <article className={`card queue-row ${c.beyond_my_authority ? "beyond" : ""}`} key={c.claim_no}>
            <h2 className="flush">
              <span className="mono">{c.claim_no}</span> · {c.customer_name}
              {" "}<span className={`badge ${STATUS_TONE[c.status] || ""}`}>{c.status_label}</span>
            </h2>
            <p className="muted">
              {c.member_name} · {c.hospital_name}{c.hospital_city ? `, ${c.hospital_city}` : ""} ·
              admitted {formatDate(c.admission_date)} ·{" "}
              {c.mode === "cashless" ? "cashless" : "reimbursement"}
            </p>
            <dl className="details">
              <dt>Policy</dt><dd className="mono">{c.policy_no} · {c.plan_name}</dd>
              <dt>Estimate</dt><dd className="queue-amount">{inr(c.estimate_amount)}</dd>
              {c.billed_amount && (
                <><dt>Billed</dt><dd className="queue-amount">{inr(c.billed_amount)}</dd></>
              )}
              <dt>Amount at stake</dt><dd className="queue-amount">{inr(c.amount_at_stake)}</dd>
              <dt>Documents still due</dt>
              <dd>{c.documents_due.length ? c.documents_due.join(", ") : "None"}</dd>
            </dl>

            {c.beyond_my_authority && (
              <p className="banner escalate" role="note">
                {inr(c.amount_at_stake)} is above your authority of {inr(queue.max_claim_amount)}.
                Escalate this claim to a senior claims manager; the system will refuse the decision.
              </p>
            )}

            <div className="row decision-form">
              <div className="field">
                <label htmlFor={`dec-${c.claim_no}`}>Decision</label>
                <select id={`dec-${c.claim_no}`} value={d.decision}
                        onChange={(e) => edit(c.claim_no, { decision: e.target.value })}>
                  <option value="approve">Approve</option>
                  <option value="reject">Reject</option>
                  <option value="query">Raise a query</option>
                </select>
              </div>
              {d.decision === "approve" && (
                <div className="field">
                  <label htmlFor={`amt-${c.claim_no}`}>Amount approved (INR)</label>
                  <input id={`amt-${c.claim_no}`} type="number" min="0" step="1" value={d.amount}
                         onChange={(e) => edit(c.claim_no, { amount: e.target.value })} />
                </div>
              )}
              <div className="field">
                <label htmlFor={`why-${c.claim_no}`}>Reason (shown to the customer)</label>
                <input id={`why-${c.claim_no}`} value={d.reason}
                       onChange={(e) => edit(c.claim_no, { reason: e.target.value })} />
              </div>
              <button className="button" disabled={busy === c.claim_no}
                      onClick={() => decide(c)}>
                {busy === c.claim_no ? "Saving…" : "Record decision"}
              </button>
            </div>
          </article>
        );
      })}
    </>
  );
}
