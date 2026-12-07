import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api } from "../shared/api.js";
import { membersParam, useJourney } from "../shared/journey.js";
import { lakh } from "../shared/money.js";
import { PremiumCell, waitingLabel } from "./PlansPage.jsx";

// [row label, key in the server's "best" map (for highlighting), how to render the cell]
const ROWS = [
  ["Annual premium", "premium", (p) => <PremiumCell premium={p.premium} />],
  ["Room rent", null, (p) => p.room_rent_rule],
  ["Co-payment", "copay", (p) => (Number(p.copay_pct) > 0 ? `${Number(p.copay_pct)}%` : "None")],
  ["Waiting period, existing conditions", "waiting", (p) => waitingLabel(p.ped_waiting_months)],
  ["Restoration of sum insured", null, (p) => p.restoration],
  ["Maternity cover", "maternity", (p) => p.maternity_cover],
  ["Cashless hospitals", "hospitals", (p) => p.cashless_hospitals.toLocaleString("en-IN")],
  ["Claim settlement ratio", "claims", (p) => `${Number(p.claim_settlement_ratio)}%`],
  ["Policy wording in force", null, (p) => p.current_wording_version || "—"],
];

export default function ComparePage() {
  const [journey, update] = useJourney();
  const navigate = useNavigate();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (journey.selected.length < 2) return;
    const q = new URLSearchParams({
      ids: journey.selected.join(","), members: membersParam(journey.members), cover: journey.cover,
    });
    setError(null);
    api(`/api/plans/compare?${q}`, { auth: false }).then(setData).catch((e) => setError(e.message));
  }, [journey.selected, journey.members, journey.cover]);

  if (journey.selected.length < 2) {
    return (
      <main className="page narrow">
        <p className="banner">Choose two or three plans to compare.</p>
        <Link className="button" to="/plans">Back to plans</Link>
      </main>
    );
  }

  return (
    <main className="page">
      <p className="steps">Step 2 of 3 · Compare</p>
      <h1>Compare plans</h1>
      <p className="muted">
        Cover {lakh(journey.cover)}. The best value on each row is highlighted. <Link to="/plans">Change selection</Link>
      </p>
      {error && <p className="banner error" role="alert">{error}</p>}
      {data && (
        <div className="table-wrap">
          <table className="table compare">
            <thead>
              <tr>
                <th scope="col"><span className="sr-only">Feature</span></th>
                {data.plans.map((p) => (
                  <th scope="col" key={p.code}>
                    {p.name} {p.is_popular && <span className="badge info">Popular</span>}
                    <div className="muted small">{p.insurer}</div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {ROWS.map(([label, bestKey, render]) => (
                <tr key={label}>
                  <th scope="row">{label}</th>
                  {data.plans.map((p) => {
                    const best = bestKey && data.best[bestKey]?.includes(p.code);
                    const warn = bestKey === "copay" && Number(p.copay_pct) > 0;
                    return <td key={p.code} className={warn ? "warn" : best ? "best" : ""}>{render(p)}</td>;
                  })}
                </tr>
              ))}
              <tr>
                <th scope="row"><span className="sr-only">Actions</span></th>
                {data.plans.map((p) => (
                  <td key={p.code}>
                    <button className="button small" disabled={!p.premium?.rated}
                            onClick={() => navigate(`/quote/${p.code}`)}>View premium</button>{" "}
                    <button className="link small"
                            onClick={() => update((j) => ({ selected: j.selected.filter((c) => c !== p.code) }))}>
                      Remove
                    </button>
                  </td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
      )}
    </main>
  );
}
