"""
Context fetchers for collecting different types of contextual information.
"""
from __future__ import annotations

import platform
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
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


def _run_applescript(script: str, timeout: int = 4) -> str:
    """
    Shared AppleScript executor, mirroring DesktopController._run_applescript
    (app/automation/desktop.py) -- duplicated rather than imported to avoid
    app/context/ (a lightweight, independent subsystem) depending on the
    whole desktop-automation stack for one helper. Never raises; returns
    stdout ("OK" if empty) on success, or an "Error: ..." string on failure.
    """
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if result.returncode == 0:
            return result.stdout.strip() or "OK"
        return f"Error: {(result.stderr or result.stdout or '').strip() or 'unknown error'}"
    except subprocess.TimeoutExpired:
        return "Error: AppleScript timed out"
    except Exception as e:
        return f"Error: {e}"


class CalendarContextFetcher:
    """
    Fetches real calendar/reminders context via AppleScript (Calendar.app /
    Reminders.app) -- matches the pattern DesktopController.create_reminder/
    create_calendar_event already use for writing, rather than introducing a
    separate EventKit/PyObjC dependency for reading. Reading calendar/
    reminder DATA (unlike creating new items) requires the user to grant
    Calendar/Reminders access to whatever process runs this the first time
    it's invoked from a real interactive session -- see the "Calendar
    access" note in the project's audit notes. Every failure mode (no
    access yet, AppleScript timeout, non-macOS) degrades to the same empty
    context the old placeholder always returned, so callers never need to
    special-case this.
    """

    @staticmethod
    def fetch() -> Optional[CalendarContext]:
        """Fetch real calendar + reminders context from macOS Calendar.app/Reminders.app."""
        if platform.system() != "Darwin":
            return CalendarContext(today_events=[], upcoming_meetings=[], free_busy_status="unknown")

        today_events, is_busy = CalendarContextFetcher._fetch_today_events()
        upcoming = CalendarContextFetcher._fetch_pending_reminders()

        return CalendarContext(
            today_events=today_events,
            upcoming_meetings=upcoming,
            free_busy_status="busy" if is_busy else ("free" if today_events or upcoming else "unknown"),
        )

    @staticmethod
    def _fetch_today_events() -> Tuple[List[Dict[str, Any]], bool]:
        """
        Return (today's events, whether an event is happening right now).

        Deliberately avoids AppleScript's `whose` filter -- live-tested
        against a real 8-calendar, ~1300-event account and found it takes
        ~49s (Calendar.app evaluates the predicate against every event
        regardless of match count). Fetching only `start date` in bulk
        first (one cheap property across the whole calendar), then doing a
        targeted per-match fetch of summary/end date only for actual hits,
        measured at ~5s worst case on the same account -- a ~10x speedup.
        """
        script = """
        set nowDate to current date
        set todayStart to nowDate
        set time of todayStart to 0
        set todayEnd to todayStart + (1 * days)
        set isBusy to false
        set outputLines to {}
        tell application "Calendar"
            repeat with cal in calendars
                try
                    set evtStarts to start date of every event of cal
                    repeat with i from 1 to (count of evtStarts)
                        set evtStart to item i of evtStarts
                        if evtStart < todayEnd and evtStart >= todayStart then
                            set matchEvt to item i of (every event of cal)
                            set evtEnd to end date of matchEvt
                            if evtStart <= nowDate and evtEnd > nowDate then
                                set isBusy to true
                            end if
                            set startStr to (short date string of evtStart) & " " & (time string of evtStart)
                            set end of outputLines to (summary of matchEvt) & "|" & startStr
                        end if
                    end repeat
                end try
            end repeat
        end tell
        set AppleScript's text item delimiters to linefeed
        set eventsText to outputLines as string
        set AppleScript's text item delimiters to ""
        return (isBusy as string) & "###" & eventsText
        """
        raw = _run_applescript(script, timeout=10)
        if raw.startswith("Error:") or raw == "OK":
            return [], False

        is_busy_str, _, events_text = raw.partition("###")
        events: List[Dict[str, Any]] = []
        for line in events_text.splitlines():
            title, sep, start_str = line.partition("|")
            if not sep or not title.strip():
                continue
            events.append({"title": title.strip(), "start_time": start_str.strip()})
        return events, is_busy_str.strip().lower() == "true"

    @staticmethod
    def _fetch_pending_reminders() -> List[Dict[str, Any]]:
        """Return incomplete reminders across all lists (as 'upcoming_meetings'-shaped dicts for to_context_items)."""
        script = """
        set outputLines to {}
        tell application "Reminders"
            repeat with lst in lists
                try
                    set remNames to name of every reminder of lst
                    set remDone to completed of every reminder of lst
                    set remDue to due date of every reminder of lst
                    repeat with i from 1 to (count of remNames)
                        if (item i of remDone) is false then
                            set dueStr to ""
                            try
                                set thisDue to (item i of remDue)
                                if thisDue is not missing value then
                                    set dueStr to (short date string of thisDue) & " " & (time string of thisDue)
                                end if
                            end try
                            set end of outputLines to (item i of remNames) & "|" & dueStr
                        end if
                    end repeat
                end try
            end repeat
        end tell
        set AppleScript's text item delimiters to linefeed
        set remindersText to outputLines as string
        set AppleScript's text item delimiters to ""
        return remindersText
        """
        raw = _run_applescript(script)
        if raw.startswith("Error:") or raw == "OK":
            return []

        reminders: List[Dict[str, Any]] = []
        for line in raw.splitlines():
            title, sep, due_str = line.partition("|")
            if not sep or not title.strip():
                continue
            reminders.append({"title": title.strip(), "start_time": due_str.strip()})
        return reminders[:20]

    @staticmethod
    def fetch_imminent(lookahead_minutes: int = 15) -> List[Dict[str, Any]]:
        """
        Return calendar events / reminders starting within the next
        lookahead_minutes, each as {"title", "minutes_until", "kind"}.

        Does the "is this imminent" comparison with AppleScript's own date
        arithmetic (current date, "+ N minutes") rather than fetching a
        human-readable start_time string and parsing it back in Python --
        AppleScript's `short date string`/`time string` format is locale-
        dependent, confirmed live (constructing a test date by round-
        tripping a US-formatted string through `date "..."` silently
        produced a date two years off on this machine's locale). Comparing
        actual date values inside AppleScript sidesteps that entirely.

        Explicitly excludes the "Scheduled Reminders" calendar from the
        events half of the query -- reminders with a due date are mirrored
        into Calendar.app under that name, confirmed live by seeing a single
        test reminder appear as both an "event" and a "reminder" match
        without this exclusion, which would have caused a duplicate
        notification for the same underlying item.
        """
        script = f"""
        with timeout of 12 seconds
            set nowDate to current date
            set lookaheadEnd to nowDate + ({int(lookahead_minutes)} * minutes)
            set outputLines to {{}}
            tell application "Calendar"
                repeat with cal in calendars
                    if (name of cal) is not "Scheduled Reminders" then
                        try
                            set evtStarts to start date of every event of cal
                            repeat with i from 1 to (count of evtStarts)
                                set evtStart to item i of evtStarts
                                if evtStart >= nowDate and evtStart <= lookaheadEnd then
                                    set matchEvt to item i of (every event of cal)
                                    set minutesUntil to (evtStart - nowDate) / 60
                                    set end of outputLines to "event|" & (summary of matchEvt) & "|" & (minutesUntil as integer)
                                end if
                            end repeat
                        end try
                    end if
                end repeat
            end tell
            tell application "Reminders"
                repeat with lst in lists
                    try
                        set remNames to name of every reminder of lst
                        set remDone to completed of every reminder of lst
                        set remDue to due date of every reminder of lst
                        repeat with i from 1 to (count of remNames)
                            if (item i of remDone) is false then
                                set thisDue to (item i of remDue)
                                if thisDue is not missing value and thisDue >= nowDate and thisDue <= lookaheadEnd then
                                    set minutesUntil to (thisDue - nowDate) / 60
                                    set end of outputLines to "reminder|" & (item i of remNames) & "|" & (minutesUntil as integer)
                                end if
                            end if
                        end repeat
                    end try
                end repeat
            end tell
            set AppleScript's text item delimiters to linefeed
            set resultText to outputLines as string
            set AppleScript's text item delimiters to ""
            return resultText
        end timeout
        """
        raw = _run_applescript(script, timeout=12)
        if raw.startswith("Error:") or raw == "OK":
            return []

        items: List[Dict[str, Any]] = []
        for line in raw.splitlines():
            kind, _, rest = line.partition("|")
            title, sep, minutes_str = rest.partition("|")
            if not sep or not title.strip():
                continue
            try:
                minutes_until = int(minutes_str.strip())
            except ValueError:
                continue
            items.append({"title": title.strip(), "minutes_until": minutes_until, "kind": kind.strip() or "event"})
        return items

    @staticmethod
    def fetch_from_google_calendar() -> Optional[CalendarContext]:
        """Fetch from Google Calendar (future implementation, separate from the local-calendar path above)."""
        # TODO: Implement Google Calendar API integration
        return None

    @staticmethod
    def fetch_from_local_calendar() -> Optional[CalendarContext]:
        """Alias for fetch() -- kept for callers that want to be explicit about the source."""
        return CalendarContextFetcher.fetch()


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
