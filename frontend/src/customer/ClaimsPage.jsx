import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";
import { api, ApiError, authHeaders, refreshSession } from "../shared/api.js";
import { formatDate, inr } from "../shared/money.js";
import "./ClaimsPage.css";

const STATUS_TONE = {
  intimated: "",
  documents_complete: "info",
  eligibility_check: "warning",
  decided: "success",
};

const DECISION_TONE = { approved: "success", partially_approved: "warning", rejected: "danger" };

const DOC_TYPES = [
  ["id_card", "Photo ID card"],
  ["doctors_advice", "Doctor's advice / admission note"],
  ["cost_estimate", "Hospital cost estimate"],
  ["discharge_summary", "Discharge summary"],
  ["final_bill", "Final hospital bill"],
];

const EMPTY = {
  policy_no: "", member: "", hospital_name: "", hospital_city: "",
  admission_date: "", mode: "cashless", estimate_amount: "", diagnosis: "",
};

// --- List, with the "Raise a claim" form ------------------------------------------------

export default function ClaimsPage() {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);
  const [fieldErrors, setFieldErrors] = useState({});
  const [form, setForm] = useState(EMPTY);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(null);

  const load = () => api("/api/customer/claims")
    .then(setRows).catch((e) => { setError(e.message); setRows([]); });

  useEffect(() => { load(); }, []);

  const set = (name) => (e) => setForm({ ...form, [name]: e.target.value });

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setFieldErrors({});
    try {
      const body = Object.fromEntries(
        Object.entries(form).filter(([, v]) => String(v).trim() !== ""));
      const claim = await api("/api/customer/claims", { method: "POST", body });
      setDone(`Claim ${claim.claim_no} has been intimated. Please send the documents listed on it.`);
      setForm(EMPTY);
      setOpen(false);
      await load();
    } catch (err) {
      setError(err.message);
      if (err instanceof ApiError) setFieldErrors(err.fieldErrors);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <h1>My claims</h1>
      {done && <p className="banner success" role="status">{done}</p>}
      {error && <p className="banner error" role="alert">{error}</p>}

      <div className="row">
        <button className="button" onClick={() => setOpen(!open)}>
          {open ? "Cancel" : "Raise a claim"}
        </button>
      </div>

      {open && (
        <form className="card" onSubmit={submit}>
          <h2 className="flush">Raise a claim</h2>
          <p className="muted">
            Tell us where the treatment is happening. We will list the documents we need and track
            the claim for you.
          </p>
          <div className="row">
            <div className={`field ${fieldErrors.policy_no ? "has-error" : ""}`}>
              <label htmlFor="policy_no">Policy number</label>
              <input id="policy_no" value={form.policy_no} onChange={set("policy_no")} required
                     placeholder="POL-HF-25-001207" />
            </div>
            <div className={`field ${fieldErrors.member ? "has-error" : ""}`}>
              <label htmlFor="member">Person being treated</label>
              <input id="member" value={form.member} onChange={set("member")} required />
            </div>
          </div>
          <div className="row">
            <div className="field">
              <label htmlFor="hospital_name">Hospital</label>
              <input id="hospital_name" value={form.hospital_name} onChange={set("hospital_name")} required />
            </div>
            <div className="field">
              <label htmlFor="hospital_city">City</label>
              <input id="hospital_city" value={form.hospital_city} onChange={set("hospital_city")} />
            </div>
          </div>
          <div className="row">
            <div className={`field ${fieldErrors.admission_date ? "has-error" : ""}`}>
              <label htmlFor="admission_date">Admission date</label>
              <input id="admission_date" type="date" value={form.admission_date}
                     onChange={set("admission_date")} required />
            </div>
            <div className="field">
              <label htmlFor="mode">How you want to claim</label>
              <select id="mode" value={form.mode} onChange={set("mode")}>
                <option value="cashless">Cashless at the hospital</option>
                <option value="reimbursement">Reimbursement after discharge</option>
              </select>
            </div>
            <div className={`field ${fieldErrors.estimate_amount ? "has-error" : ""}`}>
              <label htmlFor="estimate_amount">Estimated cost (INR)</label>
              <input id="estimate_amount" type="number" min="1" step="1"
                     value={form.estimate_amount} onChange={set("estimate_amount")} required />
            </div>
          </div>
          <div className="field">
            <label htmlFor="diagnosis">Diagnosis (optional)</label>
            <input id="diagnosis" value={form.diagnosis} onChange={set("diagnosis")} />
          </div>
          <button className="button" type="submit" disabled={busy}>
            {busy ? "Sending…" : "Intimate the claim"}
          </button>
        </form>
      )}

      {rows === null && <p className="muted">Loading…</p>}
      {rows?.length === 0 && !error && <p>No claims yet.</p>}
      {rows?.length > 0 && (
        <table className="table">
          <thead>
            <tr><th>Claim</th><th>Hospital</th><th>Admitted</th><th>Estimate</th><th>Status</th></tr>
          </thead>
          <tbody>
            {rows.map((c) => (
              <tr key={c.claim_no}>
                <td><Link className="mono" to={`/customer/claims/${c.claim_no}`}>{c.claim_no}</Link></td>
                <td>{c.hospital_name}</td>
                <td>{formatDate(c.admission_date)}</td>
                <td>{inr(c.estimate_amount)}</td>
                <td>
                  <span className={`badge ${STATUS_TONE[c.status] || ""}`}>{c.status_label}</span>
                  {c.decision && (
                    <> <span className={`badge ${DECISION_TONE[c.decision] || ""}`}>
                      {c.decision.replace("_", " ")}
                    </span></>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

// --- Detail: tracker, readiness check and the file upload ---------------------------------

export function ClaimDetailPage() {
  const { no } = useParams();
  const [claim, setClaim] = useState(null);
  const [error, setError] = useState(null);
  const [docType, setDocType] = useState("");
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(null);

  const load = () => api(`/api/customer/claims/${no}`)
    .then(setClaim).catch((e) => setError(e.message));

  useEffect(() => { load(); }, [no]);

  useEffect(() => {
    const due = claim?.documents?.find((d) => d.due);
    if (due && !docType) setDocType(due.doc_type);
  }, [claim]);

  // FormData must set its own Content-Type boundary, so this goes through fetch directly
  // with the same in-memory access token api() uses.
  async function upload(e) {
    e.preventDefault();
    if (!file || !docType) {
      setError("Choose the document and the file to send.");
      return;
    }
    setBusy(true);
    setError(null);
    setDone(null);
    try {
      const body = new FormData();
      body.append("doc_type", docType);
      body.append("file", file);
      let res = await fetch(`/api/customer/claims/${no}/documents`,
        { method: "POST", headers: authHeaders(), body, credentials: "same-origin" });
      if (res.status === 401 && await refreshSession()) {
        res = await fetch(`/api/customer/claims/${no}/documents`,
          { method: "POST", headers: authHeaders(), body, credentials: "same-origin" });
      }
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new ApiError(res.status, data);
      setClaim(data);
      setFile(null);
      e.target.reset();
      setDone("Document received. Thank you.");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  if (error && !claim) return (
    <>
      <p className="banner error" role="alert">{error}</p>
      <p><Link to="/customer/claims">Back to my claims</Link></p>
    </>
  );
  if (!claim) return <p className="muted">Loading…</p>;

  const readiness = claim.readiness;

  return (
    <>
      <p className="muted"><Link to="/customer/claims">My claims</Link></p>
      <h1><span className="mono">{claim.claim_no}</span></h1>
      <p className="row">
        <span className={`badge ${STATUS_TONE[claim.status] || ""}`}>{claim.status_label}</span>
        {claim.decision && (
          <span className={`badge ${DECISION_TONE[claim.decision] || ""}`}>
            {claim.decision.replace("_", " ")}
          </span>
        )}
      </p>
      {done && <p className="banner success" role="status">{done}</p>}
      {error && <p className="banner error" role="alert">{error}</p>}

      <article className="card">
        <dl className="details">
          <dt>Policy</dt><dd className="mono">{claim.policy_no} · {claim.plan_name}</dd>
          <dt>Person treated</dt><dd>{claim.member_name}</dd>
          <dt>Hospital</dt>
          <dd>{claim.hospital_name}{claim.hospital_city ? `, ${claim.hospital_city}` : ""}</dd>
          <dt>Admitted</dt><dd>{formatDate(claim.admission_date)}</dd>
          {claim.discharge_date && (<><dt>Discharged</dt><dd>{formatDate(claim.discharge_date)}</dd></>)}
          <dt>How you are claiming</dt>
          <dd>{claim.mode === "cashless" ? "Cashless at the hospital" : "Reimbursement"}</dd>
          <dt>Estimate</dt><dd>{inr(claim.estimate_amount)}</dd>
          {claim.billed_amount && (<><dt>Billed</dt><dd>{inr(claim.billed_amount)}</dd></>)}
          {claim.decision && (
            <>
              <dt>Settled</dt><dd>{inr(claim.approved_amount)}</dd>
              <dt>Why</dt><dd>{claim.decision_reason}</dd>
            </>
          )}
        </dl>
      </article>

      <article className="card">
        <h2 className="flush">Where your claim is</h2>
        <ol className="tracker">
          {claim.events.map((e) => (
            <li key={e.step} className={e.status}>
              <span className="step-name">{e.label}</span>
              <span className="step-when">
                {e.status === "pending" ? "Not started yet" : formatDate(e.occurred_at.slice(0, 10))}
              </span>
              {e.note && <span className="step-note">{e.note}</span>}
            </li>
          ))}
        </ol>
      </article>

      {readiness && (
        <article className="card">
          <h2 className="flush">Claim Readiness Check</h2>
          <p className="muted">
            What we can already see from your policy and the wording frozen on it
            (version {readiness.wording_version}).
          </p>
          <ul className="readiness">
            {readiness.checks.map((c) => (
              <li key={c.code} className={c.result}>
                <span className="check-label">{c.label}</span>
                <span className="check-detail">{c.detail}</span>
              </li>
            ))}
          </ul>
          <p className="banner claim-disclaimer" role="note">{readiness.disclaimer}</p>
        </article>
      )}

      <article className="card">
        <h2 className="flush">Documents</h2>
        <table className="table">
          <thead><tr><th>Document</th><th>Status</th><th>File</th></tr></thead>
          <tbody>
            {claim.documents.map((d) => (
              <tr key={d.doc_type}>
                <td>{d.label}</td>
                <td>
                  <span className={`badge ${d.due ? "warning" : "success"}`}>
                    {d.status === "due_after_discharge" ? "Due after discharge"
                      : d.status === "due" ? "Still due" : "Received"}
                  </span>
                </td>
                <td className="muted">
                  {d.original_filename ? `${d.original_filename} · ${formatDate((d.uploaded_at || "").slice(0, 10))}` : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>

        {claim.status !== "decided" && (
          <form className="row doc-upload" onSubmit={upload}>
            <div className="field">
              <label htmlFor="doc_type">Document</label>
              <select id="doc_type" value={docType} onChange={(e) => setDocType(e.target.value)}>
                <option value="">Choose…</option>
                {DOC_TYPES.filter((t) => claim.documents.some((d) => d.doc_type === t[0]))
                  .map(([code, label]) => <option key={code} value={code}>{label}</option>)}
              </select>
            </div>
            <div className="field">
              <label htmlFor="doc_file">File (PDF, JPEG or PNG, up to 5 MB)</label>
              <input id="doc_file" type="file" accept="application/pdf,image/jpeg,image/png"
                     onChange={(e) => setFile(e.target.files[0] || null)} />
            </div>
            <button className="button" type="submit" disabled={busy}>
              {busy ? "Sending…" : "Upload"}
            </button>
          </form>
        )}
      </article>
    </>
  );
}
