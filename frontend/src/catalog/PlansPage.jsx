import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api } from "../shared/api.js";
import { MAX_COMPARE, RELATIONSHIP_LABEL, plansQuery, useJourney } from "../shared/journey.js";
import { inr, lakh } from "../shared/money.js";
import { validateQuick } from "./QuickQuote.jsx";

const SORTS = [
  ["recommended", "Recommended"],
  ["premium", "Premium: low to high"],
  ["waiting", "Shortest waiting period"],
  ["hospitals", "Most cashless hospitals"],
];

export function waitingLabel(months) {
  return months % 12 === 0 ? `${months / 12} year${months === 12 ? "" : "s"}` : `${months} months`;
}

export function PremiumCell({ premium }) {
  if (!premium) return <span className="muted">—</span>;
  if (!premium.rated) return <span className="muted small">{premium.not_rated_reason}</span>;
  return <strong>{inr(premium.plan_premium)}</strong>;
}

export default function PlansPage() {
  const [journey, update] = useJourney();
  const navigate = useNavigate();
  const [filters, setFilters] = useState({ no_copay: false, maternity: false, max_waiting_months: "", sort: "recommended" });
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const incomplete = Object.keys(validateQuick(journey)).length > 0;

  useEffect(() => {
    if (incomplete) return undefined;
    let live = true;
    setError(null);
    api(`/api/plans?${plansQuery(journey, filters)}`, { auth: false })
      .then((d) => live && setData(d))
      .catch((e) => live && setError(e.message));
    return () => { live = false; };
  }, [journey.members, journey.cover, journey.pin, filters, incomplete]); // eslint-disable-line react-hooks/exhaustive-deps

  if (incomplete) {
    return (
      <main className="page narrow">
        <p className="banner">Tell us who to cover first.</p>
        <Link className="button" to="/">Start a quick quote</Link>
      </main>
    );
  }

  const toggle = (code) => update((j) => ({
    selected: j.selected.includes(code) ? j.selected.filter((c) => c !== code)
      : j.selected.length < MAX_COMPARE ? [...j.selected, code] : j.selected,
  }));
  const who = journey.members.map((m) => `${RELATIONSHIP_LABEL[m.relationship]} ${m.age}`).join(", ");

  return (
    <main className="page">
      <p className="steps">Step 2 of 3 · Choose plan</p>
      <h1>Plans for your family</h1>
      <p className="lead">
        {who} · {lakh(journey.cover)}{data?.city ? ` · ${data.city}` : ""}
        {data?.family_label ? <span className="muted"> ({data.family_label})</span> : null}{" "}
        <Link to="/" className="small">Change</Link>
      </p>

      <div className="toolbar" role="group" aria-label="Filter and sort">
        <label><input type="checkbox" checked={filters.no_copay}
                      onChange={(e) => setFilters({ ...filters, no_copay: e.target.checked })} /> No co-payment</label>
        <label><input type="checkbox" checked={filters.maternity}
                      onChange={(e) => setFilters({ ...filters, maternity: e.target.checked })} /> Maternity cover</label>
        <label>Waiting period{" "}
          <select value={filters.max_waiting_months}
                  onChange={(e) => setFilters({ ...filters, max_waiting_months: e.target.value })}>
            <option value="">Any</option>
            <option value="12">Up to 1 year</option>
            <option value="24">Up to 2 years</option>
          </select>
        </label>
        <label>Sort{" "}
          <select value={filters.sort} onChange={(e) => setFilters({ ...filters, sort: e.target.value })}>
            {SORTS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>
      </div>

      {error && <p className="banner error" role="alert">{error}</p>}
      {!data && !error && <p className="muted">Loading plans…</p>}
      {data && data.plans.length === 0 && (
        <p className="banner">No plan matches these filters. Try removing one.</p>
      )}
      {data && data.plans.length > 0 && (
        <p className="muted small">
          Showing {data.plans.length} of {data.total_plans} plans. Annual plan premium before the{" "}
          {Number(data.online_discount_pct) * 100}% online discount and add-ons. Rating table {data.rating_version}.
        </p>
      )}

      <div className="plan-grid">
        {data?.plans.map((p) => {
          const chosen = journey.selected.includes(p.code);
          const full = !chosen && journey.selected.length >= MAX_COMPARE;
          return (
            <article key={p.code} className={`card plan${p.is_popular ? " popular" : ""}`}>
              {p.is_popular && <span className="badge info">Popular</span>}
              <h3>{p.name}</h3>
              <p className="muted small">{p.insurer}</p>
              <p className="price">
                <PremiumCell premium={p.premium} />
                {p.premium?.rated && <span className="muted small"> a year</span>}
              </p>
              <ul className="features">
                <li>Room rent: {p.room_rent_rule}</li>
                <li className={Number(p.copay_pct) > 0 ? "warn" : ""}>
                  Co-payment: {Number(p.copay_pct) > 0 ? `${Number(p.copay_pct)}%` : "None"}
                </li>
                <li>Existing conditions wait: {waitingLabel(p.ped_waiting_months)}</li>
                <li>Restoration: {p.restoration}</li>
                <li>Maternity: {p.maternity_cover}</li>
                <li>
                  {p.cashless_hospitals.toLocaleString("en-IN")} cashless hospitals ·{" "}
                  {Number(p.claim_settlement_ratio)}% claims settled
                </li>
              </ul>
              <div className="row">
                <button className="button small" disabled={!p.premium?.rated}
                        onClick={() => navigate(`/quote/${p.code}`)}>View premium</button>
                <label className="small">
                  <input type="checkbox" checked={chosen} disabled={full} onChange={() => toggle(p.code)}
                         aria-label={`Compare ${p.name}`} /> Compare
                </label>
              </div>
            </article>
          );
        })}
      </div>

      {journey.selected.length > 0 && (
        <div className="compare-bar" role="region" aria-label="Plans to compare">
          <span>{journey.selected.length} of {MAX_COMPARE} selected</span>
          <button className="button" disabled={journey.selected.length < 2}
                  onClick={() => navigate("/compare")}>Compare</button>
          <button className="link" onClick={() => update({ selected: [] })}>Clear</button>
        </div>
      )}
    </main>
  );
}
