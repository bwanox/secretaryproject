import React, { useState, useEffect } from 'react';

const VoiceDomain = () => {
  const [isRecording, setIsRecording] = useState(false);
  const [spectrum, setSpectrum] = useState(Array(32).fill(0));

  useEffect(() => {
    let interval;
    if (isRecording) {
      interval = setInterval(() => {
        setSpectrum(Array.from({ length: 32 }, () => Math.random() * 100));
      }, 100);
    } else {
      setSpectrum(Array(32).fill(0));
    }
    return () => clearInterval(interval);
  }, [isRecording]);

  return (
    <div className="voice-domain" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', height: '100%', color: 'var(--amber)', fontFamily: 'var(--font-mono)' }}>
      <div style={{ fontSize: '64px', opacity: isRecording ? 1 : 0.3, transition: 'opacity 0.2s' }}>◉</div>
      
      <div className="vu-meter" style={{ display: 'flex', gap: '2px', height: '64px', marginTop: '40px', alignItems: 'flex-end' }}>
        {spectrum.map((val, i) => (
          <div key={i} style={{ 
            width: '6px', 
            height: `${Math.max(4, val)}%`, 
            backgroundColor: 'var(--amber)',
            opacity: 0.8,
            transition: 'height 0.1s ease-out'
          }}></div>
        ))}
      </div>

      <div className="voice-controls" style={{ marginTop: '60px', display: 'flex', gap: '20px', fontSize: '16px' }}>
        <button 
          onClick={() => setIsRecording(true)} 
          style={{ color: isRecording ? 'var(--body)' : 'var(--amber)' }}
        >
          [START]
        </button>
        <button 
          onClick={() => setIsRecording(false)} 
          style={{ color: !isRecording ? 'var(--body)' : 'var(--amber)' }}
        >
          [STOP]
        </button>
      </div>
    </div>
  );
};

export default VoiceDomain;
