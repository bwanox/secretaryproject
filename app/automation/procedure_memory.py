"""
Phase 4: Procedure Learning & Memory
Phase 5: Generalization — Recall, Adapt, Replay

Stores successful multi-step procedures extracted by the TaskAgent so
that similar future tasks can be completed faster and more reliably.

Architecture:
    ┌────────────────────────────────────────────────────┐
    │               ProcedureMemory                      │
    │  ┌──────────┐  ┌──────────┐  ┌───────────────┐    │
    │  │  store()  │  │ recall() │  │ generalize()  │    │
    │  │          │  │          │  │ + replay()     │    │
    │  └──────────┘  └──────────┘  └───────────────┘    │
    │        ↓              ↓              ↓             │
    │  ┌─────────────────────────────────────────────┐   │
    │  │          JSON file storage                  │   │
    │  │  ~/.secretary/procedures/                   │   │
    │  │     <hash>.json per procedure               │   │
    │  │     _index.json  (goal→hash lookup)         │   │
    │  └─────────────────────────────────────────────┘   │
    └────────────────────────────────────────────────────┘

Storage format (each procedure file):
    {
      "id": "<hash>",
      "goal": "play mind over matter playlist on spotify",
      "goal_template": "play {query} playlist on {app}",
      "tags": ["music", "spotify", "playlist"],
      "steps": [
        {"action": "open_app", "params": {"application": "Spotify"}, ...},
        {"action": "wait_for_app", "params": {"app": "Spotify"}, ...},
        ...
      ],
      "success_count": 3,
      "fail_count": 0,
      "created_at": "2026-03-01T12:00:00",
      "last_used_at": "2026-03-03T09:30:00",
      "avg_duration_ms": 8500.0,
    }

Phase 5 — Generalization:
    When a new task comes in, we:
    1. Search for similar procedures by goal text (fuzzy matching)
    2. If found, extract the "template" (goal with specific values replaced
       by placeholders) and the "bindings" (placeholder → value)
    3. Adapt the stored procedure with new bindings
    4. Replay the adapted procedure step-by-step, verifying each step
    5. If replay fails at any step, fall back to the full agent loop

    This means: "play chill vibes playlist on spotify" can reuse the
    procedure learned from "play mind over matter playlist on spotify"
    by substituting the query parameter.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DEFAULT_PROCEDURE_DIR = os.path.join(
    os.path.expanduser("~"), ".secretary", "procedures"
)
PROCEDURE_DIR = os.getenv("SECRETARY_PROCEDURE_DIR", DEFAULT_PROCEDURE_DIR)

# Minimum similarity score (0-1) to consider a stored procedure a match
RECALL_SIMILARITY_THRESHOLD = float(
    os.getenv("SECRETARY_RECALL_THRESHOLD", "0.55")
)
# Maximum number of procedures to keep (oldest/least-used pruned)
MAX_STORED_PROCEDURES = int(os.getenv("SECRETARY_MAX_PROCEDURES", "200"))


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

@dataclass
class ProcedureStep:
    """A single step in a stored procedure."""
    action: str = ""
    params: Dict[str, Any] = field(default_factory=dict)
    result_hint: str = ""            # expected result substring
    wait_after: Optional[str] = None  # e.g. "wait_for_app:Spotify"
    optional: bool = False            # step can be skipped if it fails

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"action": self.action, "params": self.params}
        if self.result_hint:
            d["result_hint"] = self.result_hint
        if self.wait_after:
            d["wait_after"] = self.wait_after
        if self.optional:
            d["optional"] = True
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ProcedureStep":
        return cls(
            action=str(data.get("action", "")),
            params=dict(data.get("params") or {}),
            result_hint=str(data.get("result_hint", "")),
            wait_after=data.get("wait_after"),
            optional=bool(data.get("optional", False)),
        )


@dataclass
class Procedure:
    """A complete stored procedure."""
    id: str = ""
    goal: str = ""
    goal_template: str = ""           # e.g. "play {query} on {app}"
    tags: List[str] = field(default_factory=list)
    steps: List[ProcedureStep] = field(default_factory=list)
    success_count: int = 0
    fail_count: int = 0
    created_at: str = ""
    last_used_at: str = ""
    avg_duration_ms: float = 0.0

    @property
    def reliability(self) -> float:
        """Success rate as 0.0-1.0."""
        total = self.success_count + self.fail_count
        if total == 0:
            return 0.5  # unknown
        return self.success_count / total

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "goal": self.goal,
            "goal_template": self.goal_template,
            "tags": self.tags,
            "steps": [s.to_dict() for s in self.steps],
            "success_count": self.success_count,
            "fail_count": self.fail_count,
            "created_at": self.created_at,
            "last_used_at": self.last_used_at,
            "avg_duration_ms": self.avg_duration_ms,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Procedure":
        return cls(
            id=str(data.get("id", "")),
            goal=str(data.get("goal", "")),
            goal_template=str(data.get("goal_template", "")),
            tags=list(data.get("tags") or []),
            steps=[ProcedureStep.from_dict(s) for s in (data.get("steps") or [])],
            success_count=int(data.get("success_count", 0)),
            fail_count=int(data.get("fail_count", 0)),
            created_at=str(data.get("created_at", "")),
            last_used_at=str(data.get("last_used_at", "")),
            avg_duration_ms=float(data.get("avg_duration_ms", 0)),
        )


@dataclass
class RecallResult:
    """Result of a procedure recall / search."""
    procedure: Optional[Procedure] = None
    similarity: float = 0.0
    bindings: Dict[str, str] = field(default_factory=dict)
    source: str = ""  # "exact", "fuzzy", "template"

    @property
    def found(self) -> bool:
        return self.procedure is not None and self.similarity >= RECALL_SIMILARITY_THRESHOLD


@dataclass
class ReplayResult:
    """Result of replaying an adapted procedure."""
    success: bool = False
    steps_completed: int = 0
    steps_total: int = 0
    failed_at_step: int = -1
    message: str = ""
    duration_ms: float = 0.0
    procedure_id: str = ""


# ---------------------------------------------------------------------------
# Goal Normalization & Hashing
# ---------------------------------------------------------------------------

_STOPWORDS = frozenset([
    "the", "a", "an", "my", "on", "in", "at", "to", "for", "of",
    "and", "then", "please", "can", "you", "could", "would", "i",
    "want", "need", "like", "me",
])


def normalize_goal(goal: str) -> str:
    """Normalize a goal string for comparison.
    
    Lowercases, removes stopwords and punctuation, collapses whitespace.
    """
    text = goal.lower().strip()
    text = re.sub(r"[^\w\s]", " ", text)
    words = [w for w in text.split() if w and w not in _STOPWORDS]
    return " ".join(words)


def goal_hash(goal: str) -> str:
    """Produce a short stable hash for a normalized goal."""
    norm = normalize_goal(goal)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Template Extraction (Phase 5 — Generalization)
# ---------------------------------------------------------------------------

# Common app names and content-type keywords that become template slots
_APP_NAMES = [
    "spotify", "chrome", "safari", "firefox", "slack", "zoom",
    "vscode", "code", "finder", "terminal", "iterm", "messages",
    "mail", "notes", "reminders", "music", "photos", "calendar",
    "maps", "facetime", "teams", "discord",
]

_CONTENT_KEYWORDS = [
    "playlist", "album", "song", "track", "video", "channel",
    "folder", "file", "document", "page", "tab", "window",
    "setting", "option", "preference",
]


def extract_template(goal: str) -> Tuple[str, Dict[str, str]]:
    """
    Extract a goal template by replacing specific values with placeholders.

    Returns (template_string, bindings_dict).

    Example:
        "play mind over matter playlist on spotify"
        → ("play {query} playlist on {app}", {"query": "mind over matter", "app": "spotify"})
    """
    lower = goal.lower().strip()
    bindings: Dict[str, str] = {}

    # 1) Detect app name
    template = lower
    for app in _APP_NAMES:
        # Match app name at word boundaries
        pattern = rf"\b{re.escape(app)}\b"
        if re.search(pattern, template):
            bindings["app"] = app
            template = re.sub(pattern, "{app}", template, count=1)
            break

    # 2) Detect quoted strings
    quoted = re.findall(r'"([^"]+)"', template)
    for i, q in enumerate(quoted):
        key = f"quoted_{i}" if i > 0 else "query"
        bindings[key] = q
        template = template.replace(f'"{q}"', f"{{{key}}}", 1)

    # 3) Detect content between action verb and content-type keyword
    #    e.g. "play <CONTENT> playlist on {app}"
    for kw in _CONTENT_KEYWORDS:
        match = re.search(
            rf"(play|start|open|find|search|go to)\s+(.+?)\s+{re.escape(kw)}\b",
            template,
        )
        if match and "query" not in bindings:
            content = match.group(2).strip()
            # Don't templatize if it's already a placeholder
            if not content.startswith("{"):
                bindings["query"] = content
                template = template.replace(content, "{query}", 1)
            break

    # 4) Detect URLs
    url_match = re.search(r"(https?://\S+)", template)
    if url_match:
        bindings["url"] = url_match.group(1)
        template = template.replace(bindings["url"], "{url}", 1)

    # 5) Detect file paths
    path_match = re.search(r"(/[\w/.~-]+)", template)
    if path_match:
        bindings["path"] = path_match.group(1)
        template = template.replace(bindings["path"], "{path}", 1)

    return template, bindings


def apply_template(template: str, bindings: Dict[str, str]) -> str:
    """Apply bindings to a template to produce a concrete goal."""
    result = template
    for key, value in bindings.items():
        result = result.replace(f"{{{key}}}", value)
    return result


def adapt_procedure(
    procedure: Procedure,
    old_bindings: Dict[str, str],
    new_bindings: Dict[str, str],
) -> Procedure:
    """
    Create a copy of a procedure with parameter values substituted.

    Walks through each step's params and replaces old binding values
    with new ones.  This is how "play X on spotify" becomes
    "play Y on spotify" without re-exploring.
    """
    adapted = Procedure(
        id=procedure.id,
        goal=apply_template(procedure.goal_template, new_bindings),
        goal_template=procedure.goal_template,
        tags=list(procedure.tags),
        steps=[],
        success_count=procedure.success_count,
        fail_count=procedure.fail_count,
        created_at=procedure.created_at,
        last_used_at=datetime.utcnow().isoformat(),
        avg_duration_ms=procedure.avg_duration_ms,
    )

    for step in procedure.steps:
        new_params = dict(step.params)
        for param_key, param_val in new_params.items():
            if isinstance(param_val, str):
                for bind_key, old_val in old_bindings.items():
                    if old_val and old_val in param_val.lower():
                        new_val = new_bindings.get(bind_key, old_val)
                        # Case-preserving replacement
                        new_params[param_key] = re.sub(
                            re.escape(old_val), new_val, param_val,
                            flags=re.IGNORECASE, count=1,
                        )
        adapted_step = ProcedureStep(
            action=step.action,
            params=new_params,
            result_hint=step.result_hint,
            wait_after=step.wait_after,
            optional=step.optional,
        )
        adapted.steps.append(adapted_step)

    return adapted


# ---------------------------------------------------------------------------
# Similarity scoring
# ---------------------------------------------------------------------------

def goal_similarity(a: str, b: str) -> float:
    """
    Compute similarity between two goals.
    Uses a combination of normalized token overlap and sequence matching.
    """
    na = normalize_goal(a)
    nb = normalize_goal(b)
    if not na or not nb:
        return 0.0

    # Sequence-based similarity
    seq_sim = SequenceMatcher(None, na, nb).ratio()

    # Token-based Jaccard similarity
    tokens_a = set(na.split())
    tokens_b = set(nb.split())
    if tokens_a or tokens_b:
        jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b)
    else:
        jaccard = 0.0

    # Template similarity: compare templates
    tmpl_a, _ = extract_template(a)
    tmpl_b, _ = extract_template(b)
    tmpl_sim = SequenceMatcher(None, tmpl_a, tmpl_b).ratio()

    # Weighted combination
    return 0.35 * seq_sim + 0.30 * jaccard + 0.35 * tmpl_sim


def extract_tags(goal: str) -> List[str]:
    """Extract semantic tags from a goal for indexing."""
    lower = goal.lower()
    tags: List[str] = []

    # App tags
    for app in _APP_NAMES:
        if app in lower:
            tags.append(app)

    # Content type tags
    for kw in _CONTENT_KEYWORDS:
        if kw in lower:
            tags.append(kw)

    # Action verb tags
    action_verbs = [
        "play", "open", "close", "search", "find", "navigate",
        "create", "delete", "send", "download", "upload", "type",
        "click", "select", "enable", "disable", "set", "change",
    ]
    for verb in action_verbs:
        if re.search(rf"\b{verb}\b", lower):
            tags.append(verb)

    return sorted(set(tags))

def _embed_tokens(text: str) -> Dict[str, float]:
    norm = normalize_goal(text)
    toks = [t for t in norm.split() if t]
    if not toks:
        return {}
    counts: Dict[str, float] = {}
    for t in toks:
        counts[t] = counts.get(t, 0.0) + 1.0
    n = float(len(toks))
    for k in list(counts.keys()):
        counts[k] = counts[k] / n
    return counts

def _cosine_dict(a: Dict[str, float], b: Dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    inter = set(a.keys()) & set(b.keys())
    num = sum(a[k] * b[k] for k in inter)
    da = sum(v * v for v in a.values())
    db = sum(v * v for v in b.values())
    if da <= 0.0 or db <= 0.0:
        return 0.0
    return num / ((da ** 0.5) * (db ** 0.5))


# ---------------------------------------------------------------------------
# ProcedureMemory — Storage & Retrieval
# ---------------------------------------------------------------------------

class ProcedureMemory:
    """
    Persistent storage for learned automation procedures.

    Procedures are stored as individual JSON files in a directory,
    with an index file for fast lookup.  No external DB dependency.

    Usage:
        pm = ProcedureMemory()
        pm.store(goal, steps, duration_ms)
        recall = pm.recall("play chill vibes on spotify")
        if recall.found:
            adapted = adapt_procedure(recall.procedure, ...)
    """

    def __init__(self, storage_dir: Optional[str] = None) -> None:
        self._dir = Path(storage_dir or PROCEDURE_DIR)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._index_path = self._dir / "_index.json"
        self._index: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------------
    # Index management
    # ------------------------------------------------------------------

    def _load_index(self) -> Dict[str, Any]:
        """Load or initialize the procedure index."""
        if self._index is not None:
            return self._index
        if self._index_path.exists():
            try:
                with open(self._index_path, "r") as f:
                    self._index = json.load(f)
            except Exception:
                self._index = {"procedures": {}, "version": 1}
        else:
            self._index = {"procedures": {}, "version": 1}
        return self._index

    def _save_index(self) -> None:
        """Persist the index to disk."""
        if self._index is None:
            return
        try:
            with open(self._index_path, "w") as f:
                json.dump(self._index, f, indent=2)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Store
    # ------------------------------------------------------------------

    def store(
        self,
        goal: str,
        steps: List[Dict[str, Any]],
        duration_ms: float = 0.0,
    ) -> Optional[str]:
        """
        Store a learned procedure.

        Args:
            goal: The original natural-language goal.
            steps: List of step dicts (from TaskAgent._extract_procedure).
            duration_ms: How long the procedure took to execute.

        Returns:
            The procedure ID, or None on failure.
        """
        if not goal or not steps:
            return None

        proc_id = goal_hash(goal)
        template, bindings = extract_template(goal)
        tags = extract_tags(goal)

        # Convert raw step dicts to ProcedureStep objects
        proc_steps: List[ProcedureStep] = []
        for raw_step in steps:
            ps = ProcedureStep(
                action=str(raw_step.get("action", "")),
                params=dict(raw_step.get("params") or {}),
                result_hint=str(raw_step.get("result_hint", "")),
            )
            # Auto-detect wait_after hints
            if ps.action == "open_app":
                app = ps.params.get("application", "")
                if app:
                    ps.wait_after = f"wait_for_app:{app}"
            elif ps.action in ("click_text", "click_icon"):
                ps.wait_after = "wait_for_change"

            proc_steps.append(ps)

        now = datetime.utcnow().isoformat()

        # Check if procedure already exists (update stats)
        existing = self._load_procedure(proc_id)
        if existing is not None:
            existing.success_count += 1
            existing.last_used_at = now
            # Rolling average duration
            if existing.avg_duration_ms > 0:
                existing.avg_duration_ms = (
                    existing.avg_duration_ms * 0.7 + duration_ms * 0.3
                )
            else:
                existing.avg_duration_ms = duration_ms
            # Update steps if the new ones are shorter (more efficient)
            if len(proc_steps) < len(existing.steps) or len(existing.steps) == 0:
                existing.steps = proc_steps
            self._save_procedure(existing)
            return proc_id

        proc = Procedure(
            id=proc_id,
            goal=goal.lower().strip(),
            goal_template=template,
            tags=tags,
            steps=proc_steps,
            success_count=1,
            fail_count=0,
            created_at=now,
            last_used_at=now,
            avg_duration_ms=duration_ms,
        )
        self._save_procedure(proc)

        # Update index
        index = self._load_index()
        embedding = _embed_tokens(proc.goal)
        index["procedures"][proc_id] = {
            "goal": proc.goal,
            "template": template,
            "tags": tags,
            "reliability": proc.reliability,
            "embedding": embedding,
        }
        self._prune_index(index)
        self._save_index()

        return proc_id

    def record_failure(self, proc_id: str) -> None:
        """Record that a procedure replay failed."""
        proc = self._load_procedure(proc_id)
        if proc:
            proc.fail_count += 1
            proc.last_used_at = datetime.utcnow().isoformat()
            self._save_procedure(proc)
            # Update index reliability
            index = self._load_index()
            if proc_id in index.get("procedures", {}):
                index["procedures"][proc_id]["reliability"] = proc.reliability
                self._save_index()

    def record_episode(self, goal: str, steps_count: int, duration_ms: float, success: bool) -> float:
        index = self._load_index()
        episodes = index.setdefault("episodes", [])
        reward = (1.0 if success else 0.0) + max(0.0, 1.0 / (1.0 + (duration_ms / 10000.0))) + max(0.0, 1.0 / (1.0 + float(max(steps_count, 1))))
        episodes.append({
            "ts": datetime.utcnow().isoformat(),
            "goal": normalize_goal(goal),
            "raw_goal": goal,
            "steps": int(steps_count),
            "duration_ms": float(duration_ms),
            "success": bool(success),
            "reward": float(reward),
        })
        if len(episodes) > 300:
            del episodes[: len(episodes) - 300]
        self._save_index()
        return reward

    def get_performance_trend(self, recent_window: int = 20) -> Dict[str, Any]:
        """
        Summarize the rolling episode log recorded by record_episode() into
        a trend a caller can act on or display, instead of leaving it as a
        write-only log nothing ever reads back.
        """
        index = self._load_index()
        episodes = list(index.get("episodes", []))
        total = len(episodes)
        if total == 0:
            return {
                "total_episodes": 0,
                "overall_success_rate": None,
                "avg_reward": None,
                "recent_success_rate": None,
                "recent_avg_reward": None,
                "trend": "no_data",
                "recent_episodes": [],
            }

        overall_success_rate = sum(1 for e in episodes if e.get("success")) / total
        overall_avg_reward = sum(float(e.get("reward", 0.0)) for e in episodes) / total

        window = episodes[-max(1, recent_window):]
        recent_success_rate = sum(1 for e in window if e.get("success")) / len(window)
        recent_avg_reward = sum(float(e.get("reward", 0.0)) for e in window) / len(window)

        if total < recent_window * 2:
            trend = "not_enough_data"
        elif recent_avg_reward > overall_avg_reward * 1.05:
            trend = "improving"
        elif recent_avg_reward < overall_avg_reward * 0.95:
            trend = "declining"
        else:
            trend = "stable"

        return {
            "total_episodes": total,
            "overall_success_rate": overall_success_rate,
            "avg_reward": overall_avg_reward,
            "recent_success_rate": recent_success_rate,
            "recent_avg_reward": recent_avg_reward,
            "trend": trend,
            "recent_episodes": window[-10:],
        }

    # ------------------------------------------------------------------
    # Recall (Phase 4 — exact/fuzzy match)
    # ------------------------------------------------------------------

    def recall(self, goal: str) -> RecallResult:
        """
        Search for a stored procedure that matches the given goal.

        Returns a RecallResult with the best match (if any).
        """
        if not goal:
            return RecallResult()

        # 1) Try exact hash match
        proc_id = goal_hash(goal)
        exact = self._load_procedure(proc_id)
        if exact is not None and exact.reliability >= 0.3:
            _, bindings = extract_template(goal)
            return RecallResult(
                procedure=exact,
                similarity=1.0,
                bindings=bindings,
                source="exact",
            )

        # 2) Fuzzy match against all stored procedures
        index = self._load_index()
        best_match: Optional[RecallResult] = None
        best_sim = 0.0

        query_emb = _embed_tokens(goal)
        for pid, meta in index.get("procedures", {}).items():
            stored_goal = meta.get("goal", "")
            reliability = float(meta.get("reliability", 0.5))
            if reliability < 0.3:
                continue  # skip unreliable procedures

            sim_text = goal_similarity(goal, stored_goal)
            stored_emb = meta.get("embedding") or {}
            sim_emb = _cosine_dict(query_emb, {str(k): float(v) for k, v in (stored_emb.items() if isinstance(stored_emb, dict) else {})})
            sim = 0.6 * sim_emb + 0.4 * sim_text

            # Boost similarity if tags overlap
            stored_tags = set(meta.get("tags", []))
            new_tags = set(extract_tags(goal))
            if stored_tags and new_tags:
                tag_overlap = len(stored_tags & new_tags) / max(1, len(stored_tags | new_tags))
                sim = sim * 0.8 + tag_overlap * 0.2

            if sim > best_sim:
                best_sim = sim
                proc = self._load_procedure(pid)
                if proc is not None:
                    # Extract bindings for both goals
                    _, stored_bindings = extract_template(stored_goal)
                    _, new_bindings = extract_template(goal)
                    best_match = RecallResult(
                        procedure=proc,
                        similarity=sim,
                        bindings=new_bindings,
                        source="fuzzy" if sim >= 0.85 else "template",
                    )

        if best_match and best_sim >= RECALL_SIMILARITY_THRESHOLD:
            return best_match

        return RecallResult()

    # ------------------------------------------------------------------
    # Generalize + Replay (Phase 5)
    # ------------------------------------------------------------------

    def generalize_and_replay(
        self,
        goal: str,
        action_executor: Callable[[Dict[str, Any]], str],
        event_emitter: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ) -> Optional[ReplayResult]:
        """
        Try to recall a similar procedure, adapt it, and replay it.

        This is the main Phase 5 entry point.  Called before the full
        agent loop — if replay succeeds, we skip the expensive LLM-based
        observe-act cycle entirely.

        Args:
            goal: The user's natural language task.
            action_executor: Callable (dispatcher_command_dict) → result_str.
            event_emitter: Optional callable to report progress.

        Returns:
            ReplayResult if a procedure was found and replayed,
            None if no suitable procedure was found.
        """
        recall = self.recall(goal)
        if not recall.found or recall.procedure is None:
            return None

        proc = recall.procedure
        source = recall.source

        # If it's a template match (not exact), we need to adapt
        if source == "template":
            _, stored_bindings = extract_template(proc.goal)
            new_bindings = recall.bindings
            if stored_bindings and new_bindings:
                proc = adapt_procedure(proc, stored_bindings, new_bindings)

        if event_emitter:
            event_emitter("procedure_replay_started", {
                "goal": goal,
                "procedure_id": proc.id,
                "similarity": recall.similarity,
                "source": source,
                "steps_count": len(proc.steps),
            })

        # Replay each step
        return self._replay_procedure(proc, action_executor, event_emitter)

    def _replay_procedure(
        self,
        proc: Procedure,
        action_executor: Callable[[Dict[str, Any]], str],
        event_emitter: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ) -> ReplayResult:
        """Execute a procedure step-by-step with verification."""
        start = time.time()
        steps_completed = 0

        for i, step in enumerate(proc.steps):
            if event_emitter:
                event_emitter("procedure_replay_step", {
                    "procedure_id": proc.id,
                    "step_index": i + 1,
                    "step_total": len(proc.steps),
                    "action": step.action,
                    "params": step.params,
                })

            # Build dispatcher command
            cmd = self._step_to_dispatcher_command(step)
            if cmd is None:
                # Internal action (wait, etc)
                self._handle_internal_step(step)
                steps_completed += 1
                continue

            # Execute
            try:
                result = action_executor(cmd)
            except Exception as exc:
                result = f"Error: {exc}"

            # Check success
            result_str = str(result or "")
            is_ok = self._step_succeeded(result_str, step)

            if not is_ok and not step.optional:
                # Step failed — abort replay
                self.record_failure(proc.id)
                if event_emitter:
                    event_emitter("procedure_replay_failed", {
                        "procedure_id": proc.id,
                        "failed_at": i + 1,
                        "result": result_str[:200],
                    })
                return ReplayResult(
                    success=False,
                    steps_completed=steps_completed,
                    steps_total=len(proc.steps),
                    failed_at_step=i + 1,
                    message=f"Step {i+1} failed: {step.action} → {result_str[:100]}",
                    duration_ms=(time.time() - start) * 1000,
                    procedure_id=proc.id,
                )

            steps_completed += 1

            # Post-step wait
            if step.wait_after:
                self._execute_wait(step.wait_after)
            else:
                # Default small delay between steps
                time.sleep(0.5)

        # All steps completed
        elapsed = (time.time() - start) * 1000

        # Update stats
        proc.success_count += 1
        proc.last_used_at = datetime.utcnow().isoformat()
        if proc.avg_duration_ms > 0:
            proc.avg_duration_ms = proc.avg_duration_ms * 0.7 + elapsed * 0.3
        else:
            proc.avg_duration_ms = elapsed
        self._save_procedure(proc)
        # Refresh the index's cached reliability too -- record_failure()
        # does this on failure, but a successful replay previously only
        # updated the procedure's own file, leaving the index's copy (what
        # recall()'s fuzzy/template match path actually filters and ranks
        # by) frozen at whatever it was after the last store()/failure.
        # Without this, reliability could only ever decay, never recover
        # from a streak of successful replays.
        index = self._load_index()
        if proc.id in index.get("procedures", {}):
            index["procedures"][proc.id]["reliability"] = proc.reliability
            self._save_index()

        if event_emitter:
            event_emitter("procedure_replay_done", {
                "procedure_id": proc.id,
                "steps_completed": steps_completed,
                "duration_ms": elapsed,
            })

        return ReplayResult(
            success=True,
            steps_completed=steps_completed,
            steps_total=len(proc.steps),
            message=f"Replayed {steps_completed}-step procedure successfully",
            duration_ms=elapsed,
            procedure_id=proc.id,
        )

    # ------------------------------------------------------------------
    # List / inspect procedures
    # ------------------------------------------------------------------

    def list_procedures(self, limit: int = 50) -> List[Dict[str, Any]]:
        """List stored procedures (for UI / debugging)."""
        index = self._load_index()
        items = []
        for pid, meta in index.get("procedures", {}).items():
            proc = self._load_procedure(pid)
            if proc:
                items.append({
                    "id": pid,
                    "goal": proc.goal,
                    "template": proc.goal_template,
                    "steps": len(proc.steps),
                    "success_count": proc.success_count,
                    "fail_count": proc.fail_count,
                    "reliability": f"{proc.reliability:.0%}",
                    "last_used": proc.last_used_at,
                })
        # Sort by last_used descending
        items.sort(key=lambda x: x.get("last_used", ""), reverse=True)
        return items[:limit]

    def get_procedure(self, proc_id: str) -> Optional[Procedure]:
        """Get a specific procedure by ID."""
        return self._load_procedure(proc_id)

    def delete_procedure(self, proc_id: str) -> bool:
        """Delete a procedure by ID."""
        path = self._dir / f"{proc_id}.json"
        try:
            if path.exists():
                path.unlink()
            index = self._load_index()
            index.get("procedures", {}).pop(proc_id, None)
            self._save_index()
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _load_procedure(self, proc_id: str) -> Optional[Procedure]:
        """Load a procedure from disk."""
        path = self._dir / f"{proc_id}.json"
        if not path.exists():
            return None
        try:
            with open(path, "r") as f:
                return Procedure.from_dict(json.load(f))
        except Exception:
            return None

    def _save_procedure(self, proc: Procedure) -> None:
        """Save a procedure to disk."""
        path = self._dir / f"{proc.id}.json"
        try:
            with open(path, "w") as f:
                json.dump(proc.to_dict(), f, indent=2)
        except Exception:
            pass

    def _prune_index(self, index: Dict[str, Any]) -> None:
        """Remove oldest/least-reliable procedures if over limit."""
        procs = index.get("procedures", {})
        if len(procs) <= MAX_STORED_PROCEDURES:
            return

        # Score each: reliability * recency
        scored: List[Tuple[str, float]] = []
        for pid, meta in procs.items():
            reliability = float(meta.get("reliability", 0.5))
            scored.append((pid, reliability))

        # Sort by score ascending (worst first)
        scored.sort(key=lambda x: x[1])

        # Remove excess -- reuse delete_procedure so index+file removal go
        # through one real, tested path instead of duplicating its logic.
        to_remove = len(procs) - MAX_STORED_PROCEDURES
        for pid, _ in scored[:to_remove]:
            self.delete_procedure(pid)

    @staticmethod
    def _step_to_dispatcher_command(step: ProcedureStep) -> Optional[Dict[str, Any]]:
        """Convert a ProcedureStep to a dispatcher command dict."""
        action = step.action

        # Internal actions
        if action in ("wait", "wait_for_text", "wait_for_app",
                       "wait_for_change", "assert_text", "assert_app",
                       "screenshot", "done", "stuck"):
            return None

        # Map to dispatcher format (same logic as TaskAgent)
        if action == "open_app":
            return {"tool": "open_app", "arguments": {"application": step.params.get("application", "")}}
        if action == "close_app":
            return {"tool": "desktop", "action": "close_application", "params": {"application": step.params.get("application", "")}}
        if action == "click_text":
            return {"tool": "desktop", "action": "move_to_text_target", "params": {"text": step.params.get("text", ""), "click": True, "corner": step.params.get("corner", ""), "color": step.params.get("color", "")}}
        if action == "click_icon":
            return {"tool": "desktop", "action": "move_to_icon_target", "params": {"name": step.params.get("name", ""), "corner": step.params.get("corner", ""), "click": True}}
        if action == "click_at":
            return {"tool": "desktop", "action": "click_at", "params": {"x": step.params.get("x", 0), "y": step.params.get("y", 0)}}
        if action == "type_text":
            return {"tool": "desktop", "action": "type_text", "params": {"text": step.params.get("text", "")}}
        if action == "press_hotkey":
            keys = step.params.get("keys", [])
            if isinstance(keys, str):
                keys = [k.strip() for k in keys.split("+")]
            return {"tool": "desktop", "action": "press_hotkey", "params": {"keys": keys}}
        if action == "scroll":
            return {"tool": "desktop", "action": "scroll", "params": {"amount": step.params.get("amount", -300)}}
        if action == "open_url":
            return {"tool": "browser", "action": "open_page", "params": {"url": step.params.get("url", "")}}
        if action == "play_music":
            return {"tool": "desktop", "action": "play_music", "params": {"application": step.params.get("application", ""), "playlist": step.params.get("query", "") or step.params.get("playlist", ""), "query": step.params.get("query", "")}}
        if action == "stop_music":
            return {"tool": "desktop", "action": "stop_music", "params": {"application": step.params.get("application", "")}}
        if action == "set_volume":
            return {"tool": "desktop", "action": "set_volume", "params": {"level": step.params.get("level", 50)}}

        # Generic fallback
        return {"tool": "desktop", "action": action, "params": step.params}

    @staticmethod
    def _step_succeeded(result: str, step: ProcedureStep) -> bool:
        """Check if a step's result indicates success."""
        if not result:
            return False
        lower = result.lower()
        fail_words = [
            "error", "failed", "denied", "not found", "unavailable",
            "couldn't", "could not", "unable",
        ]
        if any(w in lower for w in fail_words):
            return False
        # If there's a result_hint, check for it
        if step.result_hint:
            hint = step.result_hint.lower()
            if hint not in lower and not any(h in lower for h in hint.split()):
                # Hint not matched — but don't fail hard, some hints are approximate
                pass
        return True

    @staticmethod
    def _handle_internal_step(step: ProcedureStep) -> None:
        """Handle wait/assert steps during replay."""
        action = step.action
        if action == "wait":
            seconds = float(step.params.get("seconds", 1))
            time.sleep(max(0.5, min(10.0, seconds)))
        elif action == "wait_for_text":
            try:
                from app.automation.wait_conditions import wait_for_text
                wait_for_text(
                    step.params.get("text", ""),
                    timeout=float(step.params.get("timeout", 8)),
                )
            except Exception:
                time.sleep(2.0)
        elif action == "wait_for_app":
            try:
                from app.automation.wait_conditions import wait_for_app
                wait_for_app(
                    step.params.get("app", "") or step.params.get("application", ""),
                    timeout=float(step.params.get("timeout", 5)),
                )
            except Exception:
                time.sleep(2.0)
        elif action == "wait_for_change":
            try:
                from app.automation.wait_conditions import wait_for_change
                wait_for_change(timeout=float(step.params.get("timeout", 5)))
            except Exception:
                time.sleep(2.0)
        else:
            time.sleep(0.5)

    @staticmethod
    def _execute_wait(wait_spec: str) -> None:
        """Execute a wait_after specification like 'wait_for_app:Spotify'."""
        if ":" in wait_spec:
            wait_type, wait_arg = wait_spec.split(":", 1)
        else:
            wait_type = wait_spec
            wait_arg = ""

        try:
            if wait_type == "wait_for_app":
                from app.automation.wait_conditions import wait_for_app
                wait_for_app(wait_arg, timeout=5)
            elif wait_type == "wait_for_text":
                from app.automation.wait_conditions import wait_for_text
                wait_for_text(wait_arg, timeout=8)
            elif wait_type == "wait_for_change":
                from app.automation.wait_conditions import wait_for_change
                wait_for_change(timeout=5)
            else:
                time.sleep(1.0)
        except Exception:
            time.sleep(1.0)
