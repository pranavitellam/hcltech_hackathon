import { Link, Navigate, Route, Routes } from "react-router";
import { useAuth } from "./shared/auth.jsx";
import RequireRole from "./shared/RequireRole.jsx";
import LoginPage from "./shared/LoginPage.jsx";
import RegisterPage from "./customer/RegisterPage.jsx";
import CustomerLayout from "./customer/CustomerLayout.jsx";
import AccountPage from "./customer/AccountPage.jsx";
import StaffLayout from "./staff/StaffLayout.jsx";
import AdminLayout from "./admin/AdminLayout.jsx";
import UsersPage from "./admin/UsersPage.jsx";

const STAFF_ROLES = ["claims_officer", "senior_claims_manager", "underwriter"];

function PublicHome() {
  const { user } = useAuth();
  return (
    <main className="page narrow">
      <h1>SecureShield</h1>
      <p className="lead">Compare health plans, see exactly how your premium is calculated, buy online and track claims.</p>
      <p className="muted">Quick quote arrives in step 3.</p>
      {user ? (
        <Link className="button" to={user.home}>Go to your dashboard</Link>
      ) : (
        <div className="row">
          <Link className="button" to="/register">Create an account</Link>
          <Link className="button secondary" to="/login">Sign in</Link>
        </div>
      )}
    </main>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<PublicHome />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />

      <Route path="/customer" element={<RequireRole roles={["customer"]}><CustomerLayout /></RequireRole>}>
        <Route index element={<AccountPage />} />
      </Route>

      <Route path="/staff" element={<RequireRole roles={STAFF_ROLES}><StaffLayout /></RequireRole>} />

      <Route path="/admin" element={<RequireRole roles={["admin"]}><AdminLayout /></RequireRole>}>
        <Route index element={<UsersPage />} />
      </Route>

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
