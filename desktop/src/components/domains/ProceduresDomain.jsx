function ProceduresDomain({
  procedureRows,
  procedureStatus,
  performanceTrend,
  onListLearnedProcedures,
  onDeleteLearnedProcedure,
  onGetProcedurePerformanceTrend,
}) {
  const rows = procedureRows || [];
  const trend = performanceTrend || {};
  const episodes = trend.total_episodes ?? 0;
  const hasHistory = trend.available !== false && episodes > 0;

  const rateClass = (pct) => (pct >= 70 ? "hi" : pct >= 30 ? "mid" : "lo");

  return (
    <div className="domain">
      <div className="domain-header">
        <h2>What I already know how to do</h2>
        <p>
          Tasks learned by doing them once. A run that matches one of these replays it directly
          instead of planning from scratch.
        </p>
      </div>

      <section className="section">
        <div className="section-title">Track record</div>
        {hasHistory ? (
          <div className="stat-grid">
            <div className="stat-tile">
              <div className="stat-value">{episodes}</div>
              <div className="stat-label">Runs logged</div>
            </div>
            <div className="stat-tile">
              <div className="stat-value">{Math.round((trend.overall_success_rate || 0) * 100)}%</div>
              <div className="stat-label">Success rate</div>
            </div>
            <div className="stat-tile">
              <div
                className="stat-value"
                style={{
                  color:
                    trend.trend === "improving"
                      ? "var(--green-ok)"
                      : trend.trend === "declining"
                      ? "var(--red-err)"
                      : "var(--bright)",
                }}
              >
                {String(trend.trend || "unknown").replace(/_/g, " ")}
              </div>
              <div className="stat-label">Direction</div>
            </div>
          </div>
        ) : (
          <div className="stat-meta">No runs logged yet — the trend appears after a few tasks.</div>
        )}
      </section>

      <section className="section">
        <div className="section-title">Learned procedures · {procedureStatus}</div>
        {rows.length > 0 ? (
          <div className="rec-list">
            {rows.map((proc, idx) => {
              const pct = parseInt(proc.reliability, 10);
              return (
                <div className="rec" key={proc.id || idx}>
                  <span className="what">{proc.goal || "Untitled procedure"}</span>
                  <span className="runs">
                    {proc.success_count ?? 0} / {(proc.success_count ?? 0) + (proc.fail_count ?? 0)}
                  </span>
                  <span className={`rate ${Number.isNaN(pct) ? "" : rateClass(pct)}`}>
                    {proc.reliability || "—"}
                  </span>
                  <button
                    type="button"
                    className="rec-forget"
                    onClick={() => onDeleteLearnedProcedure(proc.id)}
                    title={`Forget "${proc.goal || proc.id}"`}
                  >
                    Forget
                  </button>
                </div>
              );
            })}
          </div>
        ) : (
          <div className="stat-meta">
            Nothing learned yet. Finish a multi-step task and it will be remembered here.
          </div>
        )}
      </section>

      <section className="section" style={{ display: "flex", alignItems: "center", gap: "26px" }}>
        <button type="button" className="engage" onClick={onListLearnedProcedures}>
          Reload
        </button>
        <button type="button" className="quiet" onClick={onGetProcedurePerformanceTrend}>
          Recheck trend
        </button>
      </section>
    </div>
  );
}

export default ProceduresDomain;
