import React, { useEffect, useMemo, useState } from "react";
import DomainRouter from "./components/DomainRouter.jsx";
import ErrorBanner from "./components/layout/ErrorBanner.jsx";
import SignalBar from "./components/layout/SignalBar.jsx";
import OrbitalCore from "./components/layout/OrbitalCore.jsx";
import SettingsDrawer from "./components/layout/SettingsDrawer.jsx";
import ErrorBoundary from "./components/layout/ErrorBoundary.jsx";
import useSecretaryConsole from "./hooks/useSecretaryConsole.js";

function App() {
  const { navEntries, activeDomain, setActiveDomain, startupError, bannerError, domains } = useSecretaryConsole();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const widgetMode = new URLSearchParams(window.location.search).get("widget") === "1";
  const validDomains = useMemo(
    () =>
      new Set(
        (Array.isArray(navEntries) ? navEntries : [])
          .map((entry) => (Array.isArray(entry) ? String(entry[0] || "").trim() : ""))
          .filter(Boolean)
      ),
    [navEntries]
  );

  // Keep domain state valid after upgrades / stale local state.
  useEffect(() => {
    if (!validDomains.has(activeDomain)) {
      setActiveDomain("overview");
    }
  }, [activeDomain, setActiveDomain, validDomains]);

  if (widgetMode) {
    return (
      <div className="widget-shell">
        <div
          className="widget-header"
          style={{ padding: "8px", borderBottom: "1px solid var(--seam)", display: "flex", justifyContent: "space-between" }}
        >
          <span>SECRETARY</span>
          <button onClick={domains.assistant.onShowMainWindow}>[EXPAND]</button>
        </div>
        <div className="widget-body" style={{ flex: 1, overflow: "hidden" }}>
          <DomainRouter activeDomain="assistant" domains={domains} compact />
        </div>
      </div>
    );
  }

  // "overview" is no longer a panel — it IS the core, centred in its own field.
  const coreMode = activeDomain === "overview" ? "core" : "domain";

  return (
    <div className="app-container">
      <SignalBar onOpenSettings={() => setSettingsOpen(true)} domains={domains} />
      {(startupError || bannerError) && (
        <div style={{ padding: "10px", backgroundColor: "var(--red-err)", color: "#1a0505", fontSize: "12px" }}>
          <ErrorBanner startupError={startupError} bannerError={bannerError} />
        </div>
      )}
      <div className="main-layout">
        <div className="stage" data-mode={coreMode}>
          <OrbitalCore
            mode={coreMode}
            navEntries={navEntries}
            activeDomain={activeDomain}
            onSelectDomain={setActiveDomain}
            health={domains.overview?.health}
            runtime={domains.overview?.runtime}
            activity={domains.overview?.activity}
            calendarSummary={domains.overview?.calendarSummary}
            assistant={domains.assistant}
            onOpenExternal={domains.overview?.onOpenExternal}
            onRunHealthCheck={domains.overview?.onRunHealthCheck}
            onStartEventBus={domains.overview?.onStartEventBus}
            onStopEventBus={domains.overview?.onStopEventBus}
            onEditOnboarding={domains.overview?.onEditOnboarding}
          />
          {coreMode === "domain" && (
            <div className="content-area">
              <ErrorBoundary>
                <DomainRouter activeDomain={activeDomain} domains={domains} />
              </ErrorBoundary>
            </div>
          )}
        </div>
        <SettingsDrawer isOpen={settingsOpen} onClose={() => setSettingsOpen(false)} domains={domains} />
      </div>
    </div>
  );
}

export default App;
