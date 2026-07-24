"""
Three-Lane Memory Architecture

Lanes:
- Raw: Immutable chat events with short retention policy
- Fact: Canonical facts with confidence, last_seen, source_refs, optional expires_at
- Summary: Session summaries, daily digests, rolling profile summaries

Summarization triggers:
- Session end
- Topic shift / inactivity window
- Daily scheduled digest

Retrieval budget:
- 1-2 identity/profile memories
- 2-3 task/context-relevant facts
- 1 recent conversational snippet
"""
from app.memory.config import (
    CATEGORY_KEYWORDS,
    MEMORY_CATEGORY_ORDER,
    PREFERENCE_REQUEST_KEYWORDS,
    FILTERED_REQUEST_PREFIXES,
    is_preference_request,
    should_skip_fact_extraction,
    get_categories_for_text,
)
from app.memory.models import (
    BeliefMemory,
    FactMemory,
    MemoryLane,
    RawMemory,
    RetrievalBudget,
    SummaryMemory,
    SummaryType,
    TaskMemory,
    TaskStatus,
    UserState,
)
from app.memory.embeddings import (
    EmbeddingProvider,
    embed_text,
    embed_texts,
    get_embedding_provider,
)
from app.memory.lanes import (
    BaseLane,
    BeliefLane,
    FactLane,
    RawLane,
    StateLane,
    SummaryLane,
    TaskLane,
)
from app.memory.retrieval import (
    BudgetedRetriever,
    ContextBuilder,
    RetrievedContext,
)
from app.memory.summarizer import (
    MemorySummarizer,
    SummarizationConfig,
    SummarizationScheduler,
)


__all__ = [
    # Config
    "CATEGORY_KEYWORDS",
    "MEMORY_CATEGORY_ORDER",
    "PREFERENCE_REQUEST_KEYWORDS",
    "FILTERED_REQUEST_PREFIXES",
    "is_preference_request",
    "should_skip_fact_extraction",
    "get_categories_for_text",
    # Models
    "BeliefMemory",
    "FactMemory",
    "MemoryLane",
    "RawMemory",
    "RetrievalBudget",
    "SummaryMemory",
    "SummaryType",
    "TaskMemory",
    "TaskStatus",
    "UserState",
    # Embeddings
    "EmbeddingProvider",
    "embed_text",
    "embed_texts",
    "get_embedding_provider",
    # Lanes
    "BaseLane",
    "BeliefLane",
    "FactLane",
    "RawLane",
    "SummaryLane",
    "TaskLane",
    # Retrieval
    "BudgetedRetriever",
    "ContextBuilder",
    "RetrievedContext",
    # Summarization
    "MemorySummarizer",
    "SummarizationConfig",
    "SummarizationScheduler",
]


class MemorySystem:
    """
    High-level interface for the three-lane memory system.
    
    Usage:
        memory = MemorySystem(user_key="default")
        
        # Store raw chat event
        memory.record_message(role="user", content="Hello!")
        
        # Retrieve context for prompt
        context = memory.get_context_for_prompt("What should I work on?")
        
        # End session (triggers summarization)
        memory.end_session()
    """
    
    def __init__(
        self,
        user_key: str = "default",
        budget: RetrievalBudget | None = None,
        summarization_config: SummarizationConfig | None = None,
    ) -> None:
        self.user_key = user_key
        
        # Initialize lanes
        self.raw_lane = RawLane()
        self.fact_lane = FactLane()
        self.summary_lane = SummaryLane()
        self.belief_lane = BeliefLane()
        self.state_lane = StateLane()
        self.task_lane = TaskLane()

        # Initialize retriever
        self.retriever = BudgetedRetriever(
            raw_lane=self.raw_lane,
            fact_lane=self.fact_lane,
            summary_lane=self.summary_lane,
            belief_lane=self.belief_lane,
            state_lane=self.state_lane,
            task_lane=self.task_lane,
            budget=budget,
        )
        
        # Initialize summarizer
        self.summarizer = MemorySummarizer(
            raw_lane=self.raw_lane,
            fact_lane=self.fact_lane,
            summary_lane=self.summary_lane,
            config=summarization_config,
        )
        
        # Initialize context builder
        self.context_builder = ContextBuilder(
            retriever=self.retriever,
        )
    
    def set_llm_generator(self, generator) -> None:
        """Set LLM generator for summarization."""
        self.summarizer.set_llm_generator(generator)
    
    def record_message(
        self,
        role: str,
        content: str,
        source: str = "gui",
        metadata: dict | None = None,
    ) -> str:
        """
        Record a chat message to the raw lane.
        Returns the memory ID.
        """
        session_id = self.summarizer.get_or_create_session(self.user_key)
        
        memory = RawMemory(
            user_key=self.user_key,
            role=role,
            content=content,
            source=source,
            session_id=session_id,
            metadata=metadata or {},
        )
        
        return self.raw_lane.store(memory)
    
    def add_fact(
        self,
        content: str,
        categories: list[str],
        importance: int = 0,
        expires_at=None,
    ) -> tuple[FactMemory, bool]:
        """
        Add a fact to the fact lane.
        Merges with existing similar fact if found.
        Returns (fact, is_new) tuple.
        """
        return self.fact_lane.merge_or_create(
            user_key=self.user_key,
            content=content,
            categories=categories,
            importance=importance,
            expires_at=expires_at,
        )

    def add_task(
        self,
        content: str,
        due_at=None,
        priority: int = 0,
    ) -> TaskMemory:
        """Add an open task/goal to the task lane."""
        task = TaskMemory(
            user_key=self.user_key,
            content=content,
            due_at=due_at,
            priority=priority,
        )
        self.task_lane.store(task)
        return task

    def complete_task(self, task_id: str) -> bool:
        """Mark a task done. Returns False if the task wasn't found."""
        return self.task_lane.mark_done(self.user_key, task_id)

    def list_open_tasks(self, limit: int = 20) -> list[TaskMemory]:
        """List open tasks for this user."""
        return self.task_lane.list_open(self.user_key, limit=limit)

    def get_context_for_prompt(
        self,
        query: str,
        system_instructions: str | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> dict:
        """
        Get complete context for LLM prompt.
        
        Returns dict with:
        - system_context: Combined system instructions + memory context
        - history: Trimmed conversation history
        - memory_context: Retrieved memory context object
        """
        return self.context_builder.build(
            user_key=self.user_key,
            query=query,
            history=history,
            system_instructions=system_instructions,
        )
    
    def retrieve_context(self, query: str) -> RetrievedContext:
        """Retrieve memory context for a query."""
        return self.retriever.retrieve(self.user_key, query)
    
    def end_session(self) -> str | None:
        """End current session and trigger summarization."""
        return self.summarizer.end_session(self.user_key)
    
    def generate_daily_digest(self, date_key: str | None = None) -> str | None:
        """Generate daily digest for the specified date."""
        return self.summarizer.generate_daily_digest(self.user_key, date_key)
    
    def update_profile_summary(self) -> str | None:
        """Update the rolling profile summary."""
        return self.summarizer.update_profile_summary(self.user_key)
    
    def cleanup(self) -> dict[str, int]:
        """Clean up expired data from all lanes."""
        return {
            "raw_deleted": self.raw_lane.cleanup_expired(self.user_key),
            "facts_deleted": self.fact_lane.cleanup_expired(self.user_key),
        }
