import React, { useMemo } from 'react';

const Row = ({ label, children }) => (
  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '12px', padding: '8px 0' }}>
    <span style={{ color: 'var(--body)' }}>{label}</span>
    <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>{children}</div>
  </div>
);

const ToggleSquare = ({ value, onChange }) => (
  <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
    <button onClick={() => onChange(false)} style={{ border: '1px solid var(--seam)', padding: '4px 8px' }}>{value ? '□ OFF' : '■ OFF'}</button>
    <button onClick={() => onChange(true)} style={{ border: '1px solid var(--seam)', padding: '4px 8px' }}>{value ? '■ ON' : '□ ON'}</button>
  </div>
);

const SettingsDrawer = ({ isOpen, onClose, domains }) => {
  const assistant = domains.assistant;
  const persona = domains.persona;
  const voice = domains.assistant.voice;
  const automation = domains.automation || {};
  const eventBus = domains.eventBus || {};
  const routingEvents = Array.isArray(eventBus.eventMonitorLines) ? eventBus.eventMonitorLines : [];
  const routingEntries = Array.isArray(eventBus.eventMonitorEntries) ? eventBus.eventMonitorEntries : [];
  const automationConsole = Array.isArray(automation.automationConsole) ? automation.automationConsole : [];
  const lastConversation = Array.isArray(assistant.conversation) ? assistant.conversation.slice(-6) : [];
  const personaModes = Array.isArray(assistant.personaModes) && assistant.personaModes.length > 0
    ? assistant.personaModes
    : [{ id: "default", label: "Default", description: "Balanced assistant behavior." }];
  const activePersonaMode = String(assistant.personaMode || "default");

  const personaName = persona.personaUsername;
  const personaDirty = persona.personaDirty;
  const voiceKeySaved = voice.picovoiceKeySaved;

  const personaStatusColor = useMemo(() => {
    return persona.personaStatus === 'Failed' ? 'var(--red-err)' : persona.personaStatus === 'Loaded' || persona.personaStatus === 'Saved'
      ? 'var(--green-ok)'
      : 'var(--dim)';
  }, [persona.personaStatus]);

  return (
    <aside className={`settings-drawer ${isOpen ? 'open' : ''}`}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', borderBottom: '1px solid var(--seam)', paddingBottom: '10px', marginBottom: '20px' }}>
        <h2 style={{ fontSize: '18px', color: 'var(--amber)' }}>SETTINGS</h2>
        <button onClick={onClose} style={{ color: 'var(--dim)' }}>[CLOSE]</button>
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
        <div>
          <h3 style={{ fontSize: '12px', color: 'var(--dim)', marginBottom: '8px', textTransform: 'uppercase' }}>Routing & Execution Debug</h3>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px' }}>
            <div>
              <div style={{ fontSize: '11px', color: 'var(--dim)', marginBottom: '6px' }}>Recent Conversation</div>
              <div style={{ border: '1px solid var(--seam)', backgroundColor: 'var(--coal)', padding: '10px', maxHeight: '140px', overflowY: 'auto' }}>
                {lastConversation.length > 0 ? lastConversation.map((msg) => (
                  <div key={msg.id} style={{ marginBottom: '6px', fontFamily: 'var(--font-mono)', fontSize: '11px' }}>
                    <span style={{ color: 'var(--text-ghost)' }}>[{new Date(msg.timestamp).toLocaleTimeString([], { hour12: false })}]</span>{' '}
                    <span style={{ color: msg.role === 'user' ? 'var(--amber)' : 'var(--bright)' }}>{msg.role.toUpperCase()}:</span>{' '}
                    <span style={{ color: 'var(--body)' }}>{String(msg.text || '').slice(0, 240)}</span>
                  </div>
                )) : (
                  <div style={{ color: 'var(--dim)' }}>-- No messages --</div>
                )}
              </div>
              {(() => {
                const lastAssist = [...lastConversation].reverse().find((m) => m.role !== 'user' && m.routing);
                if (!lastAssist) return null;
                const r = lastAssist.routing || {};
                return (
                  <div style={{ marginTop: '10px', border: '1px solid var(--seam)', backgroundColor: 'var(--coal)', padding: '8px', fontFamily: 'var(--font-mono)', fontSize: '11px' }}>
                    <div style={{ color: 'var(--dim)', marginBottom: '6px' }}>Last Assistant Routing</div>
                    <div style={{ color: 'var(--body)' }}>
                      provider={r.provider} model={r.model} mode={r.mode} capability={r.capability}
                    </div>
                    <div style={{ color: 'var(--body)' }}>
                      router={JSON.stringify(r.router || {})} decision={JSON.stringify(r.decision || {})}
                    </div>
                  </div>
                );
              })()}
            </div>
            <div>
              <div style={{ fontSize: '11px', color: 'var(--dim)', marginBottom: '6px' }}>Automation Console</div>
              <div style={{ border: '1px solid var(--seam)', backgroundColor: 'var(--coal)', padding: '10px', maxHeight: '140px', overflowY: 'auto' }}>
                {automationConsole.length > 0 ? automationConsole.slice(-20).map((line, i) => (
                  <div key={i} style={{ color: line.level === 'ERROR' ? 'var(--red-err)' : line.level === 'SUCCESS' ? 'var(--green-ok)' : 'var(--body)', fontFamily: 'var(--font-mono)', fontSize: '11px' }}>
                    [{line.timestamp}] {line.level} {line.message}
                  </div>
                )) : (
                  <div style={{ color: 'var(--dim)' }}>-- No entries --</div>
                )}
              </div>
            </div>
          </div>
          <div style={{ marginTop: '12px' }}>
            <div style={{ fontSize: '11px', color: 'var(--dim)', marginBottom: '6px' }}>Routing & Agent Events</div>
            <div style={{ border: '1px solid var(--seam)', backgroundColor: 'var(--coal)', padding: '10px', maxHeight: '220px', overflowY: 'auto' }}>
              {routingEntries.length > 0 ? routingEntries.slice(-80).map((entry, idx) => {
                const t = entry?.type || "";
                const ts = entry?.timestamp || "-";
                const p = entry?.payload || {};
                const highlight = /task_agent_|capability_group_selected|cloud_plan/i.test(t);
                const color = highlight ? 'var(--amber)' : 'var(--body)';
                const small = { fontFamily: 'var(--font-mono)', fontSize: '11px' };
                if (t === 'task_agent_intent_classified') {
                  return (
                    <div key={idx} style={{ color, ...small }}>
                      [{ts}] intent={p.intent_type} group={p.capability_group} mode={p.planning_mode} needs_plan={String(p.requires_planning)}
                    </div>
                  );
                }
                if (t === 'capability_group_selected') {
                  return (
                    <div key={idx} style={{ color, ...small }}>
                      [{ts}] group_selected={p.group} goal={p.goal} iter={p.iteration}
                    </div>
                  );
                }
                if (t === 'task_agent_cloud_plan_attempt') {
                  const stats = p.token_stats || {};
                  return (
                    <div key={idx} style={{ color, ...small }}>
                      [{ts}] cloud_attempt mode={p.planning_mode} group={p.capability_group} can_use_cloud={String(p.can_use_cloud)} tokens={stats.current_usage}/{stats.daily_limit}
                    </div>
                  );
                }
                if (t === 'task_agent_cloud_plan_generated') {
                  const stats = p.token_stats || {};
                  return (
                    <div key={idx} style={{ color, ...small }}>
                      [{ts}] cloud_plan steps={p.steps_count} mode={p.planning_mode} group={p.capability_group} provider={p.cloud_provider} tokens={stats.current_usage}/{stats.daily_limit} placeholders={p.placeholder_count} sensitive_filtered={String(p.sensitive_filtered)}
                    </div>
                  );
                }
                if (t === 'task_agent_local_plan_generated') {
                  return (
                    <div key={idx} style={{ color, ...small }}>
                      [{ts}] local_plan steps={p.steps_count} mode={p.planning_mode} group={p.capability_group}
                    </div>
                  );
                }
                if (t === 'task_agent_step') {
                  return (
                    <div key={idx} style={{ color, ...small }}>
                      [{ts}] step iter={p.iteration} action={p.action} params={JSON.stringify(p.params || {})}
                    </div>
                  );
                }
                if (t === 'LLM_REPLIED') {
                  return (
                    <div key={idx} style={{ color, ...small }}>
                      [{ts}] llm_replied provider={p.provider} model={p.model} text_len={(p.text || '').length}
                    </div>
                  );
                }
                return (
                  <div key={idx} style={{ color, ...small }}>
                    [{ts}] {t} {JSON.stringify(p)}
                  </div>
                );
              }) : (
                <div style={{ color: 'var(--dim)' }}>-- No events --</div>
              )}
            </div>
          </div>
        </div>

        <div>
          <h3 style={{ fontSize: '12px', color: 'var(--dim)', marginBottom: '8px', textTransform: 'uppercase' }}>System</h3>
          <Row label="Use Persona">
            <ToggleSquare value={assistant.usePersona} onChange={(next) => assistant.onToggleUsePersona(next)} />
          </Row>
          <Row label="Conversation Mode">
            <select
              value={activePersonaMode}
              onChange={(event) => assistant.onSetPersonaMode(event.target.value)}
              style={{
                border: '1px solid var(--seam)',
                padding: '6px 8px',
                background: 'var(--coal)',
                color: 'var(--bright)',
                fontFamily: 'var(--font-mono)',
                minWidth: '170px',
              }}
            >
              {personaModes.map((mode) => (
                <option key={mode.id} value={mode.id}>
                  {mode.label}
                </option>
              ))}
            </select>
          </Row>
          <div style={{ fontSize: '10px', color: 'var(--dim)' }}>
            {(personaModes.find((mode) => mode.id === activePersonaMode)?.description || "").toString()}
          </div>
          <Row label="Preferred Browser">
            <select
              value={String(assistant.preferredBrowser || "auto")}
              onChange={(event) => assistant.onSetPreferredBrowser(event.target.value)}
              style={{
                border: '1px solid var(--seam)',
                padding: '6px 8px',
                background: 'var(--coal)',
                color: 'var(--bright)',
                fontFamily: 'var(--font-mono)',
                minWidth: '170px',
              }}
            >
              <option value="auto">Auto</option>
              <option value="safari">Safari</option>
              <option value="chrome">Chrome</option>
            </select>
          </Row>
          <div style={{ fontSize: '10px', color: 'var(--dim)' }}>
            Used for browser automation when a request doesn't name a specific browser. "Auto" prefers Safari if installed.
          </div>
          <Row label="Chrome LLM Provider">
            <select
              value={String(assistant.chromeLlmProvider || "gemini")}
              onChange={(event) => assistant.onSetChromeLlmProvider(event.target.value)}
              style={{
                border: '1px solid var(--seam)',
                padding: '6px 8px',
                background: 'var(--coal)',
                color: 'var(--bright)',
                fontFamily: 'var(--font-mono)',
                minWidth: '170px',
              }}
            >
              <option value="gemini">Gemini (free)</option>
              <option value="openai">OpenAI</option>
              <option value="ollama">Local (Qwen2.5-VL)</option>
            </select>
          </Row>
          <div style={{ fontSize: '10px', color: 'var(--dim)' }}>
            Which LLM drives the Chrome automation agent (browser-use). Gemini uses your free-tier API key at no cost.
          </div>
          <Row label="Routing Debug">
            <ToggleSquare value={assistant.routingDebug} onChange={(next) => assistant.onToggleRoutingDebug(next)} />
          </Row>
          <div style={{ fontSize: '10px', color: 'var(--dim)' }}>
            Verbose routing/capability-selection detail in assistant responses.
          </div>
        </div>

        <div style={{ borderTop: '1px solid var(--seam)', paddingTop: '16px' }}>
          <h3 style={{ fontSize: '12px', color: 'var(--dim)', marginBottom: '8px', textTransform: 'uppercase' }}>Persona</h3>
          <Row label="Username">
            <input
              value={personaName}
              onChange={(e) => persona.setPersonaUsername(e.target.value)}
              style={{ border: '1px solid var(--seam)', padding: '6px 8px', background: 'transparent', color: 'var(--bright)', fontFamily: 'var(--font-mono)' }}
            />
            <button onClick={persona.onLoadPersona} style={{ border: '1px solid var(--seam)', padding: '6px 8px' }}>[LOAD]</button>
            <button onClick={persona.onSavePersona} style={{ border: '1px solid var(--seam)', padding: '6px 8px', color: personaDirty ? 'var(--amber)' : 'var(--dim)' }}>[SAVE]</button>
            <button onClick={persona.onResetPersona} style={{ border: '1px solid var(--seam)', padding: '6px 8px' }}>[RESET]</button>
          </Row>
          <div style={{ fontSize: '10px', color: personaStatusColor, marginTop: '4px', textTransform: 'uppercase' }}>{persona.personaStatus}</div>
          <div style={{ marginTop: '12px', display: 'flex', flexDirection: 'column', gap: '12px' }}>
            {Object.entries(persona.traitGroups || {}).map(([groupName, traits]) => (
              <div key={groupName}>
                <div style={{ fontSize: '11px', color: 'var(--dim)', marginBottom: '6px', textTransform: 'uppercase' }}>{groupName}</div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                  {traits.map((traitKey) => {
                    const v = Number(persona.traitValues?.[traitKey] ?? 0.5);
                    const dec = Math.max(0, Math.min(1, Math.round((v - 0.1) * 100) / 100));
                    const inc = Math.max(0, Math.min(1, Math.round((v + 0.1) * 100) / 100));
                    return (
                      <div key={traitKey} style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
                        <span style={{ width: '180px', fontFamily: 'var(--font-mono)', color: 'var(--body)', textTransform: 'uppercase' }}>{traitKey}</span>
                        <span style={{ width: '60px', textAlign: 'right', fontFamily: 'var(--font-mono)', color: 'var(--amber)' }}>{v.toFixed(2)}</span>
                        <button onClick={() => persona.onTraitChange(traitKey, dec)} style={{ border: '1px solid var(--seam)', padding: '4px 8px' }}>[-]</button>
                        <button onClick={() => persona.onTraitChange(traitKey, inc)} style={{ border: '1px solid var(--seam)', padding: '4px 8px' }}>[+]</button>
                      </div>
                    );
                  })}
                </div>
              </div>
            ))}
            <div style={{ display: 'flex', gap: '10px', alignItems: 'center', marginTop: '8px' }}>
              <button onClick={persona.onPreviewPersona} style={{ border: '1px solid var(--seam)', padding: '6px 8px' }}>[PREVIEW]</button>
            </div>
            <div style={{ border: '1px solid var(--seam)', backgroundColor: 'var(--coal)', padding: '10px', color: 'var(--bright)', fontFamily: 'var(--font-mono)', fontSize: '11px', maxHeight: '120px', overflow: 'auto' }}>
              {persona.personaPreview}
            </div>
          </div>
        </div>

        <div style={{ borderTop: '1px solid var(--seam)', paddingTop: '16px' }}>
          <h3 style={{ fontSize: '12px', color: 'var(--dim)', marginBottom: '8px', textTransform: 'uppercase' }}>Access Keys</h3>
          <Row label="Picovoice Key">
            <input
              type={voice.showKey ? 'text' : 'password'}
              value={voice.picovoiceKey}
              onChange={(e) => voice.setPicovoiceKey(e.target.value)}
              placeholder="[ENTER KEY]"
              style={{ border: '1px solid var(--seam)', padding: '6px 8px', background: 'transparent', color: 'var(--bright)', fontFamily: 'var(--font-mono)', width: '180px' }}
            />
            <button onClick={() => voice.setShowKey(!voice.showKey)} style={{ border: '1px solid var(--seam)', padding: '6px 8px' }}>[{voice.showKey ? 'HIDE' : 'SHOW'}]</button>
            <button onClick={voice.onSavePicovoiceKey} style={{ border: '1px solid var(--seam)', padding: '6px 8px', color: voiceKeySaved ? 'var(--green-ok)' : 'var(--amber)' }}>[SAVE]</button>
            <button onClick={voice.onClearSavedPicovoiceKey} style={{ border: '1px solid var(--seam)', padding: '6px 8px', color: 'var(--red-err)' }}>[CLEAR]</button>
          </Row>
        </div>

        <div style={{ borderTop: '1px solid var(--seam)', paddingTop: '16px' }}>
          <h3 style={{ fontSize: '12px', color: 'var(--dim)', marginBottom: '8px', textTransform: 'uppercase' }}>Voice</h3>
          <Row label="Live Chat">
            <ToggleSquare value={voice.autoSend && voice.speakReply} onChange={(next) => domains.assistant.onToggleLiveVoiceChat(next)} />
          </Row>
          <Row label="Background">
            <ToggleSquare value={voice.backgroundEnabled} onChange={(next) => voice.onToggleBackground(next)} />
          </Row>
        </div>
      </div>
    </aside>
  );
};

export default SettingsDrawer;
