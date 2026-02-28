import { useEffect } from "react";

function LogsDomain({
  logRows,
  onRefreshLogs,
}) {
  useEffect(() => {
    onRefreshLogs();
  }, [onRefreshLogs]);

  return (
    <div className="logs-domain" style={{ padding: '20px', height: '100%', overflowY: 'auto', fontFamily: 'var(--font-mono)' }}>
      <div className="logs-header" style={{ marginBottom: '20px', borderBottom: '1px solid var(--seam)', paddingBottom: '10px' }}>
        <h2 style={{ fontSize: '18px', color: 'var(--amber)' }}>SYSTEM LOGS</h2>
      </div>

      <div className="logs-feed" style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
        {logRows && logRows.length > 0 ? (
          logRows.map((row, idx) => (
            <div key={idx} className="log-line" style={{ display: 'flex', gap: '8px', fontSize: '12px', alignItems: 'flex-start' }}>
              <span className="log-ts" style={{ color: 'var(--dim)', whiteSpace: 'nowrap' }}>
                [{new Date(row.time || Date.now()).toLocaleTimeString([], { hour12: false, hour: '2-digit', minute:'2-digit', second:'2-digit', fractionalSecondDigits: 3 })}]
              </span>
              <span className="log-lvl" style={{ 
                color: row.level === 'ERROR' ? 'var(--red-err)' : row.level === 'WARN' ? 'var(--amber)' : 'var(--green-ok)',
                width: '60px',
                textAlign: 'right'
              }}>
                {row.level || 'INFO'}
              </span>
              <span className="log-msg" style={{ color: 'var(--body)', flex: 1 }}>
                {row.message}
                {row.metadata && Object.keys(row.metadata).length > 0 && (
                  <span style={{ color: 'var(--dim)', marginLeft: '8px' }}>
                    {JSON.stringify(row.metadata)}
                  </span>
                )}
              </span>
            </div>
          ))
        ) : (
           <div className="log-line" style={{ color: 'var(--dim)' }}>-- End of stream --</div>
        )}
      </div>
    </div>
  );
}

export default LogsDomain;
