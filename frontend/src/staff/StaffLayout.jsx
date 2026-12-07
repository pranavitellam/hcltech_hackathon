import Shell from "../shared/Shell.jsx";
import { useAuth } from "../shared/auth.jsx";

export default function StaffLayout() {
  const { user } = useAuth();
  return (
    <Shell area="Staff" links={[["/staff", "Dashboard"]]}>
      <h1>Welcome, {user.display_name}</h1>
      <p className="muted">
        {user.role === "underwriter"
          ? "The referred-proposals queue arrives in step 4."
          : "The claims queue arrives in step 6."}
      </p>
    </Shell>
  );
}
