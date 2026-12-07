// Paying for an accepted proposal. The amount is never sent: the server charges the
// total stored on the quote. The Idempotency-Key is generated once per proposal and kept
// in state, so a double click (or a retry after a network blip) cannot pay twice.

import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api, ApiError } from "../shared/api.js";
import { formatDate, inr, lakh } from "../shared/money.js";
import "./PaymentPage.css";

const SANDBOX_UPI = "neha.kulkarni@okbank";

const METHODS = [
  { code: "upi", label: "UPI" },
  { code: "card", label: "Card" },
  { code: "netbanking", label: "Net banking" },
];

const BANKS = ["State Bank of India", "HDFC Bank", "ICICI Bank", "Axis Bank"];

function newKey() {
  if (typeof crypto !== "undefined" && crypto.randomUUID) return crypto.randomUUID();
  return `pay-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function Line({ label, value, note, strong }) {
  return (
    <tr className={strong ? "total-row" : undefined}>
      <th scope="row">{label}{note && <span className="muted small"> {note}</span>}</th>
      <td className="amount">{value}</td>
    </tr>
  );
}

export default function PaymentPage() {
  const { no } = useParams();
  const navigate = useNavigate();
  const [proposal, setProposal] = useState(null);
  const [quote, setQuote] = useState(null);
  const [method, setMethod] = useState("upi");
  const [vpa, setVpa] = useState(SANDBOX_UPI);
  const [bank, setBank] = useState(BANKS[0]);
  const [acknowledged, setAcknowledged] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  // One key for this proposal, for the whole life of the page.
  const [idempotencyKey, setIdempotencyKey] = useState(newKey);
  useEffect(() => { setIdempotencyKey(newKey()); }, [no]);

  useEffect(() => {
    let live = true;
    api(`/api/customer/proposals/${no}`)
      .then(async (p) => {
        if (!live) return;
        setProposal(p);
        setQuote(await api(`/api/customer/quotes/${p.quote.quote_ref}`));
      })
      .catch((e) => live && setError(e.message));
    return () => { live = false; };
  }, [no]);

  const period = useMemo(() => {
    if (!proposal) return null;
    const [y, m, d] = proposal.inception_date.split("-").map(Number);
    const end = new Date(y + 1, m - 1, d - 1);
    const iso = (dt) => `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
    const freeLook = new Date(y, m - 1, d + 29);
    return { start: proposal.inception_date, end: iso(end), freeLook: iso(freeLook) };
  }, [proposal]);

  async function payNow() {
    setBusy(true);
    setError(null);
    try {
      const body = { proposal_no: proposal.proposal_no, method };
      if (method === "upi") body.vpa = vpa.trim();
      if (method === "netbanking") body.bank = bank;
      const result = await api("/api/customer/payments", {
        method: "POST",
        body,
        headers: { "Idempotency-Key": idempotencyKey },
      });
      navigate(`/customer/policies/${result.policy_no}?issued=1`);
    } catch (e) {
      setError(e.message);
      // A declined payment is final for this key: the next attempt is a new one.
      if (e instanceof ApiError && (e.code === "payment_declined" || e.code === "idempotency_conflict")) {
        setIdempotencyKey(newKey());
      }
    } finally {
      setBusy(false);
    }
  }

  if (error && !proposal) return <p className="banner error" role="alert">{error}</p>;
  if (!proposal || !quote) return <p className="muted">Loading…</p>;

  if (!proposal.can_pay) {
    return (
      <>
        <h1>Pay for proposal <span className="mono small">{proposal.proposal_no}</span></h1>
        <p className="banner warning" role="status">
          This proposal is {proposal.status} and cannot be paid for right now.
        </p>
        <Link className="link" to={`/customer/proposals/${proposal.proposal_no}`}>Back to the proposal</Link>
      </>
    );
  }

  return (
    <>
      <p className="steps">Step 4 of 4 · Payment</p>
      <h1>Pay for proposal <span className="mono small">{proposal.proposal_no}</span></h1>

      <p className="banner sandbox" role="status">
        <strong>Sandbox payment.</strong> No real money moves and no card or bank details are stored.
        Use the test UPI ID <span className="mono">{SANDBOX_UPI}</span>.
      </p>

      <div className="card">
        <h2 className="flush">Order summary</h2>
        <p className="muted">
          {quote.plan_name} · {quote.insurer} · cover {lakh(quote.sum_insured)}
        </p>
        <table className="table summary">
          <tbody>
            <Line label="Premium" value={inr(quote.plan_premium, { paise: true })} />
            <Line label="Online discount" note="5%" value={`− ${inr(quote.discount, { paise: true })}`} />
            {quote.addons.map((a) => (
              <Line key={a.code} label={`Add-on · ${a.name}`} value={inr(a.price, { paise: true })} />
            ))}
            <Line label="Taxes (GST)" value={inr(quote.taxes, { paise: true })} />
            <Line strong label="Amount to pay" value={inr(quote.total, { paise: true })} />
          </tbody>
        </table>
        <p className="muted">
          Cover runs {formatDate(period.start)} to {formatDate(period.end)}.
        </p>
      </div>

      <div className="card">
        <h2 className="flush">How would you like to pay?</h2>
        <div className="row methods">
          {METHODS.map((m) => (
            <label key={m.code} className={`method ${method === m.code ? "chosen" : ""}`}>
              <input type="radio" name="method" value={m.code} checked={method === m.code}
                     onChange={() => setMethod(m.code)} />
              {m.label}
            </label>
          ))}
        </div>

        {method === "upi" && (
          <div className="field">
            <label htmlFor="vpa">UPI ID</label>
            <input id="vpa" value={vpa} autoComplete="off" onChange={(e) => setVpa(e.target.value)} />
            <p className="muted small">Sandbox test ID: <span className="mono">{SANDBOX_UPI}</span></p>
          </div>
        )}
        {method === "card" && (
          <p className="muted">
            The sandbox gateway approves the payment without asking for card details, so none are
            collected or stored here.
          </p>
        )}
        {method === "netbanking" && (
          <div className="field">
            <label htmlFor="bank">Bank</label>
            <select id="bank" value={bank} onChange={(e) => setBank(e.target.value)}>
              {BANKS.map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
          </div>
        )}
      </div>

      <div className="card">
        <label className="free-look">
          <input type="checkbox" checked={acknowledged} onChange={(e) => setAcknowledged(e.target.checked)} />
          <span>
            I understand that cover starts on {formatDate(period.start)} and that I may cancel within
            the 30-day free-look period, until {formatDate(period.freeLook)}, for a full refund.
          </span>
        </label>
      </div>

      {error && <p className="banner error" role="alert">{error}</p>}

      <div className="row">
        <button className="button" disabled={busy || !acknowledged} onClick={payNow}>
          {busy ? "Paying…" : `Pay ${inr(quote.total)}`}
        </button>
        <Link className="link" to={`/customer/proposals/${proposal.proposal_no}`}>Back to the proposal</Link>
      </div>
    </>
  );
}
