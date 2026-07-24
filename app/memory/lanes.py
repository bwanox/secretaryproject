"""
Memory lane managers for the 3-lane architecture.
- RawLane: immutable chat events with short retention
- FactLane: canonical facts with confidence tracking
- SummaryLane: session/daily/profile summaries

Uses Qdrant for vector storage with separate collections per lane.
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
from datetime import datetime, timedelta
from typing import Any, List, Optional, Tuple

from qdrant_client.http import models as qmodels

from app.memory.models import (
    BeliefMemory,
    FactMemory,
    MemoryLane,
    RawMemory,
    SummaryMemory,
    SummaryType,
    TaskMemory,
    TaskStatus,
    UserState,
)
from app.memory.embeddings import get_embedding_provider
from app.vector_store import get_qdrant_client

logger = logging.getLogger(__name__)


class BaseLane:
    """Base class for memory lanes with common Qdrant operations."""
    
    COLLECTION_PREFIX = "memory_lane"
    DEFAULT_VECTOR_SIZE = 768
    
    def __init__(
        self,
        lane_type: MemoryLane,
        collection_name: Optional[str] = None,
    ) -> None:
        self.lane_type = lane_type
        self._collection_name = collection_name
        self._client = None
        # RLock: _ensure_collection() holds this lock while calling _get_client(),
        # which also acquires it on first use — a plain Lock would self-deadlock.
        self._lock = threading.RLock()
        self._collection_ensured = False
        self._embedding_provider = get_embedding_provider()
    
    @property
    def collection_name(self) -> str:
        if self._collection_name:
            return self._collection_name
        return f"{self.COLLECTION_PREFIX}_{self.lane_type.value}"
    
    @property
    def vector_size(self) -> int:
        return self._embedding_provider.dimension
    
    def _get_client(self):
        """Get or create Qdrant client."""
        if self._client is None:
            with self._lock:
                if self._client is None:
                    self._client = get_qdrant_client()
        return self._client
    
    def _ensure_collection(self) -> None:
        """Ensure the Qdrant collection exists."""
        if self._collection_ensured:
            return
        
        with self._lock:
            if self._collection_ensured:
                return
            
            client = self._get_client()
            collections = client.get_collections().collections
            if any(c.name == self.collection_name for c in collections):
                self._collection_ensured = True
                return
            
            client.create_collection(
                collection_name=self.collection_name,
                vectors_config=qmodels.VectorParams(
                    size=self.vector_size,
                    distance=qmodels.Distance.COSINE,
                ),
            )
            self._collection_ensured = True
    
    def _embed(self, text: str) -> List[float]:
        """Generate embedding for text."""
        return self._embedding_provider.embed(text)
    
    @staticmethod
    def _point_id(user_key: str, memory_id: str) -> int:
        """Generate deterministic point ID from user_key and memory_id."""
        seed = f"{user_key}:{memory_id}".encode("utf-8")
        return int(hashlib.sha256(seed).digest()[0:8].hex(), 16) % (2**63)

    def _search(
        self,
        collection_name: str,
        query_vector: List[float],
        query_filter: Optional[qmodels.Filter] = None,
        limit: int = 10,
        with_payload: bool = True,
    ) -> List[Any]:
        """Defensive search helper to handle QdrantClient version differences."""
        client = self._get_client()
        if hasattr(client, "search"):
            return client.search(
                collection_name=collection_name,
                query_vector=query_vector,
                query_filter=query_filter,
                limit=limit,
                with_payload=with_payload,
            )
        elif hasattr(client, "query_points"):
            # Fallback for newer qdrant-client versions
            return client.query_points(
                collection_name=collection_name,
                query=query_vector,
                query_filter=query_filter,
                limit=limit,
                with_payload=with_payload,
            ).points
        else:
            raise AttributeError(f"'QdrantClient' instance has no 'search' or 'query_points' attribute.")


class RawLane(BaseLane):
    """
    Raw lane: stores immutable chat events.
    Short retention policy - events older than retention_hours are eligible for cleanup.
    """
    
    DEFAULT_RETENTION_HOURS = 168  # 7 days
    
    def __init__(
        self,
        collection_name: Optional[str] = None,
        retention_hours: Optional[int] = None,
    ) -> None:
        super().__init__(MemoryLane.MOMENT, collection_name)
        self.retention_hours = retention_hours or int(
            os.getenv("MEMORY_RAW_RETENTION_HOURS", str(self.DEFAULT_RETENTION_HOURS))
        )
    
    def store(self, memory: RawMemory) -> str:
        """Store a raw memory entry. Returns the memory ID."""
        try:
            self._ensure_collection()

            vector = self._embed(memory.content)
            payload = memory.to_dict()
            point_id = self._point_id(memory.user_key, memory.id)

            point = qmodels.PointStruct(id=point_id, vector=vector, payload=payload)
            self._get_client().upsert(collection_name=self.collection_name, points=[point])
        except Exception:
            logger.warning("RawLane.store failed (Qdrant unavailable?); message not persisted", exc_info=True)

        return memory.id
    
    def get_session_entries(
        self,
        user_key: str,
        session_id: str,
        limit: int = 100,
    ) -> List[RawMemory]:
        """Get all entries for a session."""
        self._ensure_collection()
        
        filter_cond = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="user_key",
                    match=qmodels.MatchValue(value=user_key),
                ),
                qmodels.FieldCondition(
                    key="session_id",
                    match=qmodels.MatchValue(value=session_id),
                ),
            ]
        )
        
        # Scroll through all matching points
        results = self._get_client().scroll(
            collection_name=self.collection_name,
            scroll_filter=filter_cond,
            limit=limit,
            with_payload=True,
        )
        
        entries = []
        for point in results[0]:
            payload = dict(point.payload or {})
            entries.append(RawMemory.from_dict(payload))
        
        # Sort by created_at
        entries.sort(key=lambda x: x.created_at or datetime.min)
        return entries
    
    def get_recent(
        self,
        user_key: str,
        hours: int = 24,
        limit: int = 50,
    ) -> List[RawMemory]:
        """Get recent raw entries within the specified hours."""
        self._ensure_collection()
        
        cutoff = datetime.utcnow() - timedelta(hours=hours)
        
        filter_cond = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="user_key",
                    match=qmodels.MatchValue(value=user_key),
                ),
            ]
        )
        
        results = self._get_client().scroll(
            collection_name=self.collection_name,
            scroll_filter=filter_cond,
            limit=limit * 2,  # Over-fetch to filter by time
            with_payload=True,
        )
        
        entries = []
        for point in results[0]:
            payload = dict(point.payload or {})
            memory = RawMemory.from_dict(payload)
            if memory.created_at and memory.created_at >= cutoff:
                entries.append(memory)
        
        entries.sort(key=lambda x: x.created_at or datetime.min, reverse=True)
        return entries[:limit]
    
    def cleanup_expired(self, user_key: str) -> int:
        """Delete entries older than retention period. Returns count deleted."""
        self._ensure_collection()
        
        cutoff = datetime.utcnow() - timedelta(hours=self.retention_hours)
        cutoff_str = cutoff.isoformat()
        
        # Get old entries
        filter_cond = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="user_key",
                    match=qmodels.MatchValue(value=user_key),
                ),
            ]
        )
        
        results = self._get_client().scroll(
            collection_name=self.collection_name,
            scroll_filter=filter_cond,
            limit=1000,
            with_payload=True,
        )
        
        to_delete = []
        for point in results[0]:
            payload = dict(point.payload or {})
            created_at = payload.get("created_at", "")
            if created_at and created_at < cutoff_str:
                to_delete.append(point.id)
        
        if to_delete:
            self._get_client().delete(
                collection_name=self.collection_name,
                points_selector=qmodels.PointIdsList(points=to_delete),
            )
        
        return len(to_delete)


class FactLane(BaseLane):
    """
    Fact lane: stores canonical facts with confidence tracking.
    Facts can be updated, have expiry dates, and track source references.
    """
    
    IDENTITY_CATEGORIES = ("identity", "profile", "preferences")
    
    def __init__(self, collection_name: Optional[str] = None) -> None:
        super().__init__(MemoryLane.TRAIT, collection_name)
    
    def store(self, fact: FactMemory) -> str:
        """Store or update a fact. Returns the fact ID."""
        self._ensure_collection()
        
        vector = self._embed(fact.content)
        payload = fact.to_dict()
        point_id = self._point_id(fact.user_key, fact.id)
        
        point = qmodels.PointStruct(id=point_id, vector=vector, payload=payload)
        self._get_client().upsert(collection_name=self.collection_name, points=[point])
        
        return fact.id
    
    def search(
        self,
        user_key: str,
        query: str,
        limit: int = 10,
        categories: Optional[List[str]] = None,
        min_confidence: float = 0.0,
        include_expired: bool = False,
    ) -> List[Tuple[FactMemory, float]]:
        """
        Search facts by semantic similarity.
        Returns list of (fact, score) tuples.
        """
        self._ensure_collection()
        
        vector = self._embed(query)
        
        must_conditions = [
            qmodels.FieldCondition(
                key="user_key",
                match=qmodels.MatchValue(value=user_key),
            ),
        ]
        
        if categories:
            must_conditions.append(
                qmodels.FieldCondition(
                    key="categories",
                    match=qmodels.MatchAny(any=categories),
                )
            )
        
        filter_cond = qmodels.Filter(must=must_conditions)
        
        results = self._search(
            collection_name=self.collection_name,
            query_vector=vector,
            query_filter=filter_cond,
            limit=limit * 2 if not include_expired else limit,
            with_payload=True,
        )
        
        facts = []

        for point in results:
            payload = dict(point.payload or {})
            fact = FactMemory.from_dict(payload)
            
            # Filter by confidence
            if fact.confidence < min_confidence:
                continue
            
            # Filter expired unless requested
            if not include_expired and fact.is_expired:
                continue
            
            facts.append((fact, float(point.score)))
        
        return facts[:limit]
    
    def get_identity_facts(
        self,
        user_key: str,
        limit: int = 5,
    ) -> List[FactMemory]:
        """Get identity/profile facts for a user."""
        self._ensure_collection()
        
        filter_cond = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="user_key",
                    match=qmodels.MatchValue(value=user_key),
                ),
                qmodels.FieldCondition(
                    key="categories",
                    match=qmodels.MatchAny(any=list(self.IDENTITY_CATEGORIES)),
                ),
            ]
        )
        
        results = self._get_client().scroll(
            collection_name=self.collection_name,
            scroll_filter=filter_cond,
            limit=limit,
            with_payload=True,
        )
        
        facts = []
        for point in results[0]:
            payload = dict(point.payload or {})
            fact = FactMemory.from_dict(payload)
            if not fact.is_expired:
                facts.append(fact)
        
        # Sort by importance and confidence
        facts.sort(key=lambda f: (f.importance, f.confidence), reverse=True)
        return facts[:limit]
    
    def find_similar(
        self,
        user_key: str,
        content: str,
        threshold: float = 0.85,
    ) -> Optional[FactMemory]:
        """Find an existing fact that is semantically similar."""
        results = self.search(user_key, content, limit=1)
        if results and results[0][1] >= threshold:
            return results[0][0]
        return None
    
    def merge_or_create(
        self,
        user_key: str,
        content: str,
        categories: List[str],
        source_ref: Optional[str] = None,
        importance: int = 0,
        expires_at: Optional[datetime] = None,
        similarity_threshold: float = 0.85,
    ) -> Tuple[FactMemory, bool]:
        """
        Merge with existing similar fact or create new one.
        Returns (fact, is_new) tuple.
        """
        existing = self.find_similar(user_key, content, threshold=similarity_threshold)
        
        if existing:
            # Boost confidence and add source ref
            existing.boost_confidence()
            if source_ref:
                existing.add_source_ref(source_ref)
            # Update importance if higher
            if importance > existing.importance:
                existing.importance = importance
            self.store(existing)
            return (existing, False)
        
        # Create new fact
        fact = FactMemory(
            user_key=user_key,
            content=content,
            confidence=0.5,
            categories=categories,
            source_refs=[source_ref] if source_ref else [],
            importance=importance,
            expires_at=expires_at,
        )
        self.store(fact)
        return (fact, True)
    
    def cleanup_expired(self, user_key: str) -> int:
        """Delete expired facts. Returns count deleted."""
        self._ensure_collection()
        
        now_str = datetime.utcnow().isoformat()
        
        filter_cond = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="user_key",
                    match=qmodels.MatchValue(value=user_key),
                ),
            ]
        )
        
        results = self._get_client().scroll(
            collection_name=self.collection_name,
            scroll_filter=filter_cond,
            limit=1000,
            with_payload=True,
        )
        
        to_delete = []
        for point in results[0]:
            payload = dict(point.payload or {})
            expires_at = payload.get("expires_at")
            if expires_at and expires_at < now_str:
                to_delete.append(point.id)
        
        if to_delete:
            self._get_client().delete(
                collection_name=self.collection_name,
                points_selector=qmodels.PointIdsList(points=to_delete),
            )
        
        return len(to_delete)


class SummaryLane(BaseLane):
    """
    Summary lane: stores session summaries, daily digests, and profile summaries.
    """
    
    def __init__(self, collection_name: Optional[str] = None) -> None:
        super().__init__(MemoryLane.PATTERN, collection_name)
    
    def store(self, summary: SummaryMemory) -> str:
        """Store a summary. Returns the summary ID."""
        self._ensure_collection()
        
        vector = self._embed(summary.content)
        payload = summary.to_dict()
        point_id = self._point_id(summary.user_key, summary.id)
        
        point = qmodels.PointStruct(id=point_id, vector=vector, payload=payload)
        self._get_client().upsert(collection_name=self.collection_name, points=[point])
        
        return summary.id
    
    def search(
        self,
        user_key: str,
        query: str,
        limit: int = 5,
        summary_type: Optional[SummaryType] = None,
    ) -> List[Tuple[SummaryMemory, float]]:
        """Search summaries by semantic similarity."""
        self._ensure_collection()
        
        vector = self._embed(query)
        
        must_conditions = [
            qmodels.FieldCondition(
                key="user_key",
                match=qmodels.MatchValue(value=user_key),
            ),
        ]
        
        if summary_type:
            must_conditions.append(
                qmodels.FieldCondition(
                    key="summary_type",
                    match=qmodels.MatchValue(value=summary_type.value),
                )
            )
        
        filter_cond = qmodels.Filter(must=must_conditions)
        
        results = self._search(
            collection_name=self.collection_name,
            query_vector=vector,
            query_filter=filter_cond,
            limit=limit,
            with_payload=True,
        )
        
        summaries = []
        for point in results:
            payload = dict(point.payload or {})
            summary = SummaryMemory.from_dict(payload)
            summaries.append((summary, float(point.score)))
        
        return summaries
    
    def get_session_summary(
        self,
        user_key: str,
        session_id: str,
    ) -> Optional[SummaryMemory]:
        """Get summary for a specific session."""
        self._ensure_collection()
        
        filter_cond = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="user_key",
                    match=qmodels.MatchValue(value=user_key),
                ),
                qmodels.FieldCondition(
                    key="session_id",
                    match=qmodels.MatchValue(value=session_id),
                ),
                qmodels.FieldCondition(
                    key="summary_type",
                    match=qmodels.MatchValue(value=SummaryType.SESSION.value),
                ),
            ]
        )
        
        results = self._get_client().scroll(
            collection_name=self.collection_name,
            scroll_filter=filter_cond,
            limit=1,
            with_payload=True,
        )
        
        if results[0]:
            payload = dict(results[0][0].payload or {})
            return SummaryMemory.from_dict(payload)
        return None
    
    def get_daily_digest(
        self,
        user_key: str,
        date_key: str,
    ) -> Optional[SummaryMemory]:
        """Get daily digest for a specific date (YYYY-MM-DD)."""
        self._ensure_collection()
        
        filter_cond = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="user_key",
                    match=qmodels.MatchValue(value=user_key),
                ),
                qmodels.FieldCondition(
                    key="date_key",
                    match=qmodels.MatchValue(value=date_key),
                ),
                qmodels.FieldCondition(
                    key="summary_type",
                    match=qmodels.MatchValue(value=SummaryType.DAILY_DIGEST.value),
                ),
            ]
        )
        
        results = self._get_client().scroll(
            collection_name=self.collection_name,
            scroll_filter=filter_cond,
            limit=1,
            with_payload=True,
        )
        
        if results[0]:
            payload = dict(results[0][0].payload or {})
            return SummaryMemory.from_dict(payload)
        return None
    
    def get_profile_summary(
        self,
        user_key: str,
    ) -> Optional[SummaryMemory]:
        """Get the rolling profile summary for a user."""
        self._ensure_collection()
        
        filter_cond = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="user_key",
                    match=qmodels.MatchValue(value=user_key),
                ),
                qmodels.FieldCondition(
                    key="summary_type",
                    match=qmodels.MatchValue(value=SummaryType.PROFILE.value),
                ),
            ]
        )
        
        results = self._get_client().scroll(
            collection_name=self.collection_name,
            scroll_filter=filter_cond,
            limit=1,
            with_payload=True,
        )
        
        if results[0]:
            payload = dict(results[0][0].payload or {})
            return SummaryMemory.from_dict(payload)
        return None
    
    def get_recent_session_summaries(
        self,
        user_key: str,
        limit: int = 5,
    ) -> List[SummaryMemory]:
        """Get recent session summaries."""
        self._ensure_collection()
        
        filter_cond = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="user_key",
                    match=qmodels.MatchValue(value=user_key),
                ),
                qmodels.FieldCondition(
                    key="summary_type",
                    match=qmodels.MatchValue(value=SummaryType.SESSION.value),
                ),
            ]
        )
        
        results = self._get_client().scroll(
            collection_name=self.collection_name,
            scroll_filter=filter_cond,
            limit=limit * 2,
            with_payload=True,
        )
        
        summaries = []
        for point in results[0]:
            payload = dict(point.payload or {})
            summaries.append(SummaryMemory.from_dict(payload))
        
        # Sort by created_at descending
        summaries.sort(key=lambda s: s.created_at or datetime.min, reverse=True)
        return summaries[:limit]


class StateLane(BaseLane):
    """
    State lane: stores current mental/emotional state of the user.
    """
    def __init__(self, collection_name: Optional[str] = None) -> None:
        super().__init__(MemoryLane.STATE, collection_name)

    def store(self, state: UserState) -> str:
        self._ensure_collection()
        vector = self._embed(f"User state: {state.mentally}, {state.emotionally}, {state.physically}")
        payload = state.to_dict()
        point_id = self._point_id(state.user_key, state.id)
        point = qmodels.PointStruct(id=point_id, vector=vector, payload=payload)
        self._get_client().upsert(collection_name=self.collection_name, points=[point])
        return state.id

    def get_current(self, user_key: str) -> Optional[UserState]:
        self._ensure_collection()
        filter_cond = qmodels.Filter(
            must=[qmodels.FieldCondition(key="user_key", match=qmodels.MatchValue(value=user_key))]
        )
        results = self._get_client().scroll(
            collection_name=self.collection_name,
            scroll_filter=filter_cond,
            limit=1,
            with_payload=True,
        )
        if results[0]:
            return UserState.from_dict(dict(results[0][0].payload))
        return None


class BeliefLane(BaseLane):
    """
    Belief lane: stores high-level interpretations of user behavior/values.
    Beliefs can be reinforced, weakened, or marked as outdated.
    """
    
    def __init__(self, collection_name: Optional[str] = None) -> None:
        super().__init__(MemoryLane.BELIEF, collection_name)
    
    def store(self, belief: BeliefMemory) -> str:
        """Store or update a belief. Returns the belief ID."""
        self._ensure_collection()
        
        vector = self._embed(belief.content)
        payload = belief.to_dict()
        point_id = self._point_id(belief.user_key, belief.id)
        
        point = qmodels.PointStruct(id=point_id, vector=vector, payload=payload)
        self._get_client().upsert(collection_name=self.collection_name, points=[point])
        
        return belief.id
    
    def search(
        self,
        user_key: str,
        query: str,
        limit: int = 5,
        min_confidence: float = 0.0,
        include_outdated: bool = False,
    ) -> List[Tuple[BeliefMemory, float]]:
        """Search beliefs by semantic similarity."""
        self._ensure_collection()
        
        vector = self._embed(query)
        
        must_conditions = [
            qmodels.FieldCondition(
                key="user_key",
                match=qmodels.MatchValue(value=user_key),
            ),
        ]
        
        filter_cond = qmodels.Filter(must=must_conditions)
        
        results = self._search(
            collection_name=self.collection_name,
            query_vector=vector,
            query_filter=filter_cond,
            limit=limit * 2 if not include_outdated else limit,
            with_payload=True,
        )
        
        beliefs = []
        for point in results:
            payload = dict(point.payload or {})
            belief = BeliefMemory.from_dict(payload)
            
            if belief.confidence < min_confidence:
                continue
            if not include_outdated and belief.is_outdated:
                continue
            
            beliefs.append((belief, float(point.score)))
        
        return beliefs[:limit]

    def list_all(
        self,
        user_key: str,
        limit: int = 100,
        include_outdated: bool = False,
    ) -> List[BeliefMemory]:
        """List all beliefs for a user."""
        self._ensure_collection()
        
        filter_cond = qmodels.Filter(
            must=[
                qmodels.FieldCondition(
                    key="user_key",
                    match=qmodels.MatchValue(value=user_key),
                ),
            ]
        )
        
        results = self._get_client().scroll(
            collection_name=self.collection_name,
            scroll_filter=filter_cond,
            limit=limit,
            with_payload=True,
        )
        
        beliefs = []
        for point in results[0]:
            payload = dict(point.payload or {})
            belief = BeliefMemory.from_dict(payload)
            if not include_outdated and belief.is_outdated:
                continue
            beliefs.append(belief)
            
        return beliefs


class TaskLane(BaseLane):
    """
    Task lane: stores tracked, in-progress goals/reminders/follow-ups.
    """

    def __init__(self, collection_name: Optional[str] = None) -> None:
        super().__init__(MemoryLane.TASK, collection_name)

    def store(self, task: TaskMemory) -> str:
        """Store or update a task. Returns the task ID."""
        try:
            self._ensure_collection()
            vector = self._embed(task.content)
            payload = task.to_dict()
            point_id = self._point_id(task.user_key, task.id)
            point = qmodels.PointStruct(id=point_id, vector=vector, payload=payload)
            self._get_client().upsert(collection_name=self.collection_name, points=[point])
        except Exception:
            logger.warning("TaskLane.store failed (Qdrant unavailable?); task not persisted", exc_info=True)
        return task.id

    def list_open(self, user_key: str, limit: int = 20) -> List[TaskMemory]:
        """List open tasks for a user, highest priority and soonest due first."""
        try:
            self._ensure_collection()
            filter_cond = qmodels.Filter(
                must=[
                    qmodels.FieldCondition(key="user_key", match=qmodels.MatchValue(value=user_key)),
                    qmodels.FieldCondition(key="status", match=qmodels.MatchValue(value=TaskStatus.OPEN.value)),
                ]
            )
            results = self._get_client().scroll(
                collection_name=self.collection_name,
                scroll_filter=filter_cond,
                limit=limit,
                with_payload=True,
            )
            tasks = [TaskMemory.from_dict(dict(point.payload or {})) for point in results[0]]
            tasks.sort(key=lambda t: (-t.priority, t.due_at or datetime.max))
            return tasks[:limit]
        except Exception:
            logger.warning("TaskLane.list_open failed (Qdrant unavailable?); returning no tasks", exc_info=True)
            return []

    def mark_done(self, user_key: str, task_id: str) -> bool:
        """Mark a task done by ID. Returns False if the task wasn't found or couldn't be updated."""
        return self._complete(user_key, task_id, cancelled=False)

    def mark_cancelled(self, user_key: str, task_id: str) -> bool:
        """Mark a task cancelled by ID. Returns False if the task wasn't found or couldn't be updated."""
        return self._complete(user_key, task_id, cancelled=True)

    def _complete(self, user_key: str, task_id: str, cancelled: bool) -> bool:
        try:
            self._ensure_collection()
            point_id = self._point_id(user_key, task_id)
            points = self._get_client().retrieve(
                collection_name=self.collection_name, ids=[point_id], with_payload=True
            )
            if not points:
                return False
            task = TaskMemory.from_dict(dict(points[0].payload or {}))
            if cancelled:
                task.mark_cancelled()
            else:
                task.mark_done()
            self.store(task)
            return True
        except Exception:
            logger.warning("TaskLane._complete failed (Qdrant unavailable?)", exc_info=True)
            return False
