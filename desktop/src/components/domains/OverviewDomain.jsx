import DomainHeader from "./DomainHeader.jsx";

function OverviewDomain({
  health,
  runtime,
  activity,
  onboarding,
  onEditOnboarding,
  onRunHealthCheck,
  onStartEventBus,
  onStopEventBus,
  onOpenExternal,
  calendarSummary,
  onGetCalendarSummary,
}) {
  const stats = [
    {
      label: "LLM",
      value: health?.LLM ? "Online" : "Offline",
      status: health?.LLM ? "ok" : "bad",
    },
    {
      label: "PostgreSQL",
      value: health?.PostgreSQL ? "Online" : "Offline",
      status: health?.PostgreSQL ? "ok" : "bad",
    },
    {
      label: "Qdrant",
      value: health?.Qdrant ? "Online" : "Offline",
      status: health?.Qdrant ? "ok" : "bad",
    },
    {
      label: "Event Bus",
      value: runtime.event_bus_running ? "Online" : "Offline",
      status: runtime.event_bus_running ? "ok" : "bad",
    },
  ];
  const needsSetup = !health?.LLM || !health?.PostgreSQL || !health?.Qdrant;

  return (
    <div className="domain domain-animate" style={{ flex: 1, minHeight: 0, overflowY: "auto" }}>
      <DomainHeader title="Overview" subtitle="Minimal system state and activity signal" />

      {needsSetup && (
        <section className="section">
          <div className="section-title">Quick Setup</div>
          <div className="setup-card">
            <div className="setup-title">Get the core services running</div>
            <div className="setup-list">
              {!health?.LLM && <div>1. Install Ollama for the local LLM.</div>}
              {(!health?.PostgreSQL || !health?.Qdrant) && <div>2. Install Docker Desktop for data services.</div>}
              <div>3. Start services, then run the health check.</div>
            </div>
            <div className="setup-actions">
              {!health?.LLM && (
                <button type="button" className="ghost-btn" onClick={() => onOpenExternal?.("https://ollama.com/download")}>
                  Install Ollama
                </button>
              )}
              {(!health?.PostgreSQL || !health?.Qdrant) && (
                <button
                  type="button"
                  className="ghost-btn"
                  onClick={() => onOpenExternal?.("https://www.docker.com/products/docker-desktop/")}
                >
                  Install Docker
                </button>
              )}
              <button type="button" className="ghost-btn" onClick={onRunHealthCheck}>
                Run health check
              </button>
            </div>
          </div>
        </section>
      )}

      <section className="section">
        <div className="section-title">System Snapshot</div>
        <div className="stat-grid">
          {stats.map((item) => (
            <div key={item.label} className="stat-tile">
              <div className={`status-dot ${item.status}`} />
              <div className="stat-value">{item.value}</div>
              <div className="stat-label">{item.label}</div>
            </div>
          ))}
        </div>
        <div className="stat-meta mono">
          Queue {runtime.queue_depth} · Last event {runtime.last_event || "-"}
        </div>
      </section>

      <section className="section">
        <div className="section-title" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <span>Next Up</span>
          <button type="button" className="ghost-btn" onClick={onGetCalendarSummary}>
            Refresh
          </button>
        </div>
        {calendarSummary?.available === false ? (
          <div className="stat-meta mono">Calendar unavailable</div>
        ) : calendarSummary?.next ? (
          <div className="stat-meta mono">
            {calendarSummary.next.title}
            {calendarSummary.next.start_time ? ` — ${calendarSummary.next.start_time}` : ""}
          </div>
        ) : (
          <div className="stat-meta mono">Nothing on the calendar right now</div>
        )}
        {calendarSummary?.available && (
          <div className="stat-meta mono">
            {calendarSummary.today_event_count} event(s) today · {calendarSummary.reminder_count} reminder(s) pending
          </div>
        )}
      </section>

      <section className="section">
        <div className="section-title">Activity</div>
        <div className="activity-feed mono">
          {activity.map((entry, idx) => (
            <div key={`${entry.timestamp}_${idx}`} className="activity-line">
              <span className="activity-time">{entry.timestamp}</span>
              <span className="activity-text">{entry.message}</span>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

export default OverviewDomain;
