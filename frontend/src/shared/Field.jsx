// Labelled input with an inline error that screen readers announce.
export default function Field({ id, label, error, hint, children, ...inputProps }) {
  const describedBy = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(" ") || undefined;
  return (
    <div className={`field${error ? " has-error" : ""}`}>
      <label htmlFor={id}>{label}</label>
      {children ?? <input id={id} name={id} aria-invalid={Boolean(error)} aria-describedby={describedBy} {...inputProps} />}
      {hint && <p id={`${id}-hint`} className="hint">{hint}</p>}
      {error && <p id={`${id}-error`} className="error" role="alert">{error}</p>}
    </div>
  );
}

export function Checkbox({ id, label, error, checked, onChange }) {
  return (
    <div className={`field checkbox${error ? " has-error" : ""}`}>
      <label htmlFor={id}>
        <input id={id} name={id} type="checkbox" checked={checked} onChange={onChange}
               aria-invalid={Boolean(error)} aria-describedby={error ? `${id}-error` : undefined} />
        {label}
      </label>
      {error && <p id={`${id}-error`} className="error" role="alert">{error}</p>}
    </div>
  );
}
