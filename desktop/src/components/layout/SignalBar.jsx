import React, { useState, useEffect } from 'react';

const SignalBar = ({ onOpenSettings, domains }) => {
  const [time, setTime] = useState(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));
  const voice = domains?.assistant?.voice || {};
  const voiceRunning = Boolean(voice.running);
  const onStartVoice = voice.onStart || (() => {});
  const onStopVoice = voice.onStop || (() => {});

  useEffect(() => {
    const timer = setInterval(() => {
      setTime(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));
    }, 1000);
    return () => clearInterval(timer);
  }, []);
  
  return (
    <div className="signal-bar">
      <div className="signal-left">
        <div className="status-dot"></div>
        <span>SECRETARY / ONLINE</span>
      </div>
      <div className="signal-center">
        <div className="pill-badge active" style={{ color: 'var(--green-ok)', borderColor: 'var(--green-ok)' }}>OLLAMA <span>◆</span></div>
        <div className="pill-badge" style={{ color: 'var(--amber)', borderColor: 'var(--amber)' }}>POSTGRES <span>◆</span></div>
        <div className="pill-badge" style={{ color: 'var(--red-err)', borderColor: 'var(--red-err)' }}>QDRANT <span>◆</span></div>
      </div>
      <div className="signal-right">
        <span>{time}</span>
        <button
          className={voiceRunning ? 'icon-btn active' : 'icon-btn'}
          onClick={() => (voiceRunning ? onStopVoice() : onStartVoice({ openMic: true }))}
          title={voiceRunning ? 'Stop microphone' : 'Start microphone'}
          aria-label={voiceRunning ? 'Stop microphone listening' : 'Start microphone listening'}
          style={{ marginLeft: '8px' }}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true" style={{ width: '18px', height: '18px' }}>
            <path
              d="M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3Zm5 9a1 1 0 1 0-2 0 3 3 0 1 1-6 0 1 1 0 1 0-2 0 5 5 0 0 0 4 4.9V20H9a1 1 0 1 0 0 2h6a1 1 0 1 0 0-2h-2v-3.1A5 5 0 0 0 17 12Z"
              fill="currentColor"
            />
          </svg>
        </button>
        <button className="settings-glyph" onClick={onOpenSettings} style={{ fontSize: '14px' }}>⚙</button>
      </div>
    </div>
  );
};

export default SignalBar;
