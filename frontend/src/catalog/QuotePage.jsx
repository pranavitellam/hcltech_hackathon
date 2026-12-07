import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api } from "../shared/api.js";
import { useAuth } from "../shared/auth.jsx";
import { plansQuery, quoteRequest, useJourney } from "../shared/journey.js";
import { factor, inr, lakh } from "../shared/money.js";

// The breakdown table, used for a live preview and for a saved quote. Every value is
// the server's; this component only formats.
export function Breakdown({ q }) {
  return (
    <table className="table breakdown">
      <tbody>
        <tr>
          <th scope="row">Plan premium: {inr(q.base_premium)} × {factor(q.family_factor)} × {factor(q.age_factor)}</th>
          <td>{inr(q.plan_premium)}</td>
        </tr>
        <tr>
          <th scope="row">
            Online purchase discount{q.discount_pct ? ` (${Number(q.discount_pct) * 100}% of the plan premium)` : ""}
          </th>
          <td>− {inr(q.discount)}</td>
        </tr>
        {q.addons.map((a) => (
          <tr key={a.code}><th scope="row">{a.name}</th><td>+ {inr(a.price)}</td></tr>
        ))}
        <tr>
          <th scope="row">Taxes ({Number(q.tax_rate) * 100}%, configured rate)</th>
          <td>{inr(q.taxes)}</td>
        </tr>
        <tr className="total">
          <th scope="row">Total payable for 1 year</th>
          <td>{inr(q.total)}<div className="muted small">about {inr(q.monthly_equivalent)} a month</div></td>
        </tr>
      </tbody>
    </table>
  );
}

export default function QuotePage() {
  const { code } = useParams();
  const { user } = useAuth();
  const navigate = useNavigate();
  const [journey, update] = useJourney();
  const [plans, setPlans] = useState(null);   // for cover options and add-on list
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [showWhy, setShowWhy] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api(`/api/plans?${plansQuery(journey)}`, { auth: false }).then(setPlans).catch(() => {});
  }, [journey.members, journey.cover]); // eslint-disable-line react-hooks/exhaustive-deps

  // SS-C3: any change to cover, members or add-ons asks the engine again.
  useEffect(() => {
    let live = true;
    setError(null);
    api("/api/quotes/preview", { method: "POST", auth: false, body: quoteRequest(journey, code) })
      .then((d) => live && setData(d))
      .catch((e) => live && setError(e.message));
    return () => { live = false; };
  }, [code, journey.members, journey.cover, journey.addons, journey.pin]); // eslint-disable-line react-hooks/exhaustive-deps

  const plan = plans?.plans.find((p) => p.code === code);
  const premium = data?.premium;

  const toggleAddon = (c) =>
    update((j) => ({ addons: j.addons.includes(c) ? j.addons.filter((a) => a !== c) : [...j.addons, c] }));

  async function save() {
    const body = quoteRequest(journey, code);
    if (!user) {
      update({ pendingSave: body });
      navigate("/login?next=/customer/quotes");
      return;
    }
    if (user.role !== "customer") {
      setError("Only customers can save quotes.");
      return;
    }
    setBusy(true);
    try {
      const saved = await api("/api/customer/quotes", { method: "POST", body });
      navigate(`/customer/quotes/${saved.quote_ref}`, { state: { justSaved: true } });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="page narrow-wide">
      <p className="steps">Step 2 of 3 · Your premium</p>
      <h1>{data ? `${data.plan_name}` : "Premium"} <span className="muted small">{data?.insurer}</span></h1>
      <p><Link to="/plans">← All plans</Link></p>
      {error && <p className="banner error" role="alert">{error}</p>}

      <div className="field">
        <label htmlFor="cover">Cover amount</label>
        <select id="cover" value={journey.cover} onChange={(e) => update({ cover: e.target.value })}>
          {(plans?.cover_options || ["500000", "1000000", "2000000"]).map((c) => (
            <option key={c} value={String(Number(c))}>
              {lakh(c)}{plan && !plan.cover_options.some((o) => Number(o) === Number(c)) ? " (not offered)" : ""}
            </option>
          ))}
        </select>
      </div>

      {premium && !premium.rated && (
        <p className="banner" role="status">{premium.not_rated_reason}</p>
      )}

      {premium?.rated && (
        <>
          <div className="card">
            <Breakdown q={premium} />
            <button className="link" aria-expanded={showWhy} onClick={() => setShowWhy(!showWhy)}>
              {showWhy ? "Hide" : "Why this price?"}
            </button>
            {showWhy && (
              <ol className="trace">
                {premium.trace.map((t) => (
                  <li key={t.step}>
                    <span>{t.label}</span> <strong>{t.value}</strong> <span className="muted small">({t.source})</span>
                  </li>
                ))}
              </ol>
            )}
          </div>

          <fieldset className="card">
            <legend>Optional add-ons</legend>
            {(plans?.addons || []).map((a) => (
              <label key={a.code} className="addon">
                <input type="checkbox" checked={journey.addons.includes(a.code)} onChange={() => toggleAddon(a.code)}
                       aria-label={`${a.name}, ${inr(a.price)} a year`} />
                <span>{a.name}</span> <span className="muted">+ {inr(a.price)} a year</span>
              </label>
            ))}
          </fieldset>

          <div className="row">
            <button className="button" onClick={save} disabled={busy}>
              {busy ? "Saving…" : user ? "Save quote" : "Sign in to save this quote"}
            </button>
            <span className="muted small">A saved quote keeps this price for 7 days and is emailed to you.</span>
          </div>
        </>
      )}
      {!data && !error && <p className="muted">Calculating…</p>}
    </main>
  );
}
