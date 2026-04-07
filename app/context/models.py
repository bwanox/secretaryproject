"""
Context models and data structures for the context awareness system.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Union
import uuid


class ContextType(str, Enum):
    """Types of context information."""
    TEMPORAL = "temporal"
    CALENDAR = "calendar"
    FILE = "file"
    CONVERSATION = "conversation"
    SYSTEM_STATE = "system_state"


class ContextRelevance(float, Enum):
    """Context relevance scoring."""
    LOW = 0.3
    MEDIUM = 0.6
    HIGH = 0.8
    CRITICAL = 1.0


@dataclass
class ContextItem:
    """Individual context item with relevance scoring."""
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    type: ContextType = ContextType.TEMPORAL
    content: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)
    relevance_score: float = 0.5
    created_at: datetime = field(default_factory=datetime.utcnow)
    expires_at: Optional[datetime] = None
    
    def is_expired(self) -> bool:
        """Check if context item has expired."""
        if self.expires_at is None:
            return False
        return datetime.utcnow() > self.expires_at
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary representation."""
        return {
            "id": self.id,
            "type": self.type.value,
            "content": self.content,
            "metadata": self.metadata,
            "relevance_score": self.relevance_score,
            "created_at": self.created_at.isoformat(),
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
        }


@dataclass
class TemporalContext:
    """Temporal context information."""
    current_time: datetime
    timezone: str
    day_of_week: str
    is_weekend: bool
    time_of_day: str  # morning, afternoon, evening, night
    
    def to_context_items(self) -> List[ContextItem]:
        """Convert to context items."""
        items = []
        
        # Current time
        items.append(ContextItem(
            type=ContextType.TEMPORAL,
            content=f"Current time: {self.current_time.strftime('%A %H:%M')} ({self.time_of_day})",
            metadata={
                "timezone": self.timezone,
                "day_of_week": self.day_of_week,
                "is_weekend": self.is_weekend,
            },
            relevance_score=ContextRelevance.CRITICAL,
        ))
        
        return items


@dataclass
class CalendarContext:
    """Calendar context information."""
    today_events: List[Dict[str, Any]]
    upcoming_meetings: List[Dict[str, Any]]
    free_busy_status: str
    
    def to_context_items(self) -> List[ContextItem]:
        """Convert to context items."""
        items = []
        
        if self.today_events:
            events_summary = []
            for event in self.today_events[:5]:  # Top 5 events
                start_time = event.get("start_time", "")
                title = event.get("title", "")
                events_summary.append(f"- {start_time}: {title}")
            
            items.append(ContextItem(
                type=ContextType.CALENDAR,
                content=f"Today's schedule:\n" + "\n".join(events_summary),
                metadata={
                    "total_events": len(self.today_events),
                    "free_busy_status": self.free_busy_status,
                },
                relevance_score=ContextRelevance.HIGH,
            ))
        
        if self.upcoming_meetings:
            next_meeting = self.upcoming_meetings[0]
            items.append(ContextItem(
                type=ContextType.CALENDAR,
                content=f"Next meeting: {next_meeting.get('title', '')} at {next_meeting.get('start_time', '')}",
                metadata={
                    "meeting_count": len(self.upcoming_meetings),
                    "next_meeting_time": next_meeting.get("start_time"),
                },
                relevance_score=ContextRelevance.HIGH,
            ))
        
        return items


@dataclass
class FileContext:
    """File system context information."""
    recent_files: List[Dict[str, Any]]
    recent_folders: List[Dict[str, Any]]
    recent_downloads: List[Dict[str, Any]]
    active_documents: List[Dict[str, Any]]
    
    def to_context_items(self) -> List[ContextItem]:
        """Convert to context items."""
        items = []
        
        if self.recent_files:
            file_summary = []
            for file_info in self.recent_files[:5]:  # Top 5 files
                name = file_info.get("name", "")
                modified = file_info.get("modified", "")
                file_summary.append(f"- {name} (modified: {modified})")
            
            items.append(ContextItem(
                type=ContextType.FILE,
                content=f"Recent files:\n" + "\n".join(file_summary),
                metadata={
                    "total_recent_files": len(self.recent_files),
                    "file_types": list(set(f.get("type", "") for f in self.recent_files)),
                },
                relevance_score=ContextRelevance.MEDIUM,
            ))
        
        if self.active_documents:
            doc_summary = []
            for doc in self.active_documents[:3]:  # Top 3 active docs
                name = doc.get("name", "")
                doc_summary.append(f"- {name}")
            
            items.append(ContextItem(
                type=ContextType.FILE,
                content=f"Active documents:\n" + "\n".join(doc_summary),
                metadata={
                    "active_document_count": len(self.active_documents),
                },
                relevance_score=ContextRelevance.MEDIUM,
            ))
        
        return items


@dataclass
class ConversationContext:
    """Conversation context information."""
    recent_requests: List[Dict[str, Any]]
    recent_goals: List[Dict[str, Any]]
    unfinished_tasks: List[Dict[str, Any]]
    current_topic: Optional[str] = None
    last_assistant_content: Optional[str] = None
    
    def to_context_items(self) -> List[ContextItem]:
        """Convert to context items."""
        items = []

        # Surface the last assistant response prominently — this is the
        # content most likely referenced by "it" in commands like
        # "make it into PDF" or "save that as a document".
        if self.last_assistant_content:
            # Truncate to a reasonable length for the prompt
            preview = self.last_assistant_content[:2000]
            items.append(ContextItem(
                type=ContextType.CONVERSATION,
                content=f"[LAST ASSISTANT RESPONSE]\n{preview}",
                metadata={
                    "source": "last_assistant_message",
                    "full_length": len(self.last_assistant_content),
                },
                relevance_score=ContextRelevance.CRITICAL,
            ))
        
        if self.recent_requests:
            request_summary = []
            for request in self.recent_requests[:3]:  # Top 3 requests
                content = request.get("content", "")
                timestamp = request.get("timestamp", "")
                request_summary.append(f"- {content}")
            
            items.append(ContextItem(
                type=ContextType.CONVERSATION,
                content=f"Recent requests:\n" + "\n".join(request_summary),
                metadata={
                    "request_count": len(self.recent_requests),
                    "current_topic": self.current_topic,
                },
                relevance_score=ContextRelevance.HIGH,
            ))
        
        if self.unfinished_tasks:
            task_summary = []
            for task in self.unfinished_tasks[:3]:  # Top 3 unfinished tasks
                description = task.get("description", "")
                status = task.get("status", "")
                task_summary.append(f"- {description} ({status})")
            
            items.append(ContextItem(
                type=ContextType.CONVERSATION,
                content=f"Unfinished tasks:\n" + "\n".join(task_summary),
                metadata={
                    "unfinished_task_count": len(self.unfinished_tasks),
                },
                relevance_score=ContextRelevance.HIGH,
            ))
        
        return items


@dataclass
class SystemStateContext:
    """System state context information."""
    active_agents: List[Dict[str, Any]]
    running_tasks: List[Dict[str, Any]]
    failed_tasks: List[Dict[str, Any]]
    pending_workflows: List[Dict[str, Any]]
    system_health: str
    
    def to_context_items(self) -> List[ContextItem]:
        """Convert to context items."""
        items = []
        
        if self.active_agents:
            agent_summary = []
            for agent in self.active_agents[:3]:  # Top 3 active agents
                name = agent.get("name", "")
                goal = agent.get("goal", "")
                agent_summary.append(f"- {name}: {goal}")
            
            items.append(ContextItem(
                type=ContextType.SYSTEM_STATE,
                content=f"Active agents:\n" + "\n".join(agent_summary),
                metadata={
                    "active_agent_count": len(self.active_agents),
                    "system_health": self.system_health,
                },
                relevance_score=ContextRelevance.MEDIUM,
            ))
        
        if self.running_tasks:
            task_summary = []
            for task in self.running_tasks[:3]:  # Top 3 running tasks
                description = task.get("description", "")
                start_time = task.get("start_time", "")
                task_summary.append(f"- {description} (started: {start_time})")
            
            items.append(ContextItem(
                type=ContextType.SYSTEM_STATE,
                content=f"Running tasks:\n" + "\n".join(task_summary),
                metadata={
                    "running_task_count": len(self.running_tasks),
                },
                relevance_score=ContextRelevance.MEDIUM,
            ))
        
        return items


@dataclass
class ContextSnapshot:
    """Complete context snapshot for a given moment."""
    temporal: Optional[TemporalContext] = None
    calendar: Optional[CalendarContext] = None
    file: Optional[FileContext] = None
    conversation: Optional[ConversationContext] = None
    system_state: Optional[SystemStateContext] = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    limited_items: Optional[List[ContextItem]] = None
    
    def get_all_items(self) -> List[ContextItem]:
        """Get all context items from this snapshot."""
        if self.limited_items is not None:
            return list(self.limited_items)

        items = []
        
        if self.temporal:
            items.extend(self.temporal.to_context_items())
        if self.calendar:
            items.extend(self.calendar.to_context_items())
        if self.file:
            items.extend(self.file.to_context_items())
        if self.conversation:
            items.extend(self.conversation.to_context_items())
        if self.system_state:
            items.extend(self.system_state.to_context_items())
        
        return items
    
    def to_prompt_text(self, max_items: int = 10) -> str:
        """Convert to formatted text for LLM prompts."""
        items = self.get_all_items()
        
        # Sort by relevance score
        items.sort(key=lambda x: x.relevance_score, reverse=True)
        
        # Filter expired items
        items = [item for item in items if not item.is_expired()]
        
        # Limit to top items
        items = items[:max_items]
        
        if not items:
            return ""
        
        sections = {}
        for item in items:
            type_name = item.type.value.replace("_", " ").title()
            if type_name not in sections:
                sections[type_name] = []
            sections[type_name].append(item.content)
        
        parts = []
        for section_name, contents in sections.items():
            parts.append(f"### {section_name}")
            for content in contents:
                parts.append(content)
            parts.append("")  # Empty line between sections
        
        return "\n".join(parts).strip()
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary representation."""
        return {
            "temporal": self.temporal.__dict__ if self.temporal else None,
            "calendar": {
                "today_events": self.calendar.today_events,
                "upcoming_meetings": self.calendar.upcoming_meetings,
                "free_busy_status": self.calendar.free_busy_status,
            } if self.calendar else None,
            "file": {
                "recent_files": self.file.recent_files,
                "recent_folders": self.file.recent_folders,
                "recent_downloads": self.file.recent_downloads,
                "active_documents": self.file.active_documents,
            } if self.file else None,
            "conversation": {
                "recent_requests": self.conversation.recent_requests,
                "recent_goals": self.conversation.recent_goals,
                "unfinished_tasks": self.conversation.unfinished_tasks,
                "current_topic": self.conversation.current_topic,
            } if self.conversation else None,
            "system_state": {
                "active_agents": self.system_state.active_agents,
                "running_tasks": self.system_state.running_tasks,
                "failed_tasks": self.system_state.failed_tasks,
                "pending_workflows": self.system_state.pending_workflows,
                "system_health": self.system_state.system_health,
            } if self.system_state else None,
            "created_at": self.created_at.isoformat(),
        }
