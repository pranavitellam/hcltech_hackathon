import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { api } from "../shared/api.js";
import { RELATIONSHIP_LABEL, updateJourney, useJourney } from "../shared/journey.js";
import { formatDate, inr, lakh } from "../shared/money.js";
import { Breakdown } from "../catalog/QuotePage.jsx";

function Validity({ q }) {
  return q.expired
    ? <span className="badge warning">Expired {formatDate(q.valid_till)}</span>
    : <span className="badge success">Valid until {formatDate(q.valid_till)}</span>;
}

export function QuoteDetailPage() {
  const { ref } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [justSaved] = useState(Boolean(location.state?.justSaved));
  const [q, setQ] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    api(`/api/customer/quotes/${encodeURIComponent(ref)}`).then(setQ).catch((e) => setError(e.message));
  }, [ref]);

  if (error) return <p className="banner error" role="alert">{error}</p>;
  if (!q) return <p className="muted">Loading…</p>;
  return (
    <>
      {justSaved && (
        <p className="banner success" role="status">
          Quote {q.quote_ref} saved{q.emailed ? " and emailed to you" : ""}.
        </p>
      )}
      <h1>Quote <span className="mono">{q.quote_ref}</span></h1>
      <p><Validity q={q} /></p>
      <dl className="details card">
        <dt>Plan</dt><dd>{q.plan_name} ({q.insurer})</dd>
        <dt>Cover</dt><dd>{lakh(q.sum_insured)}</dd>
        <dt>Members</dt>
        <dd>{q.members.map((m) => `${RELATIONSHIP_LABEL[m.relationship]} ${m.age}`).join(", ")}</dd>
        {q.city && (<><dt>City</dt><dd>{q.city}</dd></>)}
        <dt>Rating table</dt><dd>{q.rating_version}</dd>
      </dl>
      <div className="card"><Breakdown q={q} /></div>
      <div className="row">
        <button className="button" disabled={busy || q.expired} onClick={async () => {
          setBusy(true);
          setError(null);
          try {
            const p = await api("/api/customer/proposals", { method: "POST", body: { quote_ref: q.quote_ref } });
            navigate(`/customer/proposals/${p.proposal_no}`);
          } catch (e) {
            setError(e.message);
          } finally {
            setBusy(false);
          }
        }}>{busy ? "Opening…" : "Buy this plan"}</button>
        <span className="muted small">Next: health declaration, nominee and address.</span>
      </div>
      <p><Link to="/customer/quotes">← My quotes</Link></p>
    </>
  );
}

export default function QuotesPage() {
  const [journey] = useJourney();
  const [quotes, setQuotes] = useState(null);
  const [error, setError] = useState(null);
  const [saved, setSaved] = useState(null);
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    (async () => {
      try {
        // A quote chosen before signing in is saved now, once.
        if (journey.pendingSave) {
          const body = journey.pendingSave;
          updateJourney({ pendingSave: null });
          setSaved(await api("/api/customer/quotes", { method: "POST", body }));
        }
        setQuotes(await api("/api/customer/quotes"));
      } catch (e) {
        setError(e.message);
        setQuotes([]);
      }
    })();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <>
      <h1>My quotes</h1>
      {saved && (
        <p className="banner success" role="status">
          Quote <Link to={`/customer/quotes/${saved.quote_ref}`}>{saved.quote_ref}</Link> saved and emailed to you.
        </p>
      )}
      {error && <p className="banner error" role="alert">{error}</p>}
      {quotes === null && <p className="muted">Loading…</p>}
      {quotes?.length === 0 && !error && (
        <p>No saved quotes yet. <Link to="/">Get a quick quote</Link>.</p>
      )}
      {quotes?.length > 0 && (
        <table className="table">
          <thead>
            <tr><th>Reference</th><th>Plan</th><th>Cover</th><th>Total a year</th><th>Status</th></tr>
          </thead>
          <tbody>
            {quotes.map((q) => (
              <tr key={q.quote_ref}>
                <td><Link className="mono" to={`/customer/quotes/${q.quote_ref}`}>{q.quote_ref}</Link></td>
                <td>{q.plan_name}</td>
                <td>{lakh(q.sum_insured)}</td>
                <td>{inr(q.total)}</td>
                <td><Validity q={q} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
