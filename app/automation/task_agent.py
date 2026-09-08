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
import platform
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse
import difflib

from pydantic import ValidationError
try:
    from pydantic import TypeAdapter
except Exception:
    TypeAdapter = None

try:
    from app.automation.app_catalog import extract_explicit_apps, resolve_app_name
except Exception:
    extract_explicit_apps = None
    resolve_app_name = None

try:
    from app.automation.desktop import _is_app_installed, _fallback_installed_browser
except Exception:
    _is_app_installed = None
    _fallback_installed_browser = None

try:
    from app.automation.app_workflows import (
        lookup_workflow,
        get_macos_knowledge,
        get_all_app_hints_for_goal,
    )
    APP_WORKFLOWS_AVAILABLE = True
except Exception:
    APP_WORKFLOWS_AVAILABLE = False
    lookup_workflow = None
    get_macos_knowledge = None
    get_all_app_hints_for_goal = None

from app.automation.actions import AutomationAction
from app.automation.safety import is_dangerous_text
from app.automation.screen_state import ScreenState, ScreenStateCapture
from app.automation.capability_groups import (
    CapabilityGroup
)
from app.brain import BrainRequest, SecretaryBrain
from app.cloud import CloudPlanner, PlanningMode, get_cloud_planner
from app.routing import IntentRouter, IntentType, get_intent_router

try:
    from app.automation.wait_conditions import (
        wait_for_text,
        wait_for_app,
        wait_for_change,
        assert_text_visible,
        assert_app_active,
    )
    WAIT_CONDITIONS_AVAILABLE = True
except Exception:
    WAIT_CONDITIONS_AVAILABLE = False

try:
    PROCEDURE_MEMORY_AVAILABLE = True
except Exception:
    PROCEDURE_MEMORY_AVAILABLE = False


def _pydantic_dump(model: Any) -> Dict[str, Any]:
    if hasattr(model, "model_dump"):
        return model.model_dump()
    if hasattr(model, "dict"):
        return model.dict()
    return dict(model)


def _pydantic_validate_action(obj: Any) -> Optional[Dict[str, Any]]:
    try:
        if TypeAdapter is not None:
            action_model = TypeAdapter(AutomationAction).validate_python(obj)
        else:
            from pydantic import parse_obj_as

            action_model = parse_obj_as(AutomationAction, obj)
        return _pydantic_dump(action_model)
    except ValidationError:
        return None


def _pydantic_validate_action_list(objs: Any) -> List[Dict[str, Any]]:
    try:
        if TypeAdapter is not None:
            actions = TypeAdapter(List[AutomationAction]).validate_python(objs)
        else:
            from pydantic import parse_obj_as

            actions = parse_obj_as(List[AutomationAction], objs)
        return [_pydantic_dump(a) for a in actions]
    except ValidationError:
        return []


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
    confidence: float = 0.0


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

DEFAULT_MAX_ITERATIONS = 6
DEFAULT_STEP_DELAY = 1.0  # seconds between steps for UI to settle
DEFAULT_VISION_ENABLED = os.getenv("SECRETARY_VISION_ENABLED", "true").lower() in (
    "true", "1", "yes", "on",
)
DEFAULT_FULL_CAPTURE_INTERVAL = int(os.getenv("TASK_AGENT_FULL_CAPTURE_INTERVAL", "3") or "3")
SEMANTIC_MIN_SCORE = float(os.getenv("TASK_AGENT_SEMANTIC_MIN_SCORE", "0.12"))
APP_FOCUS_CONFIDENCE_SECONDS = float(os.getenv("TASK_AGENT_FOCUS_CONFIDENCE_SECONDS", "8.0"))
SCREEN_CHANGE_MIN_DELTA = float(os.getenv("TASK_AGENT_SCREEN_CHANGE_MIN_DELTA", "0.08"))
DEFAULT_PLANNING_ENABLED = os.getenv("TASK_AGENT_PLANNING_ENABLED", "true").lower() in (
    "true", "1", "yes", "on",
)
REPLAN_MAX_ATTEMPTS = int(os.getenv("TASK_AGENT_REPLAN_MAX", "1") or "1")
# Threshold below which a "successful" (no error string) action is still
# flagged as unverified -- matches the confidence gate _ui_cache already
# uses for its own click-override reuse, so both subsystems agree on what
# "low confidence" means.
LOW_CONFIDENCE_THRESHOLD = float(os.getenv("TASK_AGENT_LOW_CONFIDENCE_THRESHOLD", "0.2"))
CONSECUTIVE_LOW_CONFIDENCE_WARN_AT = int(os.getenv("TASK_AGENT_LOW_CONFIDENCE_WARN_AT", "2") or "2")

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
    "browser.click_first_href_containing",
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
    "is_app_open",
    "screenshot",
    "login_to_website",
    "download_file",
    "send_email",
    "post_message",
    "upload_file",
    "fill_form",
    "reset_password",
    "skill.web_search",
    "safari.open_url",
    "safari.search",
    "safari.new_tab",
    "safari.close_tab",
    "safari.reload",
    "chrome.open_url",
    "chrome.search",
    "chrome.new_tab",
    "chrome.close_tab",
    "chrome.reload",
    "skill.summarize",
    "skill.research_ai_news",
    "skill.research_web",
    "skill.write_report",
    "skill.export_chat_to_pdf",
    "skill.search_files",
    "skill.ocr_image",
    "done",
    "stuck",
    "run_procedure",
    "ui.search_command",
    "terminal.run",
    "shell.run",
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
- Launch/Start an app: {{"action": "open_app", "application": "App Name"}}
- Bring app to foreground: {{"action": "focus_app", "application": "App Name"}}
- Open a website URL (ONLY for navigation): {{"action": "open_url", "url": "https://www.google.com"}}
- Search within the active app (command palette / menu search): {{"action": "ui.search_command", "query": "open folder"}}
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
- Check if an app is running now: {{"action": "is_app_open", "app": "Calendar"}}
- Take a screenshot to observe: {{"action": "screenshot"}}
- Browser click by text: {{"action": "browser.click_text", "text": "Sign in"}}
- Browser click by selector: {{"action": "browser.click_selector", "selector": "button[type=submit]"}}
- Browser fill a field: {{"action": "browser.fill_field", "field": "Email", "value": "me@example.com"}}
- Browser press a key: {{"action": "browser.press_key", "key": "Enter"}}
- Browser upload a file: {{"action": "browser.set_file_input", "path": "/path/file.pdf", "field": "Upload"}}
- Browser scrape a page (headless-only, NOT the visible Safari/Chrome window -- if Safari or Chrome is the app you're actually working in, use safari.extract_text / safari.snapshot_elements instead, or browser.* for Chrome): {{"action": "browser.scrape", "url": "https://example.com", "item_selector": ".result", "fields": {{"title": "h2", "link": "a"}}, "max_items": 10}}
- Search the live web and collect sources: {{"action": "skill.research_web", "query": "latest AI coding agents", "max_results": 3}}
- Run a web search and return result URLs: {{"action": "skill.web_search", "query": "OpenAI latest announcements"}}
- Summarize provided content: {{"action": "skill.summarize", "text": "content to summarize"}}
- CONVERT CONTENT TO DOCUMENT: {{"action": "skill.write_report", "title": "Report Title", "summary": "...", "format": "pdf"}}
- Write and save a research report/summary to disk: {{"action": "skill.write_report", "title": "Research Report", "summary": "actual content here", "format": "rtf"}}
- EXPORT ENTIRE CHAT TRANSCRIPT TO PDF: {{"action": "skill.export_chat_to_pdf", "title": "Chat Export", "path": "/path/to/export.pdf", "open": true}}
- Search for files on macOS (Spotlight): {{"action": "skill.search_files", "query": "filename part"}}
- Extract text from image (OCR): {{"action": "skill.ocr_image", "path": "/path/to/image.png"}}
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
- Safari: {{"action": "safari.open_url", "url": "https://www.google.com"}}
- Safari Search: {{"action": "safari.search", "query": "something"}}
- Safari New Tab: {{"action": "safari.new_tab", "url": "https://www.google.com"}}
- Safari click first search result (real DOM click, use this instead of guessing a selector): {{"action": "safari.click_first_result"}}
- Safari read the current page's visible text (use to answer questions about search results without OCR): {{"action": "safari.extract_text"}}
- PREFERRED for "search the web and click/read a result": skill.safari_search verifies real results actually loaded (not just "navigated successfully"), skill.safari_click_result takes a plain 1-based index instead of a guessed selector, and skill.safari_read_page reads the real page text. Use these three together instead of composing safari.search + browser.click_selector + safari.extract_text by hand: {{"action": "skill.safari_search", "query": "latest SpaceX Starship launch"}}, then {{"action": "skill.safari_click_result", "index": 1}}, then {{"action": "skill.safari_read_page"}}
- Safari list numbered clickable/fillable elements on the current page (call this FIRST whenever you need to click or fill something in Safari that isn't the first search result -- never invent a CSS selector): {{"action": "safari.snapshot_elements"}}
- Safari click a numbered element from the last safari.snapshot_elements list: {{"action": "safari.click_element", "index": 3}}
- Safari fill a numbered input from the last safari.snapshot_elements list: {{"action": "safari.fill_element", "index": 0, "value": "some text"}}
- Chrome: {{"action": "chrome.search", "query": "something"}}
- Chrome New Tab: {{"action": "chrome.new_tab", "url": "https://www.google.com"}}
- PREFERRED for any web task when Chrome is the active/locked browser (search, click a result, fill a form, extract content, etc.): chrome.browser_agent hands the WHOLE task to a real, autonomous browser-driving agent that handles searching, clicking, and reading in one call -- do NOT compose it step by step with browser.click_selector/browser.extract_content when Chrome is the target; describe the complete outcome you need instead: {{"action": "chrome.browser_agent", "task": "search for the latest SpaceX Starship launch news, click a result, and summarize it in one sentence"}}
- Finder: {{"action": "finder.open_path", "path": "~/Downloads"}}
- Notes: {{"action": "notes.create_note", "text": "..." }}
- Calendar: {{"action": "calendar.create_event", "title": "Meeting", "date": "tomorrow", "time": "3pm"}}
- Mail: {{"action": "mail.compose", "to": "a@b.com", "subject": "Hi", "body": "...", "send": false}}
- Messages: {{"action": "messages.send", "to": "Name", "text": "..."}}
SHELL COMMANDS (PREFERRED for file/folder operations — much more reliable than GUI):
- Run a shell command directly: {{"action": "shell.run", "command": "mkdir -p ~/Desktop/myproject"}}
- Run shell and open in a new VSCode window: {{"action": "shell.run", "command": "code -n ~/Desktop/myproject"}}
- Run shell with working dir: {{"action": "shell.run", "command": "ls -la", "cwd": "~/Desktop"}}
- Run in Terminal.app: {{"action": "terminal.run", "command": "npm init -y"}}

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
 - browser.set_file_input(path, field|selector) → upload a file via input[type=file] (headless-only browser, NOT the visible Safari/Chrome window)
- skill.research_web(query, max_results) → search the web, scrape top sources, and return cited research notes
- skill.web_search(query) → search the web and return result URLs
- skill.summarize(text) → summarize provided content with sources preserved when present
- skill.write_report(title, summary, format?, output_path?, open?) → convert content to a document file (PDF, RTF, MD). Use this for "make it into PDF", "save that as a document", or "turn it into a report". If summary is not provided, the system will automatically use the last assistant response.
- skill.export_chat_to_pdf(title?, path?, open?) → export the ENTIRE conversation transcript to a PDF. Use ONLY when the user says "export the chat" or "save our conversation". Do NOT use for "make it into PDF" (use write_report instead).
- skill.search_files(query) → search for local files by name using macOS Spotlight index (mdfind)
- skill.ocr_image(path) → extract text from an image file using OCR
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
2. NEVER use a CSS selector, URL, or text label that you cannot see in the CURRENT SCREEN STATE.
3. DO NOT use information from your training data or external context (like Google search suggestions) to guess selectors. If it's not on the screen, you cannot click it.
4. To open or switch to an application on the computer, ALWAYS use open_app.
5. NEVER use open_url or safari.open_url to launch the Safari application. Use open_app "Safari" instead.
6. ONLY use open_url or safari.open_url if you are already inside a browser and need to navigate to a SPECIFIC website URL mentioned by the user.
7. If the user says "open safari" or "start chrome", use open_app.
8. LOOK at the screen state carefully — what app is active? What text is visible?
9. When Safari is the active/target browser and you need to click or fill something that ISN'T just "the first search result," call safari.snapshot_elements FIRST, then act on a numbered index with safari.click_element / safari.fill_element. NEVER invent a CSS selector for browser.click_selector — if you don't have a selector visible on screen or from a snapshot, you cannot know a real one, and guessing produces "NOT_FOUND" or clicks the wrong thing. browser.click_text, browser.fill_field, browser.press_key, and browser.click_first_href_containing also run for real against the visible Safari window's actual page DOM (via the Safari driver) when Safari is the target. When Chrome is the active/target browser instead, prefer chrome.browser_agent directly — it hands your whole task to a real, autonomous browser-driving agent instead of you composing browser.* actions by hand (though browser.open_url/click_selector/click_first_href_containing/fill_field/extract_content/scrape do also run for real against a visible, dedicated automation Chrome window if you use them directly with Chrome as the target). In every OTHER context (no specific browser open, or a goal that explicitly asks for background/headless scraping via skill.research_web, skill.web_search), browser.* instead controls a separate, hidden automation browser window that is NOT what the user sees and will not affect the real screen. When in doubt, or for apps other than Safari/Chrome, use the visual/keyboard actions: click_text, click_at, type_text, press_hotkey, press_key, scroll.
10. After every action, the next iteration shows you the updated screen — READ IT.
11. If the screen didn't change after an action, try a DIFFERENT approach — DO NOT repeat the same action with the same parameters.
12. If the goal is already achieved (based on screen state), return done immediately.
13. Maximum {max_iterations} iterations. Be efficient — NEVER repeat an action that already succeeded.
14. ABSOLUTELY NEVER issue the same action with the same parameters twice in a row.
   - If open_app already succeeded for "Safari", do NOT call open_app "Safari" again.
   - Instead use focus_app to bring it to the foreground, or proceed to the next step.
   - ALWAYS provide the 'application' name for open_app, focus_app, and close_app.
15. If you already opened an app successfully (shown as [✓] in history), it IS running.
   The Active App in screen state may still show a different app — that's normal.
   Use focus_app to bring your target app to the foreground, then continue.
16. If click_text fails or doesn't achieve what you wanted, try a DIFFERENT approach:
   - Use click_at with coordinates if you can see the target's position
   - Use click_icon for buttons/icons instead of their text labels
   - Use press_hotkey for keyboard shortcuts
   - Use a different, more specific text string that uniquely identifies the target
17. TEMPORAL REASONING:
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
16. When you see search results or a list of items, prefer deterministic anchors:
    - browser.click_selector for first-result patterns (e.g. first video/result selectors)
    - exact visible link/button text from DOM/accessibility snapshots
    Avoid vague placeholders like "first video result" unless they are exact visible labels.
17. If you need to take a photo (Photo Booth, camera apps): open the app, wait for
    it to load, then look for a capture/shutter button and click it.

PREFER SHELL COMMANDS FOR FILE/FOLDER OPERATIONS:
18. When creating files, folders, or projects — ALWAYS prefer shell.run over GUI navigation:
    - shell.run with "mkdir -p ~/Desktop/myproject" instead of navigating Finder
    - shell.run with "code -n ~/Desktop/myproject" to open a folder directly in a new VSCode window
    - shell.run with "touch ~/Desktop/file.txt" to create files
    - shell.run with "open ~/Desktop" to open Finder at a path
    This is MUCH more reliable than clicking through file dialogs.

STRATEGY WHEN STUCK:
19. If an action failed, DO NOT retry it identically. Instead:
    - Try shell.run as an alternative (e.g., mkdir instead of Finder "New Folder")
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
- Launch/Start an app: {"action": "open_app", "application": "Spotify"}
- Bring app to foreground: {"action": "focus_app", "application": "Spotify"}
- Search within the active app (command palette / menu search): {"action": "ui.search_command", "query": "open folder"}
- Open a website URL (ONLY for navigation): {"action": "open_url", "url": "https://www.google.com"}
- Click on text: {"action": "click_text", "text": "Search"}
- Click on icon: {"action": "click_icon", "name": "play button"}
- Click at coordinates: {"action": "click_at", "x": 100, "y": 200}
- Type text: {"action": "type_text", "text": "violin playlist"}
- Press key: {"action": "press_key", "key": "return"}
- Press keyboard shortcut: {"action": "press_hotkey", "keys": ["command", "k"]}
- Scroll: {"action": "scroll", "amount": -300}
- Browser click by text: {"action": "browser.click_text", "text": "Sign in"}
- Browser click by selector: {"action": "browser.click_selector", "selector": "button[type=submit]"}
- Browser fill field: {"action": "browser.fill_field", "field": "Email", "value": "me@example.com"}
- Browser press key: {"action": "browser.press_key", "key": "Enter"}
- Browser upload file: {"action": "browser.set_file_input", "path": "/path/file.pdf", "field": "Upload"}
- Browser scrape page (headless-only, NOT the visible Safari/Chrome window -- if Safari or Chrome is the app you're actually working in, use safari.extract_text / safari.snapshot_elements instead, or browser.* for Chrome): {"action": "browser.scrape", "url": "https://example.com", "item_selector": ".result", "fields": {"title": "h2", "link": "a"},"max_items": 10}
- Get weather: {"action": "get_weather", "location": "current location"}
- Wait for app: {"action": "wait_for_app", "app": "Spotify", "timeout": 5}
- Wait for text: {"action": "wait_for_text", "text": "Search", "timeout": 8}
- Wait for change: {"action": "wait_for_change", "timeout": 6}
- Assert text: {"action": "assert_text", "text": "Playing"}
- Done: {"action": "done", "summary": "what was accomplished"}
SEMANTIC ACTIONS (use when it saves multiple steps):
- Log into site: {"action": "login_to_website", "url": "https://example.com", "username": "me", "password": "secret"}
- Download file: {"action": "download_file", "url": "https://example.com/file.pdf", "link_text": "Download"}
- Send email: {"action": "send_email", "to": "a@b.com", "subject": "Hi", "body": "..."}
- Post message: {"action": "post_message", "app": "slack", "channel": "#general", "text": "..."}
- Upload file: {"action": "upload_file", "url": "https://example.com/upload", "path": "/path/file.pdf", "field": "Upload"}
- Fill form: {"action": "fill_form", "url": "https://example.com/form", "fields": {"Name": "Ada", "Email": "a@b.com"}, "submit": true}
- Reset password: {"action": "reset_password", "url": "https://example.com/login", "email": "a@b.com"}
DRIVER ACTIONS (use when target app is known to reduce steps):
- Safari: {"action": "safari.open_url", "url": "https://www.google.com"}
- Safari Search: {"action": "safari.search", "query": "something"}
- Safari New Tab: {"action": "safari.new_tab", "url": "https://www.google.com"}
- Safari click first search result (real DOM click): {"action": "safari.click_first_result"}
- Safari read current page text: {"action": "safari.extract_text"}
- PREFERRED for "search the web and click/read a result": skill.safari_search (verifies results actually loaded), skill.safari_click_result (1-based index, no guessed selector), skill.safari_read_page -- use these three instead of composing lower-level actions by hand: {"action": "skill.safari_search", "query": "..."}, {"action": "skill.safari_click_result", "index": 1}, {"action": "skill.safari_read_page"}
- Safari list numbered clickable/fillable elements (call first before clicking/filling anything other than the first result -- never invent a CSS selector): {"action": "safari.snapshot_elements"}
- Safari click a numbered element: {"action": "safari.click_element", "index": 3}
- Safari fill a numbered input: {"action": "safari.fill_element", "index": 0, "value": "some text"}
- Chrome: {"action": "chrome.search", "query": "something"}
- Chrome New Tab: {"action": "chrome.new_tab", "url": "https://www.google.com"}
- PREFERRED for any web task when Chrome is the active/locked browser: chrome.browser_agent hands the whole task to a real autonomous browser-driving agent (search, click, extract, in one call) -- describe the complete outcome rather than composing browser.click_selector/browser.extract_content by hand: {"action": "chrome.browser_agent", "task": "search for X, click a result, and summarize it"}
- Finder: {"action": "finder.open_path", "path": "~/Downloads"}
- Notes: {"action": "notes.create_note", "text": "..." }
- Calendar: {"action": "calendar.create_event", "title": "Meeting", "date": "tomorrow", "time": "3pm"}
- Mail: {"action": "mail.compose", "to": "a@b.com", "subject": "Hi", "body": "...", "send": false}

PLANNING RULES:
- Plan 3-8 steps maximum.
- NEVER use a selector, URL, or text label that is not visible on the screen.
- ALWAYS use open_app to launch or start an application. NEVER use open_url to launch an app.
- ONLY use open_url or safari.open_url if you are already inside a browser and need to navigate to a specific website.
- Always provide the application name for open_app, focus_app, and close_app.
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
        canonical = self._p._canonicalize_application_name(name)
        if canonical and self._p._has_recent_assumed_active_app(canonical):
            return
        focus_res = str(self._do({"action": "focus_app", "application": name}) or "")
        if self._p._is_success(focus_res):
            if canonical:
                self._p._mark_assumed_active_app(canonical)
        else:
            open_res = str(self._do({"action": "open_app", "application": name}) or "")
            if self._p._is_success(open_res) and canonical:
                self._p._mark_assumed_active_app(canonical)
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
        g = self._p._goal_stem_for_lock(goal).lower()
        lock = (app_lock or "").lower()
        if a in ("spotify.play_playlist", "spotify.search", "spotify.play", "spotify.pause", "spotify.next_track", "play_music"):
            return True
        if "spotify" in g or lock == "spotify":
            return a in ("open_app", "focus_app", "press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        a = str(action.get("action", "")).strip().lower()
        if a in ("open_app", "focus_app", "press_hotkey", "type_text", "press_key", "scroll", "click_text", "click_icon", "click_at"):
            return self._do({k: v for k, v in action.items()})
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
        if a.startswith("spotify."):
            return f"Error: Unknown Spotify action: {a}"
        return "Driver executed: Spotify"

def _safari_run_js(js_code: str, timeout: float = 8.0) -> Tuple[bool, str]:
    """
    Execute JavaScript in Safari's frontmost document via JXA (JavaScript for
    Automation). This drives the real, visible Safari window the user is
    looking at -- unlike Playwright, which only automates its own bundled
    WebKit build and cannot control the actual Safari.app at all. Requires
    only the same Automation permission (System Settings > Privacy &
    Security > Automation) already needed for every other AppleScript-based
    action in this file -- confirmed to work with no extra setup.
    """
    encoded = json.dumps(js_code)
    script = (
        'var Safari = Application("Safari");\n'
        'if (Safari.documents.length === 0) { "__NO_DOCUMENT__"; } else {\n'
        '  var doc = Safari.documents[0];\n'
        f'  Safari.doJavaScript({encoded}, {{in: doc}});\n'
        '}\n'
    )
    try:
        result = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", script],
            capture_output=True, text=True, timeout=timeout,
        )
        if result.returncode != 0:
            return False, (result.stderr or "unknown error").strip()
        out = (result.stdout or "").strip()
        if out == "__NO_DOCUMENT__":
            return False, "Safari has no open window/document."
        return True, out
    except Exception as exc:
        return False, str(exc)


def _safari_run_applescript(script: str, timeout: float = 8.0) -> Tuple[bool, str]:
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=timeout,
        )
        if result.returncode != 0:
            return False, (result.stderr or "unknown error").strip()
        return True, (result.stdout or "").strip()
    except Exception as exc:
        return False, str(exc)


# JS payloads for real DOM interaction, injected via _safari_run_js. Each is
# a self-invoking function so it can be embedded as a single JSON-encoded
# string and always returns a short status string.
_SAFARI_JS_CLICK_SELECTOR = """
(function(selector) {
    var el = document.querySelector(selector);
    if (!el) return "NOT_FOUND";
    el.scrollIntoView({block: "center"});
    el.click();
    return "OK";
})(%s);
"""

_SAFARI_JS_CLICK_TEXT = """
(function(text) {
    var needle = text.trim().toLowerCase();
    var candidates = Array.from(document.querySelectorAll(
        "a, button, [role=button], input[type=submit], input[type=button], summary, label"
    ));
    function label(el) { return (el.innerText || el.value || "").trim().toLowerCase(); }
    var match = candidates.find(function(el) { return label(el) === needle; })
        || candidates.find(function(el) { return label(el).indexOf(needle) !== -1; });
    if (!match) return "NOT_FOUND";
    match.scrollIntoView({block: "center"});
    match.click();
    return "OK";
})(%s);
"""

_SAFARI_JS_FILL_FIELD = """
(function(field, value) {
    var needle = field.trim().toLowerCase();
    var inputs = Array.from(document.querySelectorAll("input, textarea"));
    function hay(el) {
        var labelText = (el.labels && el.labels.length) ? el.labels[0].innerText : "";
        return [el.name, el.id, el.placeholder, el.getAttribute("aria-label"), labelText]
            .filter(Boolean).join(" ").toLowerCase();
    }
    var el = inputs.find(function(i) { return needle && hay(i).indexOf(needle) !== -1; });
    if (!el && inputs.length === 1) el = inputs[0];
    if (!el && inputs.length > 0) el = inputs[0];
    if (!el) return "NOT_FOUND";
    el.focus();
    el.value = value;
    el.dispatchEvent(new Event("input", {bubbles: true}));
    el.dispatchEvent(new Event("change", {bubbles: true}));
    return "OK";
})(%s, %s);
"""

_SAFARI_JS_CLICK_FIRST_RESULT = """
(function() {
    var candidates = Array.from(document.querySelectorAll("#search a h3, #rso a h3"));
    if (!candidates.length) candidates = Array.from(document.querySelectorAll("h3 a, a h3"));
    if (!candidates.length) return "NOT_FOUND";
    var heading = candidates[0];
    var link = heading.closest("a") || heading;
    link.scrollIntoView({block: "center"});
    link.click();
    return "OK:" + (heading.innerText || "").trim();
})();
"""

# Shared building blocks for the skill.safari_* actions: count/click a real
# search-result link by index instead of a guessed selector, so
# skill.safari_search can report a truthful "N results found" (not just
# "navigated successfully") and skill.safari_click_result can take a plain
# 1-based index instead of the model inventing a CSS selector.
_SAFARI_JS_COUNT_SEARCH_RESULTS = """
(function() {
    var candidates = Array.from(document.querySelectorAll("#search a h3, #rso a h3"));
    if (!candidates.length) candidates = Array.from(document.querySelectorAll("h3 a, a h3"));
    return String(candidates.length);
})();
"""

_SAFARI_JS_CLICK_RESULT_BY_INDEX = """
(function(idx) {
    var candidates = Array.from(document.querySelectorAll("#search a h3, #rso a h3"));
    if (!candidates.length) candidates = Array.from(document.querySelectorAll("h3 a, a h3"));
    if (!candidates.length) return "NOT_FOUND:0";
    if (idx < 1 || idx > candidates.length) return "OUT_OF_RANGE:" + candidates.length;
    var heading = candidates[idx - 1];
    var link = heading.closest("a") || heading;
    link.scrollIntoView({block: "center"});
    link.click();
    return "OK:" + (heading.innerText || "").trim();
})(%s);
"""

_SAFARI_JS_SUBMIT_FOCUSED_FORM = """
(function() {
    var el = document.activeElement;
    var form = (el && el.form) || document.querySelector("form");
    if (!form) return "NO_FORM";
    if (form.requestSubmit) { form.requestSubmit(); } else { form.submit(); }
    return "OK";
})();
"""

_SAFARI_JS_EXTRACT_TEXT = "document.body.innerText.slice(0, 4000);"

_SAFARI_JS_CURRENT_URL = "document.URL;"

# Indexed-element interaction, the same technique the most successful
# open-source browser agents (e.g. browser-use) use instead of asking the
# model to invent a CSS selector or guess pixel coordinates: scan the page
# once for interactive elements, hand the model a numbered list of what's
# actually there, and let it act by index. Elements are stashed on `window`
# so a later click/fill call can look the same element back up by index
# within the same page (a navigation naturally invalidates old indices,
# same as browser-use's re-scan-per-turn behavior).
_SAFARI_JS_SNAPSHOT_ELEMENTS = """
(function() {
    var selectors = 'a[href], button, input, textarea, select, summary, ' +
        '[role="button"], [role="link"], [role="checkbox"], [role="textbox"], [onclick]';
    var seen = new Set();
    var elements = Array.from(document.querySelectorAll(selectors)).filter(function(el) {
        if (seen.has(el)) return false;
        seen.add(el);
        var rect = el.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return false;
        var style = window.getComputedStyle(el);
        if (style.visibility === "hidden" || style.display === "none") return false;
        return true;
    }).slice(0, 60);
    window.__secretary_elements__ = elements;
    if (!elements.length) return "NO_INTERACTIVE_ELEMENTS";
    var lines = elements.map(function(el, i) {
        var tag = el.tagName.toLowerCase();
        var role = el.getAttribute("role") || tag;
        var text = (el.innerText || el.value || el.placeholder ||
            el.getAttribute("aria-label") || el.getAttribute("title") || "")
            .trim().replace(/\\s+/g, " ").slice(0, 70);
        return "[" + i + "] <" + role + "> " + text;
    });
    return lines.join("\\n");
})();
"""

_SAFARI_JS_CLICK_BY_INDEX = """
(function(index) {
    var els = window.__secretary_elements__;
    if (!els || !els[index]) return "NOT_FOUND: run safari.snapshot_elements first, or index is stale after navigation.";
    var el = els[index];
    el.scrollIntoView({block: "center"});
    el.click();
    return "OK";
})(%s);
"""

_SAFARI_JS_FILL_BY_INDEX = """
(function(index, value) {
    var els = window.__secretary_elements__;
    if (!els || !els[index]) return "NOT_FOUND: run safari.snapshot_elements first, or index is stale after navigation.";
    var el = els[index];
    el.focus();
    el.value = value;
    el.dispatchEvent(new Event("input", {bubbles: true}));
    el.dispatchEvent(new Event("change", {bubbles: true}));
    return "OK";
})(%s, %s);
"""


class SafariDriver(AppDriver):
    app_name = "Safari"

    @staticmethod
    def _is_search_click_read_goal(goal: str) -> bool:
        """
        Goals shaped like "search X, click a result, tell me what it says".
        For this specific shape, restrict to the three verified
        skill.safari_* actions instead of leaving older, easier-to-misuse
        options (browser.click_selector, browser.click_first_href_containing)
        also on the menu. Observed live: even with clear redirect error
        messages already in place for bad selectors/wrong backends, the
        model doesn't reliably pivot to the correct action after a bad
        guess -- it tries a DIFFERENT wrong thing instead (a hallucinated
        selector, then browser.scrape, then OCR/coordinate fallbacks).
        Removing the option outright for this task shape is more effective
        than hoping a redirect message steers it.
        """
        g = str(goal or "").lower()
        has_search = any(k in g for k in ("search", "look up", "look for"))
        has_click = "click" in g
        has_read = any(
            k in g
            for k in ("summar", "tell me what it says", "tell me about", "what does it say", "read")
        )
        return has_search and has_click and has_read

    def supported_actions(self) -> Tuple[str, ...]:
        return (
            "safari.open_url",
            "safari.search",
            "safari.new_tab",
            "safari.close_tab",
            "safari.reload",
            "safari.click_first_result",
            "safari.extract_text",
            "safari.snapshot_elements",
            "safari.click_element",
            "safari.fill_element",
            "skill.safari_search",
            "skill.safari_click_result",
            "skill.safari_read_page",
            "browser.click_text",
            "browser.click_selector",
            "browser.click_first_href_containing",
            "browser.fill_field",
            "browser.press_key",
            "browser.extract_content",
        )

    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = self._p._goal_stem_for_lock(goal).lower()
        lock = (app_lock or "").lower()
        if a.startswith("safari."):
            return True
        if a in ("skill.safari_search", "skill.safari_click_result", "skill.safari_read_page"):
            # Unambiguously Safari-named (unlike generic browser.* actions,
            # which could also mean Chrome) -- always real-DOM, never routed
            # through the legacy hidden-browser dispatcher path.
            return True
        if a.startswith("browser.") and ("safari" in g or lock == "safari"):
            return a in (
                "browser.open_url",
                "browser.click_text",
                "browser.click_selector",
                "browser.click_first_href_containing",
                "browser.fill_field",
                "browser.press_key",
                "browser.extract_content",
                "browser.scrape",
                "browser.set_file_input",
            )
        if "safari" in g or lock == "safari":
            return a in (
                "open_url",
                "press_hotkey",
                "type_text",
                "press_key",
                "browser.click_text",
                "browser.click_selector",
                "browser.click_first_href_containing",
                "browser.fill_field",
                "browser.press_key",
                "browser.extract_content",
                "browser.scrape",
                "browser.set_file_input",
            )
        return False

    def execute(self, action: Dict[str, Any]) -> str:
        a = str(action.get("action", "")).strip().lower()
        self._ensure_app("Safari")
        if a in ("browser.scrape", "browser.set_file_input"):
            # These two ALLOWED_ACTIONS have no real-Safari implementation at
            # all -- they only ever run against a separate, hidden, headless
            # browser instance (the legacy BrowserManager/Playwright
            # dispatcher path), completely disconnected from the real,
            # visible Safari window this driver controls. Observed live: the
            # model picked browser.scrape mid-task while working in real
            # Safari, silently got a result from a page it never actually
            # navigated to, and the task failed with no clear signal why.
            # Intercepting here (SafariDriver is checked before the router
            # ever falls through to that dispatcher path) turns a silent
            # wrong-backend failure into an explicit redirect instead.
            return (
                f"Error: '{a}' operates on a separate, hidden, headless browser -- "
                "NOT the real, visible Safari window you are working in. It cannot "
                "see anything you've navigated to here and will not affect this "
                "page. Use safari.extract_text to read the current page's text, or "
                "safari.snapshot_elements followed by safari.click_element / "
                "safari.fill_element to interact with it, instead."
            )
        if a in ("press_hotkey", "type_text", "press_key", "scroll", "click_text", "click_icon", "click_at"):
            return self._do({k: v for k, v in action.items()})

        if a in ("open_url", "safari.open_url", "browser.open_url"):
            url = str(action.get("url") or "").strip()
            if not url:
                return f"Error: {a} requires url."
            ok, _out = _safari_run_applescript(f'tell application "Safari" to open location {json.dumps(url)}')
            if ok:
                return "Driver executed: Safari open_url"
            # Fall back to keyboard navigation if AppleScript fails for any reason.
            self._hotkey(["command", "l"])
            self._type(url)
            self._key("return")
            return "Driver executed: Safari open_url (keyboard fallback)"

        if a == "safari.search":
            # Delegate to skill.safari_search's verified implementation
            # instead of duplicating the plain navigate-and-hope logic here.
            # Whichever action name the model reaches for, it gets the same
            # "actually confirm results loaded" behavior -- reliability
            # shouldn't depend on the model picking the newer name.
            return self.execute({**action, "action": "skill.safari_search"})

        if a == "safari.new_tab":
            ok, _out = _safari_run_applescript(
                'tell application "Safari" to tell window 1 to set current tab to (make new tab)'
            )
            url = str(action.get("url") or "").strip()
            if url:
                _safari_run_applescript(f'tell application "Safari" to open location {json.dumps(url)}')
                return f"Driver executed: Safari new_tab with URL: {url}"
            if ok:
                return "Driver executed: Safari new_tab"
            self._hotkey(["command", "t"])
            return "Driver executed: Safari new_tab (keyboard fallback)"

        if a == "safari.close_tab":
            self._hotkey(["command", "w"])
            return "Driver executed: Safari close_tab"

        if a == "safari.reload":
            ok, _out = _safari_run_applescript('tell application "Safari" to tell front document to do JavaScript "location.reload()"')
            if ok:
                return "Driver executed: Safari reload"
            self._hotkey(["command", "r"])
            return "Driver executed: Safari reload (keyboard fallback)"

        if a in ("browser.click_text", "safari.click_text"):
            text = str(action.get("text") or "").strip()
            if not text:
                return "Error: click_text requires text."
            ok, out = _safari_run_js(_SAFARI_JS_CLICK_TEXT % json.dumps(text))
            if ok and out.startswith("OK"):
                return "Driver executed: Safari click_text (DOM)"
            return self._do({"action": "click_text", "text": text})

        if a == "browser.press_key":
            key = str(action.get("key") or "return").strip() or "return"
            if key.lower() in ("return", "enter"):
                ok, out = _safari_run_js(_SAFARI_JS_SUBMIT_FOCUSED_FORM)
                if ok and out == "OK":
                    return "Driver executed: Safari press_key (form submit via DOM)"
            return self._do({"action": "press_key", "key": key})

        if a == "browser.fill_field":
            field = str(action.get("field") or "").strip()
            value = str(action.get("value") or "").strip()
            if not value:
                return "Driver executed: Safari fill_field (no value provided)"
            ok, out = _safari_run_js(_SAFARI_JS_FILL_FIELD % (json.dumps(field), json.dumps(value)))
            if ok and out == "OK":
                return "Driver executed: Safari fill_field (DOM)"
            # Fallback: click near the field label, then type.
            if field:
                _ = self._do({"action": "click_text", "text": field})
            return self._do({"action": "type_text", "text": value})

        if a == "safari.click_first_result":
            # Delegate to skill.safari_click_result's verified implementation
            # (index=1) instead of the plain best-effort click below, so this
            # action name gets the same NOT_FOUND/OUT_OF_RANGE distinction
            # regardless of which name the model reaches for.
            return self.execute({"action": "skill.safari_click_result", "index": 1})

        if a in (
            "browser.click_first_href_containing", "safari.click_first_href_containing",
            "browser.click_selector", "safari.click_selector",
        ) and self._is_search_click_read_goal(getattr(self._p, "_current_goal", "")):
            return (
                f"Error: '{a}' is not available for this kind of task (search, click a "
                "result, then read/summarize it). Use skill.safari_search, then "
                "skill.safari_click_result, then skill.safari_read_page instead -- "
                "they are the verified, reliable path for exactly this flow."
            )

        if a in ("browser.click_first_href_containing", "safari.click_first_href_containing"):
            ok, out = _safari_run_js(_SAFARI_JS_CLICK_FIRST_RESULT)
            if ok and out.startswith("OK"):
                return "Driver executed: Safari click_first_result (DOM)"
            substring = str(action.get("substring") or action.get("query") or action.get("text") or "").strip()
            if substring:
                return self._do({"action": "click_text", "text": substring})
            return self._do({"action": "click_icon", "name": "search result"})

        if a in ("browser.click_selector", "safari.click_selector"):
            selector = str(action.get("selector") or "").strip()
            if not selector:
                return "Error: click_selector requires selector."
            # jQuery-only pseudo-classes (:contains, :visible, :eq, ...) are
            # not valid native CSS -- document.querySelector throws on them,
            # which Safari's doJavaScript silently swallows into a null
            # result rather than a helpful error. This was observed live:
            # the model invented "h2:contains('...') ~ a" repeatedly and
            # burned its whole iteration budget on variations of it instead
            # of ever switching approach. Catch the common ones up front and
            # point straight at the reliable alternative instead of letting
            # it fail silently or guess again.
            if re.search(r":(contains|visible|hidden|eq|first|last)\(", selector):
                return (
                    f"Error: '{selector}' is not a valid CSS selector (that's jQuery-only "
                    "syntax, not supported here). Call safari.snapshot_elements to get a "
                    "numbered list of real elements, then use safari.click_element with an index."
                )
            ok, out = _safari_run_js(_SAFARI_JS_CLICK_SELECTOR % json.dumps(selector))
            if ok and out == "OK":
                return "Driver executed: Safari click_selector (DOM)"
            if ok and out == "NOT_FOUND":
                # Selector didn't match a real element; try it as visible text.
                m = re.search(r"['\"](.+?)['\"]", selector)
                if m:
                    return self.execute({"action": "browser.click_text", "text": m.group(1)})
                return "Error: no element matched selector in Safari."
            if ok and out in ("null", "undefined", ""):
                return (
                    f"Error: '{selector}' is not a valid CSS selector. Call "
                    "safari.snapshot_elements to get a numbered list of real elements, "
                    "then use safari.click_element with an index instead of guessing a selector."
                )
            return f"Error: Safari click_selector failed: {out}"

        if a in ("browser.extract_content", "safari.extract_text"):
            ok, out = _safari_run_js(_SAFARI_JS_EXTRACT_TEXT)
            if ok:
                return out or "(empty page text)"
            return f"Error: could not extract Safari page text: {out}"

        if a == "skill.safari_read_page":
            # Same real-DOM text extraction as safari.extract_text, exposed
            # under the skill.* naming the model reaches for alongside the
            # other skill.* actions (research_web, web_search, ...).
            ok, out = _safari_run_js(_SAFARI_JS_EXTRACT_TEXT)
            if ok:
                return f"Skill executed: safari_read_page\n{out or '(empty page text)'}"
            return f"Error: safari_read_page could not extract page text: {out}"

        if a == "skill.safari_search":
            # Unlike safari.search, this VERIFIES the search actually
            # produced real result links before reporting success -- observed
            # live: a plain navigate-and-report-success action lets the model
            # believe a search worked when the page never actually loaded
            # results (e.g. "Clicked successfully" with nothing to click).
            q = str(action.get("query") or action.get("text") or "").strip()
            if not q:
                q = self._p._goal_search_phrase(getattr(self._p, "_current_goal", ""))
            if not q:
                return "Error: skill.safari_search requires query."
            from urllib.parse import quote_plus
            url = f"https://www.google.com/search?q={quote_plus(q)}"
            ok, _out = _safari_run_applescript(f'tell application "Safari" to open location {json.dumps(url)}')
            if not ok:
                self._hotkey(["command", "l"])
                self._key("backspace")
                time.sleep(0.1)
                self._type(url)
                self._key("return")
            count = 0
            for attempt in range(3):
                time.sleep(1.0 if attempt == 0 else 1.5)
                ok, out = _safari_run_js(_SAFARI_JS_COUNT_SEARCH_RESULTS)
                try:
                    count = int(out.strip()) if ok else 0
                except Exception:
                    count = 0
                if count > 0:
                    break
            if count > 0:
                return f"Skill executed: safari_search -- found {count} result(s) for '{q}'"
            return (
                f"Error: safari_search navigated to results for '{q}' but no result "
                "links were detected after waiting -- the page may still be loading, "
                "blocked, or showing something unexpected. Call safari.snapshot_elements "
                "to inspect the actual current state before retrying."
            )

        if a == "skill.safari_click_result":
            try:
                index = int(action.get("index", 1) or 1)
            except Exception:
                index = 1
            if index < 1:
                index = 1
            ok, out = _safari_run_js(_SAFARI_JS_CLICK_RESULT_BY_INDEX % index)
            if ok and out.startswith("OK"):
                title = out[3:].strip()
                return f"Skill executed: safari_click_result -- clicked result #{index}: {title}"
            if ok and out.startswith("OUT_OF_RANGE"):
                available = out.split(":", 1)[-1].strip()
                return f"Error: safari_click_result -- only {available} result(s) available, cannot click index {index}."
            if ok and out.startswith("NOT_FOUND"):
                return "Error: safari_click_result -- no search result links found on the current page. Call skill.safari_search first."
            return f"Error: safari_click_result failed: {out}"

        if a == "safari.snapshot_elements":
            ok, out = _safari_run_js(_SAFARI_JS_SNAPSHOT_ELEMENTS)
            if ok:
                return out or "NO_INTERACTIVE_ELEMENTS"
            return f"Error: could not snapshot Safari page elements: {out}"

        if a == "safari.click_element":
            index = action.get("index")
            if index is None:
                return "Error: click_element requires index (call safari.snapshot_elements first)."
            try:
                index = int(index)
            except Exception:
                return "Error: click_element index must be an integer."
            ok, out = _safari_run_js(_SAFARI_JS_CLICK_BY_INDEX % json.dumps(index))
            if ok and out == "OK":
                return "Driver executed: Safari click_element (DOM)"
            return f"Error: Safari click_element failed: {out}" if ok else f"Error: {out}"

        if a == "safari.fill_element":
            index = action.get("index")
            value = str(action.get("value") or action.get("text") or "").strip()
            if index is None:
                return "Error: fill_element requires index (call safari.snapshot_elements first)."
            if not value:
                return "Error: fill_element requires value."
            try:
                index = int(index)
            except Exception:
                return "Error: fill_element index must be an integer."
            ok, out = _safari_run_js(_SAFARI_JS_FILL_BY_INDEX % (json.dumps(index), json.dumps(value)))
            if ok and out == "OK":
                return "Driver executed: Safari fill_element (DOM)"
            return f"Error: Safari fill_element failed: {out}" if ok else f"Error: {out}"

        if a.startswith("safari."):
            return f"Error: Unknown Safari action: {a}"
        return "Driver executed: Safari"


class ChromeAgentDriver(AppDriver):
    """
    Real Chrome automation backed by browser-use (a mature, actively
    maintained agent framework built on Playwright) instead of the
    keyboard-only/OCR-fallback approach in ChromeDriver below. Unlike
    Safari, Playwright can genuinely drive the real, installed Chrome
    (channel="chrome"), which is what makes adopting a proven open-source
    library viable here in a way it never was for Safari/WebKit.

    browser-use's Agent is a fully autonomous sub-agent -- it runs its own
    LLM loop, indexed-element interaction, and retry logic internally.
    Rather than exposing its internals as granular actions for this outer
    ReAct loop to call one at a time (fighting the grain of how the
    library is designed), this driver delegates the WHOLE current goal to
    it in one call and returns a complete result -- the same
    self-contained-capability shape already used by skill.research_web/
    skill.web_search elsewhere in this codebase.

    Registered before ChromeDriver in DriverRouter, so it takes priority
    for essentially every Chrome-specific navigation/interaction action
    once Chrome is locked -- including the chrome.new_tab/chrome.search/
    chrome.open_url actions that used to go to the old keyboard-driven
    ChromeDriver. Those must be delegated here too, not left on the old
    path: ChromeAgentSession drives a SEPARATE, dedicated automation-
    profile Chrome window, completely disconnected from whatever the old
    ChromeDriver's keyboard shortcuts operate on (the real, visible Chrome
    the user already has open). Observed live: the model opened a new tab
    and navigated via chrome.new_tab (the real Chrome window), then called
    browser.scrape expecting it to read that same page -- but the
    delegated call runs against the OTHER, still-blank automation window,
    so it repeatedly returned empty results. Routing every Chrome-specific
    action through this one driver keeps the whole flow on a single,
    consistent browser surface. Generic open_app/focus_app (used to
    launch/foreground the Chrome.app icon itself, not the automation
    profile) are unaffected -- those still go through the standard
    dispatcher path, which is harmless since it doesn't touch either
    Chrome surface directly.
    """

    app_name = "Google Chrome"

    def supported_actions(self) -> Tuple[str, ...]:
        return ("chrome.browser_agent",)

    _DELEGATED_ACTIONS = (
        "open_url",
        "browser.open_url",
        "browser.click_text",
        "browser.click_selector",
        "browser.click_first_href_containing",
        "browser.fill_field",
        "browser.extract_content",
        "browser.scrape",
        "browser.set_file_input",
        "chrome.new_tab",
        "chrome.close_tab",
        "chrome.reload",
        "chrome.search",
        "chrome.open_url",
    )

    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        if a.startswith("chrome."):
            # Explicit chrome.* action names are unambiguous -- claim them
            # unconditionally, same as SafariDriver does for safari.*,
            # rather than gating on goal-text/lock detection.
            return True
        g = self._p._goal_stem_for_lock(goal).lower()
        lock = (app_lock or "").lower()
        if lock in ("chrome", "google chrome") or "chrome" in g:
            return a in self._DELEGATED_ACTIONS
        return False

    def execute(self, action: Dict[str, Any]) -> str:
        a = str(action.get("action", "")).strip().lower()
        if a == "chrome.browser_agent":
            task = str(action.get("task") or action.get("query") or action.get("goal") or "").strip()
        else:
            # Generic browser.*/open_url actions: delegate the whole
            # current goal, not just this one step -- browser-use will
            # handle whatever multi-step work is needed (search, click,
            # extract, ...) autonomously in a single call, so the model
            # doesn't need to keep issuing individual granular actions.
            task = str(getattr(self._p, "_current_goal", "") or "").strip()
        if not task:
            return "Error: chrome.browser_agent requires a task/goal to work with."
        from app.automation.chrome_agent_driver import run_chrome_browser_task

        return run_chrome_browser_task(task)


class ChromeDriver(AppDriver):
    app_name = "Google Chrome"
    def supported_actions(self) -> Tuple[str, ...]:
        return (
            "chrome.open_url",
            "chrome.search",
            "chrome.new_tab",
            "chrome.close_tab",
            "chrome.reload",
            "browser.click_text",
            "browser.click_selector",
            "browser.click_first_href_containing",
            "browser.fill_field",
            "browser.press_key",
        )

    @staticmethod
    def _selector_to_native_click(selector: str) -> Optional[Dict[str, Any]]:
        s = str(selector or "").strip().lower()
        if not s:
            return None
        if any(token in s for token in ("ytd-video-renderer", "a#video-title", "video-title", "ytd-rich-item-renderer")):
            return {"action": "click_icon", "name": "video thumbnail"}
        if "#rso" in s or "a h3" in s or " h3" in s:
            return {"action": "click_icon", "name": "search result"}
        if "youtube" in s:
            return {"action": "click_text", "text": "YouTube"}
        return None

    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = self._p._goal_stem_for_lock(goal).lower()
        lock = (app_lock or "").lower()
        if a.startswith("chrome."):
            return True
        if a.startswith("browser.") and ("chrome" in g or lock in ("chrome", "google chrome")):
            return a in (
                "browser.open_url",
                "browser.click_text",
                "browser.click_selector",
                "browser.click_first_href_containing",
                "browser.fill_field",
                "browser.press_key",
                "browser.scrape",
                "browser.set_file_input",
            )
        if "chrome" in g or lock in ("chrome", "google chrome"):
            return a in (
                "open_url",
                "press_hotkey",
                "type_text",
                "press_key",
                "browser.click_text",
                "browser.click_selector",
                "browser.click_first_href_containing",
                "browser.fill_field",
                "browser.press_key",
                "browser.scrape",
                "browser.set_file_input",
            )
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        a = str(action.get("action", "")).strip().lower()
        self._ensure_app("Google Chrome")
        if a in ("browser.scrape", "browser.set_file_input"):
            # Same reasoning as SafariDriver: these two ALLOWED_ACTIONS only
            # ever run against a separate, hidden, headless browser instance
            # completely disconnected from the real, visible Chrome window
            # this driver controls -- intercept and redirect instead of
            # silently falling through to that dispatcher path.
            return (
                f"Error: '{a}' operates on a separate, hidden, headless browser -- "
                "NOT the real, visible Chrome window you are working in. It cannot "
                "see anything you've navigated to here and will not affect this "
                "page. Use browser.click_text / browser.click_selector / "
                "browser.fill_field to interact with the real page instead."
            )
        if a in ("press_hotkey", "type_text", "press_key", "scroll", "click_text", "click_icon", "click_at"):
            return self._do({k: v for k, v in action.items()})
        if a == "open_url":
            url = str(action.get("url") or "").strip()
            if not url:
                return "Error: open_url requires url."
            self._hotkey(["command", "l"])
            self._type(url)
            self._key("return")
            return "Driver executed: Chrome open_url"
        if a == "chrome.open_url":
            url = str(action.get("url") or "").strip()
            self._hotkey(["command", "l"])
            self._type(url)
            self._key("return")
            return "Driver executed: Chrome open_url"
        if a == "browser.open_url":
            url = str(action.get("url") or "").strip()
            if not url:
                return "Error: browser.open_url requires url."
            self._hotkey(["command", "l"])
            self._type(url)
            self._key("return")
            return "Driver executed: Chrome open_url"
        if a == "chrome.search":
            q = str(action.get("query") or action.get("text") or "").strip()
            if not q:
                q = self._p._goal_search_phrase(getattr(self._p, "_current_goal", ""))
            if not q:
                return "Error: chrome.search requires query."
            self._hotkey(["command", "l"])
            # Aggressively clear the address bar
            self._key("backspace")
            time.sleep(0.1)
            self._type(q)
            self._key("return")
            return "Driver executed: Chrome search"
        if a == "chrome.new_tab":
            self._hotkey(["command", "t"])
            url = str(action.get("url") or "").strip()
            if url:
                self._hotkey(["command", "l"])
                self._type(url)
                self._key("return")
                return f"Driver executed: Chrome new_tab with URL: {url}"
            return "Driver executed: Chrome new_tab"
        if a == "chrome.close_tab":
            self._hotkey(["command", "w"])
            return "Driver executed: Chrome close_tab"
        if a == "chrome.reload":
            self._hotkey(["command", "r"])
            return "Driver executed: Chrome reload"
        if a == "browser.click_text":
            text = str(action.get("text") or "").strip()
            if not text:
                return "Error: browser.click_text requires text."
            return self._do({"action": "click_text", "text": text})
        if a == "browser.press_key":
            key = str(action.get("key") or "return").strip() or "return"
            return self._do({"action": "press_key", "key": key})
        if a == "browser.fill_field":
            field = str(action.get("field") or "").strip()
            value = str(action.get("value") or "").strip()
            if field:
                _ = self._do({"action": "click_text", "text": field})
            if value:
                return self._do({"action": "type_text", "text": value})
            return "Driver executed: Chrome fill_field (no value provided)"
        if a == "browser.click_first_href_containing" or a == "chrome.click_first_href_containing":
            substring = str(action.get("substring") or action.get("query") or action.get("text") or "").strip()
            goal_phrase = str(self._p._goal_search_phrase(getattr(self._p, "_current_goal", "")) or "").strip()
            if not substring:
                return self._do({"action": "click_icon", "name": "search result"})
            if goal_phrase and substring.lower() == goal_phrase.lower():
                return self._do({"action": "click_icon", "name": "search result"})
            return self._do({"action": "click_text", "text": substring})
        if a == "browser.click_selector" or a == "chrome.click_selector":
            selector = str(action.get("selector") or "").strip()
            if not selector:
                return "Error: click_selector requires selector."
            mapped = self._selector_to_native_click(selector)
            if mapped is None:
                # Fallback: if we can't map it, try to click the text if the selector looks like it contains text
                if "text" in selector.lower() or "label" in selector.lower():
                    m = re.search(r"['\"](.+?)['\"]", selector)
                    if m:
                        return self._do({"action": "click_text", "text": m.group(1)})
                return "Error: Unsupported browser selector in Chrome native mode."
            return self._do(mapped)
        if a.startswith("chrome."):
            return f"Error: Unknown Chrome action: {a}"
        return "Driver executed: Chrome"

class FinderDriver(AppDriver):
    app_name = "Finder"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("finder.open_path", "finder.search", "finder.new_window", "finder.reveal_file")
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = self._p._goal_stem_for_lock(goal).lower()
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
        g = self._p._goal_stem_for_lock(goal).lower()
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
        g = self._p._goal_stem_for_lock(goal).lower()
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
        g = self._p._goal_stem_for_lock(goal).lower()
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
        g = self._p._goal_stem_for_lock(goal).lower()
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
        g = self._p._goal_stem_for_lock(goal).lower()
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
        g = self._p._goal_stem_for_lock(goal).lower()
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
        g = self._p._goal_stem_for_lock(goal).lower()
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
        g = self._p._goal_stem_for_lock(goal).lower()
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
        g = self._p._goal_stem_for_lock(goal).lower()
        lock = (app_lock or "").lower()
        if a.startswith("vscode."):
            return True
        if "vscode" in g or "visual studio code" in g or lock in ("vscode", "visual studio code"):
            return a in ("press_hotkey", "type_text", "press_key")
        return False
    def execute(self, action: Dict[str, Any]) -> str:
        self._ensure_app("Visual Studio Code")
        a = str(action.get("action", "")).strip().lower()
        if a in ("press_hotkey", "type_text", "press_key", "scroll", "click_text", "click_icon", "click_at"):
            return self._do({k: v for k, v in action.items()})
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
        if a.startswith("vscode."):
            return f"Error: Unknown VSCode action: {a}"
        return "Driver executed: VSCode"

class XcodeDriver(AppDriver):
    app_name = "Xcode"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("xcode.search",)
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        g = self._p._goal_stem_for_lock(goal).lower()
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
        g = self._p._goal_stem_for_lock(goal).lower()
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
        g = self._p._goal_stem_for_lock(goal).lower()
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
        g = self._p._goal_stem_for_lock(goal).lower()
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

class N8nDriver(AppDriver):
    app_name = "n8n"
    def supported_actions(self) -> Tuple[str, ...]:
        return ("n8n.run_workflow",)
    def can_handle(self, action: Dict[str, Any], goal: str, app_lock: str) -> bool:
        a = str(action.get("action", "")).strip().lower()
        return a.startswith("n8n.")
    def execute(self, action: Dict[str, Any]) -> str:
        cmd = self._p._translate_to_dispatcher_command(action)
        if cmd is not None:
            return self._p._execute(cmd)
        return "Driver executed: n8n"

class DriverRouter:
    def __init__(self, parent: "TaskAgent") -> None:
        self._p = parent
        self._drivers: List[AppDriver] = [
            FinderDriver(parent),
            SafariDriver(parent),
            ChromeAgentDriver(parent),
            ChromeDriver(parent),
            VSCodeDriver(parent),
            XcodeDriver(parent),
            MailDriver(parent),
            MessagesDriver(parent),
            CalendarDriver(parent),
            NotesDriver(parent),
            RemindersDriver(parent),
            ContactsDriver(parent),
            N8nDriver(parent),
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
        allowed_tools: Optional[List[str]] = None,
        cancel_event: Optional[threading.Event] = None,
        preferred_browser: Optional[str] = None,
        brain: Optional[SecretaryBrain] = None,
    ) -> None:
        self._llm = llm_generator
        self._execute = action_executor
        self._desktop = desktop_controller
        self._preferred_browser = str(preferred_browser or "").strip().lower()
        self._brain = brain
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
        self._allowed_tools: Optional[set[str]] = set([t.strip() for t in (allowed_tools or [])]) if allowed_tools else None
        self._cancel_event = cancel_event if isinstance(cancel_event, threading.Event) else None
        self._vision_enabled = bool(enable_vision)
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
        self._failed_action_keys: set[str] = set()
        # Track consecutive duplicate action attempts
        self._consecutive_dupes: int = 0
        self._last_action_key: str = ""
        self._consecutive_failures: int = 0
        # Track consecutive "reported success but low confidence" actions --
        # distinct from _consecutive_failures (no error string) and from
        # _is_stuck() (needs 3 full iterations of identical screen state).
        # This catches a single low-confidence action immediately.
        self._consecutive_low_confidence: int = 0
        self._stuck_recovery_attempted: bool = False
        self._target_app_lock: str = ""
        self._last_action_time: float = 0.0
        self._assumed_active_app: str = ""
        self._assumed_active_until: float = 0.0
        self._cloud_planner: CloudPlanner = get_cloud_planner()
        self._intent_router: IntentRouter = get_intent_router()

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
                        # This calls self._desktop.click_at directly, bypassing
                        # self._execute/dispatcher.dispatch's own governor
                        # check -- gate it the same way dispatcher gates
                        # moderate-risk actions.
                        if self._governor is not None and not self._governor.ask_permission(
                            f"Click at ({vx},{vy}) to find '{name_to_find}' (vision-located, self-healing)"
                        ):
                            return False, ""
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
        if self._cancel_event is not None and self._cancel_event.is_set():
            if self._emit:
                self._emit("task_agent_done", {"goal": goal, "summary": "Canceled", "success": False})
            return AgentResult(
                success=False,
                summary="Canceled",
                steps=[],
                total_iterations=0,
                total_duration_ms=0.0,
                goal=goal,
            )
        self._target_app_lock = self._extract_primary_app(goal) or self._resolve_preferred_browser(goal)
        self._driver_router = DriverRouter(self)
        # --- Phase 5: Try procedure replay first ---
        replay_result = self._try_procedure_replay(goal)
        if replay_result is not None:
            self._record_episode(goal, replay_result)
            return replay_result

        # --- Deterministic shortcuts for known apps (Hybrid path) ---
        shortcut_result = self._try_deterministic_shortcut(goal)
        if shortcut_result is not None:
            self._record_episode(goal, shortcut_result)
            return shortcut_result

        # --- Planner → Executor pipeline ---
        # Reset per-run tracking state
        self._state_hashes = []
        self._completed_actions = []
        self._failed_actions = []
        self._failed_action_keys = set()
        self._consecutive_dupes = 0
        self._consecutive_non_interactive = 0
        self._consecutive_low_confidence = 0
        self._last_action_key = ""
        self._stuck_recovery_attempted = False
        self._target_app_lock = self._extract_primary_app(goal) or self._resolve_preferred_browser(goal)
        self._last_action_time = 0.0
        self._assumed_active_app = ""
        self._assumed_active_until = 0.0
        self._ui_cache: Dict[str, Dict[str, Tuple[int, int, float]]] = {}
        self._planned_actions = []
        self._replan_attempts = 0
        self._consecutive_failures = 0

        self._emit_event("task_agent_started", {"goal": goal})

        self._driver_router = DriverRouter(self)
        self._current_goal = goal

        # Initial observation for planning
        initial_state: Optional[ScreenState] = None
        try:
            include_b64 = bool(getattr(self._screen_capture, "_enable_ai_description", False))
            if self._allowed_tools and self._allowed_tools == {"browser"}:
                include_b64 = False
            initial_state = self._screen_capture.capture(include_screenshot_b64=include_b64)
        except Exception:
            try:
                initial_state = self._observe()
            except Exception:
                initial_state = ScreenState(timestamp=time.time())

        if initial_state is not None and self._planning_enabled and not self._planned_actions:
            self._emit_event("task_agent_brain_mode", {
                "goal": goal,
                "mode": "single_next_action",
                "planner": "secretary_brain" if self._brain is not None else "legacy",
            })
        return self._run_react_loop(goal=goal, max_iterations=self._max_iterations, vision_enabled=self._vision_enabled)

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

    def _call_llm(self, prompt: str, images: Optional[List[str]] = None) -> str:
        """Call the LLM generator and return the response text."""
        try:
            response = self._llm(prompt, None, format="json", images=images)
        except TypeError:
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
        "browser.click_first_href_containing": "substring",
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

        # --- Parameter normalization for known actions ---
        # e.g. {"action": "open_app", "app": "Chrome"} -> {"action": "open_app", "application": "Chrome"}
        action_name = str(obj.get("action", "")).strip().lower()
        if action_name == "open_app":
            for alt in ("app", "app_name", "name", "target"):
                if alt in obj and "application" not in obj:
                    obj["application"] = obj.pop(alt)
        elif action_name == "click_text":
            for alt in ("label", "target", "value"):
                if alt in obj and "text" not in obj:
                    obj["text"] = obj.pop(alt)
            sel_raw = obj.get("selector")
            if isinstance(sel_raw, str):
                s = sel_raw.strip()
                sl = s.lower()
                if sl in ("css_selector", "css", "xpath", "selector"):
                    obj.pop("selector", None)
                else:
                    is_css = bool(s) and (
                        s[0] in ".#[>"
                        or s.startswith("(")
                        or (">" in s and " " not in s.split(">")[0])
                    )
                    if not is_css:
                        if not str(obj.get("text", "")).strip():
                            obj["text"] = s
                    obj.pop("selector", None)
        elif action_name == "type_text":
            for alt in ("text_to_type", "value", "input"):
                if alt in obj and "text" not in obj:
                    obj["text"] = obj.pop(alt)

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

        return _pydantic_validate_action(obj)

    # ------------------------------------------------------------------
    # Translate agent actions → dispatcher commands
    # ------------------------------------------------------------------

    def _translate_to_dispatcher_command(self, parsed: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Translate the agent's action JSON into a dispatcher-compatible command.
        Returns None for agent-internal actions (wait, screenshot).
        """
        action = parsed.get("action", "")
        goal = getattr(self, "_current_goal", "")

        if isinstance(action, str) and action.startswith("skill."):
            skill_action = action.split(".", 1)[1]
            return {
                "tool": "skill",
                "action": skill_action,
                "params": {k: v for k, v in parsed.items() if k != "action"},
                "intent": goal,
            }

        if action == "open_app":
            app_name = str(parsed.get("application") or parsed.get("app") or parsed.get("app_name") or "").strip()
            app_name = self._canonicalize_application_name(app_name)
            if not app_name:
                # Infer from target app lock or goal if missing
                app_name = self._target_app_lock or self._extract_primary_app(goal)
            app_name = self._resolve_locked_app_name(action, app_name, goal)
            
            return {
                "tool": "desktop",
                "action": "open_application",
                "params": {"application": app_name},
                "intent": goal,
            }

        if action == "focus_app":
            app_name = str(parsed.get("application") or parsed.get("app") or parsed.get("app_name") or "").strip()
            app_name = self._canonicalize_application_name(app_name)
            if not app_name:
                app_name = self._target_app_lock or self._extract_primary_app(goal)
            app_name = self._resolve_locked_app_name(action, app_name, goal)
            
            return {
                "tool": "desktop",
                "action": "focus_application",
                "params": {"application": app_name},
                "intent": goal,
            }

        if action == "close_app":
            app_name = str(parsed.get("application") or parsed.get("app") or parsed.get("app_name") or "").strip()
            app_name = self._canonicalize_application_name(app_name)
            if not app_name:
                app_name = self._target_app_lock or self._extract_primary_app(goal)
            app_name = self._resolve_locked_app_name(action, app_name, goal)
                
            return {
                "tool": "desktop",
                "action": "close_application",
                "params": {"application": app_name},
                "intent": goal,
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
                "intent": goal,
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
                "intent": goal,
            }

        if action == "click_at":
            return {
                "tool": "desktop",
                "action": "click_at",
                "params": {"x": parsed.get("x", 0), "y": parsed.get("y", 0)},
                "intent": goal,
            }

        if action == "type_text":
            return {
                "tool": "desktop",
                "action": "type_text",
                "params": {"text": parsed.get("text", "")},
                "intent": goal,
            }

        if action == "press_hotkey":
            keys = parsed.get("keys", [])
            if isinstance(keys, str):
                keys = [k.strip() for k in keys.split("+")]
            return {
                "tool": "desktop",
                "action": "press_hotkey",
                "params": {"keys": keys},
                "intent": goal,
            }

        if action == "press_key":
            key = parsed.get("key", "return")
            return {
                "tool": "desktop",
                "action": "press_hotkey",
                "params": {"keys": [key]},
                "intent": goal,
            }

        if action == "scroll":
            return {
                "tool": "desktop",
                "action": "scroll",
                "params": {"amount": parsed.get("amount", -300)},
                "intent": goal,
            }

        if action == "open_url":
            return {
                "tool": "browser",
                "action": "open_page",
                "params": {"url": parsed.get("url", "")},
                "intent": goal,
            }

        if isinstance(action, str) and action.startswith("n8n."):
            n8n_action = action.split(".", 1)[1]
            return {
                "tool": "n8n",
                "action": n8n_action,
                "params": {k: v for k, v in parsed.items() if k != "action"},
            }

        if isinstance(action, str) and action.startswith("browser."):
            browser_action = action.split(".", 1)[1]
            if browser_action == "open_url":
                browser_action = "open_page"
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
                       "assert_text", "assert_app", "is_app_open", "ui.search_command",
                       "shell.run", "run_procedure"):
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
                    action_executor=lambda cmd: self._execute_brain_candidate(cmd, goal_text),
                    event_emitter=self._emit,
                )
            except Exception as exc:
                return f"Error running learned procedure: {exc}"
            if replay_result is None:
                return "No learned procedure matched this goal"
            if replay_result.success:
                return f"Replayed learned procedure: {replay_result.message}"
            return f"Learned procedure replay failed: {replay_result.message}"

        if action == "ui.search_command":
            query = str(
                parsed.get("query")
                or parsed.get("text")
                or parsed.get("command")
                or ""
            ).strip()
            if not query:
                return "Error: ui.search_command requires query."
            try:
                state = self._screen_capture.capture_lightweight()
            except Exception:
                state = ScreenState(timestamp=time.time())
            app = str(
                parsed.get("app")
                or parsed.get("application")
                or self._target_app_lock
                or (state.app_name or "")
                or ""
            ).strip()
            if not app:
                return "Error: ui.search_command requires an active app or application."
            app_canon = self._canonicalize_application_name(app)
            app_l = app_canon.lower()
            if app_l in ("visual studio code", "cursor"):
                keys = ["command", "shift", "p"]
            elif app_l == "spotify":
                keys = ["command", "k"]
            else:
                keys = ["command", "shift", "/"]

            try:
                if state.app_name and not self._app_names_equivalent(state.app_name, app_canon):
                    cmd = self._translate_to_dispatcher_command({"action": "focus_app", "application": app_canon})
                    if cmd is not None:
                        self._execute(cmd)
            except Exception:
                pass

            cmd1 = self._translate_to_dispatcher_command({"action": "press_hotkey", "keys": keys})
            if cmd1 is not None:
                self._execute(cmd1)
            time.sleep(0.2)
            cmd2 = self._translate_to_dispatcher_command({"action": "type_text", "text": query})
            if cmd2 is not None:
                self._execute(cmd2)
            cmd3 = self._translate_to_dispatcher_command({"action": "press_key", "key": "return"})
            if cmd3 is not None:
                self._execute(cmd3)

            if WAIT_CONDITIONS_AVAILABLE:
                try:
                    wait_res = wait_for_change(
                        reference_state=None,
                        capture=self._screen_capture,
                        timeout=6.0,
                        interval=0.5,
                    )
                    return f"Driver executed: ui.search_command ({app_canon}) {wait_res}"
                except Exception:
                    pass
            time.sleep(0.8)
            return f"Driver executed: ui.search_command ({app_canon})"

        if action == "shell.run":
            import subprocess as _sp
            cmd_text = str(parsed.get("command") or "").strip()
            if not cmd_text:
                return "Error: shell.run requires 'command' parameter."
            # Safety: block dangerous commands (shared with dispatcher/smart_fallback)
            if is_dangerous_text(cmd_text):
                return f"Error: shell.run blocked dangerous command: {cmd_text}"
            # This path executes arbitrary shell commands directly, bypassing
            # self._execute/dispatcher.dispatch (which does its own governor
            # check downstream) -- the blocklist above is not a substitute
            # for real user approval, so gate it the same way dispatcher
            # gates severe-hazard actions.
            if self._governor is not None and not self._governor.ask_permission_strict(
                f"Run shell command: {cmd_text}"
            ):
                return f"Denied by user: shell.run blocked (no approval): {cmd_text}"
            try:
                result = _sp.run(
                    cmd_text,
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    cwd=parsed.get("cwd") or None,
                )
                output = (result.stdout or "").strip()
                err = (result.stderr or "").strip()
                if result.returncode == 0:
                    return f"Shell command succeeded (exit 0): {output[:500]}" + (f"\nstderr: {err[:200]}" if err else "")
                return f"Shell command failed (exit {result.returncode}): {err[:500] or output[:500]}"
            except _sp.TimeoutExpired:
                return f"Error: shell.run timed out after 30s: {cmd_text}"
            except Exception as exc:
                return f"Error: shell.run failed: {exc}"

        if action == "wait":
            seconds = float(parsed.get("seconds", 1))
            seconds = max(0.5, min(5.0, seconds))  # clamp
            time.sleep(seconds)
            reason = parsed.get("reason", "waiting")
            return f"Waited {seconds:.1f}s ({reason})"

        if action == "screenshot":
            return "Screenshot captured (will be analyzed on next iteration)"

        if action == "is_app_open":
            app = str(parsed.get("app", "") or parsed.get("application", "")).strip()
            if not app:
                return "Error: is_app_open requires an app name."
            helper = getattr(self._desktop, "is_application_running", None)
            if callable(helper):
                try:
                    return str(helper(app))
                except Exception as exc:
                    return f"Error: could not inspect running applications: {exc}"
            if platform.system() != "Darwin":
                return "Error: is_app_open is only implemented on macOS."
            try:
                from AppKit import NSWorkspace  # type: ignore
                target = app.casefold()
                running = NSWorkspace.sharedWorkspace().runningApplications()
                for application in running:
                    name = str(application.localizedName() or "").strip()
                    if name and (target == name.casefold() or target in name.casefold()):
                        return f"Application is open: {name}"
                return f"Application is not open: {app}"
            except Exception as exc:
                return f"Error: could not inspect running applications: {exc}"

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

        if action == "stuck":
            return "Error: Agent reported as stuck."
        if action == "done":
            return "Error: Agent reported as done."
        return f"Unknown agent action: {action}"

    def _execute_brain_candidate(self, command: Dict[str, Any], goal: str) -> str:
        brain = getattr(self, "_brain", None)
        if brain is None:
            return str(self._execute(command) or "")
        action = dict(command.get("params") or command.get("arguments") or {})
        action_name = str(command.get("action") or action.pop("action", "")).strip()
        if command.get("tool") and str(command.get("tool")).strip().lower() not in ("desktop", ""):
            action_name = f"{command.get('tool')}.{action_name}"
        action["action"] = action_name
        decision = brain.decide_candidate(action, text=goal, source="procedure_replay")
        if decision.status != "action":
            return f"Error: Brain blocked candidate ({decision.status}): {decision.answer or '; '.join(decision.validation_errors)}"
        if decision.requires_approval:
            return f"Error: Brain approval required before {action_name}"
        return str(self._execute(command) or "")

    def _map_intent_to_planning_mode(self, intent_type: Optional[IntentType]) -> PlanningMode:
        if intent_type is None:
            return PlanningMode.GENERAL
        if intent_type == IntentType.AUTOMATION:
            return PlanningMode.AUTOMATION
        if intent_type == IntentType.BROWSER:
            return PlanningMode.BROWSER
        if intent_type == IntentType.CHAT:
            return PlanningMode.CHAT
        if intent_type == IntentType.MEMORY:
            return PlanningMode.MEMORY
        return PlanningMode.GENERAL

    def _map_cloud_plan_to_actions(self, cloud_plan: Any, placeholder_map: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
        if cloud_plan is None or not getattr(cloud_plan, "steps", None):
            return []
        normalized: List[Dict[str, Any]] = []
        for step in list(cloud_plan.steps)[:8]:
            base: Dict[str, Any] = {"action": getattr(step, "action", "")}
            params = getattr(step, "params", {}) or {}
            try:
                if placeholder_map:
                    params = self._cloud_planner.rehydrate_structure(params, placeholder_map)
            except Exception:
                pass
            if isinstance(params, dict):
                for k, v in params.items():
                    if k != "action" and k not in base:
                        base[k] = v
            action_obj = TaskAgent._normalize_action(base)
            if self._allowed_tools:
                tool_name = self._infer_tool_for_action(action_obj.get("action", ""))
                if tool_name and tool_name not in self._allowed_tools:
                    continue
            normalized.append(action_obj)
        validated = _pydantic_validate_action_list(normalized)
        if validated:
            return validated
        return [a for a in normalized if a.get("action")]

    def _deduplicate_plan_actions(self, actions: List[Dict[str, Any]], goal: str) -> List[Dict[str, Any]]:
        """Remove repeated/no-op steps and fill missing search payloads from goal context."""
        deduped: List[Dict[str, Any]] = []
        seen_keys: set[str] = set()
        last_detail = ""
        search_phrase = self._goal_search_phrase(goal)

        for raw in list(actions or []):
            if not isinstance(raw, dict):
                continue
            act = self._clamp_action_to_app_lock(TaskAgent._normalize_action(dict(raw)), goal)
            action_name = str(act.get("action", "")).strip().lower()
            if not action_name:
                continue

            if action_name in ("safari.search", "chrome.search"):
                if not str(act.get("query") or "").strip() and search_phrase:
                    act["query"] = search_phrase

            if action_name == "type_text":
                typed = str(act.get("text") or "").strip()
                if not typed and search_phrase:
                    act["text"] = search_phrase

            key = self._action_key(act)
            detail = self._detailed_action_key(act)

            if key and key in seen_keys:
                continue
            if detail and detail == last_detail:
                continue

            deduped.append(act)
            if key:
                seen_keys.add(key)
            if detail:
                last_detail = detail
            if len(deduped) >= 8:
                break

        return deduped

    def _generate_plan(self, goal: str, state_text: str) -> List[Dict[str, Any]]:
        # --- Priority 0: Check pre-seeded app workflow library ---
        if APP_WORKFLOWS_AVAILABLE and lookup_workflow is not None:
            try:
                workflow_steps = lookup_workflow(goal)
                if workflow_steps:
                    raise RuntimeError(
                        "Workflow-library execution is disabled until every step is routed through SecretaryBrain.decide_candidate()."
                    )
            except Exception as exc:
                self._emit_event("task_agent_workflow_library_blocked", {
                    "goal": goal,
                    "reason": str(exc),
                    "requires_brain_routing": True,
                })
                raise

        cloud_actions: List[Dict[str, Any]] = []
        capability_group: Optional[CapabilityGroup] = None
        planning_mode: PlanningMode = PlanningMode.GENERAL
        try:
            intent_router = getattr(self, "_intent_router", None)
            if intent_router is not None:
                intent = intent_router.classify_intent(goal, state_text)
                capability_group = getattr(intent, "capability_group", None)
                intent_type = getattr(intent, "intent", None)
                planning_mode = self._map_intent_to_planning_mode(intent_type)
                requires_planning = bool(getattr(intent, "requires_planning", False))
                try:
                    self._emit_event("task_agent_intent_classified", {
                        "goal": goal,
                        "intent_type": intent_type.value if intent_type else None,
                        "capability_group": capability_group.value if capability_group else None,
                        "planning_mode": planning_mode.value,
                        "requires_planning": requires_planning,
                    })
                except Exception:
                    pass
                if intent_type != IntentType.SYSTEM and requires_planning:
                    cloud_planner = getattr(self, "_cloud_planner", None)
                    if cloud_planner is not None and cloud_planner.can_use_cloud_planning():
                        try:
                            self._emit_event("task_agent_cloud_plan_attempt", {
                                "goal": goal,
                                "planning_mode": planning_mode.value,
                                "capability_group": capability_group.value if capability_group else None,
                                "token_stats": cloud_planner.get_token_stats(),
                                "can_use_cloud": True,
                            })
                        except Exception:
                            pass
                        cloud_plan = cloud_planner.create_plan(
                            goal=goal,
                            context=state_text,
                            capability_group=capability_group,
                            planning_mode=planning_mode,
                            force_local=False,
                        )
                        if cloud_plan is not None:
                            ph_map = cloud_planner.get_placeholder_map(goal, capability_group, planning_mode)
                            cloud_actions = self._map_cloud_plan_to_actions(cloud_plan, ph_map)
                            if cloud_actions:
                                self._emit_event("task_agent_cloud_plan_generated", {
                                    "goal": goal,
                                    "steps_count": len(cloud_actions),
                                    "planning_mode": planning_mode.value,
                                    "capability_group": capability_group.value if capability_group else None,
                                    "cloud_provider": "gemini",
                                    "token_stats": cloud_planner.get_token_stats(),
                                    "sensitive_filtered": bool(getattr(cloud_plan, "sensitive_data_filtered", False)),
                                    "placeholder_count": len(ph_map or {}),
                                })
        except Exception:
            cloud_actions = []
        if cloud_actions:
            return self._deduplicate_plan_actions(cloud_actions, goal)

        # --- Local LLM fallback with enriched context ---
        allowed_examples = self._build_allowed_actions_examples()
        # Inject macOS knowledge and app-specific hints into the local prompt
        macos_ctx = ""
        app_hints_ctx = ""
        if APP_WORKFLOWS_AVAILABLE:
            try:
                if get_macos_knowledge is not None:
                    macos_ctx = get_macos_knowledge()
            except Exception:
                pass
            try:
                if get_all_app_hints_for_goal is not None:
                    app_hints_ctx = get_all_app_hints_for_goal(goal)
            except Exception:
                pass

        knowledge_block = ""
        if macos_ctx:
            knowledge_block += f"\n{macos_ctx}\n"
        if app_hints_ctx:
            knowledge_block += f"\nAPP-SPECIFIC KNOWLEDGE:\n{app_hints_ctx}\n"

        prompt_text = (
            "You are a desktop automation planner for macOS. Produce a concise ordered plan of actions to achieve the goal. "
            "Return a pure JSON array of action objects, no extra text.\n\n"
            "CRITICAL RULES:\n"
            "1. Always specify the 'application' name for open_app, focus_app, and close_app actions. Never leave it empty.\n"
            "2. For apps with a command palette (VSCode, Cursor, Sublime), ALWAYS prefer 'ui.search_command' over clicking menus.\n"
            "3. After opening an app, include a wait_for_app step before sending keyboard shortcuts.\n"
            "4. Prefer keyboard shortcuts (press_hotkey) over clicking through menus.\n"
            "5. Maximum 8 steps.\n"
            f"{knowledge_block}\n"
            f"CURRENT SCREEN STATE:\n{state_text}\n\nTASK GOAL: {goal}\n\nALLOWED ACTIONS:\n{allowed_examples}\n"
        )
        payload = prompt_text
        text = self._call_llm(payload)
        local_actions = self._parse_plan(text)
        local_actions = self._deduplicate_plan_actions(local_actions, goal)
        if self._allowed_tools:
            local_actions = [a for a in local_actions if self._infer_tool_for_action(a.get("action", "")) in self._allowed_tools]
        try:
            self._emit_event("task_agent_local_plan_generated", {
                "goal": goal,
                "steps_count": len(local_actions),
                "planning_mode": planning_mode.value,
                "capability_group": capability_group.value if capability_group else None,
                "provider": "local",
            })
        except Exception:
            pass
        return local_actions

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
        validated = _pydantic_validate_action_list(normalized)
        if validated:
            return validated
        return []

    def _infer_tool_for_action(self, action_name: str) -> Optional[str]:
        a = str(action_name or "").strip().lower()
        if not a:
            return None
        if a.startswith("browser."):
            return "browser"
        if a.startswith("skill."):
            return "skill"
        if a.startswith("n8n."):
            return "n8n"
        if a in ("open_app", "focus_app", "close_app", "click_text", "click_icon", "click_at", "type_text", "press_key", "press_hotkey", "scroll", "screenshot", "wait_for_text", "wait_for_app", "wait_for_change", "assert_text", "assert_app", "is_app_open", "set_volume", "play_music", "stop_music"):
            return "desktop"
        if a == "open_url":
            return "browser"
        if a == "done":
            return None
        return "desktop"

    def _build_allowed_actions_examples(self) -> str:
        if not self._allowed_tools:
            return "\n".join([
                '- {"action": "open_app", "application": "Spotify"}',
                '- {"action": "focus_app", "application": "Spotify"}',
                '- {"action": "click_text", "text": "Search"}',
                '- {"action": "type_text", "text": "violin playlist"}',
                '- {"action": "press_key", "key": "return"}',
                '- {"action": "open_url", "url": "https://example.com"}',
                '- {"action": "browser.click_text", "text": "Sign in"}',
                '- {"action": "browser.fill_field", "field": "Email", "value": "me@example.com"}',
                '- {"action": "skill.research_web", "query": "latest AI agents", "max_results": 3}',
                '- {"action": "skill.write_report", "title": "AI Agents Report", "summary": "findings", "format": "rtf", "open": true}',
                '- {"action": "n8n.run_workflow", "workflow": "send_email_report", "input": {"subject": "Weekly summary", "body": "..."}}',
                '- {"action": "wait_for_app", "app": "Spotify", "timeout": 5}',
                '- {"action": "wait_for_text", "text": "Search", "timeout": 8}',
                '- {"action": "wait_for_change", "timeout": 6}',
                '- {"action": "shell.run", "command": "mkdir -p ~/Desktop/myproject"}',
                '- {"action": "shell.run", "command": "code -n ~/Desktop/myproject", "_note": "open folder in a new VSCode window"}',
                '- {"action": "terminal.run", "command": "ls -la"}',
                '- {"action": "ui.search_command", "query": "Open Folder"}',
                '- {"action": "press_hotkey", "keys": ["command", "shift", "p"]}',
                '- {"action": "done", "summary": "what was accomplished"}',
            ])
        examples: List[str] = []
        if "open_app" in self._allowed_tools or "desktop" in self._allowed_tools:
            examples.extend([
                '- {"action": "open_app", "application": "App"}',
                '- {"action": "focus_app", "application": "App"}',
                '- {"action": "click_text", "text": "Button"}',
                '- {"action": "type_text", "text": "Text"}',
                '- {"action": "press_key", "key": "return"}',
                '- {"action": "wait_for_app", "app": "App", "timeout": 5}',
                '- {"action": "wait_for_text", "text": "Loaded", "timeout": 8}',
                '- {"action": "wait_for_change", "timeout": 6}',
            ])
        if "browser" in self._allowed_tools:
            examples.extend([
                '- {"action": "open_url", "url": "https://example.com"}',
                '- {"action": "browser.click_text", "text": "Sign in"}',
                '- {"action": "browser.click_selector", "selector": "button[type=submit]"}',
                '- {"action": "browser.fill_field", "field": "Email", "value": "me@example.com"}',
                '- {"action": "browser.press_key", "key": "Enter"}',
            ])
        if "skill" in self._allowed_tools:
            examples.extend([
                '- {"action": "skill.research_web", "query": "latest AI agents", "max_results": 3}',
                '- {"action": "skill.web_search", "query": "OpenAI latest announcements"}',
                '- {"action": "skill.summarize", "text": "article text or notes"}',
                '- {"action": "skill.write_report", "title": "Report", "summary": "findings", "format": "rtf", "open": true}',
            ])
        if "n8n" in self._allowed_tools:
            examples.extend([
                '- {"action": "n8n.run_workflow", "workflow": "send_email_report", "input": {"subject": "Weekly summary", "body": "..."}}',
            ])
        examples.append('- {"action": "done", "summary": "what was accomplished"}')
        return "\n".join(examples)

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
        action = str(parsed.get("action", "")).strip().lower()
        if not action:
            return ""
        # Include the most distinctive parameter for each action type
        if action in ("open_app", "focus_app", "close_app"):
            return f"{action}:{parsed.get('application', '')}".lower()
        if action in ("wait_for_app", "assert_app", "is_app_open"):
            return f"{action}:{parsed.get('app', '') or parsed.get('application', '')}".lower()
        if action == "open_url":
            return f"{action}:{parsed.get('url', '')}".lower()
        if action in ("safari.search", "chrome.search"):
            q = str(parsed.get("query", "") or parsed.get("text", "") or "").strip()
            q = q.strip("`\"' ")
            q = re.sub(r"\s+", " ", q)
            return f"{action}:{q}".lower()
        if action == "browser.fill_field":
            return f"{action}:{parsed.get('field', '')}".lower()
        if action == "browser.set_file_input":
            return f"{action}:{parsed.get('field', '') or parsed.get('selector', '')}".lower()
        if action in ("shell.run", "terminal.run"):
            command = re.sub(r"\s+", " ", str(parsed.get("command", "") or "").strip())
            cwd = re.sub(r"\s+", " ", str(parsed.get("cwd", "") or "").strip())
            key = f"{action}:{command}".lower()
            if cwd:
                key += f"@{cwd.lower()}"
            return key
        if action == "ui.search_command":
            query = re.sub(r"\s+", " ", str(parsed.get("query", "") or "").strip())
            return f"{action}:{query}".lower()
        if action == "type_text":
            return f"{action}:{parsed.get('text', '')}".lower()
        if action == "press_key":
            return f"{action}:{parsed.get('key', '')}".lower()
        if action == "press_hotkey":
            keys = parsed.get("keys", [])
            if isinstance(keys, str):
                keys = [k.strip() for k in keys.split("+")]
            if isinstance(keys, list):
                joined = "+".join(str(k).strip().lower() for k in keys if str(k).strip())
                return f"{action}:{joined}".lower()
            return action
        if action in ("play_music", "stop_music"):
            return f"{action}:{parsed.get('application', '')}".lower()
        # click_text, click_icon, click_at, press_key, press_hotkey, scroll
        # are context-dependent — clicking "YouTube" in a tab bar vs in search
        # results are different actions. These should NOT be blocked by the
        # completed-actions dedup list.  The consecutive-dupe tracker handles
        # truly repeated actions.
        if action in ("click_text", "click_icon", "click_at",
                       "browser.click_text", "browser.click_selector", "browser.press_key",
                       "done", "stuck", "wait", "wait_for_change",
                       "wait_for_text", "screenshot", "scroll", "set_volume"):
            return ""
        # Generic fallback for any action not explicitly handled above (e.g.
        # skill.research_web, skill.web_search, future actions): include the
        # most distinctive parameter if one is present, so two calls with
        # different substance (different query/url/text) aren't collapsed
        # into the same dedup key just because they share an action name --
        # only a genuinely identical call should be treated as a repeat.
        for param_name in ("query", "url", "text", "selector", "field"):
            val = str(parsed.get(param_name, "") or "").strip()
            if val:
                return f"{action}:{val}".lower()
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

        if self._consecutive_low_confidence >= CONSECUTIVE_LOW_CONFIDENCE_WARN_AT:
            lines.append("")
            lines.append(
                f"⚠️ Your last {self._consecutive_low_confidence} action(s) reported success but the "
                "screen barely changed (low confidence, marked '⚠unverified' in the history above). "
                "You may be clicking the wrong target or the action may not actually be having an "
                "effect. Verify the current screen state before continuing, and try a different "
                "target or strategy instead of repeating the same action."
            )

        return "\n".join(lines)

    def _record_action_outcome(self, parsed: Dict[str, Any], success: bool, result: str) -> None:
        """Track successful/failed actions so later iterations can avoid loops."""
        action_name = str(parsed.get("action", "")).strip().lower()
        app_name = self._canonicalize_application_name(
            str(
                parsed.get("application")
                or parsed.get("app")
                or parsed.get("app_name")
                or parsed.get("target")
                or ""
            ).strip()
        )
        if success and action_name in ("open_app", "focus_app") and app_name:
            self._mark_assumed_active_app(app_name)
        elif success and action_name == "close_app" and app_name:
            self._clear_assumed_active_app(app_name)

        key = self._action_key(parsed)
        if success:
            if key and key in self._failed_action_keys:
                self._failed_action_keys.discard(key)
            if key and key not in self._completed_actions:
                self._completed_actions.append(key)
                self._completed_actions = self._completed_actions[-30:]
            return
        if key:
            self._failed_action_keys.add(key)
        action = str(parsed.get("action", "unknown") or "unknown").strip().lower() or "unknown"
        short = re.sub(r"\s+", " ", str(result or "").strip())[:140]
        failure_desc = f"{action} -> {short}" if short else action
        self._failed_actions.append(failure_desc)
        self._failed_actions = self._failed_actions[-30:]

    def _mark_assumed_active_app(self, app_name: str) -> None:
        app = self._canonicalize_application_name(str(app_name or "").strip())
        if not app:
            return
        self._assumed_active_app = app
        self._assumed_active_until = time.time() + max(1.0, APP_FOCUS_CONFIDENCE_SECONDS)

    def _clear_assumed_active_app(self, app_name: str) -> None:
        app = self._canonicalize_application_name(str(app_name or "").strip())
        if not app:
            return
        if self._assumed_active_app and self._app_names_equivalent(self._assumed_active_app, app):
            self._assumed_active_app = ""
            self._assumed_active_until = 0.0

    def _has_recent_assumed_active_app(self, app_name: str) -> bool:
        app = self._canonicalize_application_name(str(app_name or "").strip())
        if not app:
            return False
        if time.time() > float(self._assumed_active_until or 0.0):
            return False
        return self._app_names_equivalent(self._assumed_active_app, app)

    def _coerce_completed_repeat_action(
        self,
        parsed: Dict[str, Any],
        state: Optional[ScreenState],
    ) -> Optional[Dict[str, Any]]:
        """Rewrite repeated completed actions into a safer no-loop alternative."""
        action = str(parsed.get("action", "")).strip().lower()
        goal_stem = self._goal_stem_for_lock(getattr(self, "_current_goal", "")).lower()
        search_phrase = self._goal_search_phrase(getattr(self, "_current_goal", ""))

        if action in ("safari.new_tab", "chrome.new_tab"):
            if search_phrase:
                return {"action": "safari.search" if "safari" in action else "chrome.search", "query": search_phrase}
            if "new window" in goal_stem:
                return {"action": "press_hotkey", "keys": ["command", "n"]}
            return {"action": "wait", "seconds": 0.5, "reason": "new tab already created"}

        if action in ("safari.search", "chrome.search"):
            # If search already done, maybe we need to click or scroll
            if "click" in goal_stem or "first" in goal_stem:
                return {"action": "click_icon", "name": "search result"}
            return {"action": "scroll", "amount": -300}

        if "click_first_href_containing" in action:
            # If we already tried to click first result, try scrolling to find more
            return {"action": "scroll", "amount": -400}

        if action == "press_hotkey":
            keys = [str(k).strip().lower() for k in (parsed.get("keys") or [])]
            if keys == ["command", "l"] and search_phrase:
                return {"action": "type_text", "text": search_phrase}
            if keys in (["command", "n"], ["command", "t"]) and search_phrase:
                return {"action": "press_hotkey", "keys": ["command", "l"]}
            return {"action": "wait", "seconds": 0.4, "reason": "avoid repeated hotkey loop"}

        if action == "type_text":
            typed = str(parsed.get("text", "")).strip().lower()
            if search_phrase and typed == search_phrase.lower():
                return {"action": "press_key", "key": "return"}
            return {"action": "wait", "seconds": 0.4, "reason": "avoid repeated typing"}

        if action == "press_key":
            key = str(parsed.get("key", "")).strip().lower()
            if key in ("return", "enter") and (
                "first search item" in goal_stem
                or "first result" in goal_stem
                or "first item" in goal_stem
            ):
                return {"action": "browser.click_selector", "selector": "#search a h3"}
            return {"action": "wait", "seconds": 0.5, "reason": "avoid repeated keypress loop"}

        if action not in ("open_app", "focus_app"):
            return {"action": "wait", "seconds": 0.5, "reason": f"avoid repeated action loop ({action})"}

        requested = str(
            parsed.get("application")
            or parsed.get("app")
            or parsed.get("app_name")
            or parsed.get("target")
            or self._target_app_lock
            or ""
        ).strip()
        app = self._canonicalize_application_name(requested)
        if not app:
            return None

        if action == "open_app":
            # If app was already opened successfully, refocus instead of reopening.
            return {"action": "focus_app", "application": app}

        if action == "focus_app":
            if self._is_browser_app(app):
                if "new window" in goal_stem:
                    return {"action": "press_hotkey", "keys": ["command", "n"]}
                if "new tab" in goal_stem:
                    return {"action": "press_hotkey", "keys": ["command", "t"]}
                if search_phrase or "search" in goal_stem or "open " in goal_stem:
                    return {"action": "press_hotkey", "keys": ["command", "l"]}
            if state is not None and self._app_names_equivalent(state.app_name or "", app):
                return {"action": "wait", "seconds": 0.6, "reason": "app already focused"}
            # Even when state probes are noisy, repeating focus_app rarely helps.
            return {"action": "wait", "seconds": 0.6, "reason": "avoid repeated focus loop"}
        return None

    @staticmethod
    def _actions_equivalent(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
        aa = str(a.get("action", "")).strip().lower()
        bb = str(b.get("action", "")).strip().lower()
        if not aa or aa != bb:
            return False
        if aa in ("open_app", "focus_app", "close_app"):
            av = str(a.get("application") or a.get("app") or "").strip().lower()
            bv = str(b.get("application") or b.get("app") or "").strip().lower()
            return av == bv
        if aa == "press_hotkey":
            akeys = [str(k).strip().lower() for k in (a.get("keys") or [])]
            bkeys = [str(k).strip().lower() for k in (b.get("keys") or [])]
            return akeys == bkeys
        a_params = {k: v for k, v in a.items() if k != "action"}
        b_params = {k: v for k, v in b.items() if k != "action"}
        return a_params == b_params

    def _next_progress_action_from_plan(
        self,
        current_action: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        if not self._planned_actions:
            return None
        goal = str(getattr(self, "_current_goal", "") or "")
        for raw in list(self._planned_actions)[:8]:
            if not isinstance(raw, dict):
                continue
            candidate = self._clamp_action_to_app_lock(TaskAgent._normalize_action(dict(raw)), goal)
            action_name = str(candidate.get("action", "")).strip().lower()
            if not action_name or action_name in ("done", "stuck"):
                continue
            if self._actions_equivalent(candidate, current_action):
                continue
            candidate_key = self._action_key(candidate)
            if candidate_key and candidate_key in self._completed_actions:
                continue
            if candidate_key and candidate_key in self._failed_action_keys:
                continue
            return candidate
        return None

    def _next_planned_action(self, goal: str) -> Optional[Dict[str, Any]]:
        """Return next viable planned step, skipping already-completed/failed/no-op items."""
        while self._planned_actions:
            raw = self._planned_actions[0]
            if not isinstance(raw, dict):
                self._planned_actions.pop(0)
                continue
            candidate = self._clamp_action_to_app_lock(TaskAgent._normalize_action(dict(raw)), goal)
            action_name = str(candidate.get("action", "")).strip().lower()
            if not action_name or action_name in ("done", "stuck"):
                self._planned_actions.pop(0)
                continue
            key = self._action_key(candidate)
            if key and (key in self._completed_actions or key in self._failed_action_keys):
                self._planned_actions.pop(0)
                continue
            return candidate
        return None

    def _consume_planned_action_if_matched(self, executed_action: Dict[str, Any]) -> None:
        if not self._planned_actions:
            return
        goal = str(getattr(self, "_current_goal", "") or "")
        max_scan = min(3, len(self._planned_actions))
        for idx in range(max_scan):
            raw = self._planned_actions[idx]
            if not isinstance(raw, dict):
                continue
            candidate = self._clamp_action_to_app_lock(TaskAgent._normalize_action(dict(raw)), goal)
            if self._actions_equivalent(candidate, executed_action):
                self._planned_actions.pop(idx)
                return

    # ------------------------------------------------------------------
    # History formatting
    # ------------------------------------------------------------------

    def _collect_in_session_user_turns(self, limit: int = 4) -> List[Dict[str, str]]:
        """Return the last `limit` user prompts from the same session.

        Used to seed the brain's deictic resolution. We read from the host
        service's `_assistant_history` (populated by `_append_assistant_history`
        on every ask_secretary call) and return only the user-role rows. The
        brain's planner prompt has explicit deictic-resolution rules that
        consume this list.

        Falls back to a `_pending_brain_history` stash placed there by the
        orchestrator for non-service callers (e.g. tests). Returns an empty
        list if neither source is available (e.g. test doubles without a
        real SecretaryService host).
        """
        host = None
        brain = getattr(self, "_brain", None)
        if brain is not None:
            host = getattr(brain, "_host", None)
        rows: List[Dict[str, Any]] = []
        if host is not None:
            getter = getattr(host, "_get_assistant_history_snapshot", None)
            if callable(getter):
                try:
                    rows = list(getter() or [])
                except Exception:
                    rows = []
        if not rows:
            stash = getattr(host, "_pending_brain_history", None) if host is not None else None
            if isinstance(stash, list):
                rows = list(stash)
        # Filter to user-role only, last `limit` rows.
        user_only: List[Dict[str, str]] = []
        for row in rows:
            role = str(row.get("role", "")).strip().lower()
            content = str(row.get("content", "")).strip()
            if role == "user" and content:
                user_only.append({"role": "user", "content": content[:1000]})
        return user_only[-limit:] if limit > 0 else []

    @staticmethod
    def _format_history_from_dicts(history: List[Dict[str, Any]]) -> str:
        """Format previous steps from raw dictionaries as context for LLM."""
        if not history:
            return ""
        lines: List[str] = []
        for entry in history[-10:]:  # last 10 steps for better context
            iteration = entry.get("iteration", 0)
            thought = entry.get("thought", "")
            action = entry.get("action")
            result = entry.get("result", "")
            success = entry.get("success", False)
            unverified = entry.get("unverified", False)

            action_desc = "unknown"
            action_name = ""
            if action and isinstance(action, dict):
                action_name = str(action.get("action", "")).strip().lower()
                action_desc = action.get("action", "unknown")
                params = {k: v for k, v in action.items() if k != "action" and v}
                if params:
                    action_desc += f" {json.dumps(params)}"

            status = "✓" if success else "✗"
            if unverified:
                status += " ⚠unverified"
            # Actions whose whole purpose is returning information the model
            # needs to read (an indexed element list, extracted page text)
            # get a much larger budget -- a flat 200-char cap would clip a
            # snapshot down to 2-3 elements or a page excerpt down to a
            # single sentence, defeating the point of calling them.
            info_actions = (
                "safari.snapshot_elements", "safari.extract_text",
                "browser.extract_content", "skill.ocr_image",
            )
            result_cap = 1800 if action_name in info_actions else 200
            result_short = str(result or "")[:result_cap]
            lines.append(
                f"  Step {iteration}: [Thought: {thought}] [{status}] {action_desc} → {result_short}"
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
            "xcode", "terminal", "cursor", "vscode", "visual studio code",
            "youtube", "arc", "brave browser", "brave",
        )

    @staticmethod
    def _goal_stem_for_lock(goal: Optional[str]) -> str:
        """
        User intent for app-lock decisions must ignore injected Context / conversation
        (otherwise 'Google Chrome' from prior tool logs allows Chrome on a Safari-only goal).
        """
        g = str(goal or "").strip()
        if not g:
            return ""

        # Prefer user instruction text before any injected context block.
        marker_match = re.search(r"(?is)\bcontext\s*:", g)
        if marker_match:
            before_context = g[: marker_match.start()].strip()
            if before_context:
                g = before_context

        for marker in (
            "### temporal", "### conversation", "### file", "### hard constraints",
            "(this step is part of the overall task",
        ):
            idx = g.lower().find(marker)
            if idx > 0:
                g = g[:idx].strip()

        g = re.sub(r"\s+", " ", g).strip()
        return g

    @staticmethod
    def _canonicalize_application_name(name: str) -> str:
        raw = str(name or "").strip()
        if not raw:
            return ""

        if resolve_app_name is not None:
            resolved = str(resolve_app_name(raw) or "").strip()
            if resolved:
                raw = resolved

        normalized = re.sub(r"[^a-z0-9]+", " ", raw.lower())
        normalized = re.sub(r"\s+", " ", normalized).strip()
        if not normalized:
            return raw

        alias_map = {
            "safari": "Safari",
            "chrome": "Google Chrome",
            "google chrome": "Google Chrome",
            "firefox": "Firefox",
            "arc": "Arc",
            "brave": "Brave Browser",
            "brave browser": "Brave Browser",
            "finder": "Finder",
            "mail": "Mail",
            "messages": "Messages",
            "notes": "Notes",
            "calendar": "Calendar",
            "reminders": "Reminders",
            "contacts": "Contacts",
            "photos": "Photos",
            "preview": "Preview",
            "system settings": "System Settings",
            "terminal": "Terminal",
            "cursor": "Cursor",
            "xcode": "Xcode",
            "vscode": "Visual Studio Code",
            "visual studio code": "Visual Studio Code",
            "spotify": "Spotify",
            "youtube": "YouTube",
        }

        canonical = None
        if normalized in alias_map:
            canonical = alias_map[normalized]
        else:
            for token, mapped in alias_map.items():
                if token in normalized:
                    canonical = mapped
                    break
            if canonical is None:
                close = difflib.get_close_matches(normalized, list(alias_map.keys()), n=1, cutoff=0.72)
                if close:
                    canonical = alias_map[close[0]]

        if canonical is None:
            return raw

        # Substitute an installed browser here (rather than only at execution
        # time) so _app_names_equivalent's actual-vs-expected comparison below
        # canonicalizes both sides to the SAME substituted name. Otherwise a
        # plan step targeting an uninstalled browser (e.g. "Arc" when only
        # Safari/Chrome are present) keeps "succeeding" at open time but
        # failing verification against the original name, and the agent loop
        # retries the identical step until it exhausts its iteration budget.
        _BROWSER_CANONICAL_NAMES = ("Safari", "Google Chrome", "Firefox", "Arc", "Brave Browser")
        if (
            canonical in _BROWSER_CANONICAL_NAMES
            and _is_app_installed is not None
            and not _is_app_installed(canonical)
        ):
            fallback = _fallback_installed_browser(canonical) if _fallback_installed_browser else None
            if fallback:
                return fallback

        return canonical

    @classmethod
    def _app_names_equivalent(cls, actual: str, expected: str) -> bool:
        actual_raw = str(actual or "").strip()
        expected_raw = str(expected or "").strip()
        if not actual_raw or not expected_raw:
            return False

        actual_canonical = cls._canonicalize_application_name(actual_raw).strip().lower()
        expected_canonical = cls._canonicalize_application_name(expected_raw).strip().lower()
        if actual_canonical and expected_canonical and actual_canonical == expected_canonical:
            return True

        actual_norm = re.sub(r"[^a-z0-9]+", " ", actual_raw.lower())
        actual_norm = re.sub(r"\s+", " ", actual_norm).strip()
        expected_norm = re.sub(r"[^a-z0-9]+", " ", expected_raw.lower())
        expected_norm = re.sub(r"\s+", " ", expected_norm).strip()
        if not actual_norm or not expected_norm:
            return False

        return expected_norm in actual_norm or actual_norm in expected_norm

    def _extract_primary_app(self, goal: str) -> str:
        g = self._goal_stem_for_lock(goal).lower()
        # Also search the carried-forward original-goal context (appended
        # by _run_decomposed_goal as "(This step is part of the overall
        # task: ...)"), if present. _goal_stem_for_lock deliberately
        # excludes this suffix for relevance-scoring purposes (it's long
        # relative to a subtask description and was diluting the
        # keyword-overlap score), but that's the user's own original
        # request, not unrelated injected context/conversation history --
        # excluding it here too caused a real bug: a decomposed subtask
        # like "Enter search query: ..." that never repeats "Chrome"
        # itself lost that context, fell through to the browser-preference
        # fallback, and silently relocked to Safari mid-task even though
        # the user explicitly said "Using Chrome" in the original request.
        carryforward = ""
        marker = "(this step is part of the overall task:"
        idx = str(goal or "").lower().find(marker)
        if idx >= 0:
            carryforward = str(goal)[idx:].lower()
        search_text = f"{g} {carryforward}"
        best = ""
        # Word-boundary matching only -- a plain substring fallback here
        # previously caused real false positives (e.g. "arc" -- a real
        # browser name in _known_apps() -- matching inside the word
        # "search", locking goals like "search the web for X" to the Arc
        # browser instead of leaving no app named at all).
        for app in self._known_apps():
            if re.search(rf"\b{re.escape(app)}\b", search_text):
                best = app
                break
        if not best and extract_explicit_apps is not None:
            try:
                matches = extract_explicit_apps(goal, limit=1)
            except Exception:
                matches = []
            if matches:
                best = str(matches[0] or "").strip()
        if not best and re.search(r"\bbrowser\b", search_text):
            # The goal wants "a browser" without naming one (e.g. a decomposed
            # subtask like "launch your preferred web browser"). Without this,
            # _target_app_lock stays empty and the off-goal recovery path in
            # _run_react_loop below has no concrete app to retry opening, so
            # it falls back to an unproductive "wait" until the iteration cap
            # is hit instead of ever launching a real browser.
            if _fallback_installed_browser is not None:
                fallback = _fallback_installed_browser("")
                if fallback:
                    best = fallback
        if not best:
            return ""
        return self._canonicalize_application_name(best)

    def _resolve_preferred_browser(self, goal: str) -> str:
        """
        Fallback browser choice when _extract_primary_app found no app
        named in the goal at all (e.g. "search the web for X" -- no
        "browser" keyword either, so _extract_primary_app's own narrow
        fallback branch above doesn't fire). Without this, such goals
        locked to no app and generic browser.* actions silently fell
        through to the legacy dispatcher instead of either real browser.

        Order: persisted user preference (self._preferred_browser, "safari"
        or "chrome") -> the existing Safari-first installed-browser
        fallback (same one _extract_primary_app already uses) -> "".
        Explicit in-prompt mentions ("using Chrome"/"in Safari") are
        unaffected -- this only runs when _extract_primary_app returned
        nothing at all.
        """
        pref = self._preferred_browser
        if pref == "chrome":
            return self._canonicalize_application_name("google chrome")
        if pref == "safari":
            return self._canonicalize_application_name("safari")
        if _fallback_installed_browser is not None:
            fallback = _fallback_installed_browser("")
            if fallback:
                return self._canonicalize_application_name(fallback)
        return ""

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

    # Meta/navigational actions whose whole point is discovering or acting on
    # whatever is actually on screen -- they carry no topical keywords of
    # their own (e.g. {"action": "safari.click_element", "index": 3}), so
    # the keyword-overlap relevance score below always scores them near 0
    # and incorrectly rejects them as "off-goal" no matter what the goal is.
    _RELEVANCE_EXEMPT_ACTIONS = frozenset({
        "safari.snapshot_elements", "safari.click_element", "safari.fill_element",
        "skill.safari_click_result", "skill.safari_read_page",
        "wait", "done", "stuck", "screenshot",
        "wait_for_change", "wait_for_text", "wait_for_app", "is_app_open",
    })

    def _is_action_semantically_relevant(self, goal: str, parsed: Dict[str, Any]) -> bool:
        try:
            action_name_check = str(parsed.get("action", "")).strip().lower()
            if action_name_check in self._RELEVANCE_EXEMPT_ACTIONS:
                return True
            if action_name_check in ("open_app", "focus_app", "close_app"):
                # open_app/focus_app/close_app only ever carry 2-3 tokens
                # (action name + app name), so the keyword-overlap score
                # below structurally penalizes them against any reasonably
                # long, descriptive goal sentence -- confirmed live:
                # {"action": "open_app", "application": "Chrome"} scored
                # 0.053 (well under the 0.12 threshold) against "Using
                # Chrome, search for the best universities in Morocco and
                # give me information from three different websites.",
                # even though Chrome is exactly the right, explicitly named
                # app. What actually matters for these actions is whether
                # the named app is the CORRECT one, not how many words
                # overlap -- check that directly instead of scoring it.
                app_name = str(
                    parsed.get("application")
                    or parsed.get("app")
                    or parsed.get("app_name")
                    or parsed.get("target")
                    or ""
                ).strip()
                canonical = self._canonicalize_application_name(app_name)
                if canonical:
                    target_lock = str(getattr(self, "_target_app_lock", "") or "")
                    if target_lock and self._app_names_equivalent(canonical, target_lock):
                        return True
                    if canonical.lower() in self._goal_stem_for_lock(goal).lower():
                        return True
            score = self._relevance_score(goal, parsed)
            # Basic app mismatch heuristic
            g = self._goal_stem_for_lock(goal).lower()
            txt = json.dumps(parsed).lower()
            if ("youtube" in txt and "spotify" in g) or ("spotify" in txt and "youtube" in g):
                return False
            action_values_text = " ".join(
                str(v) for k, v in parsed.items() if k != "action"
            ).lower()
            action_tokens = set(re.findall(r"[a-z0-9]+", action_values_text))
            goal_search_tokens = self._goal_search_tokens(goal)
            if goal_search_tokens:
                action_name = str(parsed.get("action", "")).strip().lower()
                if action_name == "ui.search_command":
                    goal_l = self._goal_stem_for_lock(goal).lower()
                    if any(k in goal_l for k in ("project", "workspace", "open folder", "folder", "settings", "preferences", "command palette")):
                        return True
                if action_name in ("click_text", "browser.click_text", "click_icon", "open_url", "type_text", "ui.search_command"):
                    if not (action_tokens & goal_search_tokens):
                        generic = {"first", "result", "item", "search"}
                        if not action_tokens.issubset(generic):
                            return False
                stale_media_tokens = {"youtube", "video", "thumbnail", "playlist", "song", "spotify"}
                if (action_tokens & stale_media_tokens) and not (goal_search_tokens & stale_media_tokens):
                    return False
            return score >= SEMANTIC_MIN_SCORE
        except Exception:
            return True

    @staticmethod
    def _relevance_score(goal: str, parsed: Dict[str, Any]) -> float:
        stem = TaskAgent._goal_stem_for_lock(goal)
        goal_tokens = set(re.findall(r"[a-z0-9]+", stem.lower()))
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

    @staticmethod
    def _goal_search_phrase(goal: str) -> str:
        stem = TaskAgent._goal_stem_for_lock(goal).lower()
        # Handle "search for X", "search X", "find X", "look for X"
        m = re.search(r"\b(?:search|find|look)(?:\s+for)?\s+(.+?)(?:\s+(?:and|then|after|click|select|open)\b|$)", stem)
        if not m:
            # Fallback for "open safari and search asura scan"
            m = re.search(r"\bsearch\s+(.+?)(?:\s+(?:and|then|after)\b|$)", stem)
        if not m:
            return ""
        phrase = re.sub(r"\s+", " ", (m.group(1) or "").strip())
        # Clean up common prefixes/suffixes
        phrase = re.sub(r"^(?:for|a|the)\s+", "", phrase)
        return phrase.strip()

    @staticmethod
    def _is_retryable_action(parsed: Dict[str, Any]) -> bool:
        action = str(parsed.get("action", "")).strip().lower()
        return action in (
            "click_text",
            "click_icon",
            "click_at",
            "browser.click_text",
            "browser.click_selector",
            "browser.click_first_href_containing",
        )

    @classmethod
    def _max_attempts_for_action(cls, parsed: Dict[str, Any]) -> int:
        return 2 if cls._is_retryable_action(parsed) else 1

    @staticmethod
    def _goal_search_tokens(goal: str) -> set[str]:
        phrase = TaskAgent._goal_search_phrase(goal)
        if not phrase:
            return set()
        tokens = set(re.findall(r"[a-z0-9]+", phrase))
        stop_words = {
            "the", "a", "an", "for", "on", "in", "at", "to", "of",
            "and", "then", "first", "result", "item", "search",
        }
        return {tok for tok in tokens if tok not in stop_words}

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
    def _normalized_target_text(raw: str) -> str:
        text = str(raw or "").strip()
        if not text:
            return ""
        text = text.strip("\"' ")
        text = re.sub(r"\s+", " ", text)
        return text

    def _is_low_signal_click_target(self, parsed: Dict[str, Any], state: ScreenState) -> bool:
        action = str(parsed.get("action", "")).strip().lower()
        if action not in ("click_text", "browser.click_text", "click_icon"):
            return False
        raw = parsed.get("text") if "text" in parsed else parsed.get("name")
        target = self._normalized_target_text(raw).lower()
        if not target:
            return False
        generic_phrases = {
            "first result",
            "first search result",
            "first search item",
            "first item",
            "first video result",
            "youtube first video result",
            "video result",
        }
        if target not in generic_phrases:
            return False

        anchors: set[str] = set()
        for t in list(state.visible_text or []):
            norm = self._normalized_target_text(t).lower()
            if norm:
                anchors.add(norm)
        dom = state.dom or {}
        for t in list(dom.get("links", []) or []) + list(dom.get("buttons", []) or []):
            norm = self._normalized_target_text(t).lower()
            if norm:
                anchors.add(norm)
        ax = state.browser_accessibility or {}
        for t in list(ax.get("links", []) or []) + list(ax.get("buttons", []) or []):
            norm = self._normalized_target_text(t).lower()
            if norm:
                anchors.add(norm)

        return target not in anchors

    @staticmethod
    def _is_browser_app(app_name: str) -> bool:
        app = (app_name or "").strip().lower()
        return app in ("safari", "google chrome", "chrome", "firefox", "arc", "brave browser")

    def _state_verification_before_action(
        self,
        parsed: Dict[str, Any],
        state: ScreenState,
        goal: str,
    ) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        action = str(parsed.get("action", "")).strip().lower()
        app_name = (state.app_name or "").strip()
        window_title = (state.window_title or "").strip().lower()
        dom = state.dom or {}
        dom_title = str(dom.get("title", "") or "").strip().lower()
        dom_url = str(dom.get("url", "") or "").strip().lower()

        non_interactive = {
            "wait", "wait_for_text",
            "wait_for_app", "wait_for_change", "assert_text", "assert_app",
            "is_app_open", "screenshot", "done", "stuck",
        }
        if action in non_interactive:
            return True, None, "skip_verification_for_action"

        if action in ("open_app", "focus_app", "close_app") and self._target_app_lock:
            requested = str(
                parsed.get("application")
                or parsed.get("app")
                or parsed.get("app_name")
                or parsed.get("target")
                or ""
            ).strip()
            if requested and not self._app_names_equivalent(requested, self._target_app_lock):
                stem_l = self._goal_stem_for_lock(goal).lower()
                req_norm = self._canonicalize_application_name(requested).lower()
                if req_norm not in stem_l and requested.lower() not in stem_l:
                    return (
                        False,
                        {"action": action, "application": self._target_app_lock},
                        f"app_action_lock_override requested={requested} expected={self._target_app_lock}",
                    )

        if self._target_app_lock and app_name and not self._app_names_equivalent(app_name, self._target_app_lock):
            if self._has_recent_assumed_active_app(self._target_app_lock):
                return (
                    True,
                    None,
                    f"state_mismatch_but_recent_focus_success current={app_name} assumed={self._target_app_lock}",
                )
            last_key = str(getattr(self, "_last_action_key", "") or "").lower()
            expected_l = self._target_app_lock.lower()
            recently_focused_target = (
                ("focus_app:" in last_key or "open_app:" in last_key)
                and expected_l in last_key
            )
            if recently_focused_target:
                return (
                    False,
                    {"action": "wait", "seconds": 0.8, "reason": "allow app focus to settle"},
                    f"state_mismatch_after_recent_focus current={app_name} expected={self._target_app_lock}",
                )
            return (
                False,
                {"action": "focus_app", "application": self._target_app_lock},
                f"state_mismatch_active_app current={app_name} expected={self._target_app_lock}",
            )

        if action.startswith("browser.") and not self._is_browser_app(app_name):
            target_browser = self._target_app_lock if self._is_browser_app(self._target_app_lock) else "Safari"
            if self._has_recent_assumed_active_app(target_browser):
                return (
                    True,
                    None,
                    f"browser_focus_assumed_after_recent_focus assumed={target_browser} current={app_name or 'Unknown'}",
                )
            return (
                False,
                {"action": "focus_app", "application": target_browser},
                f"browser_action_without_browser_focus current={app_name or 'Unknown'}",
            )

        if action.startswith("browser.") and not (window_title or dom_title or dom_url):
            return (
                False,
                {"action": "wait_for_change", "timeout": 2},
                "browser_state_not_ready_no_title_or_url",
            )

        if action == "open_url" and self._target_app_lock and not self._is_browser_app(self._target_app_lock):
            url = str(parsed.get("url") or "").strip().strip("`\"' ")
            lower_url = url.lower()
            looks_placeholder = ("path/to" in lower_url) or ("your/" in lower_url) or ("<" in lower_url and ">" in lower_url)
            if looks_placeholder or lower_url.startswith("vscode://") or lower_url.startswith("file://"):
                goal_l = self._goal_stem_for_lock(goal).lower()
                q = ""
                if "new window" in goal_l or "createnewwindow" in lower_url:
                    q = "new window"
                elif any(k in goal_l for k in ("project", "workspace", "folder", "open folder")) or lower_url.startswith("file://"):
                    q = "open folder"
                else:
                    q = "command"
                return (
                    False,
                    {"action": "ui.search_command", "query": q, "application": self._target_app_lock},
                    f"open_url_disallowed_in_non_browser_app url={url}",
                )

        goal_l = self._goal_stem_for_lock(goal).lower()
        if ("youtube" in goal_l) and action.startswith("browser.") and ("youtube" not in dom_url and "youtube" not in dom_title and "youtube" not in window_title):
            return (
                False,
                {"action": "open_url", "url": "https://www.youtube.com"},
                "goal_requires_youtube_context",
            )

        return True, None, "state_verified"

    def _apply_deterministic_targeting(self, parsed: Dict[str, Any], state: ScreenState) -> Dict[str, Any]:
        action = str(parsed.get("action", "")).strip().lower()
        dom = state.dom or {}
        dom_links = [str(x or "").strip() for x in (dom.get("links", []) or []) if str(x or "").strip()]
        dom_buttons = [str(x or "").strip() for x in (dom.get("buttons", []) or []) if str(x or "").strip()]
        ax = state.browser_accessibility or {}
        ax_links = [str(x or "").strip() for x in (ax.get("links", []) or []) if str(x or "").strip()]
        ax_buttons = [str(x or "").strip() for x in (ax.get("buttons", []) or []) if str(x or "").strip()]
        anchors = list(dict.fromkeys(dom_links + dom_buttons + ax_links + ax_buttons + list(state.visible_text or [])))

        if action in ("click_text", "browser.click_text"):
            original_text = self._normalized_target_text(parsed.get("text", ""))
            lowered = original_text.lower()
            if not original_text:
                return parsed
            parsed["text"] = original_text

            # Browser-specific deterministic selector upgrades.
            dom_url = str(dom.get("url", "") or "").lower()
            native_browser_lock = self._is_browser_app(self._target_app_lock)
            if "youtube" in dom_url:
                if "first video" in lowered or "first result" in lowered:
                    if native_browser_lock:
                        return {"action": "click_icon", "name": "video thumbnail"}
                    return {"action": "browser.click_selector", "selector": "ytd-video-renderer a#video-title"}
                if lowered in ("youtube", "youtube videos"):
                    if native_browser_lock:
                        return {"action": "click_text", "text": "YouTube"}
                    return {"action": "browser.click_selector", "selector": "a[href*='youtube.com']"}

            # Anchor-based deterministic replacement.
            exact = next((a for a in anchors if a.lower() == lowered), None)
            if exact:
                parsed["text"] = exact
                return parsed
            closest = difflib.get_close_matches(original_text, anchors, n=1, cutoff=0.72)
            if closest:
                parsed["text"] = closest[0]
                return parsed

        return parsed

    def _fallback_action_for_failure(self, parsed: Dict[str, Any], state: ScreenState) -> Optional[Dict[str, Any]]:
        action = str(parsed.get("action", "")).strip().lower()
        if action in ("click_text", "browser.click_text"):
            text = str(parsed.get("text", "")).strip().lower()
            # Only worth scrolling for more content if the page actually has
            # a meaningful amount of visible text already -- on a sparse/
            # still-loading page, scrolling won't reveal anything a wait
            # wouldn't, so don't waste the attempt.
            if ("first video" in text or "first result" in text) and len(state.visible_text or []) >= 5:
                return {"action": "scroll", "amount": -250}
            if WAIT_CONDITIONS_AVAILABLE:
                return {"action": "wait_for_change", "timeout": 2}
            return {"action": "wait", "seconds": 1.2}
        if action in ("browser.click_selector", "browser.click_first_href_containing", "click_at"):
            if WAIT_CONDITIONS_AVAILABLE:
                return {"action": "wait_for_change", "timeout": 2}
        if action in ("type_text", "press_key", "press_hotkey"):
            if WAIT_CONDITIONS_AVAILABLE:
                return {"action": "wait_for_change", "timeout": 2}
        if action.startswith("browser.") and self._target_app_lock:
            # If state already shows the target app focused, another
            # focus_app would just get coerced into a no-op "already
            # focused" wait by the repeat-protection system -- go straight
            # to waiting for the page itself to change instead.
            if self._app_names_equivalent(state.app_name or "", self._target_app_lock):
                if WAIT_CONDITIONS_AVAILABLE:
                    return {"action": "wait_for_change", "timeout": 2}
                return {"action": "wait", "seconds": 1.2}
            return {"action": "focus_app", "application": self._target_app_lock}
        return None

    @staticmethod
    def _url_host(url: str) -> str:
        """Extract a lowercased, www-stripped host from a URL for loose matching."""
        try:
            candidate = str(url or "").strip()
            if not candidate:
                return ""
            u = candidate if "://" in candidate else f"http://{candidate}"
            host = (urlparse(u).netloc or "").lower()
            if host.startswith("www."):
                host = host[4:]
            return host
        except Exception:
            return ""

    def _goal_completed(self, goal: str, state: Optional[ScreenState]) -> Tuple[bool, str]:
        if state is None:
            return False, "no_state"
        goal_l = self._goal_stem_for_lock(goal).lower()
        app = (state.app_name or "").lower()
        title = (state.window_title or "").lower()
        dom = state.dom or {}
        dom_title = str(dom.get("title", "") or "").lower()
        dom_url = str(dom.get("url", "") or "").lower()
        visible_joined = " ".join([str(t or "").lower() for t in (state.visible_text or [])[:30]])

        # Explicit "navigate to this URL" goals: if the goal names a concrete
        # target URL and the browser is now actually there, the navigation is
        # done -- don't leave this to the model to notice on its own (observed
        # live: it doesn't reliably notice, and keeps re-proposing the same
        # open_url action instead of finishing). state.dom is populated by the
        # legacy Playwright BrowserManager path, which never runs for
        # SafariDriver-driven flows, so dom_url is normally empty here --
        # query the real, visible Safari window directly instead, via the
        # same doJavaScript mechanism SafariDriver itself uses.
        target_url_match = re.search(r"https?://[^\s\"'<>)]+", goal)
        if target_url_match and "search" not in goal_l and "click" not in goal_l:
            # Strip trailing sentence punctuation ("...go to https://x.com."
            # -- that final period is not part of the URL).
            target_host = self._url_host(target_url_match.group(0).rstrip(".,;:!?)\"'"))
            if target_host:
                current_url = dom_url
                if not current_url and "safari" in app:
                    try:
                        ok, out = _safari_run_js(_SAFARI_JS_CURRENT_URL)
                    except Exception:
                        ok, out = False, ""
                    if ok and out and out.strip().lower() not in ("null", "undefined", "__no_document__"):
                        current_url = out.strip().lower()
                current_host = self._url_host(current_url)
                if current_host and (current_host == target_host or current_host.endswith("." + target_host)):
                    return True, "target_url_loaded"

        if "open " in goal_l and self._target_app_lock and self._target_app_lock.lower() in app:
            # If the goal names a specific target URL, merely having the app
            # open/focused isn't completion -- that's what the stricter
            # target_url_loaded check above is for. Only take this looser
            # "app is open" shortcut when there's no specific URL to verify.
            if "search" not in goal_l and "click" not in goal_l and not target_url_match:
                return True, "target_app_opened"

        needs_first_result_click = (
            "first" in goal_l
            and any(
                ph in goal_l
                for ph in (
                    "click",
                    "open ",
                    "search item",
                    "search result",
                    "first result",
                    "first item",
                )
            )
        )

        if "youtube" in goal_l and ("youtube" in dom_url or "youtube" in dom_title or "youtube" in title):
            if ("first" in goal_l and ("watch" in dom_url or "watch" in dom_title or "watch" in title)):
                return True, "youtube_first_item_opened"
            if (
                "search for" in goal_l
                and ("youtube" in visible_joined or "results" in visible_joined)
                and not needs_first_result_click
            ):
                return True, "youtube_search_loaded"

        if needs_first_result_click:
            if dom_url:
                is_google_search = ("google." in dom_url) and ("/search" in dom_url or "tbm=" in dom_url or "q=" in dom_url)
                if not is_google_search:
                    return True, "first_result_opened"

        return False, "goal_not_yet_met"

    def _resolve_locked_app_name(self, action: str, requested_app: str, goal: str) -> str:
        app_name = self._canonicalize_application_name(str(requested_app or "").strip())
        if not self._target_app_lock:
            return app_name
        if not app_name:
            return self._target_app_lock
        if self._app_names_equivalent(app_name, self._target_app_lock):
            return self._target_app_lock
        stem_l = self._goal_stem_for_lock(goal).lower()
        # If user explicitly named this app in their request (stem only), allow it.
        if app_name.lower() in stem_l:
            return app_name
        # Otherwise enforce lock to prevent cross-app drift loops.
        self._emit_event("task_agent_app_lock_override", {
            "action": action,
            "requested_application": app_name,
            "locked_application": self._target_app_lock,
        })
        return self._target_app_lock

    def _clamp_action_to_app_lock(self, parsed: Dict[str, Any], goal: str) -> Dict[str, Any]:
        """Canonicalize open_app/focus_app/close_app to the locked app (ignores context-poisoned params)."""
        a = str(parsed.get("action", "")).strip().lower()
        if a not in ("open_app", "focus_app", "close_app"):
            return parsed
        app = str(
            parsed.get("application")
            or parsed.get("app")
            or parsed.get("app_name")
            or parsed.get("target")
            or ""
        ).strip()
        canonical = self._canonicalize_application_name(app)
        if not self._target_app_lock:
            if not canonical:
                return parsed
            out = dict(parsed)
            out["application"] = canonical
            for k in ("app", "app_name", "target"):
                out.pop(k, None)
            return out
        resolved = self._resolve_locked_app_name(a, canonical, goal)
        out = dict(parsed)
        out["application"] = resolved
        for k in ("app", "app_name", "target"):
            out.pop(k, None)
        return out

    def _clamp_action_to_address_bar_goal(self, parsed: Dict[str, Any], goal: str) -> Dict[str, Any]:
        """
        When the goal is clearly "focus/click the browser address bar", force
        the real OS shortcut (Cmd+L) instead of trusting the model's own tool
        choice. browser.click_selector/browser.click_text operate on a
        separate, hidden, Chrome-only Playwright browser -- never the real
        Safari/Chrome window the user sees -- and click_at/click_icon/
        click_text guesses at the address bar's on-screen position are
        unreliable. This makes the goal work identically on Safari and
        Chrome since it's a real keyboard shortcut on the visible window.
        """
        goal_stem = self._goal_stem_for_lock(goal).lower()
        if not any(k in goal_stem for k in ("address bar", "search bar", "url bar", "location bar")):
            return parsed
        action = str(parsed.get("action", "")).strip().lower()
        if action == "press_hotkey":
            keys = [str(k).strip().lower() for k in (parsed.get("keys") or [])]
            if "command" in keys and "l" in keys:
                return parsed
        wrong_tools = (
            "browser.click_selector", "browser.click_text", "browser.fill_field",
            "click_at", "click_icon", "click_text",
        )
        if action in wrong_tools:
            return {"action": "press_hotkey", "keys": ["command", "l"]}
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
            # Store the cleaned goal stem, not the raw goal -- the raw
            # string includes injected context (current time, active
            # agents, etc.) that changes on every single call, which would
            # make future exact/fuzzy matching progressively less reliable
            # as that volatile text keeps drifting from what was stored.
            clean_goal = self._goal_stem_for_lock(goal) or goal
            proc_id = self._procedure_memory.store(
                goal=clean_goal,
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

    def _record_episode(self, goal: str, result: AgentResult) -> None:
        """
        Log this run's outcome (success/failure, steps, duration) into the
        procedure-memory performance trend -- unlike _store_procedure, this
        runs regardless of success so the trend reflects failures too, not
        just the runs worth keeping as a reusable procedure.
        """
        if not PROCEDURE_MEMORY_AVAILABLE or self._procedure_memory is None:
            return
        try:
            self._procedure_memory.record_episode(
                goal=goal,
                steps_count=len(result.steps) or result.total_iterations or 1,
                duration_ms=result.total_duration_ms,
                success=result.success,
            )
        except Exception:
            pass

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
            # Match against the cleaned goal stem, matching what was
            # actually stored (see _store_procedure) -- the raw goal
            # includes volatile injected context (current time, etc.).
            clean_goal = self._goal_stem_for_lock(goal) or goal
            replay_result = self._procedure_memory.generalize_and_replay(
                goal=clean_goal,
                action_executor=lambda cmd: self._execute_brain_candidate(cmd, clean_goal),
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
        g = self._goal_stem_for_lock(goal).lower()
        lock = getattr(self, "_target_app_lock", "")
        candidate_blocked = False

        def _run_action(act: Dict[str, Any]) -> str:
            nonlocal candidate_blocked
            try:
                brain = getattr(self, "_brain", None)
                if brain is not None:
                    decision = brain.decide_candidate(act, text=goal, source="deterministic_safari")
                    if decision.status != "action":
                        candidate_blocked = True
                        return f"Error: Brain blocked candidate ({decision.status}): {decision.answer or '; '.join(decision.validation_errors)}"
                    if decision.requires_approval:
                        candidate_blocked = True
                        return f"Error: Brain approval required before {act.get('action', '')}"
                if self._driver_router.supports(act, goal, lock):
                    return self._driver_router.execute(act, goal, lock)
            except Exception:
                pass
            cmd = self._translate_to_dispatcher_command(act)
            if cmd is not None:
                return str(self._execute(cmd) or "")
            return str(self._handle_agent_action(act) or "")
        safari_first_result = (
            ("open safari" in g or ("safari" in g and "open" in g))
            and any(k in g for k in ("search ", "search for", "find ", "look for"))
            and any(k in g for k in ("first search item", "first result", "first link", "first item", "first entry"))
        )
        safari_youtube = (
            ("open safari" in g or ("safari" in g and "open" in g))
            and ("search for youtube" in g or "search youtube" in g)
            and ("first search item" in g or "first result" in g)
        )
        if safari_first_result and not safari_youtube:
            query = self._goal_search_phrase(goal).strip()
            if not query:
                return None
            steps: List[AgentStep] = []
            started = time.time()
            scripted_actions: List[Dict[str, Any]] = [
                {"action": "open_app", "application": "Safari"},
                {"action": "focus_app", "application": "Safari"},
            ]
            if "new window" in g or "another window" in g:
                scripted_actions.append({"action": "press_hotkey", "keys": ["command", "n"]})
            scripted_actions.extend(
                [
                    {"action": "safari.search", "query": query},
                    {"action": "wait", "seconds": 2.5, "reason": "search results render"},
                ]
            )
            click_attempts: List[Dict[str, Any]] = [
                {"action": "click_icon", "name": "search result"},
                {"action": "click_at", "x": 260, "y": 320},
                {"action": "click_at", "x": 300, "y": 360},
                {"action": "scroll", "amount": -250},
                {"action": "click_icon", "name": "search result"},
            ]
            try:
                for act in scripted_actions:
                    t0 = time.time()
                    res = _run_action(act)
                    steps.append(
                        AgentStep(
                            iteration=0,
                            screen_state_summary="[Deterministic] Safari->Search->Click first result",
                            llm_response=json.dumps(act),
                            parsed_action=act,
                            action_result=str(res),
                            success=self._is_success(str(res)),
                            time=datetime.now().strftime("%H:%M:%S"),
                            duration_ms=(time.time() - t0) * 1000,
                        )
                    )
                    if not self._is_success(str(res)):
                        return None

                clicked = False
                for act in click_attempts:
                    t0 = time.time()
                    res = _run_action(act)
                    ok = self._is_success(str(res))
                    if candidate_blocked:
                        return None
                    steps.append(
                        AgentStep(
                            iteration=0,
                            screen_state_summary="[Deterministic] click first search result",
                            llm_response=json.dumps(act),
                            parsed_action=act,
                            action_result=str(res),
                            success=ok,
                            time=datetime.now().strftime("%H:%M:%S"),
                            duration_ms=(time.time() - t0) * 1000,
                        )
                    )
                    if not ok:
                        continue

                    # Prefer a real screen change confirmation.
                    wait_res = ""
                    try:
                        if WAIT_CONDITIONS_AVAILABLE:
                            wait_res = self._handle_agent_action({"action": "wait_for_change", "timeout": 6})
                        else:
                            wait_res = self._handle_agent_action({"action": "wait", "seconds": 1.2, "reason": "post-click settle"})
                        steps.append(
                            AgentStep(
                                iteration=0,
                                screen_state_summary="[Deterministic] post-click settle",
                                llm_response=json.dumps({"action": "wait_for_change", "timeout": 6} if WAIT_CONDITIONS_AVAILABLE else {"action": "wait", "seconds": 1.2}),
                                parsed_action={"action": "wait_for_change", "timeout": 6} if WAIT_CONDITIONS_AVAILABLE else {"action": "wait", "seconds": 1.2},
                                action_result=str(wait_res),
                                success=self._is_success(str(wait_res)),
                                time=datetime.now().strftime("%H:%M:%S"),
                                duration_ms=0.0,
                            )
                        )
                    except Exception:
                        pass

                    # If the goal-completion check can confirm, prefer it.
                    post_state: Optional[ScreenState] = None
                    try:
                        post_state = self._screen_capture.capture_lightweight()
                    except Exception:
                        post_state = None
                    goal_done, _reason = self._goal_completed(goal, post_state)
                    if goal_done:
                        clicked = True
                        break

                    # Fallback heuristic: accept click_icon success only if it reports a change.
                    if "changed=true" in str(res).lower() or (wait_res and self._is_success(str(wait_res))):
                        clicked = True
                        break

                if not clicked:
                    return None
                result_obj = AgentResult(
                    success=True,
                    summary=f"Opened Safari, searched '{query}', and clicked the first result",
                    steps=steps,
                    total_iterations=0,
                    total_duration_ms=(time.time() - started) * 1000,
                    goal=goal,
                    learned_procedure=self._extract_procedure(steps),
                )
                self._store_procedure(goal, result_obj)
                self._record_episode(goal, result_obj)
                return result_obj
            except Exception:
                return None
        if safari_youtube:
            steps: List[AgentStep] = []
            started = time.time()
            scripted_actions: List[Dict[str, Any]] = [
                {"action": "open_app", "application": "Safari"},
                {"action": "focus_app", "application": "Safari"},
                {"action": "press_hotkey", "keys": ["command", "n"]},
                {"action": "press_hotkey", "keys": ["command", "l"]},
                {"action": "type_text", "text": "https://www.google.com/search?q=youtube"},
                {"action": "press_key", "key": "return"},
                {"action": "wait", "seconds": 3, "reason": "Google SERP render"},
            ]
            click_attempts: List[Dict[str, Any]] = [
                {"action": "click_icon", "name": "search result"},
                {"action": "click_text", "text": "YouTube"},
                {"action": "click_icon", "name": "video thumbnail"},
            ]
            try:
                for act in scripted_actions:
                    t0 = time.time()
                    cmd = self._translate_to_dispatcher_command(act)
                    res = _run_action(act)
                    steps.append(
                        AgentStep(
                            iteration=0,
                            screen_state_summary="[Deterministic] Safari->Google->YouTube first result",
                            llm_response=json.dumps(act),
                            parsed_action=act,
                            action_result=str(res),
                            success=self._is_success(str(res)),
                            time=datetime.now().strftime("%H:%M:%S"),
                            duration_ms=(time.time() - t0) * 1000,
                        )
                    )
                    if not self._is_success(str(res)):
                        return None
                clicked = False
                for act in click_attempts:
                    t0 = time.time()
                    cmd = self._translate_to_dispatcher_command(act)
                    res = _run_action(act)
                    ok = self._is_success(str(res))
                    if candidate_blocked:
                        return None
                    steps.append(
                        AgentStep(
                            iteration=0,
                            screen_state_summary="[Deterministic] click first YouTube result",
                            llm_response=json.dumps(act),
                            parsed_action=act,
                            action_result=str(res),
                            success=ok,
                            time=datetime.now().strftime("%H:%M:%S"),
                            duration_ms=(time.time() - t0) * 1000,
                        )
                    )
                    if not ok:
                        continue

                    # A successful click is not enough; verify we actually navigated.
                    try:
                        if WAIT_CONDITIONS_AVAILABLE:
                            wait_res = self._handle_agent_action({"action": "wait_for_change", "timeout": 2})
                        else:
                            wait_res = self._handle_agent_action({"action": "wait", "seconds": 1.2, "reason": "post-click settle"})
                        steps.append(
                            AgentStep(
                                iteration=0,
                                screen_state_summary="[Deterministic] post-click settle",
                                llm_response=json.dumps({"action": "wait_for_change", "timeout": 2} if WAIT_CONDITIONS_AVAILABLE else {"action": "wait", "seconds": 1.2}),
                                parsed_action={"action": "wait_for_change", "timeout": 2} if WAIT_CONDITIONS_AVAILABLE else {"action": "wait", "seconds": 1.2},
                                action_result=str(wait_res),
                                success=True,
                                time=datetime.now().strftime("%H:%M:%S"),
                                duration_ms=0.0,
                            )
                        )
                    except Exception:
                        pass

                    post_state: Optional[ScreenState] = None
                    try:
                        post_state = self._screen_capture.capture_lightweight()
                    except Exception:
                        post_state = None
                    goal_done, _reason = self._goal_completed(goal, post_state)
                    if goal_done:
                        clicked = True
                        break
                if not clicked:
                    return None
                result_obj = AgentResult(
                    success=True,
                    summary="Opened Safari, searched YouTube, and clicked first result",
                    steps=steps,
                    total_iterations=0,
                    total_duration_ms=(time.time() - started) * 1000,
                    goal=goal,
                    learned_procedure=self._extract_procedure(steps),
                )
                self._store_procedure(goal, result_obj)
                self._record_episode(goal, result_obj)
                return result_obj
            except Exception:
                return None

        m = re.search(r"open\s+spotify.*search\s+(.+?)\s+(?:and|then)\s+play", g)
        if m:
            query = m.group(1).strip().strip('"')
            # Normalize common phrasing like "search for X" → "X"
            if query.startswith("for "):
                query = query[4:].strip()
            # Collapse excess whitespace
            query = re.sub(r"\s+", " ", query)
        else:
            m2 = re.search(r"open\s+spotify.*\bplay\s+(.+?)(?:\s+song)?$", g)
            if not m2:
                m2 = re.search(r"\bplay\s+(.+?)\s+on\s+spotify\b", g)
            if not m2:
                return None
            query = m2.group(1).strip().strip('"')
            query = re.sub(r"^(?:the\s+)?song\s+", "", query).strip()
            query = re.sub(r"\s+song$", "", query).strip()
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
                    result_obj = AgentResult(
                        success=True,
                        summary=f"Opened Spotify and started playing: {query}",
                        steps=steps,
                        total_iterations=0,
                        total_duration_ms=(time.time() - started) * 1000,
                        goal=goal,
                        learned_procedure=self._extract_procedure(steps),
                    )
                    self._store_procedure(goal, result_obj)
                    self._record_episode(goal, result_obj)
                    return result_obj
            except Exception:
                # Fallback to full agent loop
                return None
        return None

    # -----------------------------------------------------------------------
    # ReAct structured execution loop
    # -----------------------------------------------------------------------

    def _run_react_loop(
        self,
        goal: str,
        *,
        max_iterations: Optional[int] = None,
        vision_enabled: bool = False,
    ) -> "AgentResult":
        """
        Structured Thought → Action → Observation loop (ReAct pattern).

        This is an *alternative* entry-point to ``run()``.  It uses the same
        underlying screen capture, LLM call, and action execution machinery
        but wraps every iteration with explicit ReAct logging so callers can
        trace thoughts separately from actions.

        Parameters
        ----------
        goal : str
            Natural-language task description.
        max_iterations : int, optional
            Override ``self._max_iterations`` for this run.
        vision_enabled : bool
            If True, attach a screenshot image to each LLM call (requires a
            vision-capable cloud LLM and ``DEFAULT_VISION_ENABLED`` or the
            override flag).

        Returns
        -------
        AgentResult
            Same structure as ``run()``.
        """
        limit = max_iterations if max_iterations is not None else self._max_iterations
        history: List[Dict[str, Any]] = []
        # In-session user-turn history (last few requests before this goal).
        # Prepended to the per-iteration action history so the brain can
        # resolve deictics like "now close it" against the prior user turn
        # ("open Calculator") and not just the actions inside this loop.
        # Wrapped in try/except so test doubles without a real host don't
        # crash the agent loop.
        try:
            user_turn_history = self._collect_in_session_user_turns(limit=4)
        except Exception:
            user_turn_history = []
        steps: List[AgentStep] = []
        start_ts = time.time()

        if self._emit:
            self._emit("agent_react_start", {"goal": goal, "max_iterations": limit})

        for iteration in range(1, limit + 1):
            if self._cancel_event is not None and self._cancel_event.is_set():
                if self._emit:
                    self._emit("task_agent_done", {"goal": goal, "summary": "Canceled", "success": False})
                return AgentResult(
                    success=False,
                    summary="Canceled",
                    steps=steps,
                    total_iterations=iteration - 1,
                    total_duration_ms=(time.time() - start_ts) * 1000,
                    goal=goal,
                )
            iter_start = time.time()

            # 1. Observe
            state: ScreenState = ScreenState(timestamp=time.time())
            try:
                state = self._screen_capture.capture()
                state_text = state.to_prompt_context()
                self._state_hashes.append(self._hash_state(state))
                self._state_hashes = self._state_hashes[-10:]
            except Exception as exc:
                state_text = f"[Screen capture failed: {exc}]"
            history_text = self._format_history_from_dicts(history)

            # 2. Build filtered prompt
            system_prompt = AGENT_SYSTEM_PROMPT.format(
                screen_state=state_text,
                goal=goal,
                history=history_text,
                plan=self._format_plan(self._planned_actions),
                time_since_last_action=time.time() - start_ts,
                dedup_warning=self._build_dedup_warning(),
                target_app_context=(
                    f"{self._target_app_lock} — do not open_app/focus_app any other app unless the user explicitly named it in the goal"
                    if self._target_app_lock
                    else "any"
                ),
                max_iterations=limit,
            )
            filtered_prompt = self._filter_allowed_tools(system_prompt)

            parsed_action: Optional[Dict[str, Any]] = None
            brain_decision: Optional[Any] = None
            thought = ""
            raw_response = ""
            planned_action = self._next_planned_action(goal)
            if planned_action is not None:
                parsed_action = dict(planned_action)
                thought = "Following deduplicated planned step"
                raw_response = json.dumps(parsed_action, ensure_ascii=True)
                if self._emit:
                    self._emit("task_agent_plan_step_selected", {
                        "iteration": iteration,
                        "action": parsed_action.get("action", ""),
                        "remaining_plan_steps": len(self._planned_actions),
                    })
            else:
                # 3. Ask the brain for exactly one action from this observation.
                brain = getattr(self, "_brain", None)
                if brain is not None:
                    # Combine in-session user turns (for deictic resolution)
                    # with this loop's per-iteration action history.
                    combined_history = list(user_turn_history) + list(history)
                    brain_decision = brain.decide(BrainRequest(
                        text=goal,
                        source="task_agent",
                        observation={
                            "active_app": state.app_name,
                            "window_title": state.window_title,
                            "screen_text": state_text,
                        },
                        history=combined_history,
                        strict_privacy=getattr(getattr(brain, "_host", None), "_assistant_privacy_mode", "") == "strict",
                        mode="automation",
                    ))
                    raw_response = brain_decision.raw_output or json.dumps(brain_decision.as_dict(), ensure_ascii=True)
                    if brain_decision.status == "action" and brain_decision.action is not None:
                        parsed_action = dict(brain_decision.action)
                        thought = f"Brain selected one next action ({brain_decision.tier})"
                    elif brain_decision.status == "clarify":
                        parsed_action = {"action": "stuck", "reason": brain_decision.answer or "Brain requires clarification."}
                        thought = "Brain requested clarification"
                    else:
                        # Surface the real reason so the user can act on it,
                        # not a canned internal-failure string. The status
                        # itself is often the most actionable hint
                        # (e.g. "cloud_cooldown" -> retry shortly).
                        reason = self._humanize_brain_failure(brain_decision)
                        parsed_action = {"action": "stuck", "reason": reason}
                        thought = f"Brain decision status: {brain_decision.status}"
                    if self._emit:
                        self._emit("task_agent_brain_decision", {
                            "iteration": iteration,
                            "decision": brain_decision.as_dict(),
                        })
                else:
                    # Legacy fallback retained for callers that construct TaskAgent directly.
                    # attach the actual screenshot (not just the
                # pre-summarized ai_description text already folded into
                # state_text) so the decision call is genuinely multimodal
                # when vision is enabled and a screenshot was captured.
                    images = [state.screenshot_b64] if (self._vision_enabled and state.screenshot_b64) else None
                    try:
                        raw_response = self._llm(filtered_prompt, None, images=images)
                    except TypeError:
                        raw_response = self._llm(filtered_prompt, None)

                    # 4. Parse ReAct output → extract JSON action
                    thought, action_json_str = self._parse_thought_action(raw_response)

                    if self._emit:
                        self._emit("agent_react_thought", {
                            "iteration": iteration,
                            "thought": thought,
                            "raw": raw_response[:400],
                        })

                    # 5. Parse JSON action
                    try:
                        parsed_action = json.loads(action_json_str.strip()) if action_json_str.strip() else None
                    except Exception:
                        parsed_action = None

                    if not parsed_action:
                        # Try last JSON object in the raw response
                        json_matches = re.findall(r"\{[^{}]*\}", raw_response, re.DOTALL)
                        for candidate in reversed(json_matches):
                            try:
                                parsed_action = json.loads(candidate)
                                break
                            except Exception:
                                continue

            if not parsed_action:
                step = AgentStep(
                    iteration=iteration,
                    screen_state_summary=state_text[:300],
                    llm_response=raw_response,
                    parsed_action=None,
                    action_result="[No valid action parsed]",
                    success=False,
                    time=datetime.now().strftime("%H:%M:%S"),
                    duration_ms=(time.time() - iter_start) * 1000,
                )
                steps.append(step)
                history.append({"iteration": iteration, "thought": thought, "result": "[parse error]"})
                continue

            parsed_action = TaskAgent._normalize_action(dict(parsed_action))
            try:
                _validated = _pydantic_validate_action(parsed_action)
                if _validated is not None:
                    parsed_action = _validated
            except Exception:
                pass
            parsed_action = self._clamp_action_to_app_lock(parsed_action, goal)
            parsed_action = self._clamp_action_to_address_bar_goal(parsed_action, goal)
            if self._is_low_signal_click_target(parsed_action, state):
                reconsidered = self._request_reconsideration(
                    "The proposed click target is a generic placeholder and is not visible. Pick a concrete, visible target.",
                    goal,
                    history_text,
                    state_text,
                )
                if reconsidered is not None:
                    parsed_action = self._clamp_action_to_app_lock(reconsidered, goal)
            if not self._is_action_semantically_relevant(goal, parsed_action):
                reconsidered = self._request_reconsideration(
                    "The proposed action is not semantically aligned with the task goal. Choose a next action that directly advances the requested task.",
                    goal,
                    history_text,
                    state_text,
                )
                if reconsidered is not None and self._is_action_semantically_relevant(goal, reconsidered):
                    parsed_action = self._clamp_action_to_app_lock(reconsidered, goal)
                else:
                    goal_stem = self._goal_stem_for_lock(goal).lower()
                    wants_open_app = any(
                        k in goal_stem
                        for k in ("open ", "launch ", "start ", "locate ", "find ", "switch to ")
                    )
                    current_app = (state.app_name or "").strip()
                    if any(
                        k in goal_stem
                        for k in ("address bar", "search bar", "url bar", "location bar")
                    ):
                        # Deterministic recovery for browser-navigation goals:
                        # works on Safari and Chrome alike since it's a real OS
                        # keyboard shortcut on the visible window, not a
                        # browser.* (Playwright/Chrome-only, separate hidden
                        # browser) action.
                        parsed_action = {"action": "press_hotkey", "keys": ["command", "l"]}
                    elif (
                        wants_open_app
                        and self._target_app_lock
                        and current_app
                        and not self._app_names_equivalent(current_app, self._target_app_lock)
                    ):
                        parsed_action = {"action": "open_app", "application": self._target_app_lock}
                    elif (
                        wants_open_app
                        and self._target_app_lock
                        and current_app
                        and self._app_names_equivalent(current_app, self._target_app_lock)
                    ):
                        q = ""
                        if any(k in goal_stem for k in ("new project", "create project", "start new project")):
                            q = "open folder"
                        elif "new window" in goal_stem:
                            q = "new window"
                        elif any(k in goal_stem for k in ("settings", "preferences")):
                            q = "settings"
                        if q:
                            parsed_action = {"action": "ui.search_command", "query": q, "application": self._target_app_lock}
                        else:
                            parsed_action = {"action": "wait", "seconds": 0.8, "reason": "recover from off-goal action"}
                    else:
                        parsed_action = {"action": "wait", "seconds": 0.8, "reason": "recover from off-goal action"}

            # 6. Check terminal states
            action_name = str(parsed_action.get("action", "")).strip().lower()
            # Stuck detection: wait/wait_for_* are exempt from the general
            # repeat-protection system (legitimately repeatable while
            # something loads), so nothing was ever stopping a weaker model
            # from calling wait_for_change forever against an unchanging
            # screen. If the screen genuinely hasn't changed for 3
            # consecutive iterations AND the model is still choosing another
            # non-productive wait-type action (not trying anything actually
            # different), redirect into the existing clean "stuck"
            # termination below rather than let it spin until the outer
            # iteration/timeout limit.
            if self._is_stuck() and action_name in (
                "wait", "wait_for_change", "wait_for_app", "wait_for_text", "screenshot",
            ):
                parsed_action = {
                    "action": "stuck",
                    "reason": "Screen has not changed for 3 consecutive iterations despite waiting; unable to make further progress this way.",
                }
                action_name = "stuck"
            if action_name == "done":
                summary = str(parsed_action.get("summary", "Task completed"))
                if self._emit:
                    self._emit("task_agent_done", {"goal": goal, "summary": summary, "success": True, "iteration": iteration})
                return AgentResult(
                    success=True,
                    summary=summary,
                    steps=steps,
                    total_iterations=iteration,
                    total_duration_ms=(time.time() - start_ts) * 1000,
                    goal=goal,
                )
            if action_name == "stuck":
                reason = str(parsed_action.get("reason", "Unknown reason"))
                if self._emit:
                    self._emit("task_agent_stuck", {"goal": goal, "reason": reason, "iteration": iteration})
                return AgentResult(
                    success=False,
                    summary=f"Stuck: {reason}",
                    steps=steps,
                    total_iterations=iteration,
                    total_duration_ms=(time.time() - start_ts) * 1000,
                    goal=goal,
                )
            if brain_decision is not None and brain_decision.requires_approval:
                reason = f"Approval required before executing {action_name}."
                if self._emit:
                    self._emit("task_agent_approval_required", {
                        "goal": goal,
                        "iteration": iteration,
                        "action": parsed_action,
                        "decision": brain_decision.as_dict(),
                    })
                return AgentResult(
                    success=False,
                    summary=reason,
                    steps=steps,
                    total_iterations=iteration,
                    total_duration_ms=(time.time() - start_ts) * 1000,
                    goal=goal,
                )

            non_interactive_actions = {
                "wait",
                "screenshot",
                "wait_for_text",
                "wait_for_app",
                "wait_for_change",
                "assert_text",
                "assert_app",
                "is_app_open",
            }
            if action_name in non_interactive_actions:
                self._consecutive_non_interactive = getattr(self, "_consecutive_non_interactive", 0) + 1
            else:
                self._consecutive_non_interactive = 0
            if (
                self._consecutive_non_interactive >= 2
                and self._target_app_lock
                and action_name in ("wait", "screenshot")
            ):
                goal_stem = self._goal_stem_for_lock(goal).lower()
                query = ""
                if any(k in goal_stem for k in ("new project", "create project", "start new project")):
                    query = "new project"
                elif "new window" in goal_stem:
                    query = "new window"
                elif any(k in goal_stem for k in ("open folder", "folder", "workspace")):
                    query = "open folder"
                elif any(k in goal_stem for k in ("settings", "preferences", "options")):
                    query = "settings"
                if query:
                    parsed_action = {
                        "action": "ui.search_command",
                        "query": query,
                        "application": self._target_app_lock,
                    }
                    action_name = "ui.search_command"
                    self._consecutive_non_interactive = 0

            # 6.4 Deterministic targeting and state verification before action.
            try:
                parsed_action = self._apply_deterministic_targeting(parsed_action, state)
            except Exception:
                pass
            # If this exact click target was already located here before,
            # skip the OCR/vision lookup and go straight to the cached
            # coordinates -- deterministic targeting above already cleaned
            # up the target text, so the cache key it produces matches.
            try:
                parsed_action = self._apply_cached_click_override(parsed_action, state)
                action_name = str(parsed_action.get("action", "")).strip().lower()
            except Exception:
                pass
            try:
                state_ok, corrective_action, verify_reason = self._state_verification_before_action(parsed_action, state, goal)
            except Exception:
                state_ok, corrective_action, verify_reason = True, None, "verification_error_ignored"
            if not state_ok and corrective_action:
                parsed_action = corrective_action
                action_name = str(parsed_action.get("action", "")).strip().lower()
                if self._emit:
                    self._emit("task_agent_state_verification", {
                        "iteration": iteration,
                        "reason": verify_reason,
                        "corrective_action": parsed_action,
                    })
            completed_key = self._action_key(parsed_action)
            if completed_key and completed_key in self._completed_actions:
                original_action = dict(parsed_action)
                planned_escape = self._next_progress_action_from_plan(parsed_action)
                if planned_escape is not None:
                    parsed_action = planned_escape
                    action_name = str(parsed_action.get("action", "")).strip().lower()
                    if self._emit:
                        self._emit("task_agent_loop_guard", {
                            "iteration": iteration,
                            "reason": "repeated_completed_action_use_planned_step",
                            "original_action": original_action,
                            "rewritten_action": parsed_action,
                            "completed_key": completed_key,
                        })
                else:
                    reconsidered = self._request_reconsideration(
                        "This app-control action already succeeded. Do not repeat it. Choose a concrete next step that advances the goal.",
                        goal,
                        history_text,
                        state_text,
                    )
                    if reconsidered is not None and not self._actions_equivalent(reconsidered, original_action):
                        parsed_action = self._clamp_action_to_app_lock(reconsidered, goal)
                        action_name = str(parsed_action.get("action", "")).strip().lower()
                        if self._emit:
                            self._emit("task_agent_loop_guard", {
                                "iteration": iteration,
                                "reason": "repeated_completed_action_reconsidered",
                                "original_action": original_action,
                                "rewritten_action": parsed_action,
                                "completed_key": completed_key,
                            })
                    else:
                        # Unconditional fallback, symmetric with the
                        # repeated-failed-action handling below: whatever
                        # _coerce_completed_repeat_action returns (or a
                        # generic wait if it has no specific rewrite for this
                        # action type), the point is the loop must NEVER
                        # silently fall through and re-run the exact action
                        # that already succeeded. This applies uniformly to
                        # every action type instead of a curated name list --
                        # closes the same class of bug (observed live for
                        # safari.open_url and, separately, skill.research_web
                        # both repeating past their first success) in one
                        # place rather than one action name at a time.
                        rewritten = self._coerce_completed_repeat_action(parsed_action, state)
                        parsed_action = rewritten or {
                            "action": "wait",
                            "seconds": 0.5,
                            "reason": "avoid repeating completed action",
                        }
                        action_name = str(parsed_action.get("action", "")).strip().lower()
                        if self._emit:
                            self._emit("task_agent_loop_guard", {
                                "iteration": iteration,
                                "reason": "repeated_completed_action" if rewritten is not None else "repeated_completed_action_fallback_wait",
                                "original_action": original_action,
                                "rewritten_action": parsed_action,
                                "completed_key": completed_key,
                            })
            action_name = str(parsed_action.get("action", "")).strip().lower()
            failed_key = self._action_key(parsed_action)
            if failed_key and failed_key in self._failed_action_keys:
                original_failed_action = dict(parsed_action)
                reconsidered = self._request_reconsideration(
                    "This exact action failed earlier. Do not repeat it. Choose a different next step.",
                    goal,
                    history_text,
                    state_text,
                )
                if reconsidered is not None and self._action_key(reconsidered) != failed_key:
                    parsed_action = self._clamp_action_to_app_lock(reconsidered, goal)
                    action_name = str(parsed_action.get("action", "")).strip().lower()
                    if self._emit:
                        self._emit("task_agent_loop_guard", {
                            "iteration": iteration,
                            "reason": "repeated_failed_action_reconsidered",
                            "original_action": original_failed_action,
                            "rewritten_action": parsed_action,
                            "failed_key": failed_key,
                        })
                else:
                    fallback_action = self._fallback_action_for_failure(parsed_action, state)
                    parsed_action = fallback_action or {"action": "wait", "seconds": 0.6, "reason": "avoid repeating failed action"}
                    action_name = str(parsed_action.get("action", "")).strip().lower()
                    if self._emit:
                        self._emit("task_agent_loop_guard", {
                            "iteration": iteration,
                            "reason": "repeated_failed_action_fallback",
                            "original_action": original_failed_action,
                            "rewritten_action": parsed_action,
                            "failed_key": failed_key,
                        })

            # --- 6.5 Deduplication / Loop protection ---
            params_for_key = {k: v for k, v in parsed_action.items() if k != "action"}
            action_key = f"{action_name}:{json.dumps(params_for_key, sort_keys=True)}"

            if action_key == self._last_action_key:
                self._consecutive_dupes += 1
            else:
                self._consecutive_dupes = 0
                self._last_action_key = action_key

            if self._consecutive_dupes >= 3:
                # LLM is stuck in a loop repeating the same action
                reason = f"Agent stuck in loop repeating '{action_name}'"
                if self._emit:
                    self._emit("task_agent_stuck", {"goal": goal, "reason": reason, "iteration": iteration})
                return AgentResult(
                    success=False,
                    summary=f"Stuck: {reason}",
                    steps=steps,
                    total_iterations=iteration,
                    total_duration_ms=(time.time() - start_ts) * 1000,
                    goal=goal,
                )

            if self._emit:
                # Emitted here (right before execution), not at proposal time --
                # this must reflect the FINAL action after every guard above
                # (state verification, completed/failed-repeat rewriting,
                # consecutive-dupe check) has had a chance to rewrite it.
                # Logging the pre-guard proposal instead (the previous
                # behavior) made every past diagnosis of a repeated-action
                # bug ambiguous: the activity log could show the same action
                # N times in a row with no way to tell whether it genuinely
                # re-executed or was silently redirected to a no-op each time.
                params = {k: v for k, v in parsed_action.items() if k != "action"}
                self._emit("task_agent_step", {"goal": goal, "iteration": iteration, "action": action_name, "params": params})

            # 7. Execute action with bounded retry/fallback
            action_attempts = 0
            max_action_attempts = self._max_attempts_for_action(parsed_action)
            try:
                while action_attempts < max_action_attempts:
                    action_attempts += 1
                    # A. Try specialized app drivers first (Phase 2 Drivers)
                    target_app = self._target_app_lock or ""
                    if self._driver_router.supports(parsed_action, goal, target_app):
                        result_str = self._driver_router.execute(parsed_action, goal, target_app)
                        success = self._is_success(result_str)
                    else:
                        # B. Try translating to dispatcher command (Phase 1 Actions)
                        dispatcher_cmd = self._translate_to_dispatcher_command(parsed_action)
                        if dispatcher_cmd:
                            result_str = self._execute(dispatcher_cmd)
                            success = self._is_success(result_str)
                        else:
                            # C. Fallback to internal agent action (waits, screenshots, etc)
                            result_str = self._handle_agent_action(parsed_action)
                            # Internal actions are successful only if their result is semantically successful.
                            success = self._is_success(result_str) and ("Unknown agent action" not in result_str)
                    if success:
                        break
                    if action_attempts < max_action_attempts:
                        wait_res = self._handle_agent_action({"action": "wait", "seconds": 0.8, "reason": "retrying failed action"})
                        if self._emit:
                            self._emit("task_agent_action_retry", {
                                "iteration": iteration,
                                "attempt": action_attempts + 1,
                                "previous_result": result_str[:220],
                                "wait_result": wait_res,
                            })

                # Self-healing fallback if action still failed
                if not success and self._is_retryable_action(parsed_action):
                    healed, heal_msg = self._attempt_self_healing(parsed_action, result_str)
                    if healed:
                        result_str = heal_msg
                        success = True
                    else:
                        fallback_action = self._fallback_action_for_failure(parsed_action, state)
                        if fallback_action:
                            try:
                                fb_cmd = self._translate_to_dispatcher_command(fallback_action)
                                if fb_cmd:
                                    fb_result = self._execute(fb_cmd)
                                else:
                                    fb_result = self._handle_agent_action(fallback_action)
                                if self._emit:
                                    self._emit("task_agent_fallback_action", {
                                        "iteration": iteration,
                                        "failed_action": parsed_action,
                                        "fallback_action": fallback_action,
                                        "fallback_result": str(fb_result)[:240],
                                    })
                            except Exception:
                                pass

            except Exception as exc:
                result_str = f"[Action error: {exc}]"
                success = False

            if success:
                self._consecutive_failures = 0
                self._consume_planned_action_if_matched(parsed_action)
                try:
                    self._update_ui_cache_from_state(parsed_action, state)
                except Exception:
                    pass
            else:
                self._consecutive_failures += 1
            self._record_action_outcome(parsed_action, success, result_str)

            # Post-action state, captured ahead of AgentStep construction
            # (moved up from just before the goal-completion check below,
            # which still reuses this same capture) so confidence scoring
            # -- which needs both pre- and post-action state -- can run
            # before the step is built and emitted.
            post_state: Optional[ScreenState] = None
            try:
                post_state = self._screen_capture.capture_lightweight()
            except Exception:
                post_state = None

            confidence = 0.0
            if post_state is not None:
                try:
                    change_delta = self._screen_change_confidence(state, post_state)
                    confidence = self._compute_action_confidence(
                        state, post_state, parsed_action, result_str, change_delta
                    )
                except Exception:
                    confidence = 0.0

            # A "successful" action (no error string) can still be an
            # unverified no-op -- e.g. a click that didn't land on anything,
            # where the screen barely changed. Track this distinctly from
            # _consecutive_failures (which only counts explicit errors) so
            # the LLM gets an explicit nudge before it silently repeats a
            # shaky action for several iterations.
            unverified = success and confidence < LOW_CONFIDENCE_THRESHOLD
            if unverified:
                self._consecutive_low_confidence += 1
            else:
                self._consecutive_low_confidence = 0

            step = AgentStep(
                iteration=iteration,
                screen_state_summary=state_text[:300],
                llm_response=raw_response,
                parsed_action=parsed_action,
                action_result=result_str,
                success=success,
                time=datetime.now().strftime("%H:%M:%S"),
                duration_ms=(time.time() - iter_start) * 1000,
                timeline={"thought": thought},
                confidence=confidence,
            )
            steps.append(step)
            history.append({
                "iteration": iteration,
                "thought": thought,
                "action": parsed_action,
                "result": result_str,
                "success": success,
                "confidence": confidence,
                "unverified": unverified,
            })

            if self._emit:
                self._emit("agent_react_step", {
                    "iteration": iteration,
                    "action": action_name,
                    "result": result_str,
                    "success": success,
                    "confidence": confidence,
                })

            # Goal-completion check after each step.
            goal_done, done_reason = self._goal_completed(goal, post_state)
            if goal_done:
                summary = f"Goal completed ({done_reason})"
                if self._emit:
                    self._emit("task_agent_done", {"goal": goal, "summary": summary, "success": True, "iteration": iteration})
                result_obj = AgentResult(
                    success=True,
                    summary=summary,
                    steps=steps,
                    total_iterations=iteration,
                    total_duration_ms=(time.time() - start_ts) * 1000,
                    goal=goal,
                    learned_procedure=self._extract_procedure(steps),
                )
                self._store_procedure(goal, result_obj)
                self._record_episode(goal, result_obj)
                return result_obj

            # Heuristic completion for "click first search result" goals when the
            # click action reports a visible page change but URL/title probes are noisy.
            goal_stem = self._goal_stem_for_lock(goal).lower()
            needs_first_result_click = (
                "first" in goal_stem
                and any(ph in goal_stem for ph in ("click", "search item", "search result", "first result", "first link", "first item"))
            )
            result_l = str(result_str or "").lower()
            if (
                success
                and needs_first_result_click
                and action_name in (
                    "click_icon",
                    "click_text",
                    "browser.click_selector",
                    "browser.click_first_href_containing",
                    "safari.click_first_href_containing",
                )
                and "changed=true" in result_l
            ):
                summary = "Goal completed (first_result_clicked_changed)"
                if self._emit:
                    self._emit("task_agent_done", {"goal": goal, "summary": summary, "success": True, "iteration": iteration})
                result_obj = AgentResult(
                    success=True,
                    summary=summary,
                    steps=steps,
                    total_iterations=iteration,
                    total_duration_ms=(time.time() - start_ts) * 1000,
                    goal=goal,
                    learned_procedure=self._extract_procedure(steps),
                )
                self._store_procedure(goal, result_obj)
                self._record_episode(goal, result_obj)
                return result_obj

            # Heuristic completion for "...tell me a summary / what it says"
            # goals: once skill.summarize succeeds with substantial output,
            # THAT is the deliverable -- don't rely on the model to notice on
            # its own and call done. Observed live: the model produced a
            # fully correct one-sentence summary via skill.summarize, then
            # spent 4 more iterations waiting/re-focusing instead of ever
            # calling done with it, and lost the whole answer to the
            # iteration cap. Same class of gap as the target-URL completion
            # check added earlier for navigation goals -- the loop had no
            # objective signal that the requested deliverable already
            # existed.
            wants_summary = any(
                ph in goal_stem
                for ph in (
                    "summar", "tell me what it says", "tell me about",
                    "what does it say", "describe what",
                )
            )
            if (
                success
                and wants_summary
                and action_name == "skill.summarize"
                and len(str(result_str or "").strip()) > 40
            ):
                summary = str(result_str).strip()
                if self._emit:
                    self._emit("task_agent_done", {"goal": goal, "summary": summary, "success": True, "iteration": iteration})
                result_obj = AgentResult(
                    success=True,
                    summary=summary,
                    steps=steps,
                    total_iterations=iteration,
                    total_duration_ms=(time.time() - start_ts) * 1000,
                    goal=goal,
                    learned_procedure=self._extract_procedure(steps),
                )
                self._store_procedure(goal, result_obj)
                self._record_episode(goal, result_obj)
                return result_obj

            # Clean exit when repeated failures indicate a loop.
            if self._consecutive_failures >= 4:
                reason = "Repeated action failures with no stable progress"
                if self._emit:
                    self._emit("task_agent_stuck", {"goal": goal, "reason": reason, "iteration": iteration})
                return AgentResult(
                    success=False,
                    summary=f"Stuck: {reason}",
                    steps=steps,
                    total_iterations=iteration,
                    total_duration_ms=(time.time() - start_ts) * 1000,
                    goal=goal,
                )

            time.sleep(self._step_delay)

        if self._emit:
            self._emit("task_agent_max_iterations", {"goal": goal, "reason": f"Reached iteration limit ({limit})"})
        return AgentResult(
            success=False,
            summary=f"Reached iteration limit ({limit}) without completing the goal",
            steps=steps,
            total_iterations=limit,
            total_duration_ms=(time.time() - start_ts) * 1000,
            goal=goal,
        )

    @staticmethod
    def _humanize_brain_failure(decision: Any) -> str:
        """Translate a non-action brain decision into a user-readable reason.

        The brain returns several non-action statuses (cloud_cooldown,
        cloud_unavailable, privacy_blocked, ignored, invalid, answer). Without
        translation the user sees the canned "Brain could not select an action"
        even when the real cause is something they could act on (e.g. wait and
        retry, switch privacy mode, give a clearer request).
        """
        status = str(getattr(decision, "status", "") or "")
        answer = str(getattr(decision, "answer", "") or "").strip()
        validation_errors = list(getattr(decision, "validation_errors", []) or [])
        first_error = str(validation_errors[0]).strip() if validation_errors else ""

        if status == "cloud_cooldown":
            return (
                "Cloud planner is temporarily rate-limited. "
                "Wait a few seconds and try again, or use a local model."
            )
        if status == "cloud_unavailable":
            return (
                "No cloud model is configured for planning. "
                "Check ASSISTANT_LLM_CLOUD and your API key."
            )
        if status == "privacy_blocked":
            return (
                "Strict privacy mode is enabled and this request needs cloud "
                "planning. Approve a one-time exception or switch to balanced."
            )
        if status == "ignored":
            reason = getattr(decision, "validation_errors", []) or ["request was filtered by the gate"]
            return f"Request was ignored ({reason[0] if reason else 'gate filtered it'})."
        if status == "answer":
            # The LLM chose to answer rather than act — surface its answer
            # instead of pretending an action is missing.
            return answer or "The planner answered instead of producing an action."
        if status == "invalid":
            detail = first_error or "the planner's response didn't match the expected schema"
            return f"Planner returned an invalid decision: {detail}"
        # Unknown status — be honest about it
        if answer:
            return f"Planner returned status={status!r}: {answer}"
        if first_error:
            return f"Planner returned status={status!r}: {first_error}"
        return f"Planner returned status={status!r} with no actionable reason."

    def _parse_thought_action(self, raw_text: str) -> tuple[str, str]:
        """
        Extract ``Thought:`` / ``Action:`` prefix lines from ReAct-formatted
        LLM output and return ``(thought, remainder)``.

        Some LLMs prepend reasoning text before the JSON action object::

            Thought: I need to click on the search bar.
            Action: I will use click_text.
            {"action": "click_text", "text": "Search"}

        This method strips those prefix lines so the remainder can be
        JSON-parsed cleanly.  If no ReAct prefix is found the entire text is
        returned as remainder with an empty thought string.

        Parameters
        ----------
        raw_text : str
            Raw LLM output.

        Returns
        -------
        (thought, action_json_str) : tuple[str, str]
        """
        if not raw_text:
            return "", ""

        thought_lines: List[str] = []
        remaining_lines: List[str] = []
        in_thought = True

        thought_re = re.compile(r"^(?:thought|observation|reasoning)\s*:", re.IGNORECASE)
        action_re = re.compile(r"^action\s*:", re.IGNORECASE)

        for line in raw_text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if in_thought:
                if thought_re.match(stripped):
                    # Strip the "Thought:" label and keep the content
                    content = re.sub(r"^(?:thought|observation|reasoning)\s*:\s*", "", stripped, flags=re.IGNORECASE)
                    thought_lines.append(content)
                    continue
                if action_re.match(stripped):
                    # Skip the "Action:" label line — it's descriptive, not JSON
                    in_thought = False
                    continue
                # If the line looks like JSON start, stop consuming thought
                if stripped.startswith("{") or stripped.startswith("["):
                    in_thought = False
                    remaining_lines.append(line)
                else:
                    # Could still be a thought if we haven't seen JSON yet
                    thought_lines.append(stripped)
            else:
                remaining_lines.append(line)

        thought = " ".join(thought_lines).strip()
        remainder = "\n".join(remaining_lines).strip() or raw_text.strip()
        return thought, remainder

    def _filter_allowed_tools(self, prompt_text: str) -> str:
        """
        Inject the ``ALLOWED_ACTIONS_SET`` constraint into a prompt string
        to reduce hallucinated action names from the LLM.

        If ``self._allowed_tools`` is set (passed by the caller), only those
        tools are exposed.  Otherwise the global ``ALLOWED_ACTIONS_SET`` is
        used.  The filter appends a compact one-line note after the prompt's
        ``AVAILABLE ACTIONS:`` header (if present) or at the very end.

        Parameters
        ----------
        prompt_text : str
            The system prompt to augment.

        Returns
        -------
        str
            Augmented prompt with the allowed-tools notice embedded.
        """
        tools: set[str] = self._allowed_tools if self._allowed_tools else ALLOWED_ACTIONS_SET
        sorted_tools = sorted(tools)
        filter_notice = (
            "\n\n[TOOL FILTER — STRICT]: You MUST only use action names from this"
            f" exact list: {json.dumps(sorted_tools)}. "
            "Any other action name will be rejected immediately.\n"
        )

        # Insert after "AVAILABLE ACTIONS:" header if present
        marker = "AVAILABLE ACTIONS:"
        if marker in prompt_text:
            idx = prompt_text.index(marker) + len(marker)
            return prompt_text[:idx] + filter_notice + prompt_text[idx:]

        return prompt_text + filter_notice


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
    
    # [PHASE 5] Document or concept-based operations should always be evaluated as complex
    format_verbs = ["convert", "export", "extract", "summarize", "pdf", "print", "document"]
    is_format_task = any(fv in lower for fv in format_verbs)
    if is_format_task:
        return True

    # Short commands are almost always simple, unless they explicitly require formatting
    word_count = len(lower.split())
    if word_count <= 4:
        return False

    # "open <app> and go to/navigate to/visit <URL>" is a single concrete
    # navigation action -- already one driver call (safari.open_url /
    # browser.open_url) -- even though it superficially matches the general
    # "open ... and ..." multi-step pattern below. Only exempt it when the
    # URL is the last thing in the sentence: if anything follows (click,
    # search, read, ...) it's a genuine multi-step task and falls through
    # to the patterns below as before. Confirmed live: without this,
    # "Open Safari and go to https://example.com." was routed through
    # decomposition into two separate full vision-enabled agent-loop calls
    # instead of the single fast action it actually is, burning most of a
    # request's time budget on LLM/vision overhead for nothing.
    single_nav_pattern = re.compile(
        r"^(?:open|launch|start)\s+[a-z0-9 ]+?\s+and\s+(?:go\s+to|navigate\s+to|visit)\s+"
        r"(?:https?://\S+|www\.\S+|[a-z0-9-]+\.[a-z]{2,}\S*)\s*[.!?]*\s*$"
    )
    if single_nav_pattern.match(lower):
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
    
    # Generation-only requests should NOT be considered complex automation tasks
    generation_keywords = ["essay", "report", "article", "thesis", "summary", "paper", "blog post"]
    if any(word in lower for word in generation_keywords) and "save" not in lower and "export" not in lower and "pdf" not in lower:
        # If it's just "write an essay" without "save as pdf", it's a chat task
        return False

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
