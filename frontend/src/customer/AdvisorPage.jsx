// AI-A, the plan advisor: say what you need in your own words, get plans back.
//
// Every rupee on this page comes from the server (the rating engine). The page never
// computes a premium and never hides one that is over budget: those are shown with an
// "Above budget" label and the difference. The disclaimer stays on screen throughout.

import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { api } from "../shared/api.js";
import { MAX_COMPARE, updateJourney, useJourney } from "../shared/journey.js";
import { inr, lakh } from "../shared/money.js";
import "./AdvisorPage.css";

const EXAMPLES = [
  "I'm 35 and live in Pune. My wife is 33 and our son is 6. We want INR 10 lakh health cover for all three of us. Maternity isn't needed. A short waiting period matters most, and we'd like to stay under INR 25,000 a year.",
  "Find a plan with maternity cover under INR 20,000 a year for a family of three",
  "I need health insurance",
];

function PlanCard({ rec, journey, onQuote, onToggle, picked }) {
  return (
    <li className={`card plan advisor-plan${rec.withinBudget ? "" : " above-budget"}`}>
      <div className="row flush">
        <div>
          <h3>{rec.planName}</h3>
          <p className="muted small">{rec.insurer} · {rec.planId}</p>
        </div>
        <div>
          <div className="advisor-premium">{inr(rec.annualPremium)}</div>
          <div className="muted small">a year</div>
        </div>
      </div>
      {!rec.withinBudget && (
        <p>
          <span className="badge warning">Above budget</span>{" "}
          {rec.aboveBudgetBy ? <span className="small">{inr(rec.aboveBudgetBy)} more than you wanted to spend</span> : null}
        </p>
      )}
      <p>{rec.reason}</p>
      <ul className="advisor-flags">
        {rec.flags.map((f) => <li key={f}>{f}</li>)}
      </ul>
      <div className="row">
        <button className="button" onClick={() => onQuote(rec)}>Get quote</button>
        <label className="small">
          <input type="checkbox" checked={picked} onChange={() => onToggle(rec)}
                 disabled={!picked && journey.selected.length >= MAX_COMPARE} />
          {" "}Compare
        </label>
      </div>
    </li>
  );
}

export default function AdvisorPage() {
  const [journey] = useJourney();
  const navigate = useNavigate();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [answer, setAnswer] = useState(null);

  const recs = answer?.recommendations || [];

  async function send(text) {
    const asked = (text ?? message).trim();
    if (!asked) return;
    setBusy(true);
    setError(null);
    try {
      const body = {
        message: asked,
        context: {
          members: journey.members.filter((m) => m.age !== "")
            .map((m) => ({ relationship: m.relationship, age: Number(m.age) })),
          coverAmount: journey.cover ? Number(journey.cover) : null,
          pin: journey.pin || null,
        },
      };
      setAnswer(await api("/api/advisor/ask", { method: "POST", body, auth: false }));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  // Put what the advisor understood into the journey before leaving the page, so the
  // quote and comparison screens open with the same family and cover.
  function carryOver(extra = {}) {
    const patch = { ...extra };
    if (answer?.members?.length) {
      patch.members = answer.members.map((m) => ({ relationship: m.relationship, age: String(m.age) }));
    }
    if (answer?.coverAmount) patch.cover = String(Math.round(Number(answer.coverAmount)));
    updateJourney(patch);
  }

  function getQuote(rec) {
    carryOver({ selected: [rec.planId] });
    navigate(`/quote/${rec.planId}`);
  }

  function toggleCompare(rec) {
    updateJourney((j) => ({
      selected: j.selected.includes(rec.planId)
        ? j.selected.filter((c) => c !== rec.planId)
        : [...j.selected, rec.planId].slice(0, MAX_COMPARE),
    }));
  }

  function compareThese() {
    carryOver({ selected: recs.slice(0, MAX_COMPARE).map((r) => r.planId) });
    navigate("/compare");
  }

  return (
    <div className="page">
      <h1>Plan advisor</h1>
      <p className="lead">
        Tell us what you need in your own words. We read the need; the prices come from the
        same rating table as every other screen.
      </p>

      <div className="advisor-chat card">
        <label className="field">
          <span>What are you looking for?</span>
          <textarea value={message} onChange={(e) => setMessage(e.target.value)}
                    placeholder="e.g. I'm 35 and live in Pune. My wife is 33 and our son is 6…" />
        </label>
        <div className="row">
          <button className="button" onClick={() => send()} disabled={busy || !message.trim()}>
            {busy ? "Thinking…" : "Ask the advisor"}
          </button>
        </div>
        <div className="advisor-examples">
          {EXAMPLES.map((ex) => (
            <button key={ex} type="button" onClick={() => { setMessage(ex); send(ex); }}>
              {ex.length > 56 ? `${ex.slice(0, 56)}…` : ex}
            </button>
          ))}
        </div>
      </div>

      {error && <p className="banner error" role="alert">{error}</p>}

      {answer && (
        <>
          <div className="advisor-bubble" role="status">
            <p><strong>What we understood:</strong> {answer.interpretedRequirement}</p>
            {answer.coverAmount && (
              <p className="small muted">
                Cover {lakh(answer.coverAmount)}
                {answer.budget ? ` · budget ${inr(answer.budget)} a year` : ""}
              </p>
            )}
            {answer.answer && <p>{answer.answer}</p>}
          </div>

          {answer.clarifyingQuestion && (
            <p className="banner warn" role="status">{answer.clarifyingQuestion}</p>
          )}

          {recs.length > 0 && (
            <>
              <h2>Suggested plans</h2>
              <ul className="plan-grid">
                {recs.map((rec) => (
                  <PlanCard key={rec.planId} rec={rec} journey={journey}
                            picked={journey.selected.includes(rec.planId)}
                            onQuote={getQuote} onToggle={toggleCompare} />
                ))}
              </ul>
              {recs.length >= 2 && (
                <div className="row">
                  <button className="button" onClick={compareThese}>
                    Compare these {Math.min(recs.length, MAX_COMPARE)}
                  </button>
                  <Link className="link" to="/plans">See all plans</Link>
                </div>
              )}
            </>
          )}

          {answer.excludedPlans?.length > 0 && (
            <>
              <h2>Left out, and why</h2>
              <ul className="advisor-excluded">
                {answer.excludedPlans.map((p) => (
                  <li key={p.planId}>
                    <strong>{p.planName}</strong> ({p.insurer}
                    {p.annualPremium ? `, ${inr(p.annualPremium)} a year` : ""}) — {p.reason}
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      )}

      <p className="advisor-disclaimer" role="note">{answer?.disclaimer
        || "Guidance only. No plan can promise that a claim will be paid."}</p>
    </div>
  );
}
