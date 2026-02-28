import React from 'react';

const NavSpine = ({ activeDomain, onSelect }) => {
  const domains = [
    { id: 'assistant', icon: '◈' }, // MIND
    { id: 'automation', icon: '⬡' }, // TASKS
    { id: 'memory', icon: '⌬' }, // MEMORY
    { id: 'logs', icon: '⊞' }, // LOGS
    { id: 'voice', icon: '◉' }, // VOICE
  ];

  return (
    <div className="nav-spine">
      {domains.map((d) => (
        <button
          key={d.id}
          className={`nav-item ${activeDomain === d.id ? 'active' : ''}`}
          onClick={() => onSelect(d.id)}
          title={d.id.toUpperCase()}
          aria-label={d.id}
        >
          {d.icon}
        </button>
      ))}
    </div>
  );
};

export default NavSpine;
