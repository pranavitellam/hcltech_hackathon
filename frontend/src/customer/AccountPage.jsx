import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router";
import { api } from "../shared/api.js";

function formatDate(iso) {
  return new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}

export default function AccountPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const [welcome] = useState(location.state?.welcome);
  const [profile, setProfile] = useState(welcome || null);
  const [error, setError] = useState(null);
  const [otp, setOtp] = useState({ challengeId: null, code: "", hint: null, error: null });

  useEffect(() => {
    api("/api/customer/me").then(setProfile).catch((err) => setError(err.message));
  }, []);

  // Show the welcome banner once; a reload should not bring it back.
  useEffect(() => {
    if (welcome) navigate(location.pathname, { replace: true, state: null });
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  async function sendCode() {
    try {
      const res = await api("/api/auth/otp/send", { method: "POST", auth: false,
        body: { mobile: profile.mobile, purpose: "mobile_verify" } });
      setOtp({ challengeId: res.challenge_id, code: "", hint: res.sandbox_hint, error: null });
    } catch (err) {
      setOtp((o) => ({ ...o, error: err.message }));
    }
  }

  async function verify() {
    try {
      await api("/api/auth/otp/verify", { method: "POST", auth: false,
        body: { challenge_id: otp.challengeId, code: otp.code } });
      setProfile(await api("/api/customer/me/mobile/verify", { method: "POST", body: { challenge_id: otp.challengeId } }));
      setOtp({ challengeId: null, code: "", hint: null, error: null });
    } catch (err) {
      setOtp((o) => ({ ...o, error: err.fieldErrors?.code || err.message }));
    }
  }

  if (error) return <p className="banner error">{error}</p>;
  if (!profile) return <p className="muted">Loading…</p>;

  return (
    <>
      {welcome && <p className="banner success">Your account is ready. KYC status: {welcome.kyc_status === "verified" ? "Verified" : "Pending"}.</p>}
      <h1>My account</h1>
      <dl className="card details">
        <dt>Name (as on PAN)</dt><dd>{profile.full_name}</dd>
        <dt>Date of birth</dt><dd>{formatDate(profile.dob)} (age {profile.age})</dd>
        <dt>PAN</dt><dd className="mono">{profile.pan_masked}</dd>
        <dt>KYC status</dt>
        <dd><span className={`badge ${profile.kyc_status === "verified" ? "success" : "warning"}`}>
          {profile.kyc_status === "verified" ? "Verified" : "Pending"}</span></dd>
        <dt>Mobile</dt>
        <dd>{profile.mobile} {profile.mobile_verified
          ? <span className="badge success">Verified</span>
          : <button className="button secondary small" onClick={sendCode}>Verify mobile</button>}</dd>
        <dt>Email</dt><dd>{profile.email}</dd>
        <dt>PIN code</dt><dd>{profile.pin_code}{profile.city ? ` · ${profile.city}` : ""}</dd>
        <dt>Customer since</dt><dd>{formatDate(profile.customer_since)}</dd>
      </dl>
      {otp.challengeId && (
        <div className="card">
          <label htmlFor="otp">Enter the 6-digit code</label>
          <div className="field-row">
            <input id="otp" inputMode="numeric" maxLength={6} value={otp.code}
                   onChange={(e) => setOtp((o) => ({ ...o, code: e.target.value }))} />
            <button className="button" onClick={verify}>Verify</button>
          </div>
          {otp.hint && <p className="hint">{otp.hint}</p>}
          {otp.error && <p className="error" role="alert">{otp.error}</p>}
        </div>
      )}
      {!profile.mobile_verified && !otp.challengeId && otp.error && <p className="error">{otp.error}</p>}
      <p className="muted">Plans, quotes and policies arrive in the next steps.</p>
    </>
  );
}
