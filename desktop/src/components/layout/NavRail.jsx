const ICONS = {
  overview: (
    <path d="M4 5h16a1 1 0 0 1 1 1v4H3V6a1 1 0 0 1 1-1Zm-1 9h18v4a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-4Zm6-4h6v4H9v-4Z" />
  ),
  assistant: (
    <path d="M4 6a3 3 0 0 1 3-3h10a3 3 0 0 1 3 3v7a3 3 0 0 1-3 3H10l-4 3v-3H7a3 3 0 0 1-3-3V6Z" />
  ),
  automation: (
    <path d="M13 2 3 14h7l-1 8 10-12h-7l1-8Z" />
  ),
  event_bus: (
    <path d="M6 5a2 2 0 1 1 0 4 2 2 0 0 1 0-4Zm12 0a2 2 0 1 1 0 4 2 2 0 0 1 0-4ZM6 15a2 2 0 1 1 0 4 2 2 0 0 1 0-4Zm12 0a2 2 0 1 1 0 4 2 2 0 0 1 0-4Zm-8-8h4v10h-4V7Z" />
  ),
  persona: (
    <path d="M12 3a4 4 0 1 1 0 8 4 4 0 0 1 0-8Zm-6 16a6 6 0 0 1 12 0v2H6v-2Z" />
  ),
  memory: (
    <path d="M4 6c0-2 4-3 8-3s8 1 8 3-4 3-8 3-8-1-8-3Zm0 6c0 2 4 3 8 3s8-1 8-3m-16 6c0 2 4 3 8 3s8-1 8-3" />
  ),
  logs: (
    <path d="M4 5h16v4H4V5Zm0 6h16v8H4v-8Zm3 2h6v2H7v-2Z" />
  ),
  settings: (
    <path d="M12 8.8a3.2 3.2 0 1 0 0 6.4 3.2 3.2 0 0 0 0-6.4Zm9 3.2c0-.5-.04-1-.12-1.48l-2.31-.6a6.9 6.9 0 0 0-.78-1.34l1.26-2.02a8.3 8.3 0 0 0-2.1-2.1l-2.02 1.26c-.42-.32-.87-.59-1.34-.78l-.6-2.31A10.7 10.7 0 0 0 12 3c-.5 0-1 .04-1.48.12l-.6 2.31c-.47.19-.92.46-1.34.78L6.56 4.95a8.3 8.3 0 0 0-2.1 2.1l1.26 2.02c-.32.42-.59.87-.78 1.34l-2.31.6A10.7 10.7 0 0 0 3 12c0 .5.04 1 .12 1.48l2.31.6c.19.47.46.92.78 1.34l-1.26 2.02a8.3 8.3 0 0 0 2.1 2.1l2.02-1.26c.42.32.87.59 1.34.78l.6 2.31c.48.08.98.12 1.48.12.5 0 1-.04 1.48-.12l.6-2.31c.47-.19.92-.46 1.34-.78l2.02 1.26a8.3 8.3 0 0 0 2.1-2.1l-1.26-2.02c.32-.42.59-.87.78-1.34l2.31-.6c.08-.48.12-.98.12-1.48Z" />
  ),
};

function NavRail({ entries, activeDomain, onChange, onOpenSettings, avatarLabel = "U" }) {
  const initials =
    typeof avatarLabel === "string" && avatarLabel.trim().length > 0
      ? avatarLabel
          .trim()
          .split(/\s+/)
          .slice(0, 2)
          .map((s) => s[0].toUpperCase())
          .join("")
      : "U";
  return (
    <nav className="nav-rail">
      <div className="nav-rail-main">
        {entries.map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={activeDomain === key ? "nav-btn active" : "nav-btn"}
            onClick={() => onChange(key)}
            aria-label={label}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              {ICONS[key]}
            </svg>
          </button>
        ))}
      </div>
      <div className="nav-rail-bottom">
        <button type="button" className="nav-btn" onClick={onOpenSettings} aria-label="Settings">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            {ICONS.settings}
          </svg>
        </button>
        <div className="avatar-pill mono" aria-hidden="true">{initials}</div>
      </div>
    </nav>
  );
}

export default NavRail;
