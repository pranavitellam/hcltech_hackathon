import { useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api } from "../shared/api.js";
import { useAuth } from "../shared/auth.jsx";
import Field, { Checkbox } from "../shared/Field.jsx";
import { normaliseMobile, validateField, validateRegistration } from "../shared/validation.js";
import { readJourney } from "../shared/journey.js";

const EMPTY = {
  full_name: "", dob: "", mobile: "", email: "", pan: "", pin_code: "",
  password: "", confirm_password: "",
  consent_terms: false, consent_kyc: false, renewal_reminders_opt_in: false,
};

const ORDER = ["full_name", "dob", "mobile", "email", "pan", "pin_code", "password", "confirm_password",
  "consent_terms", "consent_kyc"];

export default function RegisterPage() {
  const { register } = useAuth();
  const navigate = useNavigate();
  const formRef = useRef(null);
  // Prefill from the quick quote (mobile and PIN) when the visitor came from there.
  const [form, setForm] = useState(() => {
    const j = readJourney();
    return { ...EMPTY, mobile: j.mobile || "", pin_code: j.pin || "" };
  });
  const [errors, setErrors] = useState({});
  const [banner, setBanner] = useState(null);
  const [busy, setBusy] = useState(false);
  const [otp, setOtp] = useState({ challengeId: null, code: "", verified: false, hint: null, error: null });

  const set = (name) => (event) => {
    const value = event.target.type === "checkbox" ? event.target.checked : event.target.value;
    setForm((f) => ({ ...f, [name]: name === "pan" ? value.toUpperCase() : value }));
    if (name === "mobile") setOtp({ challengeId: null, code: "", verified: false, hint: null, error: null });
  };
  // Validate on blur, except when focus is moving to the submit button: an error appearing
  // there would shift the button down and swallow the click. Submit validates everything.
  const check = (name) => (event) => {
    if (event?.relatedTarget?.type === "submit") return;
    setErrors((e) => ({ ...e, [name]: validateField(name, form) }));
  };
  const input = (name) => ({ value: form[name], onChange: set(name), onBlur: check(name), error: errors[name] });

  async function sendCode() {
    const problem = validateField("mobile", form);
    if (problem) return setErrors((e) => ({ ...e, mobile: problem }));
    try {
      const res = await api("/api/auth/otp/send", {
        method: "POST", auth: false, body: { mobile: normaliseMobile(form.mobile), purpose: "register" },
      });
      setOtp({ challengeId: res.challenge_id, code: "", verified: false, hint: res.sandbox_hint, error: null });
    } catch (err) {
      setOtp((o) => ({ ...o, error: err.fieldErrors.mobile || err.message }));
    }
  }

  async function verifyCode() {
    try {
      await api("/api/auth/otp/verify", { method: "POST", auth: false, body: { challenge_id: otp.challengeId, code: otp.code } });
      setOtp((o) => ({ ...o, verified: true, error: null }));
    } catch (err) {
      setOtp((o) => ({ ...o, error: err.fieldErrors.code || err.message }));
    }
  }

  function focusFirstError(found) {
    const first = ORDER.find((name) => found[name]);
    if (first) formRef.current?.querySelector(`#${first}`)?.focus();
  }

  async function onSubmit(event) {
    event.preventDefault();
    const found = validateRegistration(form);
    setErrors(found);
    if (Object.keys(found).length) {
      // Scenario 2: inline errors are shown and nothing is sent.
      setBanner("Please correct the highlighted fields.");
      focusFirstError(found);
      return;
    }
    setBusy(true);
    setBanner(null);
    try {
      const body = {
        ...form,
        full_name: form.full_name.trim(),
        email: form.email.trim(),
        mobile: normaliseMobile(form.mobile),
        pan: form.pan.replace(/\s/g, ""),
        ...(otp.verified ? { otp_challenge_id: otp.challengeId } : {}),
      };
      const data = await register(body);
      // A quote chosen before sign-up is saved on the My quotes page.
      navigate(readJourney().pendingSave ? "/customer/quotes" : "/customer",
               { replace: true, state: { welcome: data.profile } });
    } catch (err) {
      setErrors(err.fieldErrors || {});
      setBanner(err.message);
      focusFirstError(err.fieldErrors || {});
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="page narrow">
      <p className="steps">Step 1 of 3 · Account and KYC</p>
      <h1>Create your account</h1>
      <form ref={formRef} onSubmit={onSubmit} noValidate>
        {banner && <p className="banner error" role="alert">{banner}</p>}

        <Field id="full_name" label="Full name (as on PAN)" autoComplete="name" {...input("full_name")} />
        <Field id="dob" label="Date of birth" type="date" {...input("dob")} />

        <div className="field-row">
          <Field id="mobile" label="Mobile number" inputMode="numeric" autoComplete="tel" {...input("mobile")}
                 hint={otp.verified ? undefined : "We send a one-time code to verify it."} />
          {otp.verified ? (
            <span className="badge success">Verified</span>
          ) : (
            <button type="button" className="button secondary" onClick={sendCode}>
              {otp.challengeId ? "Resend code" : "Send code"}
            </button>
          )}
        </div>
        {otp.challengeId && !otp.verified && (
          <div className="field-row">
            <Field id="otp" label="6-digit code" inputMode="numeric" maxLength={6} value={otp.code}
                   onChange={(e) => setOtp((o) => ({ ...o, code: e.target.value }))}
                   hint={otp.hint} error={otp.error} />
            <button type="button" className="button secondary" onClick={verifyCode}>Verify</button>
          </div>
        )}
        {!otp.challengeId && otp.error && <p className="error" role="alert">{otp.error}</p>}

        <Field id="email" label="Email" type="email" autoComplete="email" {...input("email")} />
        <Field id="pan" label="PAN" autoComplete="off" maxLength={10} {...input("pan")}
               hint="Stored encrypted. We only ever show it masked, like ABCDE****F." />
        <Field id="pin_code" label="PIN code" inputMode="numeric" maxLength={6} {...input("pin_code")} />
        <Field id="password" label="Password" type="password" autoComplete="new-password" {...input("password")}
               hint="At least 8 characters with an uppercase letter, a number and a symbol." />
        <Field id="confirm_password" label="Confirm password" type="password" autoComplete="new-password"
               {...input("confirm_password")} />

        <Checkbox id="consent_terms" label="I accept the terms of use and privacy policy."
                  checked={form.consent_terms} onChange={set("consent_terms")} error={errors.consent_terms} />
        <Checkbox id="consent_kyc" label="I consent to a KYC check using my PAN."
                  checked={form.consent_kyc} onChange={set("consent_kyc")} error={errors.consent_kyc} />
        <Checkbox id="renewal_reminders_opt_in" label="Send me renewal reminders (optional)."
                  checked={form.renewal_reminders_opt_in} onChange={set("renewal_reminders_opt_in")} />

        <button className="button" type="submit" disabled={busy}>{busy ? "Creating account…" : "Create account"}</button>
      </form>
      <p>Already registered? <Link to="/login">Sign in</Link></p>
    </main>
  );
}
