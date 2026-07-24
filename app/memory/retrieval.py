"""
Budgeted memory retrieval for the 3-lane architecture.

Retrieval policy:
- 1-2 identity/profile memories
- 2-3 task/context-relevant facts
- 1 recent conversational snippet

Ensures memory context stays within budget while maximizing relevance.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from app.memory.models import (
    RetrievalBudget,
)
from app.memory.lanes import BeliefLane, FactLane, RawLane, StateLane, SummaryLane, TaskLane
from app.core.token_manager import count_tokens

logger = logging.getLogger(__name__)


@dataclass
class RetrievedContext:
    """Container for retrieved memory context."""
    user_state: Optional[Dict[str, Any]]
    identity_memories: List[Dict[str, Any]]
    task_facts: List[Dict[str, Any]]
    beliefs: List[Dict[str, Any]]
    recent_conversation: List[Dict[str, Any]]
    open_tasks: List[Dict[str, Any]]
    total_tokens: int

    def to_prompt_text(self) -> str:
        """Format retrieved context for LLM prompt."""
        parts = []

        if self.user_state:
            parts.append("### Current User State")
            s = self.user_state
            parts.append(f"- Mentally: {s.get('mentally')}, Emotionally: {s.get('emotionally')}, Physically: {s.get('physically')}")

        if self.identity_memories:
            parts.append("\n### User Profile")
            for mem in self.identity_memories:
                parts.append(f"- {mem.get('content', '')}")

        if self.beliefs:
            parts.append("\n### Core Beliefs (Interpreted)")
            for belief in self.beliefs:
                parts.append(f"- {belief.get('content', '')}")

        if self.task_facts:
            parts.append("\n### Relevant Context (Observed)")
            for fact in self.task_facts:
                confidence = fact.get("confidence", 0.5)
                content = fact.get("content", "")
                if confidence >= 0.7:
                    parts.append(f"- {content}")
                else:
                    parts.append(f"- {content} (uncertain)")

        if self.open_tasks:
            parts.append("\n### Open Tasks")
            for task in self.open_tasks:
                due = task.get("due_at")
                content = task.get("content", "")
                parts.append(f"- {content}" + (f" (due {due})" if due else ""))

        if self.recent_conversation:
            parts.append("\n### Recent Conversation")
            for conv in self.recent_conversation:
                parts.append(conv.get("content", ""))

        return "\n".join(parts)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "user_state": self.user_state,
            "identity_memories": self.identity_memories,
            "task_facts": self.task_facts,
            "beliefs": self.beliefs,
            "recent_conversation": self.recent_conversation,
            "open_tasks": self.open_tasks,
            "total_tokens": self.total_tokens,
        }


class BudgetedRetriever:
    """
    Retrieves memory context within a defined budget.
    
    Budget allocation:
    - Current user state (mentally/emotionally/physically)
    - 1-2 identity/profile memories (from fact lane + profile summary)
    - 1-2 core beliefs (from belief lane)
    - 2-3 task/context-relevant facts (from fact lane, scored by relevance)
    - 1 recent conversational snippet (from summary lane or raw lane)
    """
    
    DEFAULT_BUDGET = RetrievalBudget(
        identity_profile=2,
        task_context_facts=3,
        beliefs=2,
        recent_conversation=1,
        max_total_tokens=500,
    )
    
    def __init__(
        self,
        raw_lane: RawLane,
        fact_lane: FactLane,
        summary_lane: SummaryLane,
        belief_lane: BeliefLane,
        state_lane: StateLane,
        task_lane: Optional[TaskLane] = None,
        budget: Optional[RetrievalBudget] = None,
    ) -> None:
        self.raw_lane = raw_lane
        self.fact_lane = fact_lane
        self.summary_lane = summary_lane
        self.belief_lane = belief_lane
        self.state_lane = state_lane
        self.task_lane = task_lane
        self.budget = budget or self._load_budget_from_env()

    def _load_budget_from_env(self) -> RetrievalBudget:
        """Load budget configuration from environment."""
        return RetrievalBudget(
            identity_profile=int(os.getenv("MEMORY_BUDGET_IDENTITY", "2")),
            task_context_facts=int(os.getenv("MEMORY_BUDGET_FACTS", "3")),
            beliefs=int(os.getenv("MEMORY_BUDGET_BELIEFS", "2")),
            recent_conversation=int(os.getenv("MEMORY_BUDGET_CONVERSATION", "1")),
            open_tasks=int(os.getenv("MEMORY_BUDGET_TASKS", "3")),
            max_total_tokens=int(os.getenv("MEMORY_BUDGET_MAX_TOKENS", "500")),
        )
    
    def retrieve(
        self,
        user_key: str,
        query: str,
        budget_override: Optional[RetrievalBudget] = None,
    ) -> RetrievedContext:
        """
        Retrieve memory context for a query within budget.
        
        Args:
            user_key: User identifier
            query: Current query/prompt for context relevance
            budget_override: Optional budget to use instead of default
        
        Returns:
            RetrievedContext with allocated memories
        """
        budget = budget_override or self.budget
        total_tokens = 0

        try:
            # 0. Retrieve user state
            user_state_obj = self.state_lane.get_current(user_key)
            user_state = user_state_obj.to_dict() if user_state_obj else None

            # 1. Retrieve identity/profile memories
            identity_memories, identity_tokens = self._retrieve_identity(
                user_key, budget.identity_profile, budget.max_total_tokens
            )
            total_tokens += identity_tokens
            remaining_tokens = budget.max_total_tokens - total_tokens

            # 2. Retrieve core beliefs
            beliefs, belief_tokens = self._retrieve_beliefs(
                user_key, query, budget.beliefs, remaining_tokens
            )
            total_tokens += belief_tokens
            remaining_tokens = budget.max_total_tokens - total_tokens

            # 3. Retrieve task/context-relevant facts
            task_facts, facts_tokens = self._retrieve_task_facts(
                user_key, query, budget.task_context_facts, remaining_tokens
            )
            total_tokens += facts_tokens
            remaining_tokens = budget.max_total_tokens - total_tokens

            # 4. Retrieve recent conversation
            recent_conversation, conv_tokens = self._retrieve_recent_conversation(
                user_key, budget.recent_conversation, remaining_tokens
            )
            total_tokens += conv_tokens
            remaining_tokens = budget.max_total_tokens - total_tokens

            # 5. Retrieve open tasks
            open_tasks, task_tokens = self._retrieve_tasks(
                user_key, budget.open_tasks, remaining_tokens
            )
            total_tokens += task_tokens
        except Exception:
            logger.warning("Memory retrieval failed (Qdrant unavailable?); returning empty context", exc_info=True)
            return RetrievedContext(
                user_state=None,
                identity_memories=[],
                task_facts=[],
                beliefs=[],
                recent_conversation=[],
                open_tasks=[],
                total_tokens=0,
            )

        return RetrievedContext(
            user_state=user_state,
            identity_memories=identity_memories,
            task_facts=task_facts,
            beliefs=beliefs,
            recent_conversation=recent_conversation,
            open_tasks=open_tasks,
            total_tokens=total_tokens,
        )

    def _retrieve_tasks(
        self,
        user_key: str,
        limit: int,
        max_chars: int,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Retrieve open tasks/goals, highest priority first, within budget."""
        if self.task_lane is None or limit <= 0:
            return [], 0

        tasks = []
        total_chars = 0
        for task in self.task_lane.list_open(user_key, limit=limit):
            if len(tasks) >= limit:
                break
            content = task.content.strip()
            if not content or len(content) + total_chars > max_chars:
                continue
            tasks.append(task.to_dict())
            total_chars += len(content)
        return tasks, total_chars

    def _retrieve_beliefs(
        self,
        user_key: str,
        query: str,
        limit: int,
        max_tokens: int,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Retrieve core beliefs relevant to query."""
        beliefs = []
        total_tokens = 0
        
        if not query.strip():
            # If no query, just get top beliefs
            search_results = [(b, 1.0) for b in self.belief_lane.list_all(user_key, limit=limit)]
        else:
            search_results = self.belief_lane.search(
                user_key=user_key,
                query=query,
                limit=limit,
                min_confidence=0.5,
            )
            
        for belief, score in search_results:
            if len(beliefs) >= limit:
                break
            
            content = belief.content.strip()
            tokens = count_tokens(content)
            if tokens + total_tokens > max_tokens:
                continue
                
            beliefs.append({
                "type": "belief",
                "content": content,
                "confidence": belief.confidence,
                "relevance_score": score,
            })
            total_tokens += tokens
            
        return beliefs, total_tokens
    
    def _retrieve_identity(
        self,
        user_key: str,
        limit: int,
        max_tokens: int,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Retrieve identity/profile memories."""
        memories = []
        total_tokens = 0
        
        # First, try to get the profile summary
        profile = self.summary_lane.get_profile_summary(user_key)
        if profile and profile.content:
            content = profile.content.strip()
            tokens = count_tokens(content)
            if tokens + total_tokens <= max_tokens:
                memories.append({
                    "type": "profile_summary",
                    "content": content,
                    "created_at": profile.created_at.isoformat() if profile.created_at else None,
                })
                total_tokens += tokens
        
        # Then get identity facts
        if len(memories) < limit:
            identity_facts = self.fact_lane.get_identity_facts(
                user_key, limit=limit - len(memories) + 2
            )
            
            for fact in identity_facts:
                if len(memories) >= limit:
                    break
                content = fact.content.strip()
                tokens = count_tokens(content)
                if tokens + total_tokens > max_tokens:
                    continue
                
                # Avoid duplicates with profile summary
                if memories and content in memories[0].get("content", ""):
                    continue
                
                memories.append({
                    "type": "identity_fact",
                    "content": content,
                    "confidence": fact.confidence,
                    "categories": fact.categories,
                    "last_seen": fact.last_seen.isoformat() if fact.last_seen else None,
                })
                total_tokens += tokens
        
        return memories, total_tokens
    
    def _retrieve_task_facts(
        self,
        user_key: str,
        query: str,
        limit: int,
        max_tokens: int,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Retrieve task/context-relevant facts based on query."""
        facts = []
        total_tokens = 0
        
        if not query.strip():
            return facts, total_tokens
        
        # Search for relevant facts
        search_results = self.fact_lane.search(
            user_key=user_key,
            query=query,
            limit=limit * 2,  # Over-fetch for filtering
            min_confidence=0.3,
        )
        
        # Filter out identity categories (already retrieved)
        identity_categories = set(self.fact_lane.IDENTITY_CATEGORIES)
        
        for fact, score in search_results:
            if len(facts) >= limit:
                break
            
            # Skip if primarily identity
            fact_categories = set(fact.categories)
            if fact_categories and fact_categories.issubset(identity_categories):
                continue
            
            content = fact.content.strip()
            tokens = count_tokens(content)
            if tokens + total_tokens > max_tokens:
                continue
            
            facts.append({
                "type": "context_fact",
                "content": content,
                "confidence": fact.confidence,
                "categories": fact.categories,
                "relevance_score": score,
                "importance": fact.importance,
                "last_seen": fact.last_seen.isoformat() if fact.last_seen else None,
            })
            total_tokens += tokens
        
        return facts, total_tokens
    
    def _retrieve_recent_conversation(
        self,
        user_key: str,
        limit: int,
        max_chars: int,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Retrieve recent conversational context."""
        conversations = []
        total_chars = 0
        
        # First try recent session summaries
        session_summaries = self.summary_lane.get_recent_session_summaries(
            user_key, limit=limit + 1
        )
        
        for summary in session_summaries:
            if len(conversations) >= limit:
                break
            
            content = summary.content.strip()
            if len(content) + total_chars > max_chars:
                # Truncate if needed
                available = max_chars - total_chars
                if available > 50:
                    content = content[:available - 3] + "..."
                else:
                    continue
            
            conversations.append({
                "type": "session_summary",
                "content": content,
                "session_id": summary.session_id,
                "created_at": summary.created_at.isoformat() if summary.created_at else None,
            })
            total_chars += len(content)
        
        # If no summaries, try recent raw entries
        if not conversations:
            recent_raw = self.raw_lane.get_recent(user_key, hours=24, limit=5)
            
            for raw in recent_raw:
                if len(conversations) >= limit:
                    break
                
                content = f"{raw.role.capitalize()}: {raw.content.strip()}"
                if len(content) + total_chars > max_chars:
                    continue
                
                conversations.append({
                    "type": "recent_message",
                    "content": content,
                    "role": raw.role,
                    "created_at": raw.created_at.isoformat() if raw.created_at else None,
                })
                total_chars += len(content)
        
        return conversations, total_chars
    
    def get_context_for_prompt(
        self,
        user_key: str,
        query: str,
    ) -> str:
        """
        Convenience method to get formatted context string for LLM prompt.
        """
        context = self.retrieve(user_key, query)
        return context.to_prompt_text()


class ContextBuilder:
    """
    Builds complete context for LLM prompts by combining:
    - Memory retrieval
    - System instructions
    - Conversation history
    """
    
    def __init__(
        self,
        retriever: BudgetedRetriever,
        max_history_messages: int = 10,
        max_total_context_tokens: int = 1000,
    ) -> None:
        self.retriever = retriever
        self.max_history_messages = max_history_messages
        self.max_total_context_tokens = max_total_context_tokens
    
    def build(
        self,
        user_key: str,
        query: str,
        history: Optional[List[Dict[str, str]]] = None,
        system_instructions: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Build complete context for LLM prompt.
        
        Returns dict with:
        - system_context: Combined system instructions + memory context
        - history: Trimmed conversation history
        - memory_context: Retrieved memory context object
        """
        # Retrieve memory context
        memory_context = self.retriever.retrieve(user_key, query)
        memory_text = memory_context.to_prompt_text()
        
        # Build system context
        system_parts = []
        if system_instructions:
            system_parts.append(system_instructions)
        if memory_text:
            system_parts.append("\n## Memory Context\n" + memory_text)
        
        system_context = "\n\n".join(system_parts) if system_parts else None
        
        # Trim history to fit budget
        sys_tokens = count_tokens(system_context or "")
        trimmed_history = self._trim_history(
            history or [],
            self.max_total_context_tokens - sys_tokens,
        )
        
        return {
            "system_context": system_context,
            "history": trimmed_history,
            "memory_context": memory_context,
        }
    
    def _trim_history(
        self,
        history: List[Dict[str, str]],
        max_tokens: int,
    ) -> List[Dict[str, str]]:
        """Trim history to fit within token budget."""
        if not history:
            return []
        
        # Take most recent messages first
        recent = [m for m in history][-self.max_history_messages:]
        
        # Calculate total tokens
        total = sum(count_tokens(m.get("content", "")) for m in recent)
        
        while total > max_tokens and len(recent) > 1:
            removed = recent.pop(0)
            total -= count_tokens(removed.get("content", ""))

        return recent
