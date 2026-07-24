"""
Memory lane data models for the 3-lane architecture:
- Raw lane: immutable chat events with short retention
- Fact lane: canonical facts with confidence, last_seen, source_refs, optional expiry
- Summary lane: session summaries, daily digests, rolling profile summaries
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional
import uuid


class MemoryLane(str, Enum):
    """Memory lane types."""
    MOMENT = "moment"  # Formerly Raw
    TRAIT = "trait"    # Formerly Fact
    PATTERN = "pattern"  # Formerly Summary
    BELIEF = "belief"  # New lane
    STATE = "state"    # New lane for current user state
    TASK = "task"      # New lane for open tasks/goals


class SummaryType(str, Enum):
    """Summary subtypes for the summary lane."""
    SESSION = "session"
    DAILY_DIGEST = "daily_digest"
    PROFILE = "profile"


class TaskStatus(str, Enum):
    """Status values for the task lane."""
    OPEN = "open"
    DONE = "done"
    CANCELLED = "cancelled"


@dataclass
class RawMemory:
    """
    Raw lane entry: immutable chat event.
    Short retention policy - these are cleaned up after summarization.
    """
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    user_key: str = "default"
    role: str = "user"  # user, assistant, system
    content: str = ""
    source: str = "gui"  # gui, voice, memory
    session_id: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "lane": MemoryLane.MOMENT.value,
            "user_key": self.user_key,
            "role": self.role,
            "content": self.content,
            "source": self.source,
            "session_id": self.session_id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> RawMemory:
        created_at = data.get("created_at")
        if isinstance(created_at, str):
            try:
                created_at = datetime.fromisoformat(created_at)
            except Exception:
                created_at = datetime.utcnow()
        elif not isinstance(created_at, datetime):
            created_at = datetime.utcnow()
        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            user_key=str(data.get("user_key", "default")),
            role=str(data.get("role", "user")),
            content=str(data.get("content", "")),
            source=str(data.get("source", "gui")),
            session_id=data.get("session_id"),
            created_at=created_at,
            metadata=data.get("metadata") or {},
        )


@dataclass
class FactMemory:
    """
    Fact lane entry: canonical fact with confidence tracking.
    - confidence: 0.0-1.0 score indicating reliability
    - last_seen: timestamp of last reference/confirmation
    - source_refs: list of raw memory IDs that contributed
    - expires_at: optional expiration for time-sensitive facts
    - categories: semantic categories (identity, preferences, etc.)
    """
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    user_key: str = "default"
    content: str = ""
    confidence: float = 0.5
    categories: List[str] = field(default_factory=list)
    source_refs: List[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.utcnow)
    last_seen: datetime = field(default_factory=datetime.utcnow)
    expires_at: Optional[datetime] = None
    importance: int = 0  # 0-10 scale
    is_outdated: bool = False
    usage_count: int = 0
    last_used_at: Optional[datetime] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_expired(self) -> bool:
        if self.is_outdated:
            return True
        if self.expires_at is None:
            return False
        return datetime.utcnow() > self.expires_at

    def touch(self) -> None:
        """Update last_seen timestamp."""
        self.last_seen = datetime.utcnow()

    def boost_confidence(self, delta: float = 0.1) -> None:
        """Increase confidence when fact is reconfirmed."""
        self.confidence = min(1.0, self.confidence + delta)
        self.touch()

    def weaken_confidence(self, delta: float = 0.1) -> None:
        """Decrease confidence when fact is challenged."""
        self.confidence = max(0.0, self.confidence - delta)
        self.touch()

    def decay(self, rate: float = 0.05) -> None:
        """Gradually weaken unused memories over time."""
        # Unused memories decay more significantly
        self.confidence = max(0.0, self.confidence - rate)
        if self.confidence < 0.2:
            self.is_outdated = True

    def add_source_ref(self, ref_id: str) -> None:
        """Add a source reference if not already present."""
        if ref_id and ref_id not in self.source_refs:
            self.source_refs.append(ref_id)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "lane": MemoryLane.TRAIT.value,
            "user_key": self.user_key,
            "content": self.content,
            "confidence": self.confidence,
            "categories": self.categories,
            "source_refs": self.source_refs,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_seen": self.last_seen.isoformat() if self.last_seen else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "importance": self.importance,
            "is_outdated": self.is_outdated,
            "usage_count": self.usage_count,
            "last_used_at": self.last_used_at.isoformat() if self.last_used_at else None,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> FactMemory:
        def parse_dt(val: Any) -> Optional[datetime]:
            if val is None:
                return None
            if isinstance(val, datetime):
                return val
            if isinstance(val, str):
                try:
                    return datetime.fromisoformat(val)
                except Exception:
                    return None
            return None

        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            user_key=str(data.get("user_key", "default")),
            content=str(data.get("content", "")),
            confidence=float(data.get("confidence", 0.5)),
            categories=list(data.get("categories") or []),
            source_refs=list(data.get("source_refs") or []),
            created_at=parse_dt(data.get("created_at")) or datetime.utcnow(),
            last_seen=parse_dt(data.get("last_seen")) or datetime.utcnow(),
            expires_at=parse_dt(data.get("expires_at")),
            importance=int(data.get("importance", 0)),
            is_outdated=bool(data.get("is_outdated", False)),
            usage_count=int(data.get("usage_count", 0)),
            last_used_at=parse_dt(data.get("last_used_at")),
            metadata=data.get("metadata") or {},
        )


@dataclass
class UserState:
    """Current mental/emotional/physical state of the user."""
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    user_key: str = "default"
    mentally: str = "balanced"  # e.g. "tired", "focused", "scattered"
    emotionally: str = "neutral" # e.g. "excited", "anxious", "demotivated"
    physically: str = "neutral"  # e.g. "energetic", "tired", "recovering"
    updated_at: datetime = field(default_factory=datetime.utcnow)
    confidence: float = 0.5
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "lane": MemoryLane.STATE.value,
            "user_key": self.user_key,
            "mentally": self.mentally,
            "emotionally": self.emotionally,
            "physically": self.physically,
            "updated_at": self.updated_at.isoformat(),
            "confidence": self.confidence,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> UserState:
        def parse_dt(val: Any) -> datetime:
            if isinstance(val, datetime): return val
            try: return datetime.fromisoformat(val)
            except: return datetime.utcnow()

        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            user_key=str(data.get("user_key", "default")),
            mentally=str(data.get("mentally", "balanced")),
            emotionally=str(data.get("emotionally", "neutral")),
            physically=str(data.get("physically", "neutral")),
            updated_at=parse_dt(data.get("updated_at")),
            confidence=float(data.get("confidence", 0.5)),
            metadata=data.get("metadata") or {},
        )


@dataclass
class BeliefMemory:
    """
    Belief lane entry: high-level interpretations of user behavior/values.
    - confidence: 0.0-1.0
    - source_refs: list of contributing fact/raw IDs
    - reinforcement: count of user confirmations vs. rejections
    """
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    user_key: str = "default"
    content: str = ""
    confidence: float = 0.5
    source_refs: List[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.utcnow)
    last_seen: datetime = field(default_factory=datetime.utcnow)
    importance: int = 5
    is_outdated: bool = False
    usage_count: int = 0
    last_used_at: Optional[datetime] = None
    conflict_id: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def reinforce(self, delta: float = 0.1) -> None:
        self.confidence = min(1.0, self.confidence + delta)
        self.last_seen = datetime.utcnow()

    def weaken(self, delta: float = 0.1) -> None:
        self.confidence = max(0.0, self.confidence - delta)
        self.last_seen = datetime.utcnow()

    def decay(self, rate: float = 0.03) -> None:
        """Beliefs decay more slowly than facts."""
        self.confidence = max(0.0, self.confidence - rate)
        if self.confidence < 0.15:
            self.is_outdated = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "lane": MemoryLane.BELIEF.value,
            "user_key": self.user_key,
            "content": self.content,
            "confidence": self.confidence,
            "source_refs": self.source_refs,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_seen": self.last_seen.isoformat() if self.last_seen else None,
            "importance": self.importance,
            "is_outdated": self.is_outdated,
            "usage_count": self.usage_count,
            "last_used_at": self.last_used_at.isoformat() if self.last_used_at else None,
            "conflict_id": self.conflict_id,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> BeliefMemory:
        def parse_dt(val: Any) -> Optional[datetime]:
            if val is None:
                return None
            if isinstance(val, datetime):
                return val
            if isinstance(val, str):
                try:
                    return datetime.fromisoformat(val)
                except Exception:
                    return None
            return None

        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            user_key=str(data.get("user_key", "default")),
            content=str(data.get("content", "")),
            confidence=float(data.get("confidence", 0.5)),
            source_refs=list(data.get("source_refs") or []),
            created_at=parse_dt(data.get("created_at")) or datetime.utcnow(),
            last_seen=parse_dt(data.get("last_seen")) or datetime.utcnow(),
            importance=int(data.get("importance", 5)),
            is_outdated=bool(data.get("is_outdated", False)),
            usage_count=int(data.get("usage_count", 0)),
            last_used_at=parse_dt(data.get("last_used_at")),
            conflict_id=data.get("conflict_id"),
            metadata=data.get("metadata") or {},
        )


@dataclass
class TaskMemory:
    """
    Task lane entry: a tracked, in-progress goal/reminder/follow-up.
    - status: open, done, or cancelled
    - due_at: optional deadline
    - source_refs: list of raw/fact memory IDs that led to this task
    """
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    user_key: str = "default"
    content: str = ""
    status: TaskStatus = TaskStatus.OPEN
    priority: int = 0  # 0-10 scale
    due_at: Optional[datetime] = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    completed_at: Optional[datetime] = None
    source_refs: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def mark_done(self) -> None:
        self.status = TaskStatus.DONE
        self.completed_at = datetime.utcnow()

    def mark_cancelled(self) -> None:
        self.status = TaskStatus.CANCELLED
        self.completed_at = datetime.utcnow()

    @property
    def is_open(self) -> bool:
        return self.status == TaskStatus.OPEN

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "lane": MemoryLane.TASK.value,
            "user_key": self.user_key,
            "content": self.content,
            "status": self.status.value,
            "priority": self.priority,
            "due_at": self.due_at.isoformat() if self.due_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "source_refs": self.source_refs,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> TaskMemory:
        def parse_dt(val: Any) -> Optional[datetime]:
            if val is None:
                return None
            if isinstance(val, datetime):
                return val
            if isinstance(val, str):
                try:
                    return datetime.fromisoformat(val)
                except Exception:
                    return None
            return None

        status_val = data.get("status", "open")
        try:
            status = TaskStatus(status_val)
        except ValueError:
            status = TaskStatus.OPEN

        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            user_key=str(data.get("user_key", "default")),
            content=str(data.get("content", "")),
            status=status,
            priority=int(data.get("priority", 0)),
            due_at=parse_dt(data.get("due_at")),
            created_at=parse_dt(data.get("created_at")) or datetime.utcnow(),
            completed_at=parse_dt(data.get("completed_at")),
            source_refs=list(data.get("source_refs") or []),
            metadata=data.get("metadata") or {},
        )


@dataclass
class SummaryMemory:
    """
    Summary lane entry: session summary, daily digest, or rolling profile.
    """
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    user_key: str = "default"
    summary_type: SummaryType = SummaryType.SESSION
    content: str = ""
    session_id: Optional[str] = None
    date_key: Optional[str] = None  # YYYY-MM-DD for daily digests
    source_refs: List[str] = field(default_factory=list)  # IDs of raw/fact entries summarized
    created_at: datetime = field(default_factory=datetime.utcnow)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "lane": MemoryLane.PATTERN.value,
            "user_key": self.user_key,
            "summary_type": self.summary_type.value,
            "content": self.content,
            "session_id": self.session_id,
            "date_key": self.date_key,
            "source_refs": self.source_refs,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> SummaryMemory:
        created_at = data.get("created_at")
        if isinstance(created_at, str):
            try:
                created_at = datetime.fromisoformat(created_at)
            except Exception:
                created_at = datetime.utcnow()
        elif not isinstance(created_at, datetime):
            created_at = datetime.utcnow()

        summary_type_val = data.get("summary_type", "session")
        try:
            summary_type = SummaryType(summary_type_val)
        except ValueError:
            summary_type = SummaryType.SESSION

        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            user_key=str(data.get("user_key", "default")),
            summary_type=summary_type,
            content=str(data.get("content", "")),
            session_id=data.get("session_id"),
            date_key=data.get("date_key"),
            source_refs=list(data.get("source_refs") or []),
            created_at=created_at,
            metadata=data.get("metadata") or {},
        )


@dataclass
class RetrievalBudget:
    """
    Retrieval budget configuration for budgeted memory access.
    Controls how many items from each category are retrieved.
    """
    identity_profile: int = 2  # 1-2 identity/profile memories
    task_context_facts: int = 3  # 2-3 task/context-relevant facts
    beliefs: int = 2  # 1-2 high-level beliefs
    recent_conversation: int = 1  # 1 recent conversational snippet
    open_tasks: int = 3  # up to 3 open tasks/goals
    max_total_tokens: int = 500  # Maximum total tokens for context (approx 2000 chars)

    def to_dict(self) -> Dict[str, int]:
        return {
            "identity_profile": self.identity_profile,
            "task_context_facts": self.task_context_facts,
            "beliefs": self.beliefs,
            "recent_conversation": self.recent_conversation,
            "open_tasks": self.open_tasks,
            "max_total_tokens": self.max_total_tokens,
        }
