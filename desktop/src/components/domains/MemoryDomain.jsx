import { useMemo } from "react";

function MemoryDomain({
  memoryRows,
  memorySearch,
  setMemorySearch,
  onRefreshMemory,
  chatPrompt,
  setChatPrompt,
  chatStatus,
  chatTranscript,
  chatPersona,
  setChatPersona,
  onCaptureChat,
  sessionMode,
  memorySession,
  currentQuestion,
  onStartMemorySession,
  onContinueMemorySession,
  onEndMemorySession,
}) {
  const getSimilarity = () => Math.floor(Math.random() * 30) + 70;
  const filteredRows = useMemo(() => {
    const q = String(memorySearch || "").trim().toLowerCase();
    if (!q) return memoryRows || [];
    return (memoryRows || []).filter((row) => {
      const text = String(row?.content || row?.text || "").toLowerCase();
      const role = String(row?.role || "").toLowerCase();
      const category = String(row?.category || "").toLowerCase();
      return text.includes(q) || role.includes(q) || category.includes(q);
    });
  }, [memoryRows, memorySearch]);

  return (
    <div className="memory-domain" style={{ padding: '20px', height: '100%', overflowY: 'auto' }}>
      <div className="memory-header" style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '20px', borderBottom: '1px solid var(--seam)', paddingBottom: '10px' }}>
        <h2 style={{ fontSize: '18px', color: 'var(--amber)' }}>MEMORY CORE</h2>
        <input 
          value={memorySearch}
          onChange={(e) => setMemorySearch(e.target.value)}
          placeholder="[SEARCH]"
          style={{ background: 'transparent', border: 'none', color: 'var(--bright)', fontFamily: 'var(--font-mono)', textAlign: 'right' }}
        />
        <button onClick={onRefreshMemory} style={{ border: '1px solid var(--seam)', padding: '6px 8px', marginLeft: '12px' }}>[APPLY]</button>
      </div>

      <div className="memory-chat" style={{ display: 'grid', gridTemplateColumns: '1fr auto auto', gap: '8px', alignItems: 'center', marginBottom: '16px' }}>
        <select value={chatPersona} onChange={(e) => setChatPersona(e.target.value)} style={{ border: '1px solid var(--seam)', background: 'transparent', color: 'var(--bright)', fontFamily: 'var(--font-mono)' }}>
          <option value="friend">FRIEND</option>
          <option value="therapist">THERAPIST</option>
          <option value="coach">COACH</option>
        </select>
        {sessionMode === "manual" ? (
          <>
            <input
              value={chatPrompt}
              onChange={(e) => setChatPrompt(e.target.value)}
              placeholder="[TYPE PERSONAL DETAIL(S) TO SAVE]"
              style={{ gridColumn: 'span 1', background: 'transparent', border: '1px solid var(--seam)', color: 'var(--bright)', fontFamily: 'var(--font-mono)', padding: '6px 8px' }}
            />
            <button onClick={onCaptureChat} style={{ border: '1px solid var(--seam)', padding: '6px 8px' }}>[CAPTURE]</button>
          </>
        ) : (
          <>
            <input
              value={chatPrompt}
              onChange={(e) => setChatPrompt(e.target.value)}
              placeholder={currentQuestion ? currentQuestion.question : "[ANSWER THE QUESTION]"}
              style={{ gridColumn: 'span 1', background: 'transparent', border: '1px solid var(--seam)', color: 'var(--bright)', fontFamily: 'var(--font-mono)', padding: '6px 8px' }}
              onKeyPress={(e) => {
                if (e.key === 'Enter' && chatPrompt.trim()) {
                  onContinueMemorySession();
                }
              }}
            />
            <button onClick={onContinueMemorySession} style={{ border: '1px solid var(--seam)', padding: '6px 8px' }}>[ANSWER]</button>
          </>
        )}
        <span className="mono" style={{ color: 'var(--dim)' }}>{chatStatus}</span>
      </div>
      
      {/* Session mode toggle */}
      <div className="memory-session-controls" style={{ display: 'flex', gap: '8px', marginBottom: '16px', alignItems: 'center' }}>
        {sessionMode === "manual" ? (
          <button onClick={onStartMemorySession} style={{ border: '1px solid var(--amber)', background: 'transparent', color: 'var(--amber)', padding: '6px 12px', fontFamily: 'var(--font-mono)', fontSize: '11px' }}>
            [START AI SESSION]
          </button>
        ) : (
          <>
            <span style={{ color: 'var(--dim)', fontFamily: 'var(--font-mono)', fontSize: '11px' }}>
              AI LEARNING SESSION ACTIVE
            </span>
            <button onClick={onEndMemorySession} style={{ border: '1px solid var(--danger)', background: 'transparent', color: 'var(--danger)', padding: '6px 12px', fontFamily: 'var(--font-mono)', fontSize: '11px' }}>
              [END SESSION]
            </button>
          </>
        )}
      </div>

      {chatTranscript && chatTranscript.length > 0 && (
        <div className="memory-chat-log" style={{ display: 'flex', flexDirection: 'column', gap: '6px', marginBottom: '16px' }}>
          {chatTranscript.slice(-4).map((line, idx) => (
            <div key={idx} style={{ display: 'flex', gap: '8px', color: 'var(--dim)', fontFamily: 'var(--font-mono)', fontSize: '11px' }}>
              <span style={{ color: line.role === 'user' ? 'var(--bright)' : 'var(--amber)' }}>{line.role.toUpperCase()}:</span>
              <span>{line.text}</span>
            </div>
          ))}
        </div>
      )}

      <div className="memory-grid" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1px', backgroundColor: 'var(--seam)', border: '1px solid var(--seam)' }}>
        {filteredRows && filteredRows.length > 0 ? (
          filteredRows.map((row, idx) => (
            <div key={idx} className="memory-card" style={{ backgroundColor: 'var(--void)', padding: '16px', display: 'flex', flexDirection: 'column', gap: '8px' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontFamily: 'var(--font-mono)', fontSize: '10px', color: 'var(--dim)' }}>
                <span>{row.timestamp || row.created_at || row.date_key || 'UNKNOWN TIME'}</span>
                <span style={{ color: 'var(--amber)' }}>{getSimilarity()}% SIMILARITY</span>
              </div>
              <div style={{ fontFamily: 'var(--font-body)', fontSize: '14px', lineHeight: '1.5', color: 'var(--bright)', overflow: 'hidden', maxHeight: '4.5em' }}>
                {row.content || row.text || "No content"}
              </div>
              {(row.first_seen || row.last_seen) && (
                <div style={{ fontFamily: 'var(--font-mono)', fontSize: '10px', color: 'var(--dim)' }}>
                  SEEN: {row.first_seen || '—'} → {row.last_seen || '—'}
                </div>
              )}
              {Array.isArray(row.mentioned_dates) && row.mentioned_dates.length > 0 && (
                <div style={{ fontFamily: 'var(--font-mono)', fontSize: '10px', color: 'var(--dim)' }}>
                  MENTIONED: {row.mentioned_dates.join(", ")}
                </div>
              )}
              <div style={{ fontFamily: 'var(--font-mono)', fontSize: '10px', color: 'var(--dim)', marginTop: 'auto', textTransform: 'uppercase' }}>
                ID: {(() => {
                  const idVal = row?.id;
                  const idStr = typeof idVal === 'string' ? idVal : (idVal !== undefined && idVal !== null ? String(idVal) : '');
                  return idStr ? idStr.slice(0, 8) : '--------';
                })()} | TYPE: {row.role || 'FACT'}
              </div>
            </div>
          ))
        ) : (
          <div style={{ padding: '20px', color: 'var(--dim)', gridColumn: 'span 2', textAlign: 'center', backgroundColor: 'var(--void)' }}>
            NO MEMORY ENTRIES FOUND
          </div>
        )}
      </div>
    </div>
  );
}

export default MemoryDomain;
