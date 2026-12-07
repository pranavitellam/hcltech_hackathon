import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api } from "../shared/api.js";
import { formatDate, inr } from "../shared/money.js";

const LABEL = {
  draft: ["", "Draft"],
  accepted: ["success", "Accepted"],
  referred: ["warning", "Referred"],
  declined: ["danger", "Declined"],
  paid: ["success", "Paid"],
  withdrawn: ["", "Withdrawn"],
};

export default function ProposalsPage() {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    api("/api/customer/proposals").then(setRows).catch((e) => { setError(e.message); setRows([]); });
  }, []);

  return (
    <>
      <h1>My proposals</h1>
      {error && <p className="banner error" role="alert">{error}</p>}
      {rows === null && <p className="muted">Loading…</p>}
      {rows?.length === 0 && !error && (
        <p>No proposals yet. Start from a <Link to="/customer/quotes">saved quote</Link>.</p>
      )}
      {rows?.length > 0 && (
        <table className="table">
          <thead>
            <tr><th>Proposal</th><th>Plan</th><th>Premium</th><th>Cover starts</th><th>Status</th></tr>
          </thead>
          <tbody>
            {rows.map((p) => {
              const [tone, label] = LABEL[p.status] || ["", p.status];
              return (
                <tr key={p.proposal_no}>
                  <td><Link className="mono" to={`/customer/proposals/${p.proposal_no}`}>{p.proposal_no}</Link></td>
                  <td>{p.quote.plan_name}</td>
                  <td>{inr(p.quote.total)}</td>
                  <td>{formatDate(p.inception_date)}</td>
                  <td><span className={`badge ${tone}`}>{label}</span></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </>
  );
}
