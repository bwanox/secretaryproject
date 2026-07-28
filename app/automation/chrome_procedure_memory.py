"""
Procedure memory for Chrome browsing tasks specifically -- Phase 2 of the
record-once/replay-forever idea already shipped for desktop automation in
procedure_memory.py.

Desktop automation's ProcedureMemory stores TaskAgent's own ReAct-loop
actions and replays them directly via TaskAgent's action executor. Chrome
browsing tasks don't fit that shape: the whole goal is delegated in one
call to browser-use's Agent, which decides every navigate/click/extract
step itself. What TaskAgent ever sees is one opaque chrome.browser_agent
action -- there's nothing granular for its own procedure memory to record.

This module stores browser-use's own AgentHistoryList (its native,
already-JSON-serializable step trace) instead, keyed by fuzzy goal match
using the same scoring formula procedure_memory.py already uses (imported
directly, not duplicated). Replay is handled by browser-use's own
Agent.rerun_history(), which re-locates each element via a cascading
hash/xpath/accessibility-name match rather than trusting the raw
per-page-load element index -- necessary because, unlike a desktop app,
a web page's DOM can differ between visits.

Deliberately kept separate from ProcedureMemory/TaskAgent: run_chrome_
browser_task() is the only integration point, and it still returns a
plain result string, so nothing outside chrome_agent_driver.py needs to
know this caching exists.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Any, Dict, Optional

from app.automation.procedure_memory import (
    RECALL_SIMILARITY_THRESHOLD,
    _cosine_dict,
    _embed_tokens,
    goal_hash,
    goal_similarity,
)

CHROME_PROCEDURE_DIR = os.path.join(
    os.path.expanduser("~"), ".secretary", "chrome_procedures"
)

_lock = threading.Lock()


def _index_path() -> str:
    return os.path.join(CHROME_PROCEDURE_DIR, "_index.json")


def _history_path(proc_id: str) -> str:
    return os.path.join(CHROME_PROCEDURE_DIR, f"{proc_id}.json")


def _load_index() -> Dict[str, Any]:
    path = _index_path()
    if os.path.exists(path):
        try:
            with open(path, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {"procedures": {}, "version": 1}


def _save_index(index: Dict[str, Any]) -> None:
    os.makedirs(CHROME_PROCEDURE_DIR, exist_ok=True)
    try:
        with open(_index_path(), "w") as f:
            json.dump(index, f, indent=2)
    except Exception:
        pass


def recall(goal: str) -> Optional[str]:
    """
    Find the best fuzzy-matching stored Chrome task above the shared
    similarity threshold. Returns the history file path, or None.
    """
    clean_goal = str(goal or "").strip()
    if not clean_goal:
        return None

    with _lock:
        index = _load_index()

    procedures = index.get("procedures", {})
    if not procedures:
        return None

    query_emb = _embed_tokens(clean_goal)
    best_path: Optional[str] = None
    best_sim = 0.0
    for proc_id, meta in procedures.items():
        stored_goal = str(meta.get("goal", ""))
        if not stored_goal:
            continue
        sim_text = goal_similarity(clean_goal, stored_goal)
        stored_emb = meta.get("embedding") or {}
        sim_emb = _cosine_dict(
            query_emb,
            {str(k): float(v) for k, v in (stored_emb.items() if isinstance(stored_emb, dict) else {})},
        )
        sim = 0.6 * sim_emb + 0.4 * sim_text
        if sim > best_sim:
            best_sim = sim
            best_path = _history_path(proc_id)

    if best_path is not None and best_sim >= RECALL_SIMILARITY_THRESHOLD and os.path.exists(best_path):
        return best_path
    return None


def store(goal: str, history: Any) -> Optional[str]:
    """
    Persist a successful browser-use AgentHistoryList for future replay.
    Caller is responsible for only calling this when history.is_successful()
    is true -- this function doesn't re-check that itself.
    """
    clean_goal = str(goal or "").strip()
    if not clean_goal:
        return None

    proc_id = goal_hash(clean_goal)
    os.makedirs(CHROME_PROCEDURE_DIR, exist_ok=True)
    try:
        history.save_to_file(_history_path(proc_id))
    except Exception:
        return None

    with _lock:
        index = _load_index()
        index.setdefault("procedures", {})[proc_id] = {
            "goal": clean_goal,
            "embedding": _embed_tokens(clean_goal),
        }
        _save_index(index)
    return proc_id


def list_procedures() -> list:
    with _lock:
        index = _load_index()
    out = []
    for proc_id, meta in index.get("procedures", {}).items():
        out.append({"id": proc_id, "goal": meta.get("goal", "")})
    return out


def delete_procedure(proc_id: str) -> bool:
    with _lock:
        index = _load_index()
        existed = proc_id in index.get("procedures", {})
        index.get("procedures", {}).pop(proc_id, None)
        _save_index(index)
    path = _history_path(proc_id)
    if os.path.exists(path):
        try:
            os.remove(path)
        except Exception:
            pass
    return existed
