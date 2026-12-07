import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api } from "../shared/api.js";
import Field, { Checkbox } from "../shared/Field.jsx";
import { formatDate, inr, lakh } from "../shared/money.js";
import { RELATIONSHIP_LABEL } from "../shared/journey.js";

const NOMINEE_RELATIONSHIPS = ["spouse", "son", "daughter", "father", "mother", "brother", "sister", "other"];
const RESULT_BADGE = { accepted: "success", referred: "warning", declined: "danger" };

function ResultBadge({ result }) {
  if (!result) return null;
  const label = { accepted: "Accepted", referred: "Referred", declined: "Declined" }[result] || result;
  return <span className={`badge ${RESULT_BADGE[result] || ""}`}>{label}</span>;
}

// One row of the health declaration.
function MemberCard({ value, conditions, onChange }) {
  const set = (patch) => onChange({ ...value, ...patch });
  const setCondition = (i, patch) =>
    set({ conditions: value.conditions.map((c, k) => (k === i ? { ...c, ...patch } : c)) });

  return (
    <fieldset className="card">
      <legend>{RELATIONSHIP_LABEL[value.relationship]}</legend>
      <div className="field-row">
        <Field id={`name-${value.relationship}`} label="Full name" value={value.name}
               autoComplete="off" onChange={(e) => set({ name: e.target.value })} />
        <Field id={`dob-${value.relationship}`} label="Date of birth" type="date" value={value.dob}
               onChange={(e) => set({ dob: e.target.value })} />
      </div>
      <div className="field">
        <span className="label">Any existing medical condition?</span>
        <div className="row">
          <label><input type="radio" name={`hc-${value.relationship}`} checked={!value.has_condition}
                        onChange={() => set({ has_condition: false, conditions: [] })} /> No</label>
          <label><input type="radio" name={`hc-${value.relationship}`} checked={value.has_condition}
                        onChange={() => set({ has_condition: true, conditions: [{ condition: "hypertension", since_year: "" }] })} /> Yes</label>
        </div>
      </div>
      {value.conditions.map((c, i) => (
        <div className="field-row" key={i}>
          <div className="field">
            <label htmlFor={`cond-${value.relationship}-${i}`}>Condition</label>
            <select id={`cond-${value.relationship}-${i}`} value={c.condition}
                    onChange={(e) => setCondition(i, { condition: e.target.value })}>
              {conditions.map((o) => <option key={o.code} value={o.code}>{o.label}</option>)}
            </select>
          </div>
          <Field id={`since-${value.relationship}-${i}`} label="Since (year)" inputMode="numeric"
                 maxLength={4} value={c.since_year}
                 onChange={(e) => setCondition(i, { since_year: e.target.value.replace(/\D/g, "") })} />
          {value.conditions.length > 1 && (
            <button type="button" className="link"
                    onClick={() => set({ conditions: value.conditions.filter((_, k) => k !== i) })}>Remove</button>
          )}
        </div>
      ))}
      {value.has_condition && value.conditions.length < 6 && (
        <button type="button" className="button secondary small"
                onClick={() => set({ conditions: [...value.conditions, { condition: "diabetes", since_year: "" }] })}>
          + Another condition
        </button>
      )}
      {value.uw_result && (
        <p className="uw-line"><ResultBadge result={value.uw_result} /> {value.uw_reason}</p>
      )}
    </fieldset>
  );
}

// What underwriting checked, pass or fail (the brief's underwriting panel).
export function UnderwritingPanel({ proposal }) {
  if (!proposal.uw_result) return null;
  return (
    <section className={`card uw uw-${proposal.uw_result}`} aria-labelledby="uw-heading">
      <h2 id="uw-heading" className="flush">
        Underwriting result <ResultBadge result={proposal.uw_result} />
      </h2>
      <p>{proposal.uw_headline}</p>
      <ul className="checks">
        {proposal.uw_findings.map((f, i) => (
          <li key={i} className={f.result}>
            <span className="rule mono">{f.rule}</span> {f.reason}
          </li>
        ))}
      </ul>
      {proposal.review_note && (
        <p className="muted">Underwriter's note: {proposal.review_note}</p>
      )}
    </section>
  );
}

export default function ProposalPage() {
  const { no } = useParams();
  const navigate = useNavigate();
  const [proposal, setProposal] = useState(null);
  const [conditions, setConditions] = useState([]);
  const [form, setForm] = useState(null);
  const [error, setError] = useState(null);
  const [fieldErrors, setFieldErrors] = useState({});
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api("/api/underwriting/conditions", { auth: false }).then(setConditions).catch(() => {});
  }, []);

  const show = (p) => {
    setProposal(p);
    setForm((previous) => ({
      ...(previous || {}),
      ...{
        members: p.members.length
            ? p.members.map((m) => ({ name: m.name, relationship: m.relationship, dob: m.dob,
                                      has_condition: m.has_condition, uw_result: m.uw_result,
                                      uw_reason: m.uw_reason,
                                      conditions: m.conditions.map((c) => ({ condition: c.condition,
                                                                             since_year: String(c.since_year) })) }))
          : previous?.members || [],
        nominee_name: p.nominee_name || "", nominee_relationship: p.nominee_relationship || "spouse",
        nominee_share: p.nominee_share ? String(Number(p.nominee_share)) : "100",
        address_line1: p.address_line1 || "", address_line2: p.address_line2 || "",
        city: p.city || "", state: p.state || "", pin_code: p.pin_code || "",
        declaration_accepted: p.declaration_accepted, wording_read: p.wording_read,
      },
    }));
  };

  useEffect(() => {
    api(`/api/customer/proposals/${no}`).then(show).catch((e) => setError(e.message));
  }, [no]); // eslint-disable-line react-hooks/exhaustive-deps

  // The quote fixes who is covered; the form only adds names, dates of birth and health.
  useEffect(() => {
    if (!proposal || !form || form.members.length) return;
    api(`/api/customer/quotes/${proposal.quote.quote_ref}`).then((q) => {
      setForm((f) => ({
        ...f,
        members: q.members.map((m) => ({ name: "", relationship: m.relationship, dob: "",
                                         has_condition: false, conditions: [] })),
      }));
    }).catch(() => {});
  }, [proposal, form]);

  if (error && !proposal) return <p className="banner error" role="alert">{error}</p>;
  if (!proposal || !form) return <p className="muted">Loading…</p>;

  const readOnly = proposal.status !== "draft";
  const body = () => ({
    members: form.members.map((m) => ({
      name: m.name.trim(), relationship: m.relationship, dob: m.dob,
      has_condition: m.has_condition,
      conditions: m.has_condition
        ? m.conditions.map((c) => ({ condition: c.condition, since_year: Number(c.since_year) }))
        : [],
    })),
    nominee_name: form.nominee_name.trim(), nominee_relationship: form.nominee_relationship,
    nominee_share: Number(form.nominee_share), address_line1: form.address_line1.trim(),
    address_line2: form.address_line2.trim() || null, city: form.city.trim(), state: form.state.trim(),
    pin_code: form.pin_code, declaration_accepted: form.declaration_accepted,
    wording_read: form.wording_read,
  });

  async function act(submitAfter) {
    setBusy(true);
    setError(null);
    setFieldErrors({});
    try {
      await api(`/api/customer/proposals/${no}`, { method: "PATCH", body: body() });
      const next = submitAfter
        ? await api(`/api/customer/proposals/${no}/submit`, { method: "POST" })
        : await api(`/api/customer/proposals/${no}`);
      show(next);
      if (submitAfter) window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (e) {
      setError(e.message);
      setFieldErrors(e.fieldErrors || {});
    } finally {
      setBusy(false);
    }
  }

  const q = proposal.quote;
  return (
    <>
      <p className="steps">Step 3 of 3 · Proposal</p>
      <h1>Your proposal <span className="mono small">{proposal.proposal_no}</span></h1>
      <p className="muted">
        {q.plan_name} ({q.insurer}) · {lakh(q.sum_insured)} · {inr(q.total)} a year ·
        cover starts {formatDate(proposal.inception_date)} · quote <Link to={`/customer/quotes/${q.quote_ref}`}>{q.quote_ref}</Link>
      </p>

      <UnderwritingPanel proposal={proposal} />
      {error && <p className="banner error" role="alert">{error}</p>}

      {proposal.can_pay && (
        <p className="banner success">
          Underwriting accepted this proposal. Payment arrives in the next step.
        </p>
      )}

      <h2>Health declaration</h2>
      {form.members.map((m, i) => (
        <MemberCard key={m.relationship + i} value={m} conditions={conditions}
                    onChange={readOnly ? () => {} : (v) =>
                      setForm((f) => ({ ...f, members: f.members.map((x, k) => (k === i ? v : x)) }))} />
      ))}

      <h2>Nominee</h2>
      <div className="card">
        <div className="field-row">
          <Field id="nominee_name" label="Full name" value={form.nominee_name} disabled={readOnly}
                 error={fieldErrors.nominee_name}
                 onChange={(e) => setForm({ ...form, nominee_name: e.target.value })} />
          <div className="field">
            <label htmlFor="nominee_relationship">Relationship</label>
            <select id="nominee_relationship" value={form.nominee_relationship} disabled={readOnly}
                    onChange={(e) => setForm({ ...form, nominee_relationship: e.target.value })}>
              {NOMINEE_RELATIONSHIPS.map((r) => (
                <option key={r} value={r}>{r[0].toUpperCase() + r.slice(1)}</option>
              ))}
            </select>
          </div>
          <Field id="nominee_share" label="Share (%)" inputMode="numeric" value={form.nominee_share}
                 disabled={readOnly} error={fieldErrors.nominee_share}
                 onChange={(e) => setForm({ ...form, nominee_share: e.target.value.replace(/\D/g, "") })} />
        </div>
      </div>

      <h2>Communication address</h2>
      <div className="card">
        <Field id="address_line1" label="Address line 1" value={form.address_line1} disabled={readOnly}
               error={fieldErrors.address_line1}
               onChange={(e) => setForm({ ...form, address_line1: e.target.value })} />
        <Field id="address_line2" label="Address line 2 (optional)" value={form.address_line2}
               disabled={readOnly} onChange={(e) => setForm({ ...form, address_line2: e.target.value })} />
        <div className="field-row">
          <Field id="city" label="City" value={form.city} disabled={readOnly} error={fieldErrors.city}
                 onChange={(e) => setForm({ ...form, city: e.target.value })} />
          <Field id="state" label="State" value={form.state} disabled={readOnly} error={fieldErrors.state}
                 onChange={(e) => setForm({ ...form, state: e.target.value })} />
          <Field id="pin_code" label="PIN code" inputMode="numeric" maxLength={6} value={form.pin_code}
                 disabled={readOnly} error={fieldErrors.pin_code}
                 onChange={(e) => setForm({ ...form, pin_code: e.target.value.replace(/\D/g, "") })} />
        </div>
      </div>

      {!readOnly && (
        <>
          <h2>Declarations</h2>
          <div className="card">
            <Checkbox id="declaration_accepted" checked={form.declaration_accepted}
                      onChange={(e) => setForm({ ...form, declaration_accepted: e.target.checked })}
                      label="The information I have given is true and complete." />
            <Checkbox id="wording_read" checked={form.wording_read}
                      onChange={(e) => setForm({ ...form, wording_read: e.target.checked })}
                      label="I have read the policy wording, including the exclusions and waiting periods." />
          </div>
          <div className="row">
            <button className="button" disabled={busy} onClick={() => act(true)}>
              {busy ? "Checking…" : "Submit for underwriting"}
            </button>
            <button className="button secondary" disabled={busy} onClick={() => act(false)}>Save and finish later</button>
            <Link className="link" to="/customer/proposals">All proposals</Link>
          </div>
        </>
      )}

      {readOnly && proposal.status !== "paid" && (
        <div className="row">
          <button className="button secondary" disabled={busy} onClick={async () => {
            setBusy(true);
            try {
              await api(`/api/customer/proposals/${no}/withdraw`, { method: "POST" });
              navigate("/customer/proposals");
            } finally { setBusy(false); }
          }}>Withdraw this proposal</button>
          <Link className="link" to="/customer/proposals">All proposals</Link>
        </div>
      )}
    </>
  );
}
