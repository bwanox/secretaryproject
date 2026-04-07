"""
Context fetchers for collecting different types of contextual information.
"""
from __future__ import annotations

import os
import time
import glob
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
import platform
try:
    import psutil  # type: ignore
except Exception:
    psutil = None  # type: ignore

from app.context.models import (
    TemporalContext,
    CalendarContext,
    FileContext,
    ConversationContext,
    SystemStateContext,
)


class TemporalContextFetcher:
    """Fetches temporal context information."""
    
    @staticmethod
    def fetch() -> TemporalContext:
        """Fetch current temporal context."""
        now = datetime.now()
        timezone = time.tzname[0] if hasattr(time, 'tzname') else "UTC"
        
        # Determine time of day
        hour = now.hour
        if 5 <= hour < 12:
            time_of_day = "morning"
        elif 12 <= hour < 17:
            time_of_day = "afternoon"
        elif 17 <= hour < 21:
            time_of_day = "evening"
        else:
            time_of_day = "night"
        
        return TemporalContext(
            current_time=now,
            timezone=timezone,
            day_of_week=now.strftime("%A"),
            is_weekend=now.weekday() >= 5,
            time_of_day=time_of_day,
        )


class CalendarContextFetcher:
    """Fetches calendar context information."""
    
    @staticmethod
    def fetch() -> Optional[CalendarContext]:
        """Fetch calendar context (placeholder - requires calendar integration)."""
        # TODO: Implement actual calendar integration
        # For now, return empty context
        return CalendarContext(
            today_events=[],
            upcoming_meetings=[],
            free_busy_status="unknown",
        )
    
    @staticmethod
    def fetch_from_google_calendar() -> Optional[CalendarContext]:
        """Fetch from Google Calendar (future implementation)."""
        # TODO: Implement Google Calendar API integration
        return None
    
    @staticmethod
    def fetch_from_local_calendar() -> Optional[CalendarContext]:
        """Fetch from local calendar (future implementation)."""
        # TODO: Implement local calendar integration
        return None


class FileContextFetcher:
    """Fetches file system context information."""
    
    def __init__(self, recent_hours: int = 24):
        self.recent_hours = recent_hours
        self.home_dir = Path.home()
        self.downloads_dir = self.home_dir / "Downloads"
        self.documents_dir = self.home_dir / "Documents"
    
    def fetch(self) -> FileContext:
        """Fetch file system context."""
        recent_files = self._get_recent_files()
        recent_folders = self._get_recent_folders()
        recent_downloads = self._get_recent_downloads()
        active_documents = self._get_active_documents()
        
        return FileContext(
            recent_files=recent_files,
            recent_folders=recent_folders,
            recent_downloads=recent_downloads,
            active_documents=active_documents,
        )
    
    def _get_recent_files(self) -> List[Dict[str, Any]]:
        """Get recently modified files."""
        cutoff_time = datetime.now() - timedelta(hours=self.recent_hours)
        recent_files = []
        
        # Scan common directories
        scan_dirs = [self.home_dir / "Documents", self.home_dir / "Desktop"]
        if self.downloads_dir.exists():
            scan_dirs.append(self.downloads_dir)
        
        for directory in scan_dirs:
            if not directory.exists():
                continue
                
            try:
                for file_path in directory.rglob("*"):
                    if file_path.is_file() and not file_path.name.startswith('.'):
                        try:
                            stat = file_path.stat()
                            modified_time = datetime.fromtimestamp(stat.st_mtime)
                            
                            if modified_time >= cutoff_time:
                                recent_files.append({
                                    "name": file_path.name,
                                    "path": str(file_path),
                                    "modified": modified_time.strftime("%Y-%m-%d %H:%M"),
                                    "size": stat.st_size,
                                    "type": file_path.suffix.lower(),
                                })
                        except (OSError, PermissionError):
                            continue
            except (OSError, PermissionError):
                continue
        
        # Sort by modification time (newest first)
        recent_files.sort(key=lambda x: x["modified"], reverse=True)
        return recent_files[:20]  # Limit to top 20
    
    def _get_recent_folders(self) -> List[Dict[str, Any]]:
        """Get recently modified folders."""
        cutoff_time = datetime.now() - timedelta(hours=self.recent_hours)
        recent_folders = []
        
        scan_dirs = [self.home_dir / "Documents", self.home_dir / "Desktop"]
        
        for directory in scan_dirs:
            if not directory.exists():
                continue
                
            try:
                for folder_path in directory.rglob("*"):
                    if folder_path.is_dir() and not folder_path.name.startswith('.'):
                        try:
                            stat = folder_path.stat()
                            modified_time = datetime.fromtimestamp(stat.st_mtime)
                            
                            if modified_time >= cutoff_time:
                                recent_folders.append({
                                    "name": folder_path.name,
                                    "path": str(folder_path),
                                    "modified": modified_time.strftime("%Y-%m-%d %H:%M"),
                                })
                        except (OSError, PermissionError):
                            continue
            except (OSError, PermissionError):
                continue
        
        # Sort by modification time (newest first)
        recent_folders.sort(key=lambda x: x["modified"], reverse=True)
        return recent_folders[:10]  # Limit to top 10
    
    def _get_recent_downloads(self) -> List[Dict[str, Any]]:
        """Get recent downloads."""
        if not self.downloads_dir.exists():
            return []
        
        cutoff_time = datetime.now() - timedelta(hours=self.recent_hours)
        downloads = []
        
        try:
            for file_path in self.downloads_dir.iterdir():
                if file_path.is_file() and not file_path.name.startswith('.'):
                    try:
                        stat = file_path.stat()
                        modified_time = datetime.fromtimestamp(stat.st_mtime)
                        
                        if modified_time >= cutoff_time:
                            downloads.append({
                                "name": file_path.name,
                                "path": str(file_path),
                                "modified": modified_time.strftime("%Y-%m-%d %H:%M"),
                                "size": stat.st_size,
                                "type": file_path.suffix.lower(),
                            })
                    except (OSError, PermissionError):
                        continue
        except (OSError, PermissionError):
            pass
        
        # Sort by modification time (newest first)
        downloads.sort(key=lambda x: x["modified"], reverse=True)
        return downloads[:10]  # Limit to top 10
    
    def _get_active_documents(self) -> List[Dict[str, Any]]:
        """Get active documents (recently opened/modified)."""
        # This is a simplified version - could be enhanced with:
        # - Application-specific recent file tracking
        # - OS-specific recent documents APIs
        # - File system watchers for real-time tracking
        
        recent_docs = []
        
        # Get recently modified documents from Documents folder
        if self.documents_dir.exists():
            try:
                for file_path in self.documents_dir.rglob("*"):
                    if file_path.is_file() and file_path.suffix.lower() in [
                        '.pdf', '.doc', '.docx', '.txt', '.md', '.rtf'
                    ]:
                        try:
                            stat = file_path.stat()
                            modified_time = datetime.fromtimestamp(stat.st_mtime)
                            
                            # Consider files modified in last 7 days as "active"
                            if modified_time >= datetime.now() - timedelta(days=7):
                                recent_docs.append({
                                    "name": file_path.name,
                                    "path": str(file_path),
                                    "modified": modified_time.strftime("%Y-%m-%d %H:%M"),
                                    "type": file_path.suffix.lower(),
                                })
                        except (OSError, PermissionError):
                            continue
            except (OSError, PermissionError):
                pass
        
        # Sort by modification time (newest first)
        recent_docs.sort(key=lambda x: x["modified"], reverse=True)
        return recent_docs[:10]  # Limit to top 10


class ConversationContextFetcher:
    """Fetches conversation context information."""
    
    def __init__(self, memory_manager=None):
        self.memory_manager = memory_manager
        self.recent_hours = 24
    
    def fetch(self, history: Optional[List[Dict[str, Any]]] = None) -> ConversationContext:
        """Fetch conversation context."""
        recent_requests = self._get_recent_requests(history)
        recent_goals = self._get_recent_goals(history)
        unfinished_tasks = self._get_unfinished_tasks()
        current_topic = self._get_current_topic(history)
        last_assistant_content = self._get_last_assistant_content(history)
        
        return ConversationContext(
            recent_requests=recent_requests,
            recent_goals=recent_goals,
            unfinished_tasks=unfinished_tasks,
            current_topic=current_topic,
            last_assistant_content=last_assistant_content,
        )
    
    def _get_recent_requests(self, history: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
        """Get recent user requests from history or memory."""
        items = []
        
        # 1. Try history first (live session)
        if history:
            # Take last 10 messages for immediate context
            for msg in history[-10:]:
                role = str(msg.get("role", "")).lower()
                content = str(msg.get("content", "") or msg.get("text", "")).strip()
                if content and role in ("user", "assistant"):
                    items.append({
                        "role": role,
                        "content": content,
                        "timestamp": msg.get("timestamp") or str(msg.get("created_at", "")),
                    })
        
        # 2. If no history or very short, try memory manager (persisted)
        if len(items) < 5 and self.memory_manager:
            try:
                # Assuming memory_manager has a method to get recent messages
                # If not, we'll just stick with what we have
                if hasattr(self.memory_manager, 'get_recent_messages'):
                    mem_messages = self.memory_manager.get_recent_messages(limit=10)
                    for msg in mem_messages:
                        # Avoid duplicates if some were already in history
                        content = str(msg.get("content", "")).strip()
                        if not any(item["content"] == content for item in items):
                            items.append({
                                "role": str(msg.get("role", "user")).lower(),
                                "content": content,
                                "timestamp": str(msg.get("created_at", "")),
                            })
            except Exception:
                pass
                
        return items
    
    def _get_recent_goals(self, history: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
        """Get recent goals from history or memory."""
        goals = []
        
        # 1. Try history
        if history:
            for msg in history[-10:]:
                if msg.get("role") == "user":
                    content = str(msg.get("content", "") or msg.get("text", "")).strip()
                    # A goal is usually a longer request
                    if len(content.split()) > 3:
                        goals.append({"goal": content})
        
        # 2. Try memory manager for high-level goals
        if not goals and self.memory_manager:
            try:
                if hasattr(self.memory_manager, 'get_user_goals'):
                    mem_goals = self.memory_manager.get_user_goals()
                    for goal in mem_goals:
                        goals.append({"goal": str(goal)})
            except Exception:
                pass
                
        return goals[:5]
    
    def _get_unfinished_tasks(self) -> List[Dict[str, Any]]:
        """Get unfinished tasks from memory."""
        return []
    
    def _get_current_topic(self, history: Optional[List[Dict[str, Any]]] = None) -> Optional[str]:
        """Get current conversation topic."""
        if not history:
            return None
        user_msgs = [m for m in history if m.get("role") == "user"]
        if user_msgs:
            return str(user_msgs[-1].get("content", ""))[:100]
        return None

    def _get_last_assistant_content(self, history: Optional[List[Dict[str, Any]]] = None) -> Optional[str]:
        """Extract the most recent assistant message content.

        This is essential for resolving referential commands like
        "make it into PDF" where "it" refers to the last thing the
        assistant produced.
        """
        if not history:
            return None
        for msg in reversed(history):
            role = str(msg.get("role", "")).lower()
            if role == "assistant":
                content = str(msg.get("content", "") or msg.get("text", "")).strip()
                if content:
                    return content
        return None



class SystemStateContextFetcher:
    """Fetches system state context information."""
    
    def __init__(self, agent_manager=None):
        self.agent_manager = agent_manager
    
    def fetch(self) -> SystemStateContext:
        """Fetch system state context."""
        active_agents = self._get_active_agents()
        running_tasks = self._get_running_tasks()
        failed_tasks = self._get_failed_tasks()
        pending_workflows = self._get_pending_workflows()
        system_health = self._get_system_health()
        
        return SystemStateContext(
            active_agents=active_agents,
            running_tasks=running_tasks,
            failed_tasks=failed_tasks,
            pending_workflows=pending_workflows,
            system_health=system_health,
        )
    
    def _get_active_agents(self) -> List[Dict[str, Any]]:
        """Get active agents from agent manager."""
        if not self.agent_manager:
            return []
        
        try:
            agents = self.agent_manager.list()
            active_agents = []
            
            for agent in agents:
                if hasattr(agent, 'state') and agent.state == "running":
                    active_agents.append({
                        "name": getattr(agent, 'name', 'Unknown'),
                        "goal": getattr(agent, 'goal', ''),
                        "id": getattr(agent, 'id', ''),
                        "state": getattr(agent, 'state', 'unknown'),
                    })
            
            return active_agents
        except Exception:
            return []
    
    def _get_running_tasks(self) -> List[Dict[str, Any]]:
        """Get running tasks."""
        # TODO: Integrate with task queue system
        # For now, return empty list
        return []
    
    def _get_failed_tasks(self) -> List[Dict[str, Any]]:
        """Get failed tasks."""
        # TODO: Integrate with task queue system
        # For now, return empty list
        return []
    
    def _get_pending_workflows(self) -> List[Dict[str, Any]]:
        """Get pending workflows."""
        # TODO: Integrate with workflow system
        # For now, return empty list
        return []
    
    def _get_system_health(self) -> str:
        """Get system health status."""
        try:
            if psutil is None:
                return "unknown"
            cpu_percent = psutil.cpu_percent(interval=0.5)
            memory = psutil.virtual_memory()
            if cpu_percent > 80 or memory.percent > 85:
                return "stressed"
            if cpu_percent > 60 or memory.percent > 70:
                return "busy"
            return "healthy"
        except Exception:
            return "unknown"
