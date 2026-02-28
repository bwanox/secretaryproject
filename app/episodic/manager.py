from typing import Any, Dict, List, Optional, Tuple
from datetime import datetime
from sqlalchemy.orm import Session
from app.database import get_sync_session
from app.database import EpisodicEpisode

def create_episode(
    user_key: str,
    entries: List[Dict[str, Any]],
    summary: Optional[str] = None,
    category: Optional[str] = None,
    event_type: Optional[str] = None,
) -> Dict[str, Any]:
    session = get_sync_session()
    try:
        episode = EpisodicEpisode(
            user_key=str(user_key or "default"),
            category=(category or None),
            event_type=(event_type or None),
            summary=(summary or None),
            entries=entries or [],
        )
        session.add(episode)
        session.commit()
        return {
            "id": int(episode.id or 0),
            "created_at": episode.created_at.isoformat() if episode.created_at else "",
            "user_key": episode.user_key,
            "category": episode.category,
            "event_type": episode.event_type,
            "summary": episode.summary or "",
            "entries": list(episode.entries or []),
        }
    finally:
        session.close()

def list_episodes(
    user_key: str,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    category: Optional[str] = None,
    event_type: Optional[str] = None,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    clean_limit = max(1, min(int(limit), 1000))
    session = get_sync_session()
    try:
        q = session.query(EpisodicEpisode).filter(EpisodicEpisode.user_key == str(user_key or "default"))
        if start is not None:
            q = q.filter(EpisodicEpisode.created_at >= start)
        if end is not None:
            q = q.filter(EpisodicEpisode.created_at <= end)
        if category:
            q = q.filter(EpisodicEpisode.category == category)
        if event_type:
            q = q.filter(EpisodicEpisode.event_type == event_type)
        rows = q.order_by(EpisodicEpisode.created_at.desc()).limit(clean_limit).all()
        return [
            {
                "id": int(row.id or 0),
                "created_at": row.created_at.isoformat() if row.created_at else "",
                "user_key": row.user_key,
                "category": row.category,
                "event_type": row.event_type,
                "summary": row.summary or "",
                "entries": list(row.entries or []),
            }
            for row in rows
        ]
    finally:
        session.close()

def summarize_entries(entries: List[Dict[str, Any]]) -> str:
    parts: List[str] = []
    for e in entries:
        ts = e.get("timestamp")
        desc = e.get("description") or e.get("text") or ""
        if ts and desc:
            parts.append(f"[{ts}] {desc}")
        elif desc:
            parts.append(str(desc))
    joined = " ".join(parts).strip()
    return joined[:2000]
