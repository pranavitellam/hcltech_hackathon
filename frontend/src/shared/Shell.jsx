import { NavLink, useNavigate } from "react-router";
import { useAuth } from "./auth.jsx";

const ROLE_LABEL = {
  customer: "Customer",
  claims_officer: "Claims officer",
  senior_claims_manager: "Senior claims manager",
  underwriter: "Underwriter",
  admin: "Admin",
};

// Shared header for the three role layouts.
export default function Shell({ area, links, children }) {
  const { user, signOut } = useAuth();
  const navigate = useNavigate();
  return (
    <>
      <header className="topbar">
        <strong className="brand">SecureShield <span className="area">{area}</span></strong>
        <nav>
          {links.map(([to, label]) => (
            <NavLink key={to} to={to} end>{label}</NavLink>
          ))}
        </nav>
        <span className="who">{user.display_name} · {ROLE_LABEL[user.role]}</span>
        <button className="button secondary small" onClick={async () => { await signOut(); navigate("/"); }}>
          Sign out
        </button>
      </header>
      <main className="page">{children}</main>
    </>
  );
}
