import { useEffect, useState } from "react";
import { api } from "../shared/api.js";
import { inr, lakh } from "../shared/money.js";

// The underwriter's queue: proposals the rules referred, with the reason and the
// member details needed to decide. No PAN or contact details are sent here.
export default function ReferredPage() {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);
  const [notes, setNotes] = useState({});
  const [busy, setBusy] = useState(null);
  const [done, setDone] = useState(null);

  const load = () => api("/api/staff/underwriting/referred")
    .then(setRows).catch((e) => { setError(e.message); setRows([]); });

  useEffect(() => { load(); }, []);

  async function decide(no, decision) {
    const note = (notes[no] || "").trim();
    if (note.length < 3) {
      setError("Write a short note saying why, so the decision can be explained later.");
      return;
    }
    setBusy(no);
    setError(null);
    try {
      await api(`/api/staff/underwriting/referred/${no}/decision`, { method: "POST", body: { decision, note } });
      setDone(`${no} ${decision === "accept" ? "accepted" : "declined"}.`);
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      <h1>Referred proposals</h1>
      {done && <p className="banner success" role="status">{done}</p>}
      {error && <p className="banner error" role="alert">{error}</p>}
      {rows === null && <p className="muted">Loading…</p>}
      {rows?.length === 0 && !error && <p>Nothing waiting. The queue is empty.</p>}
      {rows?.map((p) => (
        <article className="card" key={p.proposal_no}>
          <h2 className="flush">
            <span className="mono">{p.proposal_no}</span> · {p.customer_name}
          </h2>
          <p className="muted">
            {p.plan_name} · {lakh(p.sum_insured)} · {inr(p.total)} a year
          </p>
          <h3>Why it was referred</h3>
          <ul className="checks">
            {p.reasons.map((r, i) => (
              <li key={i} className={r.result}><span className="rule mono">{r.rule}</span> {r.reason}</li>
            ))}
          </ul>
          <h3>Members</h3>
          <table className="table">
            <thead><tr><th>Name</th><th>Relationship</th><th>Age at start</th><th>Declared</th></tr></thead>
            <tbody>
              {p.members.map((m) => (
                <tr key={m.name}>
                  <td>{m.name}</td>
                  <td>{m.relationship}</td>
                  <td>{m.age_at_start}</td>
                  <td>{m.conditions.length
                    ? m.conditions.map((c) => `${c.label} (since ${c.since_year})`).join(", ")
                    : "Nothing declared"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="field">
            <label htmlFor={`note-${p.proposal_no}`}>Decision note (shown to the customer)</label>
            <input id={`note-${p.proposal_no}`} value={notes[p.proposal_no] || ""}
                   onChange={(e) => setNotes({ ...notes, [p.proposal_no]: e.target.value })} />
          </div>
          <div className="row">
            <button className="button" disabled={busy === p.proposal_no}
                    onClick={() => decide(p.proposal_no, "accept")}>Accept</button>
            <button className="button secondary" disabled={busy === p.proposal_no}
                    onClick={() => decide(p.proposal_no, "decline")}>Decline</button>
          </div>
        </article>
      ))}
    </>
  );
}
