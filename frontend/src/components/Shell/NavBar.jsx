import { NavLink } from "react-router-dom";

const TABS = [
  { label: "OVERVIEW", to: "/" },
  { label: "CROSS-ASSET", to: "/cross-asset" },
  { label: "SECTORS", to: "/sectors" },
  { label: "SIGNALS", to: "/signals" },
  { label: "SCENARIO", to: "/scenario" },
  { label: "PERFORMANCE", to: "/performance" },
];

export default function NavBar() {
  return (
    <nav className="main-nav" aria-label="Main navigation">
      {TABS.map(({ label, to }) => (
        <NavLink
          key={to}
          to={to}
          end={to === "/"}
          className={({ isActive }) => isActive ? "nav-link active" : "nav-link"}
        >
          {label}
        </NavLink>
      ))}
    </nav>
  );
}
