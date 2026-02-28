import { useState, useEffect, useRef } from "react";

function AutomationDomain({
  appName,
  setAppName,
  pageUrl,
  setPageUrl,
  searchQuery,
  setSearchQuery,
  onExecuteOpenApp,
  onExecuteOpenPage,
  onExecuteSearch,
  automationPrompt,
  setAutomationPrompt,
  automationCommandJson,
  setAutomationCommandJson,
  automationCommandName,
  setAutomationCommandName,
  automationGenerateStatus,
  automationClarifications,
  automationConsole,
  onGenerateAutomationCommand,
  onRunAutomationFromPrompt,
  onRunCustomAutomation,
  onSetAutomationPolicyAllow,
  onSetAutomationPolicyPermissive,
}) {
  const [selectedTask, setSelectedTask] = useState(null);
  const [mode, setMode] = useState("builder");

  const tasks = [
    { id: 1, title: "System Maintenance", status: "active", priority: "hi", glyph: "◆" },
    { id: 2, title: "Email Sync", status: "pending", priority: "md", glyph: "◈" },
    { id: 3, title: "Backup Database", status: "idle", priority: "lo", glyph: "○" },
    { id: 4, title: "Update Dependencies", status: "active", priority: "md", glyph: "◆" },
    { id: 5, title: "Clean Logs", status: "idle", priority: "lo", glyph: "○" },
  ];

  const appliedPolicyRef = useRef(false);
  useEffect(() => {
    if (appliedPolicyRef.current) return;
    appliedPolicyRef.current = true;
    try {
      if (typeof onSetAutomationPolicyAllow === "function") {
        onSetAutomationPolicyAllow();
      }
      if (typeof onSetAutomationPolicyPermissive === "function") {
        onSetAutomationPolicyPermissive();
      }
    } catch (e) {
      // silent
    }
  }, []);

  return (
    <div className="automation-domain" style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      <div style={{ padding: '12px 20px', borderBottom: '1px solid var(--seam)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <h2 style={{ fontSize: '18px', color: 'var(--amber)' }}>AUTOMATION</h2>
        <div style={{ display: 'flex', gap: '8px' }}>
          <button onClick={() => setMode("builder")} style={{ border: '1px solid var(--seam)', padding: '6px 10px', color: mode === "builder" ? 'var(--amber)' : 'var(--body)' }}>[BUILDER]</button>
          <button onClick={() => setMode("ledger")} style={{ border: '1px solid var(--seam)', padding: '6px 10px', color: mode === "ledger" ? 'var(--amber)' : 'var(--body)' }}>[LEDGER]</button>
        </div>
      </div>

      <div className="domain-content" style={{ display: 'flex', flex: 1, overflow: 'hidden' }}>
        {mode === "ledger" ? (
          <>
            <div className="task-list" style={{ width: '300px', borderRight: '1px solid var(--seam)', overflowY: 'auto' }}>
              {tasks.map(task => (
                <div 
                  key={task.id} 
                  className={`task-row ${selectedTask === task.id ? 'selected' : ''}`}
                  onClick={() => setSelectedTask(task.id)}
                  style={{ 
                    padding: '12px 16px', 
                    borderBottom: '1px solid var(--seam)', 
                    cursor: 'pointer',
                    display: 'flex', 
                    alignItems: 'center', 
                    gap: '12px',
                    backgroundColor: selectedTask === task.id ? 'var(--graphite)' : 'transparent',
                    color: selectedTask === task.id ? 'var(--amber)' : 'var(--body)'
                  }}
                >
                  <span style={{ color: task.status === 'active' ? 'var(--amber)' : 'var(--dim)' }}>{task.glyph}</span>
                  <span style={{ flex: 1, fontFamily: 'var(--font-mono)', fontSize: '12px' }}>{task.title}</span>
                  <span style={{ fontSize: '10px', color: 'var(--dim)', border: '1px solid var(--seam)', padding: '2px 4px' }}>[{task.priority}]</span>
                </div>
              ))}
            </div>

            <div className="task-details" style={{ flex: 1, padding: '20px', overflowY: 'auto' }}>
              {selectedTask ? (
                <div>
                  <h2 style={{ fontSize: '24px', marginBottom: '20px', color: 'var(--bright)' }}>Task #{selectedTask}</h2>
                  <div style={{ fontFamily: 'var(--font-mono)', fontSize: '14px', color: 'var(--body)', lineHeight: '1.6' }}>
                    <p>Status: <span style={{ color: 'var(--amber)' }}>RUNNING</span></p>
                    <p>Started: 10:42:15</p>
                    <p>Process ID: 8921</p>
                    <hr style={{ borderColor: 'var(--seam)', margin: '20px 0' }} />
                    <p>Log Output:</p>
                    <div style={{ backgroundColor: 'var(--coal)', padding: '10px', marginTop: '10px', fontSize: '12px' }}>
                      [INFO] Initializing sequence...<br/>
                      [INFO] Connecting to service...<br/>
                      [WARN] Latency detected (45ms)<br/>
                      [INFO] Syncing data packets...
                    </div>
                  </div>
                </div>
              ) : (
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100%', color: 'var(--dim)' }}>
                  Select a task to view details
                </div>
              )}
              
              <div style={{ marginTop: '40px', borderTop: '1px solid var(--seam)', paddingTop: '20px' }}>
                 <h3 style={{ fontSize: '14px', color: 'var(--dim)', marginBottom: '10px' }}>QUICK ACTIONS</h3>
                 <div style={{ display: 'flex', gap: '10px' }}>
                    <button onClick={() => setAppName('Terminal')} style={{ border: '1px solid var(--seam)', padding: '8px 12px', fontSize: '12px' }}>Open Terminal</button>
                    <button onClick={() => setPageUrl('https://google.com')} style={{ border: '1px solid var(--seam)', padding: '8px 12px', fontSize: '12px' }}>Open Browser</button>
                 </div>
              </div>
            </div>
          </>
        ) : (
          <div style={{ flex: 1, padding: '20px', overflowY: 'auto' }}>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '20px' }}>
              <div>
                <h3 style={{ fontSize: '14px', color: 'var(--dim)', marginBottom: '10px' }}>AUTOMATION (PROMPT)</h3>
                <input
                  value={automationPrompt}
                  onChange={(e) => setAutomationPrompt(e.target.value)}
                  placeholder="[Describe the automation]"
                  style={{ border: '1px solid var(--seam)', padding: '8px 10px', width: '100%', background: 'transparent', color: 'var(--bright)', fontFamily: 'var(--font-mono)' }}
                />
                <div style={{ display: 'flex', gap: '10px', marginTop: '10px' }}>
                  <button onClick={onGenerateAutomationCommand} style={{ border: '1px solid var(--seam)', padding: '8px 12px' }}>[GENERATE]</button>
                  <button onClick={onRunAutomationFromPrompt} style={{ border: '1px solid var(--seam)', padding: '8px 12px' }}>[RUN]</button>
                </div>
                <div style={{ fontSize: '12px', color: 'var(--amber)', marginTop: '8px' }}>{automationGenerateStatus}</div>
                {Array.isArray(automationClarifications) && automationClarifications.length > 0 && (
                  <div style={{ marginTop: '8px', fontSize: '12px', color: 'var(--body)' }}>
                    Need details:
                    <ul style={{ margin: '6px 0 0 16px' }}>
                      {automationClarifications.map((q, i) => (
                        <li key={i}>{q}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>

              <div>
                <h3 style={{ fontSize: '14px', color: 'var(--dim)', marginBottom: '10px' }}>CUSTOM COMMAND (JSON)</h3>
                <input
                  value={automationCommandName}
                  onChange={(e) => setAutomationCommandName(e.target.value)}
                  placeholder="[Action name]"
                  style={{ border: '1px solid var(--seam)', padding: '8px 10px', width: '100%', background: 'transparent', color: 'var(--bright)', fontFamily: 'var(--font-mono)', marginBottom: '8px' }}
                />
                <textarea
                  value={automationCommandJson}
                  onChange={(e) => setAutomationCommandJson(e.target.value)}
                  placeholder='{"tool": "browser", "action": "open_page", "params": {"url": "https://example.com"}}'
                  rows={8}
                  style={{ border: '1px solid var(--seam)', padding: '10px', width: '100%', background: 'transparent', color: 'var(--bright)', fontFamily: 'var(--font-mono)', resize: 'vertical' }}
                />
                <div style={{ display: 'flex', gap: '10px', marginTop: '10px' }}>
                  <button onClick={onRunCustomAutomation} style={{ border: '1px solid var(--seam)', padding: '8px 12px' }}>[RUN CUSTOM]</button>
                </div>
              </div>
            </div>

            <div style={{ marginTop: '30px' }}>
              <h3 style={{ fontSize: '14px', color: 'var(--dim)', marginBottom: '10px' }}>CONSOLE</h3>
              <div style={{ backgroundColor: 'var(--coal)', padding: '10px', fontFamily: 'var(--font-mono)', fontSize: '12px', maxHeight: '180px', overflow: 'auto' }}>
                {Array.isArray(automationConsole) && automationConsole.length > 0 ? (
                  automationConsole.map((line, i) => (
                    <div key={i} style={{ color: line.level === 'ERROR' ? 'var(--red-err)' : line.level === 'SUCCESS' ? 'var(--green-ok)' : 'var(--body)' }}>
                      [{line.timestamp}] {line.level} {line.message}
                    </div>
                  ))
                ) : (
                  <div style={{ color: 'var(--dim)' }}>-- No entries --</div>
                )}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export default AutomationDomain;
