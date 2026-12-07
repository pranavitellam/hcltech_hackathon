import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useAuth } from "./auth.jsx";
import Field from "./Field.jsx";

export default function LoginPage() {
  const { signIn } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(event) {
    event.preventDefault();
    if (!identifier.trim() || !password) {
      setError("Enter your email or mobile number and your password.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const user = await signIn(identifier.trim(), password);
      const next = params.get("next");
      // Only follow "next" inside the signed-in user's own area.
      navigate(next && next.startsWith(user.home) ? next : user.home, { replace: true });
    } catch (err) {
      setError(err.message); // the server's message is deliberately generic
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="page narrow">
      <h1>Sign in</h1>
      <form onSubmit={onSubmit} noValidate>
        {error && <p className="banner error" role="alert">{error}</p>}
        <Field id="identifier" label="Email or mobile number" autoComplete="username"
               value={identifier} onChange={(e) => setIdentifier(e.target.value)} />
        <Field id="password" label="Password" type="password" autoComplete="current-password"
               value={password} onChange={(e) => setPassword(e.target.value)} />
        <button className="button" type="submit" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
      </form>
      <p>New to SecureShield? <Link to="/register">Create an account</Link></p>
    </main>
  );
}
