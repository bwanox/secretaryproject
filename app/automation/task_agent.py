"""
Phase 2: Observe-Act Agent Loop (TaskAgent)

A generic agent that performs complex multi-step desktop automation
by repeatedly observing the screen, asking the LLM what to do next,
executing one action, and verifying the result — just like a human.

This replaces the "generate all steps upfront and run blindly" pattern
with an intelligent loop that reacts to what's actually on screen.

Architecture:
    1. Capture screen state (Phase 1 ScreenStateCapture)
    2. Send state + goal + history to LLM
    3. LLM returns ONE action (or "done" / "stuck")
    4. Execute action via existing dispatcher
    5. Wait, capture new screen state
    6. Repeat until done/stuck/max iterations

Integration:
    Called from SecretaryService.run_automation_from_prompt() when the
    task is detected as complex / multi-step.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple
import difflib

from pydantic import ValidationError, TypeAdapter

from app.automation.actions import AutomationAction
from app.automation.screen_state import ScreenState, ScreenStateCapture
from app.automation.semantic_actions import is_semantic_action, expand_semantic_action

try:
    from app.automation.wait_conditions import (
        WaitResult,
        wait_for_text,
        wait_for_any_text,
        wait_for_app,
        wait_for_change,
        wait_for_element,
        wait_for_regex,
        assert_text_visible,
        assert_app_active,
        assert_text_not_visible,
        retry_action,
        check_screen,
        _text_matches,
    )
    WAIT_CONDITIONS_AVAILABLE = True
except Exception:
    WAIT_CONDITIONS_AVAILABLE = False

try:
    from app.automation.procedure_memory import (
        ProcedureMemory,
        RecallResult,
        ReplayResult,
        adapt_procedure,
        extract_template,
    )
    PROCEDURE_MEMORY_AVAILABLE = True
except Exception:
    PROCEDURE_MEMORY_AVAILABLE = False


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

@dataclass
class AgentStep:
    """Record of a single observe-act cycle."""
    iteration: int
    screen_state_summary: str  # condensed state sent to LLM
    llm_response: str  # raw LLM output
    parsed_action: Optional[Dict[str, Any]] = None
    action_result: str = ""
    success: bool = False
    time: str = ""  # formatted time string (HH:MM:SS)
    duration_ms: float = 0.0
    timeline: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentResult:
    """Final result of the agent loop."""
    success: bool
    summary: str
    steps: List[AgentStep] = field(default_factory=list)
    total_iterations: int = 0
    total_duration_ms: float = 0.0
    goal: str = ""
    learned_procedure: Optional[List[Dict[str, Any]]] = None  # for Phase 4


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_MAX_ITERATIONS = 20
DEFAULT_STEP_DELAY = 1.0  # seconds between steps for UI to settle
DEFAULT_VISION_ENABLED = os.getenv("SECRETARY_VISION_ENABLED", "false").lower() in (
    "true", "1", "yes", "on",
)
DEFAULT_FULL_CAPTURE_INTERVAL = int(os.getenv("TASK_AGENT_FULL_CAPTURE_INTERVAL", "3") or "3")
REPAIR_MAX_ATTEMPTS = 2
SEMANTIC_MIN_SCORE = float(os.getenv("TASK_AGENT_SEMANTIC_MIN_SCORE", "0.12"))
SCREEN_CHANGE_MIN_DELTA = float(os.getenv("TASK_AGENT_SCREEN_CHANGE_MIN_DELTA", "0.08"))
DEFAULT_PLANNING_ENABLED = os.getenv("TASK_AGENT_PLANNING_ENABLED", "true").lower() in (
    "true", "1", "yes", "on",
)
REPLAN_MAX_ATTEMPTS = int(os.getenv("TASK_AGENT_REPLAN_MAX", "1") or "1")

ALLOWED_ACTIONS: Tuple[str, ...] = (
    "open_app",
    "focus_app",
    "close_app",
    "click_text",
    "click_icon",
    "click_at",
    "type_text",
    "press_key",
    "press_hotkey",
    "scroll",
    "open_url",
    "browser.click_text",
    "browser.click_selector",
    "browser.fill_field",
    "browser.press_key",
    "browser.set_file_input",
    "browser.scrape",
    "get_weather",
    "play_music",
    "stop_music",
    "set_volume",
    "wait",
    "wait_for_text",
    "wait_for_app",
    "wait_for_change",
    "assert_text",
    "assert_app",
    "screenshot",
    "login_to_website",
    "download_file",
    "send_email",
    "post_message",
    "upload_file",
    "fill_form",
    "reset_password",
    "done",
    "stuck",
    "run_procedure",
)
ALLOWED_ACTIONS_SET = set(ALLOWED_ACTIONS)

AGENT_SYSTEM_PROMPT = """You are an intelligent desktop automation agent. You control a macOS computer to accomplish tasks step by step, exactly like a human sitting at the keyboard.

CURRENT SCREEN STATE:
{screen_state}

NOTE: Screen state includes OCR text, detected UI elements, accessibility snapshots, and (if a browser is active) DOM and accessibility summaries.

TASK GOAL: {goal}

STEPS COMPLETED SO FAR:
{history}

CURRENT PLAN (remaining steps; follow unless it is invalid):
{plan}

TIME ELAPSED SINCE LAST ACTION: {time_since_last_action:.1f} seconds
(Use this to decide if you need to wait longer for results to load)

{dedup_warning}

TARGET APP LOCK:
You are currently operating inside: {target_app_context}
You must NOT switch applications unless explicitly required by the goal.

REASONING FORMAT (ReAct):
Thought: Briefly explain what you observe on screen and the sub-task you will execute next.
Action: One short natural-language description of the action you will take.
Then output ONLY the JSON action object for the next step.

AVAILABLE ACTIONS:
- Open an app: {{"action": "open_app", "application": "App Name"}}
- Bring an app to the foreground: {{"action": "focus_app", "application": "App Name"}}
- Click on visible text: {{"action": "click_text", "text": "exact label to click"}}
- Click on a UI element/icon: {{"action": "click_icon", "name": "icon description"}}
- Click at coordinates: {{"action": "click_at", "x": 100, "y": 200}}
- Type text into the focused field: {{"action": "type_text", "text": "text to type"}}
- Press a single key (Enter, Space, Escape, Tab, etc.): {{"action": "press_key", "key": "return"}}
- Press keyboard shortcut: {{"action": "press_hotkey", "keys": ["command", "v"]}}
- Scroll: {{"action": "scroll", "amount": -300}}
- Wait for something to load: {{"action": "wait", "seconds": 2, "reason": "waiting for page to load"}}
- Wait until specific text appears: {{"action": "wait_for_text", "text": "Search", "timeout": 8}}
- Wait until an app is active: {{"action": "wait_for_app", "app": "Spotify", "timeout": 5}}
- Wait until screen changes: {{"action": "wait_for_change", "timeout": 5}}
- Check if text is visible now: {{"action": "assert_text", "text": "Now Playing"}}
- Check if an app is active now: {{"action": "assert_app", "app": "Chrome"}}
- Take a screenshot to observe: {{"action": "screenshot"}}
- Open a URL: {{"action": "open_url", "url": "https://..."}}
- Browser click by text: {{"action": "browser.click_text", "text": "Sign in"}}
- Browser click by selector: {{"action": "browser.click_selector", "selector": "button[type=submit]"}}
- Browser fill a field: {{"action": "browser.fill_field", "field": "Email", "value": "me@example.com"}}
- Browser press a key: {{"action": "browser.press_key", "key": "Enter"}}
- Browser upload a file: {{"action": "browser.set_file_input", "path": "/path/file.pdf", "field": "Upload"}}
- Browser scrape a page: {{"action": "browser.scrape", "url": "https://example.com", "item_selector": ".result", "fields": {{"title": "h2", "link": "a"}},"max_items": 10}}
- Get weather: {{"action": "get_weather", "location": "San Francisco"}}
- Resume/toggle music (NO specific content): {{"action": "play_music", "application": "Spotify"}}
- Stop music: {{"action": "stop_music", "application": "Spotify"}}
- Set volume: {{"action": "set_volume", "level": 50}}
- Close an app: {{"action": "close_app", "application": "App Name"}}
SEMANTIC ACTIONS (preferred when applicable):
- Log into a site: {{"action": "login_to_website", "url": "https://example.com", "username": "me", "password": "secret"}}
- Download a file: {{"action": "download_file", "url": "https://example.com/file.pdf", "link_text": "Download"}}
- Send an email: {{"action": "send_email", "to": "a@b.com", "subject": "Hi", "body": "..." }}
- Post a message: {{"action": "post_message", "app": "slack", "channel": "#general", "text": "..." }}
- Upload a file: {{"action": "upload_file", "url": "https://example.com/upload", "path": "/path/file.pdf", "field": "Upload"}}
- Fill a form: {{"action": "fill_form", "url": "https://example.com/form", "fields": {{"Name": "Ada", "Email": "a@b.com"}}, "submit": true}}
- Reset a password: {{"action": "reset_password", "url": "https://example.com/login", "email": "a@b.com"}}
DRIVER ACTIONS (preferred for known apps):
- Safari: {{"action": "safari.open_url", "url": "https://example.com"}}
- Chrome: {{"action": "chrome.search", "query": "something"}}
- Finder: {{"action": "finder.open_path", "path": "~/Downloads"}}
- Notes: {{"action": "notes.create_note", "text": "..." }}
- Calendar: {{"action": "calendar.create_event", "title": "Meeting", "date": "tomorrow", "time": "3pm"}}
- Mail: {{"action": "mail.compose", "to": "a@b.com", "subject": "Hi", "body": "...", "send": false}}
- Messages: {{"action": "messages.send", "to": "Name", "text": "..."}}

TOOLS REGISTRY:
- open_app(app) → start target app
- focus_app(app) → foreground running app
- click_text(text) → click exact visible label
- click_icon(name) → click icon by description
- click_at(x,y) → click coordinates
- type_text(text) → type into focused input
- press_hotkey(keys) → send shortcut
- press_key(key) → single key press
- scroll(amount) → scroll vertically in pixels
- open_url(url) → navigate browser to a URL
- browser.click_text(text) → click text in the browser DOM
- browser.click_selector(selector) → click a CSS selector in the browser DOM
- browser.fill_field(field, value) → fill a browser input by label/placeholder
- browser.press_key(key) → press a key in the browser
 - browser.set_file_input(path, field|selector) → upload a file via input[type=file]
Think: map sub-goals to tools explicitly before choosing the next action.

LEARNED MACRO TOOLS:
- Replay a stored successful procedure immediately (skip planning): {{"action": "run_procedure", "goal": "play mind over matter playlist on spotify"}}

SPECIAL RESPONSES:
- Task completed: {{"action": "done", "summary": "what was accomplished"}}
- Cannot proceed: {{"action": "stuck", "reason": "why you can't continue"}}

TASK DECOMPOSITION — THINK STEP BY STEP:
Before choosing an action, mentally break the goal into sub-tasks. For example:
  "open safari and open a new window and open youtube and enter first video"
  → Sub-tasks: 1) open Safari  2) new window (Cmd+N)  3) navigate to youtube.com  4) click first video
Execute ONE sub-task per step. Move to the next sub-task only after the current one succeeds.

CRITICAL RULES — READ CAREFULLY:
1. Return ONLY a single JSON object for the NEXT action. No markdown, no extra text.
2. LOOK at the screen state carefully — what app is active? What text is visible?
3. Use click_text with the EXACT text shown on screen (case-sensitive).
4. After every action, the next iteration shows you the updated screen — READ IT.
5. If the screen didn't change after an action, try a DIFFERENT approach — DO NOT repeat the same action with the same parameters.
6. If the goal is already achieved (based on screen state), return done immediately.
7. Maximum {max_iterations} iterations. Be efficient — NEVER repeat an action that already succeeded.
8. ABSOLUTELY NEVER issue the same action with the same parameters twice in a row.
   - If open_app already succeeded for "Spotify", do NOT call open_app "Spotify" again.
   - Instead use focus_app to bring it to the foreground, or proceed to the next step.
9. If you already opened an app successfully (shown as [✓] in history), it IS running.
   The Active App in screen state may still show a different app — that's normal.
   Use focus_app to bring your target app to the foreground, then continue.
10. If click_text fails or doesn't achieve what you wanted, try a DIFFERENT approach:
   - Use click_at with coordinates if you can see the target's position
   - Use click_icon for buttons/icons instead of their text labels
   - Use press_hotkey for keyboard shortcuts
   - Use a different, more specific text string that uniquely identifies the target
11. TEMPORAL REASONING:
   - If you just typed text or clicked a button and the screen hasn't changed much, but less than 2 seconds have passed, consider using wait_for_change to give it time to load.
   - If results are not loading after a reasonable time, try a different search or refresh (Cmd+R).
   - Consider the EXPECTED RESULT of your last action. If it hasn't happened yet and time elapsed is short, wait.

COMMON macOS KEYBOARD SHORTCUTS (use press_hotkey):
- New window: ["command", "n"]
- New tab: ["command", "t"]
- Close tab/window: ["command", "w"]
- Address bar (Safari/Chrome): ["command", "l"]
- Find/Search: ["command", "f"]
- Refresh page: ["command", "r"]
- Go back: ["command", "["]
- Go forward: ["command", "]"]
- Select all: ["command", "a"]
- Copy: ["command", "c"]
- Paste: ["command", "v"]
- Undo: ["command", "z"]
- Switch between windows of same app: ["command", "`"]
- Minimize: ["command", "m"]

BROWSER NAVIGATION (Safari / Chrome):
- To go to a URL: press_hotkey ["command", "l"] to focus address bar, then type_text the URL, then press_key "return"
- Alternatively: use open_url to go directly to a URL
- To open a new window: press_hotkey ["command", "n"]
- To open a new tab: press_hotkey ["command", "t"]
- To click the first video on YouTube: look for the video title text in the visible text list and click_text on it. If the title is long, use just enough text to uniquely identify it. You can also use click_at if you see coordinates of thumbnails.
- YouTube videos are arranged vertically. The first/top video result is the one closest to the top of the page.

NAVIGATION STRATEGY — HOW TO FIND & PLAY SPECIFIC CONTENT:
11. NEVER use play_music with a query to find specific playlists, albums, or songs.
    play_music ONLY resumes whatever is currently loaded — it cannot search or navigate.
12. To play a SPECIFIC playlist/album/song, you MUST navigate manually:
    a) Open the app (open_app) — ONLY ONCE, never repeat
    b) Use focus_app to make sure the app window is in the foreground
    c) Wait for it to activate (wait_for_app with timeout 5)
    d) Use the search shortcut: Spotify → Cmd+K, Chrome → Cmd+L, Finder → Cmd+Shift+G
    e) Type the search query (type_text)
    f) Press Enter or wait for results (press_key "return" or wait_for_change)
    g) READ the screen — find the correct result in the visible text
    h) Click on the EXACT matching result text (click_text)
    i) Wait for the page to load (wait_for_change)
    j) Start playback: click Play/Shuffle button or press Space
    k) Verify playback started, then return done

IMPORTANT APP-SPECIFIC SHORTCUTS:
13. Spotify search: press_hotkey ["command", "k"] opens the search bar directly.
    After typing your search, press Enter, then wait for results.
14. After opening an app, if the Active App in screen state still shows a different app,
    use focus_app to bring it to the foreground before doing anything else.
15. After clicking something that loads new content, use wait_for_change or wait_for_text.
16. When you see search results or a list of items, pick the FIRST result or the one whose
    text BEST MATCHES the goal. Use the exact text visible on screen.
17. If you need to take a photo (Photo Booth, camera apps): open the app, wait for
    it to load, then look for a capture/shutter button and click it.

STRATEGY WHEN STUCK:
18. If an action failed, DO NOT retry it identically. Instead:
    - Try a keyboard shortcut alternative (e.g., Cmd+N instead of clicking "New Window")
    - Try click_at with coordinates instead of click_text
    - Try scrolling to reveal hidden content
    - Try a completely different approach to achieve the same sub-goal

Return only the JSON action object:"""

PLAN_SYSTEM_PROMPT = """You are a desktop automation planner. Produce a concise ordered plan of actions to achieve the goal. Return a pure JSON array of action objects, no extra text.

CURRENT SCREEN STATE:
{screen_state}

TASK GOAL: {goal}

ALLOWED ACTIONS:
- {{"action": "open_app", "application": "Spotify"}}
- {{"action": "focus_app", "application": "Spotify"}}
- {{"action": "click_text", "text": "Search"}}
- {{"action": "click_icon", "name": "play button"}}
- {{"action": "click_at", "x": 100, "y": 200}}
- {{"action": "type_text", "text": "violin playlist"}}
- {{"action": "press_key", "key": "return"}}
- {{"action": "press_hotkey", "keys": ["command", "k"]}}
- {{"action": "scroll", "amount": -300}}
- {{"action": "open_url", "url": "https://example.com"}}
- {{"action": "browser.click_text", "text": "Sign in"}}
- {{"action": "browser.click_selector", "selector": "button[type=submit]"}}
- {{"action": "browser.fill_field", "field": "Email", "value": "me@example.com"}}
- {{"action": "browser.press_key", "key": "Enter"}}
- {{"action": "browser.set_file_input", "path": "/path/file.pdf", "field": "Upload"}}
- {{"action": "browser.scrape", "url": "https://example.com", "item_selector": ".result", "fields": {{"title": "h2", "link": "a"}},"max_items": 10}}
- {{"action": "get_weather", "location": "current location"}}
- {{"action": "wait_for_app", "app": "Spotify", "timeout": 5}}
- {{"action": "wait_for_text", "text": "Search", "timeout": 8}}
- {{"action": "wait_for_change", "timeout": 6}}
- {{"action": "assert_text", "text": "Playing"}}
- {{"action": "done", "summary": "what was accomplished"}}
SEMANTIC ACTIONS (use when it saves multiple steps):
- {{"action": "login_to_website", "url": "https://example.com", "username": "me", "password": "secret"}}
- {{"action": "download_file", "url": "https://example.com/file.pdf", "link_text": "Download"}}
- {{"action": "send_email", "to": "a@b.com", "subject": "Hi", "body": "..."}}
- {{"action": "post_message", "app": "slack", "channel": "#general", "text": "..."}}
- {{"action": "upload_file", "url": "https://example.com/upload", "path": "/path/file.pdf", "field": "Upload"}}
- {{"action": "fill_form", "url": "https://example.com/form", "fields": {{"Name": "Ada", "Email": "a@b.com"}}, "submit": true}}
- {{"action": "reset_password", "url": "https://example.com/login", "email": "a@b.com"}}
DRIVER ACTIONS (use when target app is known to reduce steps):
- {{"action": "safari.open_url", "url": "https://example.com"}}
- {{"action": "chrome.search", "query": "something"}}
- {{"action": "finder.open_path", "path": "~/Downloads"}}
- {{"action": "notes.create_note", "text": "..." }}
- {{"action": "calendar.create_event", "title": "Meeting", "date": "tomorrow", "time": "3pm"}}
- {{"action": "mail.compose", "to": "a@b.com", "subject": "Hi", "body": "...", "send": false}}

PLANNING RULES:
- Plan 3-8 steps maximum.
- Use wait_for_app after open_app.
- Use a search hotkey when available before type_text.
- Use press_key 'return' after typing searches.
- Prefer click_text on exact visible labels for search results or play.
- End with done when the goal is achieved.

Return only the JSON array."""


# ---------------------------------------------------------------------------
# TaskAgent
# ---------------------------------------------------------------------------

class PlannerAgent:
    def __init__(self, parent: "TaskAgent") -> None:
        self._p = parent
    def generate_plan(self, goal: str, state_text: str) -> List[Dict[str, Any]]:
        return self._p._generate_plan(goal, state_text)

class AppDriver:
    app_name: str = ""
    def __init__(self, parent: "TaskAgent") -> None:
        self._p = parent
    def supported_actions(self) -> Tuple[str, ...]:
        return tuple()
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        return ""
    def _do(self, parsed: Dict[str, Any]) -> str:
        cmd = self._p._translate_to_dispatcher_command(parsed)
        if cmd is not None:
            return self._p._execute(cmd)
        return self._p._handle_agent_action(parsed)
    def _ensure_app(self, name: str) -> None:
        _ = self._do({"action": "open_app", "application": name})
        if WAIT_CONDITIONS_AVAILABLE:
            try:
                wait_for_app(name, capture=self._p._screen_capture, timeout=6.0, interval=0.5)
            except Exception:
                pass
    def _hotkey(self, keys: List[str]) -> None:
        _ = self._do({"action": "press_hotkey", "keys": keys})
    def _type(self, text: str) -> None:
        _ = self._do({"action": "type_text", "text": text})
    def _key(self, key: str) -> None:
        _ = self._do({"action": "press_key", "key": key})

class SpotifyDriver(AppDriver):
    app_name = "Spotify"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("spotify.play_playlist", "spotify.search", "spotify.play", "spotify.pause", "spotify.next_track")
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a in ("spotify.play_playlist", "spotify.search", "spotify.play", "spotify.pause", "spotify.next_track", "play_music"):
            return True
        if "spotify" in g or lock == "spotify":
            return a in ("open_app", "focus_app", "press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        a = str(action.get("action", "")).strip().lower()
        if a == "spotify.play_playlist" or a == "spotify.search" or a == "play_music":
            query = str(action.get("query") or action.get("playlist") or "").strip()
            self._ensure_app("Spotify")
            self._hotkey(["command", "k"])
            if query:
                self._type(query)
                self._key("return")
            return "Driver executed: Spotify search/play"
        if a == "spotify.play":
            self._ensure_app("Spotify")
            self._key("space")
            return "Driver executed: Spotify play/pause"
        if a == "spotify.pause":
            self._ensure_app("Spotify")
            self._key("space")
            return "Driver executed: Spotify play/pause"
        if a == "spotify.next_track":
            self._ensure_app("Spotify")
            self._hotkey(["command", "right"])
            return "Driver executed: Spotify next track"
        return "Driver executed: Spotify"

class SafariDriver(AppDriver):
    app_name = "Safari"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("safari.open_url", "safari.search", "safari.new_tab", "safari.close_tab", "safari.reload")
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("safari."):
            return True
        if "safari" in g or lock == "safari":
            return a in ("open_url", "press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        a = str(action.get("action", "")).strip().lower()
        self._ensure_app("Safari")
        if a == "safari.open_url":
            url = str(action.get("url") or "").strip()
            self._hotkey(["command", "l"])
            self._type(url)
            self._key("return")
            return "Driver executed: Safari open_url"
        if a == "safari.search":
            q = str(action.get("query") or "").strip()
            self._hotkey(["command", "l"])
            self._type(q)
            self._key("return")
            return "Driver executed: Safari search"
        if a == "safari.new_tab":
            self._hotkey(["command", "t"])
            return "Driver executed: Safari new_tab"
        if a == "safari.close_tab":
            self._hotkey(["command", "w"])
            return "Driver executed: Safari close_tab"
        if a == "safari.reload":
            self._hotkey(["command", "r"])
            return "Driver executed: Safari reload"
        return "Driver executed: Safari"

class ChromeDriver(AppDriver):
    app_name = "Google Chrome"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("chrome.open_url", "chrome.search", "chrome.new_tab", "chrome.close_tab", "chrome.reload")
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("chrome."):
            return True
        if "chrome" in g or lock in ("chrome", "google chrome"):
            return a in ("open_url", "press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        a = str(action.get("action", "")).strip().lower()
        self._ensure_app("Google Chrome")
        if a == "chrome.open_url":
            url = str(action.get("url") or "").strip()
            self._hotkey(["command", "l"])
            self._type(url)
            self._key("return")
            return "Driver executed: Chrome open_url"
        if a == "chrome.search":
            q = str(action.get("query") or "").strip()
            self._hotkey(["command", "l"])
            self._type(q)
            self._key("return")
            return "Driver executed: Chrome search"
        if a == "chrome.new_tab":
            self._hotkey(["command", "t"])
            return "Driver executed: Chrome new_tab"
        if a == "chrome.close_tab":
            self._hotkey(["command", "w"])
            return "Driver executed: Chrome close_tab"
        if a == "chrome.reload":
            self._hotkey(["command", "r"])
            return "Driver executed: Chrome reload"
        return "Driver executed: Chrome"

class FinderDriver(AppDriver):
    app_name = "Finder"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("finder.open_path", "finder.search", "finder.new_window", "finder.reveal_file")
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("finder."):
            return True
        if "finder" in g or lock == "finder":
            return a in ("open_file", "press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        a = str(action.get("action", "")).strip().lower()
        self._ensure_app("Finder")
        if a == "finder.open_path":
            path = str(action.get("path") or "").strip()
            self._hotkey(["command", "shift", "g"])
            self._type(path)
            self._key("return")
            return "Driver executed: Finder open_path"
        if a == "finder.search":
            q = str(action.get("query") or "").strip()
            self._hotkey(["command", "f"])
            self._type(q)
            self._key("return")
            return "Driver executed: Finder search"
        if a == "finder.new_window":
            self._hotkey(["command", "n"])
            return "Driver executed: Finder new_window"
        if a == "finder.reveal_file":
            path = str(action.get("path") or "").strip()
            if path:
                _ = self._do({"action": "open_file", "path": path})
            return "Driver executed: Finder reveal_file"
        return "Driver executed: Finder"

class NotesDriver(AppDriver):
    app_name = "Notes"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("notes.create_note", "notes.search_notes", "notes.append_note")
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("notes."):
            return True
        if "notes" in g or lock == "notes":
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        a = str(action.get("action", "")).strip().lower()
        self._ensure_app("Notes")
        if a == "notes.create_note":
            text = str(action.get("text") or "").strip()
            self._hotkey(["command", "n"])
            if text:
                self._type(text)
            return "Driver executed: Notes create_note"
        if a == "notes.search_notes":
            q = str(action.get("query") or "").strip()
            self._hotkey(["command", "f"])
            self._type(q)
            self._key("return")
            return "Driver executed: Notes search_notes"
        if a == "notes.append_note":
            text = str(action.get("text") or "").strip()
            if text:
                self._type(text)
            return "Driver executed: Notes append_note"
        return "Driver executed: Notes"

class CalendarDriver(AppDriver):
    app_name = "Calendar"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("calendar.create_event",)
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("calendar."):
            return True
        if "calendar" in g or lock == "calendar":
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        self._ensure_app("Calendar")
        a = str(action.get("action", "")).strip().lower()
        if a == "calendar.create_event":
            title = str(action.get("title") or "").strip()
            date = str(action.get("date") or "").strip()
            time_str = str(action.get("time") or "").strip()
            self._hotkey(["command", "n"])
            text = title
            if date or time_str:
                text = f"{title} {date} {time_str}".strip()
            if text:
                self._type(text)
                self._key("return")
            return "Driver executed: Calendar create_event"
        return "Driver executed: Calendar"

class RemindersDriver(AppDriver):
    app_name = "Reminders"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("reminders.add_reminder",)
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("reminders."):
            return True
        if "reminders" in g or lock == "reminders":
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        self._ensure_app("Reminders")
        a = str(action.get("action", "")).strip().lower()
        if a == "reminders.add_reminder":
            text = str(action.get("text") or action.get("title") or "").strip()
            self._hotkey(["command", "n"])
            if text:
                self._type(text)
                self._key("return")
            return "Driver executed: Reminders add_reminder"
        return "Driver executed: Reminders"

class MailDriver(AppDriver):
    app_name = "Mail"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("mail.compose",)
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("mail."):
            return True
        if "mail" in g or lock == "mail":
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        self._ensure_app("Mail")
        a = str(action.get("action", "")).strip().lower()
        if a == "mail.compose":
            to = str(action.get("to") or "").strip()
            subject = str(action.get("subject") or "").strip()
            body = str(action.get("body") or "").strip()
            self._hotkey(["command", "n"])
            if to:
                self._type(to)
            self._key("tab")
            if subject:
                self._type(subject)
            self._key("tab")
            if body:
                self._type(body)
            if bool(action.get("send")):
                self._hotkey(["command", "shift", "d"])
            return "Driver executed: Mail compose"
        return "Driver executed: Mail"

class MessagesDriver(AppDriver):
    app_name = "Messages"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("messages.send",)
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("messages."):
            return True
        if "messages" in g or lock == "messages":
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        self._ensure_app("Messages")
        a = str(action.get("action", "")).strip().lower()
        if a == "messages.send":
            to = str(action.get("to") or "").strip()
            text = str(action.get("text") or "").strip()
            self._hotkey(["command", "n"])
            if to:
                self._type(to)
                self._key("return")
            self._key("tab")
            if text:
                self._type(text)
                self._key("return")
            return "Driver executed: Messages send"
        return "Driver executed: Messages"

class TerminalDriver(AppDriver):
    app_name = "Terminal"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("terminal.run",)
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("terminal."):
            return True
        if "terminal" in g or lock == "terminal":
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        self._ensure_app("Terminal")
        a = str(action.get("action", "")).strip().lower()
        if a == "terminal.run":
            cmd_text = str(action.get("command") or "").strip()
            if cmd_text:
                self._type(cmd_text)
                self._key("return")
            return "Driver executed: Terminal run"
        return "Driver executed: Terminal"

class SystemSettingsDriver(AppDriver):
    app_name = "System Settings"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("settings.open", "settings.search")
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("settings."):
            return True
        if "system settings" in g or "settings" in g or lock in ("system settings", "settings"):
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        self._ensure_app("System Settings")
        a = str(action.get("action", "")).strip().lower()
        if a in ("settings.open", "settings.search"):
            q = str(action.get("query") or action.get("name") or "").strip()
            if q:
                self._hotkey(["command", "f"])
                self._type(q)
                self._key("return")
            return "Driver executed: System Settings search"
        return "Driver executed: System Settings"

class PreviewDriver(AppDriver):
    app_name = "Preview"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("preview.open_file",)
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        if a.startswith("preview."):
            return True
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        a = str(action.get("action", "")).strip().lower()
        if a == "preview.open_file":
            path = str(action.get("path") or "").strip()
            if path:
                _ = self._do({"action": "open_file", "path": path})
            return "Driver executed: Preview open_file"
        return "Driver executed: Preview"

class PhotosDriver(AppDriver):
    app_name = "Photos"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("photos.search",)
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("photos."):
            return True
        if "photos" in g or lock == "photos":
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        self._ensure_app("Photos")
        a = str(action.get("action", "")).strip().lower()
        if a == "photos.search":
            q = str(action.get("query") or "").strip()
            if q:
                self._hotkey(["command", "f"])
                self._type(q)
                self._key("return")
            return "Driver executed: Photos search"
        return "Driver executed: Photos"

class VSCodeDriver(AppDriver):
    app_name = "Visual Studio Code"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("vscode.quick_open", "vscode.search", "vscode.new_file")
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("vscode."):
            return True
        if "vscode" in g or "visual studio code" in g or lock in ("vscode", "visual studio code"):
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        self._ensure_app("Visual Studio Code")
        a = str(action.get("action", "")).strip().lower()
        if a == "vscode.quick_open":
            q = str(action.get("query") or "").strip()
            self._hotkey(["command", "p"])
            if q:
                self._type(q)
                self._key("return")
            return "Driver executed: VSCode quick_open"
        if a == "vscode.search":
            q = str(action.get("query") or "").strip()
            self._hotkey(["command", "shift", "f"])
            if q:
                self._type(q)
                self._key("return")
            return "Driver executed: VSCode search"
        if a == "vscode.new_file":
            self._hotkey(["command", "n"])
            return "Driver executed: VSCode new_file"
        return "Driver executed: VSCode"

class XcodeDriver(AppDriver):
    app_name = "Xcode"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("xcode.search",)
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("xcode."):
            return True
        if "xcode" in g or lock == "xcode":
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        self._ensure_app("Xcode")
        a = str(action.get("action", "")).strip().lower()
        if a == "xcode.search":
            q = str(action.get("query") or "").strip()
            self._hotkey(["command", "shift", "f"])
            if q:
                self._type(q)
                self._key("return")
            return "Driver executed: Xcode search"
        return "Driver executed: Xcode"

class SlackDriver(AppDriver):
    app_name = "Slack"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("slack.search", "slack.message")
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("slack."):
            return True
        if "slack" in g or lock == "slack":
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        self._ensure_app("Slack")
        a = str(action.get("action", "")).strip().lower()
        if a == "slack.search":
            q = str(action.get("query") or "").strip()
            self._hotkey(["command", "k"])
            if q:
                self._type(q)
                self._key("return")
            return "Driver executed: Slack search"
        if a == "slack.message":
            to = str(action.get("to") or "").strip()
            text = str(action.get("text") or "").strip()
            self._hotkey(["command", "k"])
            if to:
                self._type(to)
                self._key("return")
            if text:
                self._type(text)
                self._key("return")
            return "Driver executed: Slack message"
        return "Driver executed: Slack"

class TeamsDriver(AppDriver):
    app_name = "Microsoft Teams"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("teams.search", "teams.message")
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("teams."):
            return True
        if "teams" in g or lock == "teams":
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        self._ensure_app("Microsoft Teams")
        a = str(action.get("action", "")).strip().lower()
        if a == "teams.search":
            q = str(action.get("query") or "").strip()
            self._hotkey(["command", "k"])
            if q:
                self._type(q)
                self._key("return")
            return "Driver executed: Teams search"
        if a == "teams.message":
            to = str(action.get("to") or "").strip()
            text = str(action.get("text") or "").strip()
            self._hotkey(["command", "k"])
            if to:
                self._type(to)
                self._key("return")
            if text:
                self._type(text)
                self._key("return")
            return "Driver executed: Teams message"
        return "Driver executed: Teams"

class ContactsDriver(AppDriver):
    app_name = "Contacts"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("contacts.search",)
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = (goal or "").lower()
        lock = (app_lock or "").lower()
        if a.startswith("contacts."):
            return True
        if "contacts" in g or lock == "contacts":
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        self._ensure_app("Contacts")
        a = str(action.get("action", "")).strip().lower()
        if a == "contacts.search":
            q = str(action.get("query") or "").strip()
            self._hotkey(["command", "f"])
            if q:
                self._type(q)
                self._key("return")
            return "Driver executed: Contacts search"
        return "Driver executed: Contacts"

class DriverRouter:
    def __init__(self, parent: "TaskAgent") -> None:
        self._p = parent
        self._drivers: List[AppDriver] = [
            FinderDriver(parent),
            SafariDriver(parent),
            ChromeDriver(parent),
            VSCodeDriver(parent),
            XcodeDriver(parent),
            MailDriver(parent),
            MessagesDriver(parent),
            CalendarDriver(parent),
            NotesDriver(parent),
            RemindersDriver(parent),
            ContactsDriver(parent),
            PhotosDriver(parent),
            PreviewDriver(parent),
            SystemSettingsDriver(parent),
            TerminalDriver(parent),
            SpotifyDriver(parent),
        ]
    def list_actions(self) -> List[str]:
        actions: List[str] = []
        for d in self._drivers:
            try:
                actions.extend(list(d.supported_actions()))
            except Exception:
                pass
        return sorted(set(a for a in actions if a))
    def supports(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        for d in self._drivers:
            if d.can_handle(action, goal, app_lock):
                return True
        return False
    def execute(self, action: Dict[str, Any], goal: str, app_lock: str) -> str:
        for d in self._drivers:
            if d.can_handle(action, goal, app_lock):
                return d.execute(action)
        cmd = self._p._translate_to_dispatcher_command(action)
        if cmd is not None:
            return self._p._execute(cmd)
        return self._p._handle_agent_action(action)

class ExecutionAgent:
    def __init__(self, parent: "TaskAgent") -> None:
        self._p = parent
    def execute(self, parsed: Dict[str, Any]) -> Tuple[str, Optional[Dict[str, Any]]]:
        goal = getattr(self._p, "_current_goal", "")
        lock = getattr(self._p, "_target_app_lock", "")
        if self._p._driver_router.supports(parsed, goal, lock):
            res = self._p._driver_router.execute(parsed, goal, lock)
            return res, None
        cmd = self._p._translate_to_dispatcher_command(parsed)
        if cmd is not None:
            res = self._p._execute(cmd)
            return res, cmd
        res = self._p._handle_agent_action(parsed)
        return res, None

class VerifierAgent:
    def __init__(self, parent: "TaskAgent") -> None:
        self._p = parent
    def verify(self, prev_state: ScreenState, parsed: Dict[str, Any], action_result: str, dispatcher_cmd: Optional[Dict[str, Any]]) -> Tuple[bool, str, Optional[ScreenState], float]:
        try:
            new_state = self._p._screen_capture.capture_lightweight()
        except Exception:
            new_state = None
        if new_state is None:
            return False, action_result, None, 0.0
        delta = self._p._screen_change_confidence(prev_state, new_state)
        conf = self._p._compute_action_confidence(prev_state, new_state, parsed, action_result, delta)
        if conf < 0.5:
            if WAIT_CONDITIONS_AVAILABLE and dispatcher_cmd is not None:
                try:
                    retry_res = retry_action(lambda: self._p._execute(dispatcher_cmd), attempts=1, delay=0.6)
                except Exception:
                    retry_res = action_result
                try:
                    new_state2 = self._p._screen_capture.capture_lightweight()
                    delta2 = self._p._screen_change_confidence(prev_state, new_state2)
                    conf2 = self._p._compute_action_confidence(prev_state, new_state2, parsed, str(retry_res), delta2)
                    if conf2 >= 0.5:
                        self._p._update_ui_cache_from_state(parsed, new_state2)
                        return True, str(retry_res), new_state2, conf2
                except Exception:
                    pass
            return False, f"{action_result} (Low confidence={conf:.2f})", new_state, conf
        self._p._update_ui_cache_from_state(parsed, new_state)
        return True, action_result, new_state, conf

class TaskAgent:
    """
    Observe-Act agent loop for complex multi-step desktop automation.

    The agent repeatedly:
      1. Observes the screen (OCR, active app, UI elements)
      2. Sends state + goal + history to LLM
      3. Executes the returned action
      4. Checks result, loops

    Usage:
        agent = TaskAgent(
            llm_generator=my_llm_func,
            action_executor=my_executor_func,
            desktop_controller=dc,
        )
        result = agent.run("play the mind over matter playlist on spotify")
    """

    def __init__(
        self,
        llm_generator: Callable[[str, Optional[str]], str],
        action_executor: Callable[[Dict[str, Any]], str],
        desktop_controller: Any = None,
        max_iterations: int = DEFAULT_MAX_ITERATIONS,
        step_delay: float = DEFAULT_STEP_DELAY,
        enable_vision: bool = DEFAULT_VISION_ENABLED,
        browser_state_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        governor: Any = None,
        event_emitter: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        procedure_memory: Any = None,
        planning_enabled: Optional[bool] = None,
        replan_limit: Optional[int] = None,
    ) -> None:
        self._llm = llm_generator
        self._execute = action_executor
        self._desktop = desktop_controller
        self._max_iterations = max_iterations
        self._step_delay = step_delay
        self._governor = governor
        self._emit = event_emitter
        self._procedure_memory = procedure_memory
        self._browser_state_provider = browser_state_provider
        self._planned_actions: List[Dict[str, Any]] = []
        self._planning_enabled = DEFAULT_PLANNING_ENABLED if planning_enabled is None else bool(planning_enabled)
        self._replan_limit = REPLAN_MAX_ATTEMPTS if replan_limit is None else max(0, int(replan_limit))
        self._replan_attempts = 0
        self._screen_capture = ScreenStateCapture(
            desktop_controller=desktop_controller,
            enable_ocr=True,
            enable_yolo=bool(desktop_controller),
            enable_ai_description=enable_vision,
            browser_state_provider=browser_state_provider,
        )
        self._full_capture_interval = max(1, DEFAULT_FULL_CAPTURE_INTERVAL)
        # Track repeated states for stuck detection
        self._state_hashes: List[str] = []
        # Track successful actions to prevent repeating them
        self._completed_actions: List[str] = []
        # Track failed actions so LLM avoids retrying them
        self._failed_actions: List[str] = []
        # Track consecutive duplicate action attempts
        self._consecutive_dupes: int = 0
        self._last_action_key: str = ""
        self._stuck_recovery_attempted: bool = False
        self._target_app_lock: str = ""
        self._last_action_time: float = 0.0

    def _attempt_self_healing(self, parsed: Dict[str, Any], error_msg: str) -> Tuple[bool, str]:
        """
        Improvement 4: Self-healing actions.
        If an action fails, try an alternative strategy immediately.
        """
        action = parsed.get("action", "")
        
        # Helper for vision fallback
        def _try_vision(name_to_find):
            if hasattr(self._desktop, "_ai_locate_complex_element") and hasattr(self._desktop, "click_at"):
                try:
                    vx, vy, vconf, method = self._desktop._ai_locate_complex_element(name_to_find)
                    if vx is not None and vy is not None and float(vconf or 0) >= 0.1:
                        self._desktop.click_at(vx, vy)
                        return True, f"Self-healing success: Vision found '{name_to_find}' at ({vx},{vy}) conf={vconf:.2f}."
                except Exception:
                    pass
            return False, ""

        # Strategy 1: click_text failed -> try click_icon -> try vision_target
        if action == "click_text" and "not found" in error_msg.lower():
            text = parsed.get("text", "")
            # Heuristic: if text is short, it might be an icon name
            if text and len(text) < 20:
                self._emit_event("task_agent_healing", {"strategy": "click_text -> click_icon", "text": text})
                # 1. Try click_icon
                icon_action = {
                    "tool": "desktop",
                    "action": "move_to_icon_target",
                    "params": {"name": text, "click": True}
                }
                try:
                    res = self._execute(icon_action)
                    if self._is_success(res):
                        return True, f"Self-healing success: Clicked icon '{text}' instead of text. ({res})"
                except Exception:
                    pass
                
                # 2. If click_icon failed, try vision_target
                self._emit_event("task_agent_healing", {"strategy": "click_icon -> vision_target", "name": text})
                success, msg = _try_vision(text)
                if success:
                    return True, msg

        # Strategy 2: click_icon failed -> try vision_target (direct)
        if action == "click_icon" and "not found" in error_msg.lower():
            name = parsed.get("name", "")
            if name:
                self._emit_event("task_agent_healing", {"strategy": "click_icon -> vision_target", "name": name})
                success, msg = _try_vision(name)
                if success:
                    return True, msg

        return False, error_msg

    def run(self, goal: str) -> AgentResult:
        """
        Execute the observe-act loop for a given goal.

        Pipeline:
          1. Try procedure replay (Phase 5) — if a similar task was done
             before, adapt and replay it without LLM calls.
          2. Fall through to the full observe-act loop if no procedure
             matched or if replay failed.
          3. On success, extract and store the procedure (Phase 4) for
             future recall.

        Args:
            goal: Natural language description of what to accomplish.

        Returns:
            AgentResult with success/failure, steps taken, and summary.
        """
        # --- Phase 5: Try procedure replay first ---
        replay_result = self._try_procedure_replay(goal)
        if replay_result is not None:
            return replay_result

        # --- Deterministic shortcuts for known apps (Hybrid path) ---
        shortcut_result = self._try_deterministic_shortcut(goal)
        if shortcut_result is not None:
            return shortcut_result

        # --- Full observe-act loop ---
        steps: List[AgentStep] = []
        start_time = time.time()
        # Reset per-run tracking state
        self._state_hashes = []
        self._completed_actions = []
        self._failed_actions = []
        self._consecutive_dupes = 0
        self._last_action_key = ""
        self._stuck_recovery_attempted = False
        self._target_app_lock = self._extract_primary_app(goal)
        self._last_action_time = 0.0
        self._ui_cache: Dict[str, Dict[str, Tuple[int, int, float]]] = {}
        self._planned_actions = []
        self._replan_attempts = 0

        self._emit_event("task_agent_started", {"goal": goal})

        action_success = False  # initialize before loop to avoid reference-before-assignment
        planner_agent = PlannerAgent(self)
        exec_agent = ExecutionAgent(self)
        verifier_agent = VerifierAgent(self)
        self._driver_router = DriverRouter(self)
        self._current_goal = goal

        for iteration in range(1, self._max_iterations + 1):
            step_start = time.time()

            # 1) OBSERVE — capture current screen state
            use_full_capture = (
                iteration == 1
                or self._screen_capture is not None
                and getattr(self._screen_capture, "_enable_ai_description", False)
                or self._consecutive_dupes >= 1
                or (iteration % self._full_capture_interval == 0)
            )
            if use_full_capture:
                try:
                    screen_state = self._screen_capture.capture(include_screenshot_b64=True)
                except Exception:
                    screen_state = self._observe()
            else:
                screen_state = self._observe()
            state_text = screen_state.to_prompt_context()

            if (
                iteration == 1
                and self._target_app_lock
                and (screen_state.app_name or "").strip().lower() in ("electron", "unknown", "")
                and re.search(r"\bopen\s+" + re.escape(self._target_app_lock.lower()) + r"\b", (goal or "").lower())
                and not self._planned_actions
                and not self._completed_actions
            ):
                self._planned_actions = [
                    {"action": "open_app", "application": self._target_app_lock},
                    {"action": "wait_for_app", "app": self._target_app_lock, "timeout": 10},
                    {"action": "screenshot"},
                ]

            if iteration == 1 and not self._planned_actions and self._planning_enabled:
                try:
                    plan = planner_agent.generate_plan(goal, state_text)
                except Exception:
                    plan = []
                if plan:
                    self._planned_actions = list(plan)
                    self._emit_event("task_agent_plan_generated", {
                        "goal": goal,
                        "steps_count": len(plan),
                        "plan": self._format_plan(self._planned_actions),
                    })

            # Stuck detection: if screen hasn't changed 3 times in a row
            state_hash = self._hash_state(screen_state)
            self._state_hashes.append(state_hash)
            if self._is_stuck():
                if not self._stuck_recovery_attempted:
                    self._stuck_recovery_attempted = True
                    try:
                        # Try bringing the most relevant app to foreground
                        target_app = ""
                        for prev in reversed(steps):
                            pa = prev.parsed_action or {}
                            act = pa.get("action", "")
                            if act in ("open_app", "focus_app"):
                                nm = pa.get("application", "")
                                if nm:
                                    target_app = nm
                                    break
                        if not target_app:
                            target_app = self._target_app_lock or ""
                        if target_app:
                            try:
                                focus_cmd = self._translate_to_dispatcher_command(
                                    {"action": "focus_app", "application": target_app}
                                )
                                if focus_cmd is not None:
                                    self._execute(focus_cmd)
                                if WAIT_CONDITIONS_AVAILABLE:
                                    try:
                                        wait_for_app(
                                            target_app,
                                            capture=self._screen_capture,
                                    timeout=8.0,
                                            interval=0.5,
                                        )
                                    except Exception:
                                        pass
                            except Exception:
                                pass
                            try:
                                open_cmd = self._translate_to_dispatcher_command(
                                    {"action": "open_app", "application": target_app}
                                )
                                if open_cmd is not None:
                                    self._execute(open_cmd)
                                if WAIT_CONDITIONS_AVAILABLE:
                                    try:
                                        wait_for_app(
                                            target_app,
                                            capture=self._screen_capture,
                                            timeout=8.0,
                                            interval=0.5,
                                        )
                                    except Exception:
                                        pass
                            except Exception:
                                pass
                        if WAIT_CONDITIONS_AVAILABLE:
                            try:
                                wait_for_change(reference_state=screen_state, capture=self._screen_capture, timeout=3.5, interval=0.5)
                            except Exception:
                                pass
                        try:
                            self._execute({"tool": "desktop", "action": "scroll", "params": {"amount": -220}})
                            if WAIT_CONDITIONS_AVAILABLE:
                                try:
                                    wait_for_change(reference_state=None, capture=self._screen_capture, timeout=2.5, interval=0.4)
                                except Exception:
                                    pass
                        except Exception:
                            pass
                    except Exception:
                        pass
                    continue
                else:
                    step = AgentStep(
                        iteration=iteration,
                        screen_state_summary=f"[{screen_state.app_name}] {screen_state.window_title}",
                        llm_response="",
                        parsed_action={"action": "stuck", "reason": "screen unchanged"},
                        action_result="Stuck: screen unchanged for 3 iterations",
                        success=False,
                        time=datetime.now().strftime("%H:%M:%S"),
                        duration_ms=(time.time() - step_start) * 1000,
                    )
                    steps.append(step)
                    result = AgentResult(
                        success=False,
                        summary=f"Agent stuck — screen unchanged for 3 iterations. Last app: {screen_state.app_name}",
                        steps=steps,
                        total_iterations=iteration,
                        total_duration_ms=(time.time() - start_time) * 1000,
                        goal=goal,
                    )
                    self._emit_event("task_agent_stuck", {"goal": goal, "iteration": iteration})
                    return result

            history_text = self._format_history(steps)
            dedup_warning = self._build_dedup_warning()
            time_since_last_action = time.time() - self._last_action_time if self._last_action_time > 0 else 0.0
            plan_text = self._format_plan(self._planned_actions)
            
            llm_response = ""
            parsed: Optional[Dict[str, Any]] = None
            if self._planned_actions:
                try:
                    parsed = self._planned_actions.pop(0)
                    llm_response = json.dumps(parsed)
                except Exception:
                    parsed = None
            if parsed is None:
                prompt = AGENT_SYSTEM_PROMPT.format(
                    screen_state=state_text,
                    goal=goal,
                    history=history_text or "(none yet)",
                    max_iterations=self._max_iterations,
                    dedup_warning=dedup_warning,
                    target_app_context=self._target_app_lock or "the same application",
                    time_since_last_action=time_since_last_action,
                    plan=plan_text,
                )
                try:
                    llm_response = self._call_llm(prompt)
                except Exception as exc:
                    llm_response = f'{{"action": "stuck", "reason": "LLM error: {exc}"}}'
                parsed = self._parse_action(llm_response)
            if parsed is not None and parsed.get("action") not in ALLOWED_ACTIONS_SET:
                try:
                    if not self._driver_router.supports(parsed, goal, self._target_app_lock):
                        parsed = None
                except Exception:
                    parsed = None
            if parsed is None:
                parsed = self._attempt_repair_and_retry(
                    prev_response=llm_response,
                    goal=goal,
                    history=history_text or "(none yet)",
                    screen_state_text=state_text,
                )
                if parsed is None:
                    parsed = {"action": "stuck", "reason": f"Could not parse LLM response after repair attempts"}

            semantic_origin: Optional[Dict[str, Any]] = None
            semantic_expansion: List[Dict[str, Any]] = []
            if parsed is not None and is_semantic_action(parsed.get("action", "")):
                try:
                    semantic_origin = dict(parsed)
                    expanded = expand_semantic_action(parsed, goal=goal, screen_state=screen_state)
                    if expanded:
                        parsed = expanded.pop(0)
                        semantic_expansion = expanded
                        if semantic_expansion:
                            self._planned_actions = semantic_expansion + self._planned_actions
                    else:
                        parsed = {"action": "stuck", "reason": "Semantic action expansion returned no steps"}
                except Exception as exc:
                    parsed = {"action": "stuck", "reason": f"Semantic action expansion failed: {exc}"}

            action_name = parsed.get("action", "")
            if self._violates_target_app_lock(parsed, goal):
                reconsidered = self._request_reconsideration(
                    reason=f"Action '{action_name}' targets an app other than '{self._target_app_lock}'. You must not switch applications unless explicitly required.",
                    goal=goal,
                    history=history_text or "(none yet)",
                    screen_state_text=state_text,
                )
                if reconsidered is not None:
                    parsed = reconsidered
                    action_name = parsed.get("action", "")

            # --- Duplicate action guard ---
            # If the LLM suggests an action that already succeeded, replace it
            # with a smarter alternative (e.g. open_app → focus_app, then proceed).
            action_key = self._action_key(parsed)
            if action_key and action_key in self._completed_actions:
                # The LLM is repeating an already-successful action
                if action_name == "open_app":
                    # Replace with focus_app instead of opening again
                    app_name_for_focus = parsed.get("application", "")
                    parsed = {"action": "focus_app", "application": app_name_for_focus}
                    action_name = "focus_app"
                    action_key = self._action_key(parsed)
                    # If we already focused it too, skip entirely with a wait
                    if action_key in self._completed_actions:
                        parsed = {"action": "wait_for_app", "app": app_name_for_focus, "timeout": 3}
                        action_name = "wait_for_app"
                        action_key = self._action_key(parsed)

            # Track consecutive duplicate attempts for faster stuck detection
            # Use a detailed key that includes all params (not the dedup key)
            # For click_text, we allow repeats if the screen state changed
            # (e.g., clicking "YouTube" in a tab vs in search results are different)
            detail_key = self._detailed_action_key(parsed)
            if detail_key and detail_key == self._last_action_key:
                # Check if screen actually changed since last time
                if len(self._state_hashes) >= 2 and self._state_hashes[-1] != self._state_hashes[-2]:
                    # Screen changed — this is likely a different context, reset counter
                    self._consecutive_dupes = 0
                else:
                    self._consecutive_dupes += 1
            else:
                self._consecutive_dupes = 0
            self._last_action_key = detail_key

            # If the LLM keeps issuing the exact same action 4+ times with
            # no screen change, it's truly stuck. Try recovery first.
            if self._consecutive_dupes >= 3:
                # Before giving up, try an alternative approach
                if self._consecutive_dupes == 3:
                    # Inject a screenshot + wait to give the LLM fresh context
                    self._emit_event("task_agent_recovering", {
                        "goal": goal, "iteration": iteration,
                        "reason": f"repeated {action_name} — attempting recovery",
                    })
                    # Override the action with a screenshot to force re-observation
                    parsed = {"action": "screenshot"}
                    action_name = "screenshot"
                    action_key = ""
                elif self._consecutive_dupes >= 4:
                    step = AgentStep(
                        iteration=iteration,
                        screen_state_summary=f"[{screen_state.app_name}] {screen_state.window_title}",
                        llm_response=llm_response,
                        parsed_action=parsed,
                        action_result=f"Agent stuck: repeated same action {self._consecutive_dupes + 1} times",
                        success=False,
                        time=datetime.now().strftime("%H:%M:%S"),
                        duration_ms=(time.time() - step_start) * 1000,
                    )
                    steps.append(step)
                    result = AgentResult(
                        success=False,
                        summary=f"Agent stuck — kept repeating the same action: {action_name}",
                        steps=steps,
                        total_iterations=iteration,
                        total_duration_ms=(time.time() - start_time) * 1000,
                        goal=goal,
                    )
                    self._emit_event("task_agent_stuck", {"goal": goal, "iteration": iteration, "reason": f"repeated {action_name}"})
                    return result

            # 4) Handle terminal actions
            if action_name == "done":
                step = AgentStep(
                    iteration=iteration,
                    screen_state_summary=f"[{screen_state.app_name}] {screen_state.window_title}",
                    llm_response=llm_response,
                    parsed_action=parsed,
                    action_result="Task completed",
                    success=True,
                    time=datetime.now().strftime("%H:%M:%S"),
                    duration_ms=(time.time() - step_start) * 1000,
                )
                steps.append(step)
                summary = parsed.get("summary", "Task completed successfully.")
                result = AgentResult(
                    success=True,
                    summary=summary,
                    steps=steps,
                    total_iterations=iteration,
                    total_duration_ms=(time.time() - start_time) * 1000,
                    goal=goal,
                    learned_procedure=self._extract_procedure(steps),
                )
                # Phase 4: Store learned procedure for future replay
                self._store_procedure(goal, result)
                try:
                    if PROCEDURE_MEMORY_AVAILABLE and self._procedure_memory is not None:
                        self._procedure_memory.record_episode(
                            goal=goal,
                            steps_count=len([s for s in steps if s.success]),
                            duration_ms=result.total_duration_ms,
                            success=True,
                        )
                except Exception:
                    pass
                self._emit_event("task_agent_done", {"goal": goal, "summary": summary, "iterations": iteration})
                return result

            if action_name == "stuck":
                step = AgentStep(
                    iteration=iteration,
                    screen_state_summary=f"[{screen_state.app_name}] {screen_state.window_title}",
                    llm_response=llm_response,
                    parsed_action=parsed,
                    action_result=f"Agent stuck: {parsed.get('reason', 'unknown')}",
                    success=False,
                    time=datetime.now().strftime("%H:%M:%S"),
                    duration_ms=(time.time() - step_start) * 1000,
                )
                steps.append(step)
                result = AgentResult(
                    success=False,
                    summary=f"Agent could not complete task: {parsed.get('reason', 'unknown')}",
                    steps=steps,
                    total_iterations=iteration,
                    total_duration_ms=(time.time() - start_time) * 1000,
                    goal=goal,
                )
                self._emit_event("task_agent_stuck", {"goal": goal, "reason": parsed.get("reason")})
                return result

            # 5) EXECUTE the action
            # Ensure target app is foregrounded before input actions
            foreground_required_actions = {"press_hotkey", "type_text", "click_text", "click_icon", "scroll"}
            # Track last target app from successful app actions
            target_app_hint = ""
            if action_name in ("open_app", "focus_app"):
                target_app_hint = parsed.get("application", "")
            elif self._completed_actions:
                # Find last app we successfully opened/focused
                for key in reversed(self._completed_actions):
                    if key.startswith("open_app:") or key.startswith("focus_app:"):
                        target_app_hint = key.split(":", 1)[-1]
                        break
            if action_name in foreground_required_actions and target_app_hint:
                current_app = (screen_state.app_name or "").strip().lower()
                if current_app in ("electron", "unknown", "") or current_app != (target_app_hint or "").strip().lower():
                    try:
                        pre_focus_cmd = self._translate_to_dispatcher_command({"action": "focus_app", "application": target_app_hint})
                        if pre_focus_cmd is not None:
                            _ = self._execute(pre_focus_cmd)
                        if WAIT_CONDITIONS_AVAILABLE:
                            try:
                                wait_for_app(
                                    target_app_hint,
                                    capture=self._screen_capture,
                                    timeout=8.0,
                                    interval=0.5,
                                )
                            except Exception:
                                time.sleep(0.6)
                    except Exception:
                        pass
            self._emit_event("task_agent_step", {
                "goal": goal,
                "iteration": iteration,
                "action": action_name,
                "params": {k: v for k, v in parsed.items() if k != "action"},
            })

            action_result = ""
            dispatcher_cmd: Optional[Dict[str, Any]] = None
            timeline_snapshots: Dict[str, Any] = {}
            try:
                timeline_snapshots["before_action"] = screen_state.to_dict()
            except Exception:
                pass
            if semantic_origin:
                timeline_snapshots["semantic_origin"] = semantic_origin
                if semantic_expansion:
                    timeline_snapshots["semantic_expansion"] = semantic_expansion
            try:
                parsed = self._ground_parameters(parsed, screen_state, goal)
                parsed = self._apply_cached_click_override(parsed, screen_state)
                if not self._is_action_semantically_relevant(goal, parsed):
                    reconsidered = self._request_reconsideration(
                        reason="The proposed action seems semantically unrelated to the goal. Reconsider.",
                        goal=goal,
                        history=history_text or "(none yet)",
                        screen_state_text=state_text,
                    )
                    if reconsidered is not None:
                        parsed = reconsidered
                        action_name = parsed.get("action", action_name)
                action_result, dispatcher_cmd = exec_agent.execute(parsed)
            except Exception as exc:
                action_result = f"Error executing action: {exc}"
            
            self._last_action_time = time.time()
            action_success = self._is_success(action_result)
            if not action_success:
                healed, heal_msg = self._attempt_self_healing(parsed, action_result)
                if healed:
                    action_success = True
                    action_result = heal_msg
            try:
                if action_name in ("open_app", "focus_app", "open_url", "click_text", "click_icon", "click_at", "press_hotkey", "press_key", "scroll", "type_text"):
                    ok, result_text, verified_state, _conf = verifier_agent.verify(screen_state, parsed, action_result, dispatcher_cmd)
                    action_success = ok
                    action_result = result_text
                    try:
                        if verified_state is not None:
                            key = "after_click" if action_name in ("click_text", "click_icon", "click_at") else "after_action"
                            timeline_snapshots[key] = verified_state.to_dict()
                    except Exception:
                        pass
            except Exception:
                pass

            # Track successful actions so we don't repeat them
            if action_success and action_key:
                self._completed_actions.append(action_key)

            # Track failed actions so LLM can avoid retrying them
            if not action_success:
                fail_desc = self._detailed_action_key(parsed)
                if fail_desc:
                    error_short = (action_result or "")[:100]
                    self._failed_actions.append(f"{fail_desc} → {error_short}")

            # --- Auto-focus after open_app ---
            # After opening an app, automatically focus it so the screen
            # state shows the correct active app on next observation.
            # This prevents the LLM from seeing "Electron" as active and
            # re-issuing open_app.
            if action_success and action_name == "open_app":
                app_to_focus = parsed.get("application", "")
                if app_to_focus:
                    try:
                        focus_cmd = self._translate_to_dispatcher_command(
                            {"action": "focus_app", "application": app_to_focus}
                        )
                        if focus_cmd is not None:
                            self._execute(focus_cmd)
                        if WAIT_CONDITIONS_AVAILABLE:
                            try:
                                wait_for_app(
                                    app_to_focus,
                                    capture=self._screen_capture,
                                    timeout=8.0,
                                    interval=0.5,
                                )
                            except Exception:
                                time.sleep(0.6)
                        # Also record focus_app as completed
                        focus_key = self._action_key({"action": "focus_app", "application": app_to_focus})
                        if focus_key:
                            self._completed_actions.append(focus_key)
                    except Exception:
                        pass  # best-effort

            # --- Auto-focus after click_text if it spawned a new app window ---
            if action_success and action_name == "click_text":
                try:
                    # Brief smart wait, then check active app; if it changed to a non-shell app, focus it.
                    if WAIT_CONDITIONS_AVAILABLE:
                        try:
                            wait_for_change(reference_state=screen_state, capture=self._screen_capture, timeout=2.0, interval=0.4)
                        except Exception:
                            pass
                    new_state = self._screen_capture.capture_lightweight()
                    new_app = (new_state.app_name or "").strip()
                    old_app = (screen_state.app_name or "").strip()
                    if new_app and new_app != old_app and new_app.lower() not in ("electron", "unknown"):
                        try:
                            focus_cmd = self._translate_to_dispatcher_command({"action": "focus_app", "application": new_app})
                            if focus_cmd is not None:
                                self._execute(focus_cmd)
                            focus_key = self._action_key({"action": "focus_app", "application": new_app})
                            if focus_key:
                                self._completed_actions.append(focus_key)
                        except Exception:
                            pass
                except Exception:
                    pass

            step = AgentStep(
                iteration=iteration,
                screen_state_summary=f"[{screen_state.app_name}] {screen_state.window_title}",
                llm_response=llm_response,
                parsed_action=parsed,
                action_result=action_result,
                success=action_success,
                time=datetime.now().strftime("%H:%M:%S"),
                duration_ms=(time.time() - step_start) * 1000,
                timeline=timeline_snapshots,
            )
            steps.append(step)

            # 6) SMART WAIT — use wait_for_change where possible instead
            #    of a blind sleep.  This makes the agent faster (proceeds as
            #    soon as the UI updates) and more reliable (doesn't miss slow
            #    transitions).
            if action_name in ("wait", "wait_for_text", "wait_for_app",
                               "wait_for_change", "assert_text", "assert_app",
                               "screenshot"):
                # These already handled their own waiting
                pass
            elif WAIT_CONDITIONS_AVAILABLE and action_name in (
                "open_app", "focus_app", "open_url", "click_text", "click_icon",
                "play_music", "close_app",
            ):
                # Smart wait: poll until screen changes (up to a max)
                max_wait = 6.0 if action_name in ("open_app", "focus_app", "open_url", "play_music") else 3.0
                try:
                    wait_for_change(
                        reference_state=screen_state,
                        capture=self._screen_capture,
                        timeout=max_wait,
                        interval=0.4,
                    )
                except Exception:
                    time.sleep(self._step_delay)
                # After open_app / focus_app, also wait for the target app
                # to become the active foreground app so the next observation
                # shows the correct app_name.
                if action_name in ("open_app", "focus_app") and action_success:
                    target_app = parsed.get("application", "")
                    if target_app:
                        try:
                            wait_for_app(
                                target_app,
                                capture=self._screen_capture,
                                timeout=6.0,
                                interval=0.5,
                            )
                        except Exception:
                            time.sleep(1.2)
                try:
                    after_load_state = self._screen_capture.capture_lightweight()
                    key = "after_load"
                    try:
                        steps[-1].timeline[key] = after_load_state.to_dict()
                    except Exception:
                        pass
                except Exception:
                    pass
            else:
                # Fallback: simple delay
                time.sleep(self._step_delay)
            
            if (
                not action_success
                and iteration < self._max_iterations
                and self._planning_enabled
                and self._replan_attempts < self._replan_limit
            ):
                try:
                    replan_state = self._observe()
                    replan = self._generate_plan(goal, replan_state.to_prompt_context())
                except Exception:
                    replan = []
                if replan:
                    self._planned_actions = list(replan)
                    self._replan_attempts += 1
                    self._emit_event("task_agent_plan_regenerated", {
                        "goal": goal,
                        "steps_count": len(replan),
                        "plan": self._format_plan(self._planned_actions),
                    })

        # Max iterations reached
        result = AgentResult(
            success=False,
            summary=f"Max iterations ({self._max_iterations}) reached without completing the task.",
            steps=steps,
            total_iterations=self._max_iterations,
            total_duration_ms=(time.time() - start_time) * 1000,
            goal=goal,
        )
        self._emit_event("task_agent_max_iterations", {"goal": goal})
        try:
            if PROCEDURE_MEMORY_AVAILABLE and self._procedure_memory is not None:
                self._procedure_memory.record_episode(
                    goal=goal,
                    steps_count=len([s for s in steps]),
                    duration_ms=result.total_duration_ms,
                    success=False,
                )
        except Exception:
            pass
        return result

    # ------------------------------------------------------------------
    # Observe
    # ------------------------------------------------------------------

    def _observe(self) -> ScreenState:
        """Capture current screen state."""
        try:
            return self._screen_capture.capture_lightweight()
        except Exception:
            return ScreenState(timestamp=time.time())

    # ------------------------------------------------------------------
    # LLM interaction
    # ------------------------------------------------------------------

    def _call_llm(self, prompt: str) -> str:
        """Call the LLM generator and return the response text."""
        try:
            response = self._llm(prompt, None, format="json")
        except TypeError:
            response = self._llm(prompt, None)
        return str(response or "").strip()

    # ------------------------------------------------------------------
    # Action parsing
    # ------------------------------------------------------------------

    # Map of known action names → the primary parameter name for their value
    # when the LLM uses the action name itself as a JSON key.
    # e.g. {"open_app": "Spotify"} → {"action": "open_app", "application": "Spotify"}
    _ACTION_PRIMARY_PARAM: Dict[str, str] = {
        "open_app": "application",
        "focus_app": "application",
        "close_app": "application",
        "click_text": "text",
        "click_icon": "name",
        "type_text": "text",
        "press_key": "key",
        "press_hotkey": "keys",
        "scroll": "amount",
        "open_url": "url",
        "browser.click_text": "text",
        "browser.click_selector": "selector",
        "browser.fill_field": "field",
        "browser.press_key": "key",
        "browser.set_file_input": "path",
        "play_music": "application",
        "stop_music": "application",
        "set_volume": "level",
        "wait": "seconds",
        "wait_for_text": "text",
        "wait_for_app": "app",
        "wait_for_change": "timeout",
        "assert_text": "text",
        "assert_app": "app",
        "click_at": "coordinates",
        "screenshot": "",
        "login_to_website": "url",
        "download_file": "url",
        "send_email": "to",
        "post_message": "text",
        "upload_file": "path",
        "fill_form": "fields",
        "reset_password": "email",
        "done": "summary",
        "stuck": "reason",
    }

    @staticmethod
    def _normalize_action(obj: Dict[str, Any]) -> Dict[str, Any]:
        """
        Normalize alternative JSON formats the LLM might return into
        the canonical ``{"action": ..., **params}`` form.

        Handles common deviations:
        - ``"type"`` used instead of ``"action"``
        - Nested ``"coordinates": {"x": ..., "y": ...}`` flattened to top-level
        - ``"arguments"`` / ``"params"`` / ``"parameters"`` wrappers unwrapped
        - ``"name"`` / ``"command"`` used instead of ``"action"``
        - Action name used as the key: ``{"open_app": "Spotify"}``
        - Action name used as the key with dict value: ``{"click_at": {"x": 100, "y": 200}}``
        """
        # --- Key alias: type / command / name → action ---
        if "action" not in obj:
            for alias in ("type", "command", "name", "tool"):
                if alias in obj:
                    obj["action"] = obj.pop(alias)
                    break

        # --- Action name used as JSON key ---
        # e.g. {"open_app": "Spotify"} or {"press_hotkey": ["command", "k"]}
        # or {"click_at": {"x": 100, "y": 200}}
        if "action" not in obj:
            for key in list(obj.keys()):
                if key in TaskAgent._ACTION_PRIMARY_PARAM:
                    value = obj.pop(key)
                    obj["action"] = key
                    primary_param = TaskAgent._ACTION_PRIMARY_PARAM[key]
                    if primary_param:
                        if isinstance(value, dict):
                            # e.g. {"click_at": {"x": 100, "y": 200}} → flatten
                            for k, v in value.items():
                                if k not in obj:
                                    obj[k] = v
                        else:
                            obj[primary_param] = value
                    break

        # --- Action name also used as a duplicate key ---
        # e.g. {"action": "open_app", "open_app": "Spotify"} — the LLM
        # included both the canonical "action" key AND repeated the action
        # name as a key holding the parameter value.  Extract the value
        # into the correct parameter slot.
        action_val = obj.get("action", "")
        if action_val and action_val in obj and action_val in TaskAgent._ACTION_PRIMARY_PARAM:
            value = obj.pop(action_val)
            primary_param = TaskAgent._ACTION_PRIMARY_PARAM[action_val]
            if primary_param and primary_param not in obj:
                if isinstance(value, dict):
                    for k, v in value.items():
                        if k not in obj:
                            obj[k] = v
                else:
                    obj[primary_param] = value

        # --- Flatten nested "coordinates" ---
        coords = obj.pop("coordinates", None)
        if isinstance(coords, dict):
            for k, v in coords.items():
                if k not in obj:
                    obj[k] = v
        elif isinstance(coords, (list, tuple)) and len(coords) == 2:
            if "x" not in obj:
                obj["x"] = coords[0]
            if "y" not in obj:
                obj["y"] = coords[1]

        # --- Flatten nested "arguments" / "params" / "parameters" ---
        for wrapper_key in ("arguments", "params", "parameters"):
            inner = obj.pop(wrapper_key, None)
            if isinstance(inner, dict):
                for k, v in inner.items():
                    if k not in obj:
                        obj[k] = v

        return obj

    @staticmethod
    def _parse_action(text: str) -> Optional[Dict[str, Any]]:
        """Extract a JSON action object from LLM response using Pydantic."""
        raw = (text or "").strip()
        if not raw:
            return None

        if raw.startswith("```"):
            raw = raw.strip()
            if raw.startswith("```json"):
                raw = raw[len("```json") :]
            elif raw.startswith("```"):
                raw = raw[len("```") :]
            raw = raw.lstrip()
            if raw.endswith("```"):
                raw = raw[: -len("```")].rstrip()

        # Primary parse: assume raw is JSON
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            # Fallback: extract the last JSON object from ReAct-style text
            candidate = ""
            try:
                last_open = raw.rfind("{")
                last_close = raw.rfind("}")
                if last_open != -1 and last_close != -1 and last_close > last_open:
                    candidate = raw[last_open:last_close + 1]
                    obj = json.loads(candidate)
                else:
                    return None
            except json.JSONDecodeError:
                return None

        if not isinstance(obj, dict):
            return None

        obj = TaskAgent._normalize_action(obj)

        try:
            action_model = TypeAdapter(AutomationAction).validate_python(obj)
            return action_model.model_dump()
        except ValidationError:
            return None

    # ------------------------------------------------------------------
    # Translate agent actions → dispatcher commands
    # ------------------------------------------------------------------

    @staticmethod
    def _translate_to_dispatcher_command(parsed: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Translate the agent's action JSON into a dispatcher-compatible command.
        Returns None for agent-internal actions (wait, screenshot).
        """
        action = parsed.get("action", "")

        if action == "open_app":
            return {
                "tool": "open_app",
                "arguments": {"application": parsed.get("application", "")},
            }

        if action == "focus_app":
            # Bring an already-running app to the foreground via AppleScript
            return {
                "tool": "desktop",
                "action": "focus_application",
                "params": {"application": parsed.get("application", "")},
            }

        if action == "close_app":
            return {
                "tool": "desktop",
                "action": "close_application",
                "params": {"application": parsed.get("application", "")},
            }

        if action == "click_text":
            return {
                "tool": "desktop",
                "action": "move_to_text_target",
                "params": {
                    "text": parsed.get("text", ""),
                    "click": True,
                    "corner": parsed.get("corner", ""),
                    "color": parsed.get("color", ""),
                },
            }

        if action == "click_icon":
            return {
                "tool": "desktop",
                "action": "move_to_icon_target",
                "params": {
                    "name": parsed.get("name", ""),
                    "corner": parsed.get("corner", ""),
                    "click": True,
                },
            }

        if action == "click_at":
            return {
                "tool": "desktop",
                "action": "click_at",
                "params": {"x": parsed.get("x", 0), "y": parsed.get("y", 0)},
            }

        if action == "type_text":
            return {
                "tool": "desktop",
                "action": "type_text",
                "params": {"text": parsed.get("text", "")},
            }

        if action == "press_hotkey":
            keys = parsed.get("keys", [])
            if isinstance(keys, str):
                keys = [k.strip() for k in keys.split("+")]
            return {
                "tool": "desktop",
                "action": "press_hotkey",
                "params": {"keys": keys},
            }

        if action == "press_key":
            key = parsed.get("key", "return")
            return {
                "tool": "desktop",
                "action": "press_hotkey",
                "params": {"keys": [key]},
            }

        if action == "scroll":
            return {
                "tool": "desktop",
                "action": "scroll",
                "params": {"amount": parsed.get("amount", -300)},
            }

        if action == "open_url":
            return {
                "tool": "browser",
                "action": "open_page",
                "params": {"url": parsed.get("url", "")},
            }

        if isinstance(action, str) and action.startswith("browser."):
            browser_action = action.split(".", 1)[1]
            return {
                "tool": "browser",
                "action": browser_action,
                "params": {k: v for k, v in parsed.items() if k != "action"},
            }

        if action == "play_music":
            # IMPORTANT: When used through the agent, play_music should ONLY
            # resume/toggle playback — never search.  The agent navigates to
            # specific content itself via click_text/type_text steps.
            # Strip query/playlist to prevent the dispatcher from doing its
            # own unreliable search-and-play.
            return {
                "tool": "desktop",
                "action": "play_music",
                "params": {
                    "application": parsed.get("application", ""),
                    "playlist": "",
                    "query": "",
                },
            }

        if action == "stop_music":
            return {
                "tool": "desktop",
                "action": "stop_music",
                "params": {"application": parsed.get("application", "")},
            }

        if action == "set_volume":
            return {
                "tool": "desktop",
                "action": "set_volume",
                "params": {"level": parsed.get("level", 50)},
            }

        # Agent-internal actions
        if action in ("wait", "screenshot", "done", "stuck",
                       "wait_for_text", "wait_for_app", "wait_for_change",
                       "assert_text", "assert_app"):
            return None

        # Unknown action — try as generic desktop action
        return {
            "tool": "desktop",
            "action": action,
            "params": {k: v for k, v in parsed.items() if k != "action"},
        }

    # ------------------------------------------------------------------
    # Agent-internal actions
    # ------------------------------------------------------------------

    def _handle_agent_action(self, parsed: Dict[str, Any]) -> str:
        """Handle actions that don't go through the dispatcher (waits, asserts, screenshots)."""
        action = parsed.get("action", "")

        if action == "run_procedure" and PROCEDURE_MEMORY_AVAILABLE and self._procedure_memory is not None:
            goal_text = parsed.get("goal", "") or parsed.get("name", "")
            if not goal_text:
                return "No goal provided for run_procedure"
            try:
                replay_result = self._procedure_memory.generalize_and_replay(
                    goal=goal_text,
                    action_executor=self._execute,
                    event_emitter=self._emit,
                )
            except Exception as exc:
                return f"Error running learned procedure: {exc}"
            if replay_result is None:
                return "No learned procedure matched this goal"
            if replay_result.success:
                return f"Replayed learned procedure: {replay_result.message}"
            return f"Learned procedure replay failed: {replay_result.message}"

        if action == "wait":
            seconds = float(parsed.get("seconds", 1))
            seconds = max(0.5, min(10.0, seconds))  # clamp
            time.sleep(seconds)
            reason = parsed.get("reason", "waiting")
            return f"Waited {seconds:.1f}s ({reason})"

        if action == "screenshot":
            return "Screenshot captured (will be analyzed on next iteration)"

        # --- Phase 3 wait/assert primitives ---

        if action == "wait_for_text" and WAIT_CONDITIONS_AVAILABLE:
            text = parsed.get("text", "")
            timeout = float(parsed.get("timeout", 8))
            timeout = max(1.0, min(30.0, timeout))
            result = wait_for_text(
                text,
                capture=self._screen_capture,
                timeout=timeout,
                interval=0.6,
            )
            return str(result)

        if action == "wait_for_app" and WAIT_CONDITIONS_AVAILABLE:
            app = parsed.get("app", "") or parsed.get("application", "")
            timeout = float(parsed.get("timeout", 5))
            timeout = max(1.0, min(20.0, timeout))
            result = wait_for_app(
                app,
                capture=self._screen_capture,
                timeout=timeout,
                interval=0.5,
            )
            return str(result)

        if action == "wait_for_change" and WAIT_CONDITIONS_AVAILABLE:
            timeout = float(parsed.get("timeout", 5))
            timeout = max(1.0, min(20.0, timeout))
            result = wait_for_change(
                reference_state=None,  # snapshot taken automatically
                capture=self._screen_capture,
                timeout=timeout,
                interval=0.5,
            )
            return str(result)

        if action == "assert_text" and WAIT_CONDITIONS_AVAILABLE:
            text = parsed.get("text", "")
            result = assert_text_visible(
                text,
                capture=self._screen_capture,
            )
            return str(result)

        if action == "assert_app" and WAIT_CONDITIONS_AVAILABLE:
            app = parsed.get("app", "") or parsed.get("application", "")
            result = assert_app_active(
                app,
                capture=self._screen_capture,
            )
            return str(result)

        # Fallback for wait_for_* when module not available
        if action.startswith("wait_for_") or action.startswith("assert_"):
            if not WAIT_CONDITIONS_AVAILABLE:
                time.sleep(float(parsed.get("timeout", 2)))
                return f"Waited {parsed.get('timeout', 2)}s (wait_conditions module unavailable, used simple sleep)"
            return f"Unknown wait/assert action: {action}"

        return f"Unknown agent action: {action}"

    def _generate_plan(self, goal: str, state_text: str) -> List[Dict[str, Any]]:
        payload = PLAN_SYSTEM_PROMPT.format(screen_state=state_text, goal=goal)
        text = self._call_llm(payload)
        return self._parse_plan(text)

    @staticmethod
    def _parse_plan(text: str) -> List[Dict[str, Any]]:
        raw = (text or "").strip()
        if not raw:
            return []
        if raw.startswith("```"):
            raw = raw.strip()
            if raw.startswith("```json"):
                raw = raw[len("```json") :]
            elif raw.startswith("```"):
                raw = raw[len("```") :]
            raw = raw.lstrip()
            if raw.endswith("```"):
                raw = raw[: -len("```")].rstrip()
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if not isinstance(obj, list):
            return []
        normalized: List[Dict[str, Any]] = []
        for item in obj[:8]:
            if not isinstance(item, dict):
                continue
            normalized.append(TaskAgent._normalize_action(dict(item)))
        try:
            actions = TypeAdapter(List[AutomationAction]).validate_python(normalized)
            return [a.model_dump() for a in actions]
        except ValidationError:
            return []

    # ------------------------------------------------------------------
    # Stuck detection
    # ------------------------------------------------------------------

    def _is_stuck(self) -> bool:
        """Detect if the screen hasn't changed for 3 consecutive iterations."""
        if len(self._state_hashes) < 3:
            return False
        last_three = self._state_hashes[-3:]
        return last_three[0] == last_three[1] == last_three[2]

    @staticmethod
    def _hash_state(state: ScreenState) -> str:
        """Create a rough hash of screen state for change detection."""
        # Use app name + window title + first 10 text items
        parts = [state.app_name, state.window_title]
        parts.extend(state.visible_text[:10])
        return "|".join(parts)

    # ------------------------------------------------------------------
    # Action deduplication
    # ------------------------------------------------------------------

    @staticmethod
    def _action_key(parsed: Dict[str, Any]) -> str:
        """
        Create a unique key for an action to detect duplicates.
        e.g. "open_app:Spotify", "type_text:violin playlist"

        Returns "" for actions that are legitimately repeatable in
        different contexts (click_text, click_icon, press_key, press_hotkey)
        — those are guarded by the consecutive-dupe tracker instead.
        """
        action = parsed.get("action", "")
        if not action:
            return ""
        # Include the most distinctive parameter for each action type
        if action in ("open_app", "focus_app", "close_app"):
            return f"{action}:{parsed.get('application', '')}".lower()
        if action in ("wait_for_app", "assert_app"):
            return f"{action}:{parsed.get('app', '') or parsed.get('application', '')}".lower()
        if action == "open_url":
            return f"{action}:{parsed.get('url', '')}".lower()
        if action == "browser.fill_field":
            return f"{action}:{parsed.get('field', '')}".lower()
        if action == "browser.set_file_input":
            return f"{action}:{parsed.get('field', '') or parsed.get('selector', '')}".lower()
        if action == "type_text":
            return f"{action}:{parsed.get('text', '')}".lower()
        if action in ("play_music", "stop_music"):
            return f"{action}:{parsed.get('application', '')}".lower()
        # click_text, click_icon, click_at, press_key, press_hotkey, scroll
        # are context-dependent — clicking "YouTube" in a tab bar vs in search
        # results are different actions. These should NOT be blocked by the
        # completed-actions dedup list.  The consecutive-dupe tracker handles
        # truly repeated actions.
        if action in ("click_text", "click_icon", "click_at",
                       "press_key", "press_hotkey",
                       "browser.click_text", "browser.click_selector", "browser.press_key",
                       "done", "stuck", "wait", "wait_for_change",
                       "wait_for_text", "screenshot", "scroll", "set_volume"):
            return ""
        return f"{action}".lower()

    @staticmethod
    def _detailed_action_key(parsed: Dict[str, Any]) -> str:
        """
        Create a detailed key for consecutive-duplicate detection.

        Unlike _action_key (used for the completed-actions dedup list),
        this includes ALL distinguishing parameters so we can detect
        truly identical repeated actions while allowing legitimately
        different actions that share a type (e.g. click_text on different text).
        """
        action = parsed.get("action", "")
        if not action:
            return ""
        if action in ("done", "stuck", "wait", "wait_for_change",
                       "screenshot"):
            return ""  # these are always OK to repeat
        # Build key from action + all non-empty params
        parts = [action]
        for k, v in sorted(parsed.items()):
            if k == "action" or not v:
                continue
            if isinstance(v, list):
                parts.append(f"{k}={'+'.join(str(i) for i in v)}")
            else:
                parts.append(f"{k}={v}")
        return "|".join(parts).lower()

    def _build_dedup_warning(self) -> str:
        """
        Build a warning string to inject into the LLM prompt, listing
        actions that have already succeeded and must NOT be repeated,
        plus actions that failed so the LLM tries alternatives.
        """
        lines: List[str] = []

        if self._completed_actions:
            unique = list(dict.fromkeys(self._completed_actions))
            lines.append("⚠️ ALREADY COMPLETED — DO NOT REPEAT THESE ACTIONS:")
            for key in unique:
                lines.append(f"  ✓ {key}")
            lines.append("If you need the app in the foreground, use focus_app. Otherwise, move to the NEXT step.")

        if self._failed_actions:
            lines.append("")
            lines.append("❌ THESE ACTIONS FAILED — TRY A DIFFERENT APPROACH:")
            for desc in self._failed_actions[-5:]:  # last 5 failures
                lines.append(f"  ✗ {desc}")
            lines.append("Use keyboard shortcuts, click_at with coordinates, or a different strategy instead.")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # History formatting
    # ------------------------------------------------------------------

    @staticmethod
    def _format_history(steps: List[AgentStep]) -> str:
        """Format previous steps as context for LLM."""
        if not steps:
            return ""
        lines: List[str] = []
        for step in steps[-10:]:  # last 10 steps for better context
            action_desc = "unknown"
            if step.parsed_action:
                action_desc = step.parsed_action.get("action", "unknown")
                params = {k: v for k, v in step.parsed_action.items()
                          if k != "action" and v}
                if params:
                    action_desc += f" {json.dumps(params)}"
            status = "✓" if step.success else "✗"
            result_short = (step.action_result or "")[:200]
            screen_ctx = step.screen_state_summary or ""
            lines.append(
                f"  Step {step.iteration} {screen_ctx}: [{status}] {action_desc} → {result_short}"
            )
        return "\n".join(lines)

    @staticmethod
    def _format_plan(plan: List[Dict[str, Any]]) -> str:
        if not plan:
            return "(none)"
        lines: List[str] = []
        for idx, step in enumerate(plan[:8], start=1):
            if not isinstance(step, dict):
                continue
            action = step.get("action", "unknown")
            params = {k: v for k, v in step.items() if k != "action" and v not in ("", None, [], {})}
            if params:
                try:
                    param_str = json.dumps(params, ensure_ascii=True)
                except Exception:
                    param_str = str(params)
                lines.append(f"{idx}. {action} {param_str}")
            else:
                lines.append(f"{idx}. {action}")
        remaining = len(plan) - len(lines)
        if remaining > 0:
            lines.append(f"... and {remaining} more")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Success detection
    # ------------------------------------------------------------------

    @staticmethod
    def _is_success(result: str) -> bool:
        """Check if an action result indicates success."""
        if not result:
            return False
        lower = result.lower()
        if "[✗]" in result:
            return False
        fail_words = [
            "error", "failed", "denied", "not found", "unavailable",
            "couldn't", "could not", "unable", "unknown",
            "timeout", "timed out",
        ]
        return not any(w in lower for w in fail_words)

    # ------------------------------------------------------------------
    # Procedure extraction (for Phase 4 — learning)
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_procedure(steps: List[AgentStep]) -> List[Dict[str, Any]]:
        """
        Extract a reusable procedure from successful steps.
        This can be stored in memory for future use.
        """
        procedure: List[Dict[str, Any]] = []
        for step in steps:
            if step.success and step.parsed_action:
                action = step.parsed_action.get("action", "")
                if action in ("done", "stuck", "screenshot"):
                    continue
                procedure.append({
                    "action": action,
                    "params": {k: v for k, v in step.parsed_action.items()
                               if k != "action"},
                    "result_hint": (step.action_result or "")[:80],
                })
        return procedure if procedure else []

    # ------------------------------------------------------------------
    # Event emission
    # ------------------------------------------------------------------

    def _emit_event(self, event_type: str, data: Dict[str, Any]) -> None:
        """Emit an event for the UI / event bus."""
        if self._emit:
            try:
                self._emit(event_type, data)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Helpers: target app lock, repair loop, semantic relevance, grounding
    # ------------------------------------------------------------------

    @staticmethod
    def _known_apps() -> Tuple[str, ...]:
        return (
            "spotify", "safari", "google chrome", "chrome", "firefox",
            "finder", "mail", "photos", "messages", "slack", "teams",
            "notes", "calendar", "reminders", "contacts", "system settings", "preview",
            "xcode", "terminal", "vscode", "visual studio code",
            "youtube",
        )

    def _extract_primary_app(self, goal: str) -> str:
        g = (goal or "").lower()
        best = ""
        for app in self._known_apps():
            if app in g:
                best = app
                break
        # Normalize common aliases
        if best == "chrome":
            return "Google Chrome"
        if best == "vscode" or best == "visual studio code":
            return "Visual Studio Code"
        return best.title() if best else ""

    def _violates_target_app_lock(self, parsed: Dict[str, Any], goal: str) -> bool:
        if not self._target_app_lock:
            return False
        action = parsed.get("action", "")
        if isinstance(action, str) and "." in action:
            prefix = action.split(".", 1)[0].strip().lower()
            implied = prefix
            if implied == "browser":
                if self._target_app_lock.lower() in ("safari", "google chrome", "chrome", "firefox"):
                    return False
            if implied == "chrome":
                implied = "google chrome"
            if implied == "settings":
                implied = "system settings"
            if implied and implied != self._target_app_lock.lower():
                if implied in (goal or "").lower():
                    return False
                return True
        if action in ("open_app", "focus_app", "close_app", "wait_for_app", "assert_app", "play_music", "stop_music"):
            app = parsed.get("application") or parsed.get("app") or ""
            if app and app.lower() != self._target_app_lock.lower():
                # Allow exception if goal explicitly mentions the other app
                if app.lower() in (goal or "").lower():
                    return False
                return True
        # Opening a URL implicitly targets a browser; treat as violation if lock is a non-browser app
        if action == "open_url" and self._target_app_lock and self._target_app_lock.lower() not in ("safari", "google chrome", "chrome", "firefox"):
            return True
        return False

    def _attempt_repair_and_retry(self, prev_response: str, goal: str, history: str, screen_state_text: str) -> Optional[Dict[str, Any]]:
        for _ in range(REPAIR_MAX_ATTEMPTS):
            driver_actions: List[str] = []
            try:
                driver_actions = self._driver_router.list_actions()
            except Exception:
                driver_actions = []
            repair_prompt = (
                "Your previous response violated the strict JSON action schema.\n"
                f"Valid action types are: {sorted(ALLOWED_ACTIONS_SET)}\n"
                f"Driver action types are also allowed: {driver_actions[:30]}\n"
                'Return ONLY a single JSON object with an "action" field and required parameters. No markdown.\n'
                f"Previous invalid response:\n{prev_response}\n"
                "Reissue a corrected JSON now."
            )
            try:
                candidate = self._call_llm(repair_prompt)
            except Exception:
                candidate = ""
            parsed = self._parse_action(candidate)
            if parsed is not None:
                if parsed.get("action") in ALLOWED_ACTIONS_SET:
                    return parsed
                try:
                    if self._driver_router.supports(parsed, goal, self._target_app_lock):
                        return parsed
                except Exception:
                    pass
            prev_response = candidate
        return None

    def _request_reconsideration(self, reason: str, goal: str, history: str, screen_state_text: str) -> Optional[Dict[str, Any]]:
        driver_actions: List[str] = []
        try:
            driver_actions = self._driver_router.list_actions()
        except Exception:
            driver_actions = []
        prompt = (
            f"{reason}\n"
            f"Goal: {goal}\n"
            f"Context:\n{screen_state_text}\n"
            f"History:\n{history}\n"
            f"Valid action types: {sorted(ALLOWED_ACTIONS_SET)}\n"
            f"Driver action types also allowed: {driver_actions[:30]}\n"
            'Return ONLY a JSON object with an "action" and required parameters.'
        )
        try:
            resp = self._call_llm(prompt)
        except Exception:
            resp = ""
        parsed = self._parse_action(resp)
        if parsed is not None:
            if parsed.get("action") in ALLOWED_ACTIONS_SET:
                return parsed
            try:
                if self._driver_router.supports(parsed, goal, self._target_app_lock):
                    return parsed
            except Exception:
                pass
        return None

    def _is_action_semantically_relevant(self, goal: str, parsed: Dict[str, Any]) -> bool:
        try:
            score = self._relevance_score(goal, parsed)
            # Basic app mismatch heuristic
            g = (goal or "").lower()
            txt = json.dumps(parsed).lower()
            if ("youtube" in txt and "spotify" in g) or ("spotify" in txt and "youtube" in g):
                return False
            return score >= SEMANTIC_MIN_SCORE
        except Exception:
            return True

    @staticmethod
    def _relevance_score(goal: str, parsed: Dict[str, Any]) -> float:
        goal_tokens = set(re.findall(r"[a-z0-9]+", (goal or "").lower()))
        action_desc = parsed.get("action", "")
        for k, v in parsed.items():
            if k == "action":
                continue
            action_desc += f" {str(v)}"
        act_tokens = set(re.findall(r"[a-z0-9]+", action_desc.lower()))
        if not goal_tokens or not act_tokens:
            return 0.0
        intersect = len(goal_tokens & act_tokens)
        union = len(goal_tokens | act_tokens)
        return intersect / max(union, 1)

    def _ground_parameters(self, parsed: Dict[str, Any], state: ScreenState, goal: str) -> Dict[str, Any]:
        action = parsed.get("action", "")
        if action == "click_text":
            target = str(parsed.get("text", "")).strip()
            if state.visible_text and all(target != t for t in state.visible_text):
                candidates = difflib.get_close_matches(target, state.visible_text, n=1, cutoff=0.6)
                if candidates:
                    parsed["text"] = candidates[0]
        if action in ("open_app", "focus_app") and self._target_app_lock:
            app = parsed.get("application", "")
            if app and app.lower() in (self._target_app_lock.lower(), self._target_app_lock.lower().replace("google ", "")):
                parsed["application"] = self._target_app_lock
        return parsed

    def _apply_cached_click_override(self, parsed: Dict[str, Any], state: ScreenState) -> Dict[str, Any]:
        action = parsed.get("action", "")
        app = (state.app_name or "").strip().lower()
        if not app or app in ("electron", "unknown", ""):
            return parsed
        if action == "click_text":
            key = str(parsed.get("text", "")).strip().lower()
        elif action == "click_icon":
            key = str(parsed.get("name", "")).strip().lower()
        else:
            return parsed
        cache = self._ui_cache.get(app) or {}
        if key and key in cache:
            x, y, conf = cache[key]
            if conf >= 0.2:
                return {"action": "click_at", "x": int(x), "y": int(y)}
        return parsed

    @staticmethod
    def _screen_change_confidence(prev: ScreenState, new: ScreenState) -> float:
        prev_set = set(prev.visible_text or [])
        new_set = set(new.visible_text or [])
        if not prev_set and not new_set:
            return 0.0
        diff = prev_set ^ new_set
        union = prev_set | new_set
        change_ratio = len(diff) / max(len(union), 1)
        return change_ratio

    def _compute_action_confidence(self, prev: ScreenState, new: ScreenState, parsed: Dict[str, Any], action_result: str, change_delta: float) -> float:
        score = 0.0
        score += 0.4 * max(0.0, min(1.0, change_delta))
        txt = ""
        if parsed.get("action") == "click_text":
            txt = str(parsed.get("text", "")).strip()
        if txt:
            ocr_match = 1.0 if any(t == txt for t in new.visible_text or []) else 0.0
            score += 0.3 * ocr_match
        expected = 0.0
        act = parsed.get("action", "")
        if act in ("open_app", "focus_app"):
            app = str(parsed.get("application", "")).strip()
            if app and app.lower() == (new.app_name or "").strip().lower():
                expected = 1.0
        score += 0.2 * expected
        score += 0.1 * (1.0 if self._is_success(action_result) else 0.0)
        return score

    def _update_ui_cache_from_state(self, parsed: Dict[str, Any], state: ScreenState) -> None:
        app = (state.app_name or "").strip().lower()
        if not app:
            return
        action = parsed.get("action", "")
        if action == "click_text":
            key = str(parsed.get("text", "")).strip().lower()
            if not key:
                return
            for elem in state.ui_elements or []:
                tx = str(elem.get("text", "") or "").strip().lower()
                if tx == key:
                    x = int(elem.get("x", 0))
                    y = int(elem.get("y", 0))
                    conf = float(elem.get("confidence", 0.0))
                    self._ui_cache.setdefault(app, {})[key] = (x, y, conf)
                    return
            for b in state.buttons or []:
                if (b.text or "").strip().lower() == key:
                    self._ui_cache.setdefault(app, {})[key] = (b.x, b.y, b.confidence)
                    return
        if action == "click_icon":
            key = str(parsed.get("name", "")).strip().lower()
            if not key:
                return
            for elem in state.ui_elements or []:
                cls = str(elem.get("class") or elem.get("label") or "").strip().lower()
                if cls == key:
                    x = int(elem.get("x", 0))
                    y = int(elem.get("y", 0))
                    conf = float(elem.get("confidence", 0.0))
                    self._ui_cache.setdefault(app, {})[key] = (x, y, conf)
                    return
            for ic in state.icons or []:
                if (ic.name or "").strip().lower() == key:
                    self._ui_cache.setdefault(app, {})[key] = (ic.x, ic.y, ic.confidence)
                    return

    # ------------------------------------------------------------------
    # Phase 4 & 5: Procedure memory integration
    # ------------------------------------------------------------------

    def _store_procedure(self, goal: str, result: AgentResult) -> None:
        """Store a successful procedure to memory for future replay."""
        if not PROCEDURE_MEMORY_AVAILABLE or self._procedure_memory is None:
            return
        if not result.success or not result.learned_procedure:
            return
        try:
            proc_id = self._procedure_memory.store(
                goal=goal,
                steps=result.learned_procedure,
                duration_ms=result.total_duration_ms,
            )
            if proc_id:
                self._emit_event("procedure_stored", {
                    "goal": goal,
                    "procedure_id": proc_id,
                    "steps_count": len(result.learned_procedure),
                })
        except Exception:
            pass  # Don't let storage failures break the agent

    def _try_procedure_replay(self, goal: str) -> Optional[AgentResult]:
        """
        Phase 5: Try to recall and replay a stored procedure.

        If a similar procedure exists, adapt it and replay step-by-step.
        Returns an AgentResult on success, or None to fall through to
        the full observe-act loop.
        """
        if not PROCEDURE_MEMORY_AVAILABLE or self._procedure_memory is None:
            return None

        try:
            replay_result = self._procedure_memory.generalize_and_replay(
                goal=goal,
                action_executor=self._execute,
                event_emitter=self._emit,
            )
        except Exception:
            return None

        if replay_result is None:
            return None  # No matching procedure found

        if replay_result.success:
            return AgentResult(
                success=True,
                summary=f"Replayed learned procedure: {replay_result.message}",
                steps=[],
                total_iterations=0,
                total_duration_ms=replay_result.duration_ms,
                goal=goal,
                learned_procedure=None,
            )

        # Replay failed — emit event and fall through to full loop
        self._emit_event("procedure_replay_fallback", {
            "goal": goal,
            "procedure_id": replay_result.procedure_id,
            "failed_at": replay_result.failed_at_step,
            "message": replay_result.message,
        })
        return None

    def _try_deterministic_shortcut(self, goal: str) -> Optional[AgentResult]:
        g = (goal or "").lower()
        m = re.search(r"open\s+spotify.*search\s+(.+?)\s+and\s+play", g)
        if m:
            query = m.group(1).strip().strip('"')
            # Normalize common phrasing like "search for X" → "X"
            if query.startswith("for "):
                query = query[4:].strip()
            # Collapse excess whitespace
            query = re.sub(r"\s+", " ", query)
            steps: List[AgentStep] = []
            started = time.time()
            try:
                # Step 1: Open Spotify
                step1_start = time.time()
                cmd = self._translate_to_dispatcher_command({"action": "open_app", "application": "Spotify"})
                res1 = self._execute(cmd or {"tool": "open_app", "arguments": {"application": "Spotify"}})
                step1 = AgentStep(
                    iteration=0,
                    screen_state_summary="[Desktop] Opening Spotify",
                    llm_response='{"action": "open_app", "application": "Spotify"}',
                    parsed_action={"action": "open_app", "application": "Spotify"},
                    action_result=str(res1),
                    success=self._is_success(str(res1)),
                    time=datetime.now().strftime("%H:%M:%S"),
                    duration_ms=(time.time() - step1_start) * 1000,
                )
                steps.append(step1)
                
                if WAIT_CONDITIONS_AVAILABLE:
                    try:
                        wait_for_app("Spotify", capture=self._screen_capture, timeout=6.0, interval=0.5)
                    except Exception:
                        time.sleep(1.0)
                        
                # Step 2: Open search (Cmd+K)
                step2_start = time.time()
                cmd = self._translate_to_dispatcher_command({"action": "press_hotkey", "keys": ["command", "k"]})
                res2 = self._execute(cmd or {"tool": "desktop", "action": "press_hotkey", "params": {"keys": ["command", "k"]}})
                step2 = AgentStep(
                    iteration=0,
                    screen_state_summary="[Spotify] Opening search",
                    llm_response='{"action": "press_hotkey", "keys": ["command", "k"]}',
                    parsed_action={"action": "press_hotkey", "keys": ["command", "k"]},
                    action_result=str(res2),
                    success=self._is_success(str(res2)),
                    time=datetime.now().strftime("%H:%M:%S"),
                    duration_ms=(time.time() - step2_start) * 1000,
                )
                steps.append(step2)
                
                # Step 3: Type search query
                step3_start = time.time()
                cmd = self._translate_to_dispatcher_command({"action": "type_text", "text": query})
                res3 = self._execute(cmd or {"tool": "desktop", "action": "type_text", "params": {"text": query}})
                step3 = AgentStep(
                    iteration=0,
                    screen_state_summary=f"[Spotify] Searching for '{query}'",
                    llm_response=f'{{"action": "type_text", "text": "{query}"}}',
                    parsed_action={"action": "type_text", "text": query},
                    action_result=str(res3),
                    success=self._is_success(str(res3)),
                    time=datetime.now().strftime("%H:%M:%S"),
                    duration_ms=(time.time() - step3_start) * 1000,
                )
                steps.append(step3)
                
                # Step 4: Press Enter to search
                step4_start = time.time()
                cmd = self._translate_to_dispatcher_command({"action": "press_key", "key": "return"})
                res4 = self._execute(cmd or {"tool": "desktop", "action": "press_hotkey", "params": {"keys": ["return"]}})
                step4 = AgentStep(
                    iteration=0,
                    screen_state_summary=f"[Spotify] Executing search for '{query}'",
                    llm_response='{"action": "press_key", "key": "return"}',
                    parsed_action={"action": "press_key", "key": "return"},
                    action_result=str(res4),
                    success=self._is_success(str(res4)),
                    time=datetime.now().strftime("%H:%M:%S"),
                    duration_ms=(time.time() - step4_start) * 1000,
                )
                steps.append(step4)
                
                if WAIT_CONDITIONS_AVAILABLE:
                    try:
                        wait_for_change(reference_state=None, capture=self._screen_capture, timeout=4.0, interval=0.5)
                    except Exception:
                        time.sleep(1.0)
                        
                # Step 5: Start playback with Shift+Enter (plays focused search result)
                step5_start = time.time()
                time.sleep(1.0)
                cmd = self._translate_to_dispatcher_command({"action": "press_hotkey", "keys": ["shift", "return"]})
                res5 = self._execute(cmd or {"tool": "desktop", "action": "press_hotkey", "params": {"keys": ["shift", "return"]}})
                
                step5 = AgentStep(
                    iteration=0,
                    screen_state_summary=f"[Spotify] Starting playback for '{query}'",
                    llm_response='{"action": "press_hotkey", "keys": ["shift", "return"]}',
                    parsed_action={"action": "press_hotkey", "keys": ["shift", "return"]},
                    action_result=str(res5),
                    success=self._is_success(str(res5)),
                    time=datetime.now().strftime("%H:%M:%S"),
                    duration_ms=(time.time() - step5_start) * 1000,
                )
                steps.append(step5)
                
                success = self._is_success(str(res5))
                if success:
                    return AgentResult(
                        success=True,
                        summary=f"Opened Spotify and started playing: {query}",
                        steps=steps,
                        total_iterations=0,
                        total_duration_ms=(time.time() - started) * 1000,
                        goal=goal,
                        learned_procedure=None,
                    )
            except Exception:
                # Fallback to full agent loop
                return None
        return None


# ---------------------------------------------------------------------------
# Complexity detection
# ---------------------------------------------------------------------------

def is_complex_task(prompt: str) -> bool:
    """
    Heuristic to detect whether a prompt requires the agent loop
    vs. a simple single-command execution.

    Complex tasks involve multiple apps, navigation, or multi-step workflows.
    Simple tasks are direct commands like "open spotify" or "set volume to 50".
    """
    if not prompt:
        return False
    lower = prompt.lower().strip()

    # Short commands are almost always simple
    word_count = len(lower.split())
    if word_count <= 4:
        return False

    # Explicit multi-step indicators
    multi_step_patterns = [
        r"\b(?:and then|then|after that|next|afterwards)\b",
        r"\b(?:go to|navigate to|find|search for|look for)\b.*\b(?:and|then|click|select|open)\b",
        r"\b(?:open|launch|start)\b.*\b(?:and|then)\b.*\b(?:search|find|go to|navigate|type|click|play)\b",
        r"\b(?:first|step \d|1\.)\b",
        # "open X and <action>" — two distinct actions joined by "and"
        r"\b(?:open|launch|start)\b\s+.+\s+\band\b\s+(?:take|record|capture|snap|send|write|compose|create|make|play|search|find|type|click|select|download|upload|save|delete|close|enable|disable|set|change|toggle|turn|run|execute|browse|navigate|go|open|enter)",
        # Multiple "and" connectors suggesting a chain of actions
        # e.g. "open safari and open a new window and open youtube"
        r"\band\b.*\band\b",
    ]
    for pattern in multi_step_patterns:
        if re.search(pattern, lower):
            return True

    # Tasks involving app navigation + specific content
    nav_patterns = [
        # "play X playlist/album/song on Y" with specific content name
        r"(?:play|start|put on)\s+.{5,}\s+(?:playlist|album|song|track)\s+(?:on|in|from)\s+\w+",
        # "go to settings and enable/disable X"
        r"(?:go to|open)\s+.+\s+(?:and|then)\s+(?:enable|disable|turn on|turn off|change|set|toggle)",
        # "search for X in/on Y and click/select/play"
        r"(?:search|find|look)\s+.+\s+(?:and|then)\s+(?:click|select|play|open|download)",
        # "create X in Y"
        r"(?:create|make|add|new)\s+.+\s+(?:in|on|at)\s+.+\s+(?:and|then|with)",
    ]
    for pattern in nav_patterns:
        if re.search(pattern, lower):
            return True

    # Multiple action verbs suggest multi-step
    action_verbs = [
        "open", "click", "type", "search", "navigate", "go to",
        "select", "play", "find", "enable", "disable", "create",
        "download", "upload", "send", "save", "close", "switch",
        "enter", "browse", "launch", "start", "visit", "new window",
        "new tab",
    ]
    verb_count = sum(1 for v in action_verbs if v in lower)
    if verb_count >= 2:
        return True

    # Mentions of specific in-app content that requires navigation
    content_patterns = [
        r"(?:play|start)\s+(?:the\s+)?(?:my\s+)?.{4,}\s+(?:on|in)\s+spotify",
        r"(?:open|go to)\s+.+\s+(?:in|on)\s+(?:chrome|safari|firefox|settings|finder)",
        r"(?:send|compose|write)\s+.+\s+(?:in|on|using)\s+(?:mail|messages|slack|teams)",
    ]
    for pattern in content_patterns:
        if re.search(pattern, lower):
            return True

    return False
