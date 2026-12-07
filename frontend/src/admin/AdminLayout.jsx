import { Outlet } from "react-router";
import Shell from "../shared/Shell.jsx";

export default function AdminLayout() {
  return (
    <Shell area="Admin" links={[["/admin", "Users"], ["/admin/audit", "Audit trail"]]}>
      <Outlet />
    </Shell>
  );
}
