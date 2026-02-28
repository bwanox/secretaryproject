import { useEffect, useState } from "react";

function TopBar({ runtime, health, onOpenSettings }) {
  const [clock, setClock] = useState("");
  useEffect(() => {
    const update = () => {
      const now = new Date();
      const hh = now.getHours().toString().padStart(2, "0");
      const mm = now.getMinutes().toString().padStart(2, "0");
      setClock(`${hh}:${mm}`);
    };
    update();
    const id = setInterval(update, 15000);
    return () => clearInterval(id);
  }, []);
  const statusLabel = runtime.event_bus_running ? "ONLINE" : "OFFLINE";

  return (
    <header className="top-bar">
      <div className="top-bar-copy">
        <span>Secretary</span>
        <span className="mono" style={{ color: "var(--text-ghost)", fontSize: "0.75rem" }}>· v1 Bedrock</span>
      </div>
      <div className="top-bar-actions">
        <div className="status-pills">
          <div className="status-pill">
            <span className="status-dot" aria-hidden="true" style={{ background: health?.LLM ? "var(--success)" : "var(--warning)" }} />
            <span className="mono">Ollama</span>
          </div>
          <div className="status-pill">
            <span className="status-dot" aria-hidden="true" style={{ background: health?.PostgreSQL ? "var(--success)" : "var(--warning)" }} />
            <span className="mono">Postgres</span>
          </div>
          <div className="status-pill">
            <span className="status-dot" aria-hidden="true" style={{ background: health?.Qdrant ? "var(--success)" : "var(--warning)" }} />
            <span className="mono">Qdrant</span>
          </div>
        </div>
        <div className="mono" style={{ color: "var(--text-ghost)", fontSize: "0.8rem" }}>{clock || "-"}</div>
        <button type="button" className="icon-btn" onClick={onOpenSettings} aria-label="Open settings">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path
              d="M12 8.8a3.2 3.2 0 1 0 0 6.4 3.2 3.2 0 0 0 0-6.4Zm9 3.2c0-.5-.04-1-.12-1.48l-2.31-.6a6.9 6.9 0 0 0-.78-1.34l1.26-2.02a8.3 8.3 0 0 0-2.1-2.1l-2.02 1.26c-.42-.32-.87-.59-1.34-.78l-.6-2.31A10.7 10.7 0 0 0 12 3c-.5 0-1 .04-1.48.12l-.6 2.31c-.47.19-.92.46-1.34.78L6.56 4.95a8.3 8.3 0 0 0-2.1 2.1l1.26 2.02c-.32.42-.59.87-.78 1.34l-2.31.6A10.7 10.7 0 0 0 3 12c0 .5.04 1 .12 1.48l2.31.6c.19.47.46.92.78 1.34l-1.26 2.02a8.3 8.3 0 0 0 2.1 2.1l2.02-1.26c.42.32.87.59 1.34.78l.6 2.31c.48.08.98.12 1.48.12.5 0 1-.04 1.48-.12l.6-2.31c.47-.19.92-.46 1.34-.78l2.02 1.26a8.3 8.3 0 0 0 2.1-2.1l-1.26-2.02c.32-.42.59-.87.78-1.34l2.31-.6c.08-.48.12-.98.12-1.48Z"
              fill="currentColor"
            />
          </svg>
        </button>
      </div>
    </header>
  );
}

export default TopBar;
