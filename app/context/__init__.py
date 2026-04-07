"""
Context Awareness System

Provides contextual information to agents for improved decision-making:
- Temporal context (current time, day, timezone)
- Calendar context (today's schedule, meetings)
- File context (recent files, folders, downloads)
- Conversation context (recent requests, goals, tasks)
- System state context (active agents, running tasks)

Architecture:
AgentManager
    ↓
ContextManager
    ↓
TaskAgent
    ↓
Planner
"""

from app.context.manager import ContextManager
from app.context.controller import ContextController, ContextSection
from app.context.fetchers import (
    TemporalContextFetcher,
    CalendarContextFetcher,
    FileContextFetcher,
    ConversationContextFetcher,
    SystemStateContextFetcher,
)
from app.context.models import (
    ContextSnapshot,
    ContextItem,
    ContextType,
    ContextRelevance,
)

__all__ = [
    "ContextManager",
    "ContextController",
    "ContextSection",
    "TemporalContextFetcher",
    "CalendarContextFetcher", 
    "FileContextFetcher",
    "ConversationContextFetcher",
    "SystemStateContextFetcher",
    "ContextSnapshot",
    "ContextItem",
    "ContextType",
    "ContextRelevance",
]
