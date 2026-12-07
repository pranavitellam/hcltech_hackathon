import { Link, NavLink, Navigate, Outlet, Route, Routes } from "react-router";
import { useAuth } from "./shared/auth.jsx";
import RequireRole from "./shared/RequireRole.jsx";
import LoginPage from "./shared/LoginPage.jsx";
import RegisterPage from "./customer/RegisterPage.jsx";
import CustomerLayout from "./customer/CustomerLayout.jsx";
import AccountPage from "./customer/AccountPage.jsx";
import QuotesPage, { QuoteDetailPage } from "./customer/QuotesPage.jsx";
import ProposalsPage from "./customer/ProposalsPage.jsx";
import ProposalPage from "./customer/ProposalPage.jsx";
import ClaimsPage, { ClaimDetailPage } from "./customer/ClaimsPage.jsx";
import PaymentPage from "./customer/PaymentPage.jsx";
import PoliciesPage, { PolicyDetailPage } from "./customer/PoliciesPage.jsx";
import AdvisorPage from "./customer/AdvisorPage.jsx";
import AssistantPage from "./customer/AssistantPage.jsx";
import QuickQuote from "./catalog/QuickQuote.jsx";
import PlansPage from "./catalog/PlansPage.jsx";
import ComparePage from "./catalog/ComparePage.jsx";
import QuotePage from "./catalog/QuotePage.jsx";
import StaffLayout, { StaffHome } from "./staff/StaffLayout.jsx";
import ReferredPage from "./staff/ReferredPage.jsx";
import ClaimsQueuePage from "./staff/ClaimsQueuePage.jsx";
import AdminLayout from "./admin/AdminLayout.jsx";
import UsersPage from "./admin/UsersPage.jsx";
import AuditPage from "./admin/AuditPage.jsx";

const STAFF_ROLES = ["claims_officer", "senior_claims_manager", "underwriter"];

// Header for the public pages (home, plans, compare, premium, sign-in).
function PublicLayout() {
  const { user } = useAuth();
  return (
    <>
      <header className="topbar">
        <Link to="/" className="brand plain">SecureShield</Link>
        <nav>
          <NavLink to="/plans">Plans</NavLink>
          <NavLink to="/compare">Compare</NavLink>
          <NavLink to="/advisor">Advisor</NavLink>
        </nav>
        {user ? (
          <Link className="button small" to={user.home}>My account</Link>
        ) : (
          <>
            <Link to="/login">Sign in</Link>
            <Link className="button small" to="/register">Create account</Link>
          </>
        )}
      </header>
      <Outlet />
    </>
  );
}

function PublicHome() {
  return (
    <main className="page home">
      <section>
        <h1>Insurance you can understand</h1>
        <p className="lead">
          Compare health plans from three insurers, see exactly how each premium is calculated, and buy online.
        </p>
        <ul className="trust">
          <li>Four plans compared side by side</li>
          <li>Cashless treatment at up to 11,500 hospitals</li>
          <li>30-day free-look period</li>
          <li>5% online discount</li>
        </ul>
        <p className="muted small">Plans, insurers and figures are sample data for this demo.</p>
      </section>
      <QuickQuote />
    </main>
  );
}

export default function App() {
  return (
    <Routes>
      <Route element={<PublicLayout />}>
        <Route path="/" element={<PublicHome />} />
        <Route path="/plans" element={<PlansPage />} />
        <Route path="/compare" element={<ComparePage />} />
        <Route path="/advisor" element={<AdvisorPage />} />
        <Route path="/quote/:code" element={<QuotePage />} />
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />
      </Route>

      <Route path="/customer" element={<RequireRole roles={["customer"]}><CustomerLayout /></RequireRole>}>
        <Route index element={<AccountPage />} />
        <Route path="quotes" element={<QuotesPage />} />
        <Route path="quotes/:ref" element={<QuoteDetailPage />} />
        <Route path="proposals" element={<ProposalsPage />} />
        <Route path="proposals/:no" element={<ProposalPage />} />
        <Route path="proposals/:no/pay" element={<PaymentPage />} />
        <Route path="policies" element={<PoliciesPage />} />
        <Route path="policies/:policy_no" element={<PolicyDetailPage />} />
        <Route path="advisor" element={<AdvisorPage />} />
        <Route path="assistant" element={<AssistantPage />} />
        <Route path="claims" element={<ClaimsPage />} />
        <Route path="claims/:no" element={<ClaimDetailPage />} />
      </Route>

      <Route path="/staff" element={<RequireRole roles={STAFF_ROLES}><StaffLayout /></RequireRole>}>
        <Route index element={<StaffHome />} />
        <Route path="referred" element={<RequireRole roles={["underwriter"]}><ReferredPage /></RequireRole>} />
        <Route path="claims" element={<RequireRole roles={["claims_officer", "senior_claims_manager"]}><ClaimsQueuePage /></RequireRole>} />
      </Route>

      <Route path="/admin" element={<RequireRole roles={["admin"]}><AdminLayout /></RequireRole>}>
        <Route index element={<UsersPage />} />
        <Route path="audit" element={<AuditPage />} />
      </Route>

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
