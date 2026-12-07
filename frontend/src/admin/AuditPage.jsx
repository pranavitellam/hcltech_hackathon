import { useEffect, useState } from "react";
import { api } from "../shared/api.js";

// The audit trail is append-only and hash-chained in the database. "Verify the chain"
// re-walks every row's hash, so tampering is visible even if someone edited the table.
export default function AuditPage() {
  const [page, setPage] = useState(null);
  const [verdict, setVerdict] = useState(null);
  const [filter, setFilter] = useState("");
  const [error, setError] = useState(null);

  useEffect(() => {
    const q = new URLSearchParams({ limit: "50" });
    if (filter) q.set("entity", filter);
    api(`/api/admin/audit?${q}`).then(setPage).catch((e) => setError(e.message));
  }, [filter]);

  return (
    <>
      <h1>Audit trail</h1>
      <p className="muted">
        Every proposal, payment, policy issue and claim decision is written here in the same
        transaction as the action itself. Rows cannot be changed or deleted.
      </p>
      {error && <p className="banner error" role="alert">{error}</p>}
      <div className="row">
        <label>Entity{" "}
          <select value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="">All</option>
            {["user", "quote", "proposal", "payment", "policy", "claim", "seed"].map((e) => (
              <option key={e} value={e}>{e}</option>
            ))}
          </select>
        </label>
        <button className="button secondary" onClick={async () => {
          setVerdict(null);
          try {
            setVerdict(await api("/api/admin/audit/verify"));
          } catch (e) {
            setError(e.message);
          }
        }}>Verify the chain</button>
      </div>
      {verdict && (
        <p className={`banner ${verdict.ok ? "success" : "error"}`} role="status">{verdict.message}</p>
      )}
      {page && (
        <>
          <p className="muted small">Showing {page.rows.length} of {page.total} entries, newest first.</p>
          <table className="table">
            <thead>
              <tr><th>#</th><th>When</th><th>Who</th><th>Action</th><th>Entity</th><th>Details</th></tr>
            </thead>
            <tbody>
              {page.rows.map((r) => (
                <tr key={r.id}>
                  <td className="mono">{r.id}</td>
                  <td>{new Date(r.at).toLocaleString("en-IN")}</td>
                  <td>{r.actor || "system"}{r.actor_role ? ` (${r.actor_role})` : ""}</td>
                  <td className="mono">{r.action}</td>
                  <td>{r.entity}</td>
                  <td className="small mono">{JSON.stringify(r.details)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}
