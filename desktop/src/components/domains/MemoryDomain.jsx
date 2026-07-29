import { useMemo, useState } from "react";

function MemoryDomain({
  memoryRows,
  memorySearch,
  setMemorySearch,
  onRefreshMemory,
  onReinforceMemory,
  onWeakenMemory,
  onMarkOutdated,
  onReflectMemory,
  memoryInsight,
  activeInsights,
  prediction,
  userState, // New prop
  innerDialogue, // New prop
  memoryIntensity, // New prop
  setMemoryIntensity, // New prop
  onGetActiveInsights,
  onGeneratePrediction,
  onUpdateUserState, // New prop
  onGetInnerDialogue, // New prop
  onApplyMemoryDecay, // New prop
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
  const [stateDraft, setStateDraft] = useState({ mentally: "", emotionally: "", physically: "" });

  const filteredRows = useMemo(() => {
    const q = String(memorySearch || "").trim().toLowerCase();
    if (!q) return memoryRows || [];
    return (memoryRows || []).filter((row) => {
      const text = String(row?.content || row?.text || "").toLowerCase();
      const role = String(row?.role || "").toLowerCase();
      const category = String(row?.categories?.[0] || "").toLowerCase();
      const kind = String(row?.memory_kind || "").toLowerCase();
      return text.includes(q) || role.includes(q) || category.includes(q) || kind.includes(q);
    });
  }, [memoryRows, memorySearch]);

  const groupedRows = useMemo(() => {
    const groups = {
      trait: [],
      belief: [],
      pattern: [],
      moment: [],
    };
    filteredRows.forEach(row => {
      const kind = row.memory_kind || 'moment';
      if (groups[kind]) groups[kind].push(row);
      else groups.moment.push(row);
    });
    return groups;
  }, [filteredRows]);

  const getConfidenceStyle = (confidence) => {
    const conf = parseFloat(confidence) || 0.5;
    if (conf >= 0.9) return { border: '1px solid var(--amber)', boxShadow: '0 0 10px rgba(255, 191, 0, 0.3)' };
    if (conf <= 0.3) return { opacity: 0.6 };
    return {};
  };

  const laneLabels = {
    moment: "MOMENTS",
    trait: "TRAITS (Observed)",
    pattern: "PATTERNS",
    belief: "BELIEFS (Interpreted)"
  };

  return (
    <div className="memory-domain" style={{ padding: '20px', height: '100%', overflowY: 'auto' }}>
      <div className="memory-header" style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '20px', borderBottom: '1px solid var(--seam)', paddingBottom: '10px' }}>
        <div style={{ display: 'flex', gap: '16px', alignItems: 'center' }}>
          <h2 style={{ fontSize: '18px', color: 'var(--amber)' }}>MEMORY CORE</h2>
          <div style={{ display: 'flex', gap: '4px', background: 'var(--seam)', padding: '2px', borderRadius: '4px' }}>
            {['minimal', 'balanced', 'deep'].map(m => (
              <button 
                key={m}
                onClick={() => setMemoryIntensity(m)}
                style={{ 
                  background: memoryIntensity === m ? 'var(--amber)' : 'transparent',
                  color: memoryIntensity === m ? 'var(--void)' : 'var(--dim)',
                  border: 'none',
                  fontSize: '9px',
                  padding: '2px 6px',
                  borderRadius: '2px',
                  cursor: 'pointer',
                  fontFamily: 'var(--font-mono)'
                }}
              >
                {m.toUpperCase()}
              </button>
            ))}
          </div>
        </div>
        <div style={{ display: 'flex', gap: '12px', alignItems: 'center' }}>
          <button onClick={onGetInnerDialogue} style={{ border: '1px solid var(--amber)', color: 'var(--amber)', padding: '4px 12px', fontSize: '11px' }}>
            [INNER DIALOGUE]
          </button>
          <button onClick={onGetActiveInsights} style={{ border: '1px solid var(--amber)', color: 'var(--amber)', padding: '4px 12px', fontSize: '11px' }}>
            [ANALYZE]
          </button>
          <button onClick={onReflectMemory} style={{ border: '1px solid var(--amber)', color: 'var(--amber)', padding: '4px 12px', fontSize: '11px' }}>
            [REFLECT]
          </button>
          <button onClick={onApplyMemoryDecay} style={{ border: '1px solid var(--dim)', color: 'var(--dim)', padding: '4px 12px', fontSize: '11px' }}>
            [CLEANUP]
          </button>
          <input 
            value={memorySearch}
            onChange={(e) => setMemorySearch(e.target.value)}
            placeholder="[SEARCH]"
            style={{ background: 'transparent', border: 'none', color: 'var(--bright)', fontFamily: 'var(--font-mono)', textAlign: 'right' }}
          />
          <button onClick={onRefreshMemory} style={{ border: '1px solid var(--seam)', padding: '6px 8px' }}>[APPLY]</button>
        </div>
      </div>

      {/* State Awareness Layer */}
      <div className="state-awareness-layer" style={{ marginBottom: '24px', padding: '16px', border: '1px solid var(--seam)', backgroundColor: 'rgba(255, 255, 255, 0.02)', borderRadius: '4px' }}>
        <div style={{ color: 'var(--dim)', fontSize: '11px', marginBottom: '8px', fontFamily: 'var(--font-mono)', display: 'flex', justifyContent: 'space-between' }}>
          <span>🧬 CURRENT STATE</span>
          {userState && (
            <span style={{ opacity: 0.6 }}>LAST UPDATED: {new Date(userState.updated_at).toLocaleTimeString()}</span>
          )}
        </div>
        {userState && (
          <div style={{ display: 'flex', gap: '24px', marginBottom: '12px' }}>
            <div>
              <div style={{ color: 'var(--dim)', fontSize: '10px' }}>MENTALLY</div>
              <div style={{ color: 'var(--bright)', fontSize: '14px', textTransform: 'uppercase' }}>{userState.mentally}</div>
            </div>
            <div>
              <div style={{ color: 'var(--dim)', fontSize: '10px' }}>EMOTIONALLY</div>
              <div style={{ color: 'var(--bright)', fontSize: '14px', textTransform: 'uppercase' }}>{userState.emotionally}</div>
            </div>
            <div>
              <div style={{ color: 'var(--dim)', fontSize: '10px' }}>PHYSICALLY</div>
              <div style={{ color: 'var(--bright)', fontSize: '14px', textTransform: 'uppercase' }}>{userState.physically}</div>
            </div>
          </div>
        )}
        <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
          {['mentally', 'emotionally', 'physically'].map((field) => (
            <input
              key={field}
              value={stateDraft[field]}
              onChange={(e) => setStateDraft((prev) => ({ ...prev, [field]: e.target.value }))}
              placeholder={field.toUpperCase()}
              style={{ background: 'transparent', border: '1px solid var(--seam)', color: 'var(--bright)', fontFamily: 'var(--font-mono)', fontSize: '11px', padding: '4px 6px', width: '110px' }}
            />
          ))}
          <button
            onClick={() => {
              onUpdateUserState(stateDraft);
              setStateDraft({ mentally: "", emotionally: "", physically: "" });
            }}
            disabled={!stateDraft.mentally && !stateDraft.emotionally && !stateDraft.physically}
            style={{ border: '1px solid var(--amber)', color: 'var(--amber)', padding: '4px 10px', fontSize: '11px', background: 'transparent' }}
          >
            [UPDATE STATE]
          </button>
        </div>
      </div>

      {/* Inner Dialogue Layer */}
      {innerDialogue && (
        <div className="inner-dialogue-layer" style={{ marginBottom: '24px', padding: '20px', border: '1px solid var(--amber)', background: 'rgba(255, 191, 0, 0.03)', borderRadius: '4px', fontStyle: 'italic' }}>
          <div style={{ color: 'var(--amber)', fontSize: '11px', marginBottom: '12px', fontFamily: 'var(--font-mono)', fontStyle: 'normal' }}>🧠 INNER DIALOGUE</div>
          <div style={{ color: 'var(--bright)', fontSize: '14px', lineHeight: '1.6', whiteSpace: 'pre-wrap' }}>{innerDialogue}</div>
        </div>
      )}

      {/* Active Insight Layer */}
      {activeInsights?.emerging_insight && memoryIntensity !== 'minimal' && (
        <div className="active-insight-layer" style={{ marginBottom: '24px', padding: '16px', border: '1px solid var(--amber)', background: 'linear-gradient(45deg, rgba(255, 191, 0, 0.1), transparent)', borderRadius: '4px', animation: 'pulse 2s infinite' }}>
          <div style={{ color: 'var(--amber)', fontSize: '11px', marginBottom: '8px', fontFamily: 'var(--font-mono)', display: 'flex', justifyContent: 'space-between' }}>
            <span>🔥 ACTIVE INSIGHT</span>
            <span style={{ opacity: 0.6 }}>EMERGENT PATTERN DETECTED</span>
          </div>
          <div style={{ color: 'var(--bright)', fontSize: '14px', fontWeight: 'bold' }}>{activeInsights.emerging_insight}</div>
          
          {activeInsights.conflicts?.length > 0 && (
            <div style={{ marginTop: '12px', padding: '12px', borderLeft: '2px solid var(--danger)', backgroundColor: 'rgba(255, 0, 0, 0.05)' }}>
              <div style={{ color: 'var(--danger)', fontSize: '10px', fontFamily: 'var(--font-mono)', marginBottom: '8px' }}>⚠️ TENSION DETECTED</div>
              {activeInsights.conflicts.map((conflict, i) => (
                <div key={i}>
                  <div style={{ fontSize: '12px', color: 'var(--bright)' }}>{conflict.message}</div>
                  <div style={{ display: 'flex', gap: '8px', marginTop: '12px' }}>
                    <button style={{ background: 'var(--danger)', color: 'white', border: 'none', padding: '4px 12px', fontSize: '10px', borderRadius: '2px', cursor: 'pointer' }}>
                      RESOLVE: I NEED STRUCTURE
                    </button>
                    <button style={{ background: 'transparent', border: '1px solid var(--dim)', color: 'var(--dim)', padding: '4px 12px', fontSize: '10px', borderRadius: '2px', cursor: 'pointer' }}>
                      I'M OVERWHELMED
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Prediction Layer */}
      {prediction && memoryIntensity === 'deep' && (
        <div className="prediction-layer" style={{ marginBottom: '24px', padding: '16px', border: '1px solid var(--cyan)', backgroundColor: 'rgba(0, 255, 255, 0.05)', borderRadius: '4px' }}>
          <div style={{ color: 'var(--cyan)', fontSize: '11px', marginBottom: '8px', fontFamily: 'var(--font-mono)', display: 'flex', justifyContent: 'space-between' }}>
            <span>🧠 PREDICTION (PROBABILISTIC)</span>
            <button onClick={onGeneratePrediction} style={{ background: 'transparent', border: 'none', color: 'var(--cyan)', fontSize: '9px', cursor: 'pointer' }}>[REFRESH]</button>
          </div>
          <div style={{ color: 'var(--bright)', fontSize: '13px' }}>{prediction}</div>
          <div style={{ marginTop: '8px', height: '2px', background: 'var(--seam)', width: '100%' }}>
            <div style={{ height: '100%', background: 'var(--cyan)', width: '72%', opacity: 0.5 }}></div>
          </div>
          <div style={{ color: 'var(--cyan)', fontSize: '9px', marginTop: '4px', textAlign: 'right', opacity: 0.6 }}>72% CONFIDENCE</div>
        </div>
      )}

      {memoryInsight && (
        <div className="memory-insight" style={{ marginBottom: '24px', padding: '16px', border: '1px solid var(--amber)', backgroundColor: 'rgba(255, 191, 0, 0.05)', borderRadius: '4px' }}>
          <div style={{ color: 'var(--amber)', fontSize: '11px', marginBottom: '8px', fontFamily: 'var(--font-mono)' }}>[AI REFLECTION]</div>
          <div style={{ color: 'var(--bright)', fontSize: '13px', lineHeight: '1.6', whiteSpace: 'pre-wrap' }}>{memoryInsight}</div>
        </div>
      )}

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

      <div className="memory-lanes" style={{ display: 'flex', flexDirection: 'column', gap: '32px' }}>
        {Object.entries(groupedRows).map(([kind, rows]) => (
          <div key={kind} className={`lane-${kind}`}>
            <h3 style={{ fontSize: '12px', color: 'var(--amber)', fontFamily: 'var(--font-mono)', marginBottom: '12px', borderBottom: '1px solid var(--seam)', paddingBottom: '4px' }}>
              {laneLabels[kind] || kind.toUpperCase()} ({rows.length})
            </h3>
            <div className="memory-grid" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1px', backgroundColor: 'var(--seam)', border: '1px solid var(--seam)' }}>
              {rows.length > 0 ? (
                rows.map((row, idx) => (
                  <div 
                    key={row.id || idx} 
                    className="memory-card" 
                    style={{ 
                      backgroundColor: 'var(--void)', 
                      padding: '16px', 
                      display: 'flex', 
                      flexDirection: 'column', 
                      gap: '8px',
                      ...getConfidenceStyle(row.confidence)
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontFamily: 'var(--font-mono)', fontSize: '10px', color: 'var(--dim)' }}>
                      <span>{row.timestamp || row.created_at || 'UNKNOWN TIME'}</span>
                      <span style={{ color: 'var(--amber)' }}>{Math.round((row.confidence || 0) * 100)}% CONFIDENCE</span>
                    </div>
                    
                    <div style={{ display: 'flex', gap: '8px', fontSize: '9px', fontFamily: 'var(--font-mono)', color: 'var(--dim)' }}>
                      <span>USED: {row.usage_count || 0}x</span>
                      <span style={{ color: (row.importance || 0) > 7 ? 'var(--amber)' : 'var(--dim)' }}>INFLUENCE: {(row.importance || 0) > 7 ? 'HIGH' : (row.importance || 0) > 3 ? 'MEDIUM' : 'LOW'}</span>
                    </div>
                    
                    <div style={{ fontFamily: 'var(--font-body)', fontSize: '14px', lineHeight: '1.5', color: row.is_outdated ? 'var(--dim)' : 'var(--bright)', overflow: 'hidden', display: 'flex', alignItems: 'center', gap: '8px' }}>
                      <span style={{ flex: 1 }}>{row.content || row.text || "No content"}</span>
                      {row.is_outdated && (
                        <span style={{ 
                          backgroundColor: 'var(--danger)', 
                          color: 'white', 
                          fontSize: '9px', 
                          padding: '2px 6px', 
                          borderRadius: '2px',
                          fontWeight: 'bold',
                          flexShrink: 0
                        }}>
                          OUTDATED
                        </span>
                      )}
                    </div>

                    {row.explanation && (
                      <div style={{ fontFamily: 'var(--font-mono)', fontSize: '10px', color: 'var(--amber)', opacity: 0.8 }}>
                        WHY: {row.explanation}
                      </div>
                    )}

                    {(row.first_seen || row.last_seen) && (
                      <div style={{ fontFamily: 'var(--font-mono)', fontSize: '10px', color: 'var(--dim)' }}>
                        EVOLUTION: {row.first_seen ? new Date(row.first_seen).toLocaleDateString() : '—'} → {row.last_seen ? new Date(row.last_seen).toLocaleDateString() : '—'}
                      </div>
                    )}

                    <div style={{ display: 'flex', gap: '8px', marginTop: 'auto', paddingTop: '8px' }}>
                      <button 
                        onClick={() => onReinforceMemory(row.id)} 
                        title="Reinforce this memory"
                        style={{ background: 'transparent', border: '1px solid var(--seam)', color: 'var(--dim)', fontSize: '9px', padding: '2px 6px', cursor: 'pointer' }}
                      >
                        👍 REINFORCE
                      </button>
                      <button 
                        onClick={() => onWeakenMemory(row.id)} 
                        title="Weaken this memory"
                        style={{ background: 'transparent', border: '1px solid var(--seam)', color: 'var(--dim)', fontSize: '9px', padding: '2px 6px', cursor: 'pointer' }}
                      >
                        👎 WEAKEN
                      </button>
                      <button 
                        onClick={() => onMarkOutdated(row.id)} 
                        title="Mark as outdated"
                        style={{ background: 'transparent', border: '1px solid var(--seam)', color: 'var(--dim)', fontSize: '9px', padding: '2px 6px', cursor: 'pointer' }}
                      >
                        ⌛ OUTDATED
                      </button>
                    </div>

                    <div style={{ fontFamily: 'var(--font-mono)', fontSize: '10px', color: 'var(--dim)', marginTop: '4px', textTransform: 'uppercase' }}>
                      ID: {String(row.id || '').slice(0, 8)} | CAT: {row.categories?.[0] || 'GENERAL'}
                    </div>
                  </div>
                ))
              ) : (
                <div style={{ padding: '20px', color: 'var(--dim)', gridColumn: 'span 2', textAlign: 'center', backgroundColor: 'var(--void)' }}>
                  NO {laneLabels[kind] || kind.toUpperCase()} YET
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export default MemoryDomain;
