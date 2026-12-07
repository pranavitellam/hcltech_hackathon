import { Outlet } from "react-router";
import Shell from "../shared/Shell.jsx";
import { useAuth } from "../shared/auth.jsx";

export default function StaffLayout() {
  const { user } = useAuth();
  const links = [["/staff", "Dashboard"]];
  if (user.role === "underwriter") links.push(["/staff/referred", "Referred proposals"]);
  return (
    <Shell area="Staff" links={links}>
      <Outlet />
    </Shell>
  );
}

export function StaffHome() {
  const { user } = useAuth();
  return (
    <>
      <h1>Welcome, {user.display_name}</h1>
      <p className="muted">
        {user.role === "underwriter"
          ? "Referred proposals are in the queue above."
          : "The claims queue arrives in step 6."}
      </p>
    </>
  );
}
