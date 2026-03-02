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
