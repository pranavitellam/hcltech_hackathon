// "Ask SecureShield" (AI-B). Answers come from the policy wording that applies to this
// customer - the version frozen on their policy, not whatever is current - and every
// answer shows its confidence, its citations and the disclaimer.
import { useState } from "react";
import { api } from "../shared/api.js";
import { formatDate } from "../shared/money.js";
import "./AssistantPage.css";

const CONFIDENCE = {
  HIGH: { label: "High confidence", className: "badge success" },
  MEDIUM: { label: "Medium confidence - please check with us", className: "badge warning" },
  NOT_FOUND: { label: "Not found in your documents", className: "badge danger" },
};

const EXAMPLES = [
  "What is the waiting period for existing conditions?",
  "Is there a co-payment on my plan?",
  "What documents do I need for a claim?",
];

function Confidence({ value }) {
  const band = CONFIDENCE[value] || { label: value, className: "badge" };
  return <span className={band.className}>{band.label}</span>;
}

function Sources({ sources }) {
  if (!sources.length) return null;
  return (
    <div className="assistant-sources">
      <h3>Where this comes from</h3>
      <ul>
        {sources.map((s, i) => (
          <li key={`${s.document}-${s.section}-${i}`}>
            <strong>{s.document}</strong> <span className="mono">version {s.version}</span>
            <br />
            <span className="muted small">
              {s.section} · in force from {formatDate(s.effective_date)}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function AssistantPage() {
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState(null);
  const [error, setError] = useState(null);

  async function ask(text) {
    const asked = (text ?? question).trim();
    if (asked.length < 3) return;
    setBusy(true);
    setError(null);
    try {
      setAnswer(await api("/api/customer/assistant/ask", { method: "POST", body: { question: asked } }));
    } catch (e) {
      setError(e.message);
      setAnswer(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <h1>Ask SecureShield</h1>
      <p className="muted">
        Questions about your cover, answered from the wording that applies to your policy.
      </p>

      <form
        className="card assistant-ask"
        onSubmit={(e) => {
          e.preventDefault();
          ask();
        }}
      >
        <div className="field">
          <label htmlFor="assistant-question">Your question</label>
          <input
            id="assistant-question"
            value={question}
            maxLength={500}
            placeholder="What is the waiting period for existing conditions?"
            onChange={(e) => setQuestion(e.target.value)}
          />
        </div>
        <button className="button" type="submit" disabled={busy || question.trim().length < 3}>
          {busy ? "Looking…" : "Ask"}
        </button>
        <p className="muted small">
          Try:{" "}
          {EXAMPLES.map((example) => (
            <button
              key={example}
              type="button"
              className="button small secondary assistant-example"
              onClick={() => {
                setQuestion(example);
                ask(example);
              }}
            >
              {example}
            </button>
          ))}
        </p>
      </form>

      {error && <p className="banner error" role="alert">{error}</p>}

      {answer && (
        <section className="card assistant-answer" aria-live="polite">
          <p><Confidence value={answer.confidence} /></p>
          <p className="assistant-text">{answer.answer}</p>

          {answer.version_note && (
            <p className="banner" role="note">{answer.version_note}</p>
          )}
          {answer.follow_up && (
            <p className="banner warning">
              We have flagged this for a person to follow up with you.
            </p>
          )}

          <Sources sources={answer.sources || []} />

          <p className="muted small assistant-disclaimer">{answer.disclaimer}</p>
        </section>
      )}
    </>
  );
}

export default AssistantPage;
