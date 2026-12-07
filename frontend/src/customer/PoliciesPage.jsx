// The customer's policies: the list, and one policy in full with the free-look
// cancellation. The computed status ("Starts on …", "Active", "Expired", "Cancelled")
// comes from the server so the screen and the database can never disagree.

import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { api } from "../shared/api.js";
import { formatDate, inr, lakh } from "../shared/money.js";
import { RELATIONSHIP_LABEL } from "../shared/journey.js";

const TONE = { active: "success", cancelled: "", expired: "warning" };

function StatusBadge({ policy }) {
  return <span className={`badge ${TONE[policy.status] || ""}`}>{policy.display_status}</span>;
}

export default function PoliciesPage() {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    api("/api/customer/policies").then(setRows).catch((e) => { setError(e.message); setRows([]); });
  }, []);

  return (
    <>
      <h1>My policies</h1>
      {error && <p className="banner error" role="alert">{error}</p>}
      {rows === null && <p className="muted">Loading…</p>}
      {rows?.length === 0 && !error && (
        <p>No policies yet. Start from an <Link to="/customer/proposals">accepted proposal</Link>.</p>
      )}
      {rows?.length > 0 && (
        <table className="table">
          <thead>
            <tr><th>Policy</th><th>Plan</th><th>Cover</th><th>Period</th><th>Premium paid</th><th>Status</th></tr>
          </thead>
          <tbody>
            {rows.map((p) => (
              <tr key={p.policy_no}>
                <td><Link className="mono" to={`/customer/policies/${p.policy_no}`}>{p.policy_no}</Link></td>
                <td>{p.plan_name}<div className="muted small">{p.insurer}</div></td>
                <td>{lakh(p.sum_insured)}</td>
                <td>{formatDate(p.start_date)} – {formatDate(p.end_date)}</td>
                <td>{inr(p.premium_paid)}</td>
                <td><StatusBadge policy={p} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export function PolicyDetailPage() {
  const { policy_no: policyNo } = useParams();
  const [params] = useSearchParams();
  const justIssued = params.get("issued") === "1";

  const [policy, setPolicy] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState("");

  useEffect(() => {
    api(`/api/customer/policies/${policyNo}`).then(setPolicy).catch((e) => setError(e.message));
  }, [policyNo]);

  async function cancel() {
    setBusy(true);
    setError(null);
    try {
      const result = await api(`/api/customer/policies/${policyNo}/cancel`, {
        method: "POST",
        body: { reason: reason.trim() || null },
      });
      setPolicy(result.policy);
      setNotice(`${result.message} A full refund of ${inr(result.refund_amount)} is on its way.`);
      setConfirming(false);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  if (error && !policy) return <p className="banner error" role="alert">{error}</p>;
  if (!policy) return <p className="muted">Loading…</p>;

  return (
    <>
      {justIssued && policy.status === "active" && (
        <p className="banner success" role="status">
          Payment received and your policy is issued. Policy number{" "}
          <span className="mono">{policy.policy_no}</span>; cover starts on {formatDate(policy.start_date)}.
        </p>
      )}
      {notice && <p className="banner success" role="status">{notice}</p>}
      {error && <p className="banner error" role="alert">{error}</p>}

      <h1>Policy <span className="mono small">{policy.policy_no}</span></h1>
      <p className="row">
        <StatusBadge policy={policy} />
        <span className="muted">{policy.plan_name} · {policy.insurer}</span>
      </p>

      <div className="card">
        <h2 className="flush">Cover</h2>
        <table className="table">
          <tbody>
            <tr><th scope="row">Plan</th><td>{policy.plan_name} ({policy.plan_code})</td></tr>
            <tr><th scope="row">Insurer</th><td>{policy.insurer}</td></tr>
            <tr><th scope="row">Sum insured</th><td>{lakh(policy.sum_insured)}</td></tr>
            <tr><th scope="row">Policy period</th>
                <td>{formatDate(policy.start_date)} to {formatDate(policy.end_date)}</td></tr>
            <tr><th scope="row">Premium paid</th><td>{inr(policy.premium_paid, { paise: true })}</td></tr>
            <tr><th scope="row">Free-look ends</th><td>{formatDate(policy.free_look_end)}</td></tr>
            <tr><th scope="row">Policy wording</th><td className="mono">{policy.wording_version}</td></tr>
            {policy.proposal_no && (
              <tr><th scope="row">Proposal</th>
                  <td><Link className="mono" to={`/customer/proposals/${policy.proposal_no}`}>
                    {policy.proposal_no}</Link></td></tr>
            )}
            {policy.payment_ref && (
              <tr><th scope="row">Payment</th>
                  <td><span className="mono">{policy.payment_ref}</span>{" "}
                      <span className="muted">({policy.payment_method})</span></td></tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h2 className="flush">Who is covered</h2>
        <table className="table">
          <thead><tr><th>Name</th><th>Relationship</th><th>Date of birth</th><th>Age at start</th></tr></thead>
          <tbody>
            {policy.members.map((m) => (
              <tr key={`${m.name}-${m.relationship}`}>
                <td>{m.name}</td>
                <td>{RELATIONSHIP_LABEL[m.relationship] || m.relationship}</td>
                <td>{formatDate(m.dob)}</td>
                <td>{m.age_at_start}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted">
          Nominee: {policy.nominee_name || "—"}
          {policy.nominee_relationship && ` (${policy.nominee_relationship})`}
          {policy.nominee_share && ` · ${policy.nominee_share}%`}
        </p>
      </div>

      {policy.status === "cancelled" && (
        <p className="banner">
          Cancelled on {formatDate(policy.cancelled_on)}
          {policy.refund_amount && ` · refund ${inr(policy.refund_amount, { paise: true })}`}.
          {policy.cancel_reason && ` ${policy.cancel_reason}`}
        </p>
      )}

      {policy.in_free_look && (
        <div className="card">
          <h2 className="flush">Free-look period</h2>
          <p>
            You can cancel this policy until {formatDate(policy.free_look_end)} and get the whole
            premium back. After that date the policy can no longer be cancelled online.
          </p>
          {!confirming ? (
            <button className="button secondary" onClick={() => setConfirming(true)}>
              Cancel within free-look
            </button>
          ) : (
            <>
              <div className="field">
                <label htmlFor="reason">Why are you cancelling? (optional)</label>
                <input id="reason" value={reason} autoComplete="off"
                       onChange={(e) => setReason(e.target.value)} />
              </div>
              <div className="row">
                <button className="button" disabled={busy} onClick={cancel}>
                  {busy ? "Cancelling…" : `Confirm cancellation · refund ${inr(policy.premium_paid)}`}
                </button>
                <button className="button secondary" disabled={busy}
                        onClick={() => setConfirming(false)}>Keep my policy</button>
              </div>
            </>
          )}
        </div>
      )}

      <p><Link className="link" to="/customer/policies">All policies</Link></p>
    </>
  );
}
