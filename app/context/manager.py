"""
Context manager for collecting, ranking, and injecting contextual information into agent planning.

Architecture:
AgentManager
    ↓
ContextManager
    ↓
TaskAgent
    ↓
Planner

Responsibilities:
- Collect context from various sources
- Rank context by relevance to goal
- Inject top context items into planning prompt
- Manage context memory store
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from app.context.models import (
    ContextSnapshot,
    ContextType,
    ContextRelevance,
)
from app.context.fetchers import (
    TemporalContextFetcher,
    CalendarContextFetcher,
    FileContextFetcher,
    ConversationContextFetcher,
    SystemStateContextFetcher,
)


logger = logging.getLogger(__name__)


class ContextManager:
    """Manages contextual information for agent planning."""
    
    def __init__(
        self,
        memory_manager=None,
        agent_manager=None,
        cache_duration: int = 300,  # 5 minutes
        max_context_items: int = 15,
        enable_temporal: bool = True,
        enable_calendar: bool = True,
        enable_file: bool = True,
        enable_conversation: bool = True,
        enable_system_state: bool = True,
    ):
        """Initialize context manager."""
        self.memory_manager = memory_manager
        self.agent_manager = agent_manager
        self.cache_duration = cache_duration
        self.max_context_items = max_context_items
        
        # Context fetchers
        self.temporal_fetcher = TemporalContextFetcher() if enable_temporal else None
        self.calendar_fetcher = CalendarContextFetcher() if enable_calendar else None
        self.file_fetcher = FileContextFetcher() if enable_file else None
        self.conversation_fetcher = ConversationContextFetcher(memory_manager) if enable_conversation else None
        self.system_state_fetcher = SystemStateContextFetcher(agent_manager) if enable_system_state else None
        
        # Cache for context snapshots
        self._context_cache: Optional[ContextSnapshot] = None
        self._cache_timestamp: Optional[datetime] = None
        
        # Context memory store
        self.context_store_path = Path.home() / ".secretary_context_store.json"
        self.context_store: Dict[str, Any] = self._load_context_store()
    
    def get_context(
        self,
        goal: str,
        max_items: Optional[int] = None,
        context_types: Optional[Set[ContextType]] = None,
        force_refresh: bool = False,
        history: Optional[List[Dict[str, Any]]] = None,
    ) -> ContextSnapshot:
        """
        Get context snapshot for a given goal.
        
        Args:
            goal: The user's goal or prompt
            max_items: Maximum number of context items to include
            context_types: Set of context types to include
            force_refresh: Force refresh of cached context
            history: Optional conversation history for additional context
            
        Returns:
            ContextSnapshot with relevant context items
        """
        # Check cache (ignore cache if history is provided or force_refresh is True)
        if not force_refresh and history is None and self._is_cache_valid():
            snapshot = self._context_cache
        else:
            # Real callers always pass history, so this branch runs on
            # every single request -- only fetch the types actually asked
            # for here (avoids paying for a slow fetcher, e.g. calendar's
            # AppleScript round-trip, on requests that never wanted it).
            # The cacheable path (history is None) still collects
            # everything, since the cached snapshot is reused across
            # differently-typed requests and must stay complete.
            fetch_types = context_types if history is not None else None
            snapshot = self._collect_context(history=history, context_types=fetch_types)
            if history is None:  # Only cache if no specific history was provided (general context)
                self._context_cache = snapshot
                self._cache_timestamp = datetime.utcnow()

        
        # Rank context by relevance to goal
        ranked_snapshot = self._rank_context(snapshot, goal)
        
        # Filter by context types if specified
        if context_types:
            ranked_snapshot = self._filter_by_types(ranked_snapshot, context_types)
        
        # Limit items
        if max_items is None:
            max_items = self.max_context_items
        
        return self._limit_items(ranked_snapshot, max_items)
    
    def get_context_text(
        self,
        goal: str,
        max_items: Optional[int] = None,
        context_types: Optional[Set[ContextType]] = None,
        force_refresh: bool = False,
        history: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        """Get context as formatted text for LLM prompts."""
        snapshot = self.get_context(
            goal=goal,
            max_items=max_items,
            context_types=context_types,
            force_refresh=force_refresh,
            history=history,
        )
        return snapshot.to_prompt_text(max_items or self.max_context_items)

    
    def _collect_context(
        self,
        history: Optional[List[Dict[str, Any]]] = None,
        context_types: Optional[Set[ContextType]] = None,
    ) -> ContextSnapshot:
        """
        Collect context from enabled fetchers.

        context_types=None means "fetch from every enabled fetcher"
        (unchanged original behavior, used for the cacheable snapshot so it
        stays complete regardless of what any one caller asked for). When a
        set is provided, only fetchers for those types run -- needed now
        that calendar_fetcher can be genuinely slow (a real AppleScript
        round-trip), so it shouldn't run on every request that never wanted
        calendar context in the first place.
        """
        snapshot = ContextSnapshot()
        want = context_types

        # Temporal context (always available)
        if self.temporal_fetcher and (want is None or ContextType.TEMPORAL in want):
            try:
                snapshot.temporal = self.temporal_fetcher.fetch()
            except Exception as e:
                logger.warning(f"Failed to fetch temporal context: {e}")

        # Calendar context
        if self.calendar_fetcher and (want is None or ContextType.CALENDAR in want):
            try:
                calendar_context = self.calendar_fetcher.fetch()
                if calendar_context:
                    snapshot.calendar = calendar_context
            except Exception as e:
                logger.warning(f"Failed to fetch calendar context: {e}")

        # File context
        if self.file_fetcher and (want is None or ContextType.FILE in want):
            try:
                snapshot.file = self.file_fetcher.fetch()
            except Exception as e:
                logger.warning(f"Failed to fetch file context: {e}")

        # Conversation context
        if self.conversation_fetcher and (want is None or ContextType.CONVERSATION in want):
            try:
                snapshot.conversation = self.conversation_fetcher.fetch(history=history)
            except Exception as e:
                logger.warning(f"Failed to fetch conversation context: {e}")

        # System state context
        if self.system_state_fetcher and (want is None or ContextType.SYSTEM_STATE in want):
            try:
                snapshot.system_state = self.system_state_fetcher.fetch()
            except Exception as e:
                logger.warning(f"Failed to fetch system state context: {e}")

        return snapshot

    
    def _rank_context(self, snapshot: ContextSnapshot, goal: str) -> ContextSnapshot:
        """Rank context items by relevance to the goal."""
        # Simple keyword-based relevance scoring
        # TODO: Implement more sophisticated relevance scoring
        goal_keywords = set(goal.lower().split())
        
        all_items = snapshot.get_all_items()
        
        for item in all_items:
            # Base relevance from type
            base_relevance = {
                ContextType.TEMPORAL: ContextRelevance.CRITICAL,
                ContextType.CALENDAR: ContextRelevance.HIGH,
                ContextType.FILE: ContextRelevance.MEDIUM,
                ContextType.CONVERSATION: ContextRelevance.HIGH,
                ContextType.SYSTEM_STATE: ContextRelevance.MEDIUM,
            }.get(item.type, ContextRelevance.MEDIUM)
            
            # Keyword matching bonus
            content_keywords = set(item.content.lower().split())
            keyword_overlap = len(goal_keywords.intersection(content_keywords))
            
            if keyword_overlap > 0:
                # Boost relevance based on keyword overlap
                keyword_bonus = min(0.3 * keyword_overlap, 0.4)
                item.relevance_score = min(base_relevance + keyword_bonus, 1.0)
            else:
                item.relevance_score = base_relevance
        
        return snapshot
    
    def _filter_by_types(
        self,
        snapshot: ContextSnapshot,
        context_types: Set[ContextType],
    ) -> ContextSnapshot:
        """Filter snapshot to only include specified context types."""
        # Create new snapshot with filtered data
        filtered = ContextSnapshot()
        
        if ContextType.TEMPORAL in context_types:
            filtered.temporal = snapshot.temporal
        if ContextType.CALENDAR in context_types:
            filtered.calendar = snapshot.calendar
        if ContextType.FILE in context_types:
            filtered.file = snapshot.file
        if ContextType.CONVERSATION in context_types:
            filtered.conversation = snapshot.conversation
        if ContextType.SYSTEM_STATE in context_types:
            filtered.system_state = snapshot.system_state
        
        return filtered
    
    def _limit_items(self, snapshot: ContextSnapshot, max_items: int) -> ContextSnapshot:
        """Limit the number of context items in the snapshot."""
        all_items = snapshot.get_all_items()
        
        # Sort by relevance score
        all_items.sort(key=lambda x: x.relevance_score, reverse=True)
        
        # Take top items
        top_items = all_items[:max_items]
        
        # Preserve typed context fields while constraining prompt-visible items.
        return ContextSnapshot(
            temporal=snapshot.temporal,
            calendar=snapshot.calendar,
            file=snapshot.file,
            conversation=snapshot.conversation,
            system_state=snapshot.system_state,
            created_at=snapshot.created_at,
            limited_items=top_items,
        )
    
    def _is_cache_valid(self) -> bool:
        """Check if cached context is still valid."""
        if self._context_cache is None or self._cache_timestamp is None:
            return False
        
        cache_age = (datetime.utcnow() - self._cache_timestamp).total_seconds()
        return cache_age < self.cache_duration
    
    def _load_context_store(self) -> Dict[str, Any]:
        """Load context store from disk."""
        try:
            if self.context_store_path.exists():
                with open(self.context_store_path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            logger.warning(f"Failed to load context store: {e}")
        
        return {
            "files": [],
            "events": [],
            "conversations": [],
            "system_state": [],
            "last_updated": None,
        }
    
    def _save_context_store(self) -> None:
        """Save context store to disk."""
        try:
            self.context_store["last_updated"] = datetime.utcnow().isoformat()
            
            with open(self.context_store_path, "w", encoding="utf-8") as f:
                json.dump(self.context_store, f, indent=2)
        except Exception as e:
            logger.warning(f"Failed to save context store: {e}")
    
    def add_file_context(self, file_path: str, file_type: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        """Add file context to the store."""
        file_context = {
            "path": file_path,
            "type": file_type,
            "added_at": datetime.utcnow().isoformat(),
            "metadata": metadata or {},
        }
        
        # Remove duplicates
        self.context_store["files"] = [
            f for f in self.context_store["files"] if f["path"] != file_path
        ]
        
        # Add new entry
        self.context_store["files"].append(file_context)
        
        # Keep only recent files (last 100)
        self.context_store["files"] = self.context_store["files"][-100:]
        
        self._save_context_store()
    
    def add_event_context(self, event_type: str, event_data: Dict[str, Any]) -> None:
        """Add event context to the store."""
        event_context = {
            "type": event_type,
            "data": event_data,
            "added_at": datetime.utcnow().isoformat(),
        }
        
        self.context_store["events"].append(event_context)
        
        # Keep only recent events (last 200)
        self.context_store["events"] = self.context_store["events"][-200:]
        
        self._save_context_store()
    
    def add_conversation_context(self, conversation_type: str, content: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        """Add conversation context to the store."""
        conversation_context = {
            "type": conversation_type,
            "content": content,
            "metadata": metadata or {},
            "added_at": datetime.utcnow().isoformat(),
        }
        
        self.context_store["conversations"].append(conversation_context)
        
        # Keep only recent conversations (last 100)
        self.context_store["conversations"] = self.context_store["conversations"][-100:]
        
        self._save_context_store()
    
    def clear_cache(self) -> None:
        """Clear context cache."""
        self._context_cache = None
        self._cache_timestamp = None
    
    def clear_store(self) -> None:
        """Clear context store."""
        self.context_store = {
            "files": [],
            "events": [],
            "conversations": [],
            "system_state": [],
            "last_updated": None,
        }
        self._save_context_store()
    
    def get_store_stats(self) -> Dict[str, Any]:
        """Get statistics about the context store."""
        return {
            "files_count": len(self.context_store["files"]),
            "events_count": len(self.context_store["events"]),
            "conversations_count": len(self.context_store["conversations"]),
            "system_state_count": len(self.context_store["system_state"]),
            "last_updated": self.context_store.get("last_updated"),
            "cache_valid": self._is_cache_valid(),
            "cache_age_seconds": (
                (datetime.utcnow() - self._cache_timestamp).total_seconds()
                if self._cache_timestamp else None
            ),
        }
