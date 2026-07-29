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

  return (
    <div className="procedures-domain" style={{ padding: '20px', height: '100%', overflowY: 'auto' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '20px', borderBottom: '1px solid var(--seam)', paddingBottom: '10px' }}>
        <h2 style={{ fontSize: '18px', color: 'var(--amber)' }}>LEARNED PROCEDURES</h2>
        <div style={{ display: 'flex', gap: '12px', alignItems: 'center' }}>
          <span className="mono" style={{ color: 'var(--dim)', fontSize: '11px' }}>{procedureStatus}</span>
          <button onClick={onListLearnedProcedures} style={{ border: '1px solid var(--seam)', padding: '6px 8px' }}>[REFRESH]</button>
        </div>
      </div>

      <div className="performance-trend" style={{ marginBottom: '24px', padding: '16px', border: '1px solid var(--seam)', backgroundColor: 'rgba(255, 255, 255, 0.02)', borderRadius: '4px' }}>
        <div style={{ color: 'var(--dim)', fontSize: '11px', marginBottom: '8px', fontFamily: 'var(--font-mono)', display: 'flex', justifyContent: 'space-between' }}>
          <span>PERFORMANCE TREND</span>
          <button onClick={onGetProcedurePerformanceTrend} style={{ background: 'transparent', border: 'none', color: 'var(--dim)', fontSize: '9px', cursor: 'pointer' }}>[REFRESH]</button>
        </div>
        {trend.available === false || trend.total_episodes === 0 || trend.total_episodes === undefined ? (
          <div style={{ color: 'var(--dim)', fontSize: '12px' }}>No run history yet.</div>
        ) : (
          <div style={{ display: 'flex', gap: '24px' }}>
            <div>
              <div style={{ color: 'var(--dim)', fontSize: '10px' }}>TOTAL RUNS</div>
              <div style={{ color: 'var(--bright)', fontSize: '14px' }}>{trend.total_episodes}</div>
            </div>
            <div>
              <div style={{ color: 'var(--dim)', fontSize: '10px' }}>SUCCESS RATE</div>
              <div style={{ color: 'var(--bright)', fontSize: '14px' }}>{Math.round((trend.overall_success_rate || 0) * 100)}%</div>
            </div>
            <div>
              <div style={{ color: 'var(--dim)', fontSize: '10px' }}>TREND</div>
              <div style={{ color: trend.trend === 'improving' ? 'var(--green-ok)' : trend.trend === 'declining' ? 'var(--red-err)' : 'var(--bright)', fontSize: '14px', textTransform: 'uppercase' }}>
                {trend.trend || 'unknown'}
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="procedure-grid" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1px', backgroundColor: 'var(--seam)', border: '1px solid var(--seam)' }}>
        {rows.length > 0 ? (
          rows.map((proc, idx) => {
            const successCount = proc.success_count ?? 0;
            const failCount = proc.fail_count ?? 0;
            const reliabilityPct = parseInt(proc.reliability, 10);
            const reliability = Number.isNaN(reliabilityPct) ? null : reliabilityPct;
            return (
              <div
                key={proc.id || idx}
                className="procedure-card"
                style={{ backgroundColor: 'var(--void)', padding: '16px', display: 'flex', flexDirection: 'column', gap: '8px' }}
              >
                <div style={{ fontFamily: 'var(--font-body)', fontSize: '14px', color: 'var(--bright)' }}>
                  {proc.goal || proc.name || 'Untitled procedure'}
                </div>
                <div style={{ display: 'flex', gap: '8px', fontSize: '9px', fontFamily: 'var(--font-mono)', color: 'var(--dim)' }}>
                  <span>SUCCESS: {successCount}</span>
                  <span>FAIL: {failCount}</span>
                  {reliability !== null && (
                    <span style={{ color: reliability >= 70 ? 'var(--green-ok)' : reliability >= 30 ? 'var(--amber)' : 'var(--red-err)' }}>
                      RELIABILITY: {proc.reliability}
                    </span>
                  )}
                </div>
                <div style={{ display: 'flex', gap: '8px', marginTop: 'auto', paddingTop: '8px' }}>
                  <button
                    onClick={() => onDeleteLearnedProcedure(proc.id)}
                    title="Delete this learned procedure"
                    style={{ background: 'transparent', border: '1px solid var(--seam)', color: 'var(--dim)', fontSize: '9px', padding: '2px 6px', cursor: 'pointer' }}
                  >
                    🗑 DELETE
                  </button>
                </div>
                <div style={{ fontFamily: 'var(--font-mono)', fontSize: '10px', color: 'var(--dim)', textTransform: 'uppercase' }}>
                  ID: {String(proc.id || '').slice(0, 12)}
                </div>
              </div>
            );
          })
        ) : (
          <div style={{ padding: '20px', color: 'var(--dim)', gridColumn: 'span 2', textAlign: 'center', backgroundColor: 'var(--void)' }}>
            NO LEARNED PROCEDURES YET
          </div>
        )}
      </div>
    </div>
  );
}

export default ProceduresDomain;
