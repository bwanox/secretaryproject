import React from "react";
import { DOMAIN_ORDER } from "../../constants/ui.js";

const DOMAIN_ICONS = {
  overview: "◎",
  assistant: "◈",
  automation: "⬡",
  event_bus: "≋",
  persona: "◬",
  memory: "⌬",
  procedures: "⚙",
  logs: "⊞",
  voice: "◉",
};

const NavSpine = ({ activeDomain, onSelect, domainEntries = DOMAIN_ORDER }) => {
  const domains = (Array.isArray(domainEntries) ? domainEntries : DOMAIN_ORDER).map(([id, label]) => ({
    id: String(id || "").trim(),
    label: String(label || id || "").trim() || "Domain",
    icon: DOMAIN_ICONS[String(id || "").trim()] || "•",
  }));

  return (
    <div className="nav-spine">
      {domains.map((d) => (
        <button
          key={d.id}
          className={`nav-item ${activeDomain === d.id ? "active" : ""}`}
          onClick={() => onSelect(d.id)}
          title={d.label}
          aria-label={d.id}
        >
          {d.icon}
        </button>
      ))}
    </div>
  );
};

export default NavSpine;
