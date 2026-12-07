import { Outlet } from "react-router";
import Shell from "../shared/Shell.jsx";

export default function CustomerLayout() {
  return (
    <Shell area="" links={[["/customer", "My account"], ["/customer/quotes", "My quotes"], ["/customer/proposals", "My proposals"], ["/customer/claims", "My claims"], ["/plans", "Plans"]]}>
      <Outlet />
    </Shell>
  );
}
