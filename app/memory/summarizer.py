"""
Summarization triggers and generators for the memory system.

Triggers summarization on:
- Session end
- Topic shift / inactivity window
- Daily scheduled digest

Uses LLM to generate summaries and extract facts from conversations.
"""
from __future__ import annotations

import os
import re
import threading
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
import uuid

from app.memory.models import (
    FactMemory,
    RawMemory,
    SummaryMemory,
    SummaryType,
)
from app.memory.lanes import FactLane, RawLane, SummaryLane


class SummarizationConfig:
    """Configuration for summarization triggers."""
    
    def __init__(
        self,
        inactivity_minutes: int = 30,
        topic_shift_threshold: float = 0.4,
        min_messages_for_summary: int = 4,
        max_summary_length: int = 500,
        fact_extraction_enabled: bool = True,
        daily_digest_hour: int = 3,  # 3 AM
    ) -> None:
        self.inactivity_minutes = inactivity_minutes
        self.topic_shift_threshold = topic_shift_threshold
        self.min_messages_for_summary = min_messages_for_summary
        self.max_summary_length = max_summary_length
        self.fact_extraction_enabled = fact_extraction_enabled
        self.daily_digest_hour = daily_digest_hour


# Category keywords for fact extraction
CATEGORY_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "identity": ("my name is", "call me", "i am ", "i'm ", "years old", "age "),
    "preferences": ("i like", "i love", "i prefer", "favorite", "favourite", "i dislike", "i hate"),
    "goals": ("i want", "my goal", "i plan", "i'm trying", "i am trying", "i need to"),
    "work": ("i work", "my job", "my role", "my company", "client", "startup", "team"),
    "projects": ("project", "repository", "repo", "codebase", "build", "shipping", "feature"),
    "schedule": ("today", "tomorrow", "this week", "deadline", "meeting", "calendar", "schedule"),
    "relationships": ("my wife", "my husband", "my friend", "my family", "my mom", "my dad"),
    "location": ("i live", "based in", "i am from", "i'm from", "located in"),
    "health": ("allergy", "medical", "diet", "sleep", "exercise", "medication", "health"),
    "habits": ("i usually", "i often", "i always", "i never", "routine", "habit"),
}


class MemorySummarizer:
    """
    Handles summarization of raw memories into summaries and facts.
    """
    
    def __init__(
        self,
        raw_lane: RawLane,
        fact_lane: FactLane,
        summary_lane: SummaryLane,
        llm_generator: Optional[Callable[[str, Optional[str]], str]] = None,
        config: Optional[SummarizationConfig] = None,
    ) -> None:
        self.raw_lane = raw_lane
        self.fact_lane = fact_lane
        self.summary_lane = summary_lane
        self._llm_generator = llm_generator
        self.config = config or SummarizationConfig()
        self._lock = threading.Lock()
        self._last_activity: Dict[str, datetime] = {}  # user_key -> last activity time
        self._session_ids: Dict[str, str] = {}  # user_key -> current session_id
    
    def set_llm_generator(
        self,
        generator: Callable[[str, Optional[str]], str],
    ) -> None:
        """Set the LLM generator function for summaries."""
        self._llm_generator = generator
    
    def get_or_create_session(self, user_key: str) -> str:
        """Get current session ID or create new one based on inactivity."""
        now = datetime.utcnow()
        
        with self._lock:
            last = self._last_activity.get(user_key)
            current_session = self._session_ids.get(user_key)
            
            # Check if we need a new session
            if last is None or current_session is None:
                new_session = str(uuid.uuid4())
                self._session_ids[user_key] = new_session
                self._last_activity[user_key] = now
                return new_session
            
            # Check for inactivity gap
            gap = (now - last).total_seconds() / 60
            if gap > self.config.inactivity_minutes:
                # End old session and start new one
                self._trigger_session_end(user_key, current_session)
                new_session = str(uuid.uuid4())
                self._session_ids[user_key] = new_session
                self._last_activity[user_key] = now
                return new_session
            
            # Continue current session
            self._last_activity[user_key] = now
            return current_session
    
    def record_activity(self, user_key: str) -> None:
        """Record user activity to track inactivity gaps."""
        with self._lock:
            self._last_activity[user_key] = datetime.utcnow()
    
    def _trigger_session_end(self, user_key: str, session_id: str) -> None:
        """Trigger summarization for ended session (async)."""
        def worker():
            try:
                self.summarize_session(user_key, session_id)
            except Exception:
                pass  # Log but don't fail
        
        threading.Thread(target=worker, daemon=True).start()
    
    def end_session(self, user_key: str) -> Optional[str]:
        """Explicitly end current session and trigger summarization."""
        with self._lock:
            session_id = self._session_ids.pop(user_key, None)
            self._last_activity.pop(user_key, None)
        
        if session_id:
            try:
                return self.summarize_session(user_key, session_id)
            except Exception:
                pass
        return None
    
    def summarize_session(
        self,
        user_key: str,
        session_id: str,
    ) -> Optional[str]:
        """
        Summarize a session's raw entries into a session summary.
        Also extracts facts from the conversation.
        Returns the summary ID if created.
        """
        # Check if already summarized
        existing = self.summary_lane.get_session_summary(user_key, session_id)
        if existing:
            return existing.id
        
        # Get session entries
        entries = self.raw_lane.get_session_entries(user_key, session_id)
        if len(entries) < self.config.min_messages_for_summary:
            return None
        
        # Generate summary
        summary_text = self._generate_session_summary(entries)
        if not summary_text:
            return None
        
        # Extract facts
        if self.config.fact_extraction_enabled:
            self._extract_and_store_facts(user_key, entries)
        
        # Store summary
        summary = SummaryMemory(
            user_key=user_key,
            summary_type=SummaryType.SESSION,
            content=summary_text,
            session_id=session_id,
            source_refs=[e.id for e in entries],
        )
        return self.summary_lane.store(summary)
    
    def _generate_session_summary(self, entries: List[RawMemory]) -> str:
        """Generate summary text from session entries."""
        if not entries:
            return ""
        
        # Build conversation text
        conversation_parts = []
        for entry in entries:
            role = entry.role.capitalize()
            content = entry.content.strip()
            if content:
                conversation_parts.append(f"{role}: {content}")
        
        conversation_text = "\n".join(conversation_parts)
        
        # Use LLM if available
        if self._llm_generator:
            try:
                prompt = (
                    "Summarize this conversation in 2-3 sentences. "
                    "Focus on key topics discussed, decisions made, and any important information shared.\n\n"
                    f"Conversation:\n{conversation_text[:3000]}"
                )
                summary = self._llm_generator(prompt, None)
                if summary:
                    return summary.strip()[:self.config.max_summary_length]
            except Exception:
                pass
        
        # Fallback: simple extraction
        return self._simple_summary(entries)
    
    def _simple_summary(self, entries: List[RawMemory]) -> str:
        """Generate a simple summary without LLM."""
        user_messages = [e.content for e in entries if e.role == "user"]
        if not user_messages:
            return ""
        
        # Take key snippets
        snippets = []
        for msg in user_messages[:5]:
            clean = msg.strip()[:100]
            if clean:
                snippets.append(clean)
        
        if not snippets:
            return ""
        
        summary = "Topics discussed: " + "; ".join(snippets)
        return summary[:self.config.max_summary_length]
    
    def _extract_and_store_facts(
        self,
        user_key: str,
        entries: List[RawMemory],
    ) -> List[str]:
        """Extract facts from conversation and store them."""
        facts_created = []
        
        for entry in entries:
            if entry.role != "user":
                continue
            
            content_lower = entry.content.lower()
            
            for category, keywords in CATEGORY_KEYWORDS.items():
                for keyword in keywords:
                    if keyword in content_lower:
                        # Extract the fact
                        fact_text = self._extract_fact_sentence(
                            entry.content, keyword
                        )
                        if fact_text and len(fact_text) > 10:
                            fact, is_new = self.fact_lane.merge_or_create(
                                user_key=user_key,
                                content=fact_text,
                                categories=[category],
                                source_ref=entry.id,
                                importance=self._estimate_importance(category),
                            )
                            if is_new:
                                facts_created.append(fact.id)
                        break  # One category per entry
        
        return facts_created
    
    def _extract_fact_sentence(self, content: str, keyword: str) -> str:
        """Extract the sentence containing the keyword."""
        # Split into sentences
        sentences = re.split(r'[.!?]+', content)
        keyword_lower = keyword.lower()
        
        for sentence in sentences:
            if keyword_lower in sentence.lower():
                clean = sentence.strip()
                if len(clean) > 10:
                    return clean
        
        return ""
    
    def _estimate_importance(self, category: str) -> int:
        """Estimate importance based on category."""
        importance_map = {
            "identity": 8,
            "preferences": 6,
            "goals": 7,
            "work": 6,
            "projects": 5,
            "schedule": 4,
            "relationships": 7,
            "location": 5,
            "health": 6,
            "habits": 4,
        }
        return importance_map.get(category, 3)
    
    def generate_daily_digest(
        self,
        user_key: str,
        date_key: Optional[str] = None,
    ) -> Optional[str]:
        """
        Generate daily digest from session summaries.
        Returns the digest ID if created.
        """
        if date_key is None:
            date_key = datetime.utcnow().strftime("%Y-%m-%d")
        
        # Check if already exists
        existing = self.summary_lane.get_daily_digest(user_key, date_key)
        if existing:
            return existing.id
        
        # Get recent session summaries
        sessions = self.summary_lane.get_recent_session_summaries(user_key, limit=10)
        
        # Filter to sessions from this date
        day_start = datetime.strptime(date_key, "%Y-%m-%d")
        day_end = day_start + timedelta(days=1)
        
        day_sessions = [
            s for s in sessions
            if s.created_at and day_start <= s.created_at < day_end
        ]
        
        if not day_sessions:
            return None
        
        # Generate digest
        digest_text = self._generate_daily_digest_text(day_sessions)
        if not digest_text:
            return None
        
        # Store digest
        digest = SummaryMemory(
            user_key=user_key,
            summary_type=SummaryType.DAILY_DIGEST,
            content=digest_text,
            date_key=date_key,
            source_refs=[s.id for s in day_sessions],
        )
        return self.summary_lane.store(digest)
    
    def _generate_daily_digest_text(
        self,
        sessions: List[SummaryMemory],
    ) -> str:
        """Generate digest text from session summaries."""
        if not sessions:
            return ""
        
        session_texts = [s.content for s in sessions if s.content]
        combined = " | ".join(session_texts)
        
        # Use LLM if available
        if self._llm_generator and len(combined) > 100:
            try:
                prompt = (
                    "Create a brief daily summary from these conversation summaries. "
                    "Highlight key themes and important information.\n\n"
                    f"Sessions:\n{combined[:2000]}"
                )
                digest = self._llm_generator(prompt, None)
                if digest:
                    return digest.strip()[:self.config.max_summary_length]
            except Exception:
                pass
        
        # Fallback
        return f"Daily activity: {combined[:self.config.max_summary_length]}"
    
    def update_profile_summary(
        self,
        user_key: str,
    ) -> Optional[str]:
        """
        Update the rolling profile summary based on facts.
        Returns the summary ID.
        """
        # Get identity facts
        identity_facts = self.fact_lane.get_identity_facts(user_key, limit=10)
        
        if not identity_facts:
            return None
        
        # Build profile text
        profile_parts = []
        for fact in identity_facts:
            if fact.content:
                profile_parts.append(fact.content)
        
        if not profile_parts:
            return None
        
        profile_text = " ".join(profile_parts)
        
        # Use LLM to consolidate if available
        if self._llm_generator and len(profile_parts) > 3:
            try:
                prompt = (
                    "Consolidate these facts about a user into a brief profile description:\n\n"
                    + "\n".join(f"- {p}" for p in profile_parts)
                )
                consolidated = self._llm_generator(prompt, None)
                if consolidated:
                    profile_text = consolidated.strip()
            except Exception:
                pass
        
        # Store/update profile summary
        profile = SummaryMemory(
            user_key=user_key,
            summary_type=SummaryType.PROFILE,
            content=profile_text[:self.config.max_summary_length],
            source_refs=[f.id for f in identity_facts],
        )
        return self.summary_lane.store(profile)


class SummarizationScheduler:
    """
    Scheduler for periodic summarization tasks.
    Handles daily digests and cleanup.
    """
    
    def __init__(
        self,
        summarizer: MemorySummarizer,
        check_interval_seconds: int = 3600,  # 1 hour
    ) -> None:
        self.summarizer = summarizer
        self.check_interval = check_interval_seconds
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._users: List[str] = []
    
    def register_user(self, user_key: str) -> None:
        """Register a user for scheduled summarization."""
        if user_key not in self._users:
            self._users.append(user_key)
    
    def start(self) -> None:
        """Start the scheduler."""
        if self._running:
            return
        
        self._running = True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
    
    def stop(self) -> None:
        """Stop the scheduler."""
        self._running = False
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)
            self._thread = None
    
    def _run_loop(self) -> None:
        """Main scheduler loop."""
        while self._running and not self._stop_event.is_set():
            try:
                self._check_and_run_tasks()
            except Exception:
                pass  # Log but continue
            
            self._stop_event.wait(timeout=self.check_interval)
    
    def _check_and_run_tasks(self) -> None:
        """Check if any scheduled tasks should run."""
        now = datetime.utcnow()
        
        # Check for daily digest time
        if now.hour == self.summarizer.config.daily_digest_hour:
            yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
            for user_key in self._users:
                try:
                    self.summarizer.generate_daily_digest(user_key, yesterday)
                except Exception:
                    pass
        
        # Cleanup expired data
        for user_key in self._users:
            try:
                self.summarizer.raw_lane.cleanup_expired(user_key)
                self.summarizer.fact_lane.cleanup_expired(user_key)
            except Exception:
                pass
