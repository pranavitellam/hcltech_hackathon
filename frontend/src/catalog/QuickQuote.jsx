import { useState } from "react";
import { useNavigate } from "react-router";
import { RELATIONSHIP_LABEL, useJourney } from "../shared/journey.js";
import { lakh } from "../shared/money.js";

const COVERS = ["500000", "1000000", "2000000"];

// Client-side checks mirror the server's (the server re-checks everything).
export function validateQuick(j) {
  const errors = {};
  j.members.forEach((m, i) => {
    const age = String(m.age).trim();
    if (!/^\d{1,3}$/.test(age) || Number(age) > 120) errors[`age${i}`] = "Enter an age in years.";
  });
  if (!j.members.some((m) => m.relationship === "self" || m.relationship === "spouse")) {
    errors.members = "Cover at least one adult.";
  }
  if (j.pin && !/^[1-9]\d{5}$/.test(j.pin)) errors.pin = "Enter a 6-digit PIN code.";
  if (j.mobile && !/^(\+?91)?[6-9]\d{9}$/.test(j.mobile.replace(/[\s-]/g, ""))) {
    errors.mobile = "Enter a 10-digit mobile number.";
  }
  return errors;
}

export default function QuickQuote() {
  const [journey, update] = useJourney();
  const navigate = useNavigate();
  const [errors, setErrors] = useState({});
  const rels = journey.members.map((m) => m.relationship);
  const children = rels.filter((r) => r === "son" || r === "daughter").length;

  const setMember = (i, patch) =>
    update((j) => ({ members: j.members.map((m, k) => (k === i ? { ...m, ...patch } : m)) }));
  const addMember = (relationship) =>
    update((j) => ({ members: [...j.members, { relationship, age: "" }] }));
  const removeMember = (i) => update((j) => ({ members: j.members.filter((_, k) => k !== i) }));

  function onSubmit(event) {
    event.preventDefault();
    const found = validateQuick(journey);
    setErrors(found);
    if (Object.keys(found).length) return;
    update({ selected: [], addons: [] });
    navigate("/plans");
  }

  return (
    <form className="card quick-quote" onSubmit={onSubmit} noValidate aria-label="Quick quote">
      <h2 className="flush">Quick quote</h2>
      <fieldset>
        <legend>Who do you want to cover?</legend>
        {journey.members.map((m, i) => (
          <div className="member-row" key={i}>
            <span className="member-name">{RELATIONSHIP_LABEL[m.relationship]}</span>
            <label className="sr-only" htmlFor={`age${i}`}>{RELATIONSHIP_LABEL[m.relationship]} age</label>
            <input id={`age${i}`} inputMode="numeric" placeholder="Age" value={m.age} className="age"
                   aria-invalid={Boolean(errors[`age${i}`])}
                   onChange={(e) => setMember(i, { age: e.target.value.replace(/\D/g, "").slice(0, 3) })} />
            <span className="muted">years</span>
            {(m.relationship !== "self" || journey.members.length > 1) && (
              <button type="button" className="link" onClick={() => removeMember(i)}
                      aria-label={`Remove ${RELATIONSHIP_LABEL[m.relationship]}`}>Remove</button>
            )}
            {errors[`age${i}`] && <span className="error" role="alert">{errors[`age${i}`]}</span>}
          </div>
        ))}
        <div className="row">
          {!rels.includes("self") && <button type="button" className="button secondary small" onClick={() => addMember("self")}>+ You</button>}
          {!rels.includes("spouse") && <button type="button" className="button secondary small" onClick={() => addMember("spouse")}>+ Spouse</button>}
          {children < 2 && <button type="button" className="button secondary small" onClick={() => addMember("son")}>+ Son</button>}
          {children < 2 && <button type="button" className="button secondary small" onClick={() => addMember("daughter")}>+ Daughter</button>}
        </div>
        {errors.members && <p className="error" role="alert">{errors.members}</p>}
      </fieldset>

      <fieldset>
        <legend>Cover amount</legend>
        <div className="segmented" role="radiogroup">
          {COVERS.map((c) => (
            <label key={c} className={journey.cover === c ? "on" : ""}>
              <input type="radio" name="cover" value={c} checked={journey.cover === c}
                     onChange={() => update({ cover: c })} />
              {lakh(c).replace("INR ", "")}
            </label>
          ))}
        </div>
      </fieldset>

      <div className="field-row">
        <div className={`field${errors.pin ? " has-error" : ""}`}>
          <label htmlFor="pin">PIN code</label>
          <input id="pin" inputMode="numeric" maxLength={6} value={journey.pin} aria-invalid={Boolean(errors.pin)}
                 onChange={(e) => update({ pin: e.target.value.replace(/\D/g, "") })} />
          {errors.pin && <p className="error" role="alert">{errors.pin}</p>}
        </div>
        <div className={`field${errors.mobile ? " has-error" : ""}`}>
          <label htmlFor="qmobile">Mobile number</label>
          <input id="qmobile" inputMode="tel" maxLength={14} value={journey.mobile} aria-invalid={Boolean(errors.mobile)}
                 onChange={(e) => update({ mobile: e.target.value })} />
          {errors.mobile && <p className="error" role="alert">{errors.mobile}</p>}
        </div>
      </div>
      <button className="button" type="submit">See plans and prices</button>
      <p className="hint">Prices come from our rating tables. No sign-up needed to compare.</p>
    </form>
  );
}
