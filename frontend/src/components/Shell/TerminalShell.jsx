import { Outlet } from "react-router-dom";
import TopStatusBar from "./TopStatusBar";
import NavBar from "./NavBar";
import BottomStatusBar from "./BottomStatusBar";

export default function TerminalShell() {
  return (
    <div
      className="terminal-shell"
      style={{
        display: "grid",
        gridTemplateRows: "auto auto minmax(0, 1fr) auto",
        height: "100dvh",
        width: "100vw",
        overflow: "hidden",
        position: "relative",
      }}
    >
      <a className="skip-link" href="#main-content">Skip to content</a>
      <TopStatusBar />
      <NavBar />

      <main id="main-content" tabIndex={-1}
        style={{
          overflow: "auto",
          padding: "clamp(0.75rem, 2.4vw, 2rem)",
        }}
      >
        <Outlet />
      </main>

      <BottomStatusBar />
    </div>
  );
}
