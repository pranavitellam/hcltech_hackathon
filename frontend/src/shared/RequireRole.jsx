import { Link, Navigate, useLocation } from "react-router";
import { useAuth } from "./auth.jsx";

// UI convenience only: the API enforces roles on every /api/customer, /api/staff and
// /api/admin route regardless of what the browser shows.
export default function RequireRole({ roles, children }) {
  const { user, ready } = useAuth();
  const location = useLocation();
  if (!ready) return <main className="page"><p className="muted">Loading…</p></main>;
  if (!user) return <Navigate to={`/login?next=${encodeURIComponent(location.pathname)}`} replace />;
  if (!roles.includes(user.role)) {
    return (
      <main className="page narrow">
        <h1>No access</h1>
        <p>You do not have access to this area.</p>
        <Link className="button" to={user.home}>Go to your dashboard</Link>
      </main>
    );
  }
  return children;
}
