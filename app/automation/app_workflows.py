"""
App Workflow Library for Secretary AI

Pre-seeded knowledge base of common per-app workflows on macOS.
The task agent consults this library BEFORE calling any LLM, so it can
follow known-good step sequences for frequent tasks.

Each workflow is keyed by (app_name_lower, task_keyword) and contains
a list of action dicts that the TaskAgent can execute directly.

Usage:
    from app.automation.app_workflows import lookup_workflow, get_macos_knowledge

    steps = lookup_workflow("open vscode and create new project on desktop")
    if steps:
        # skip LLM planning, execute these steps directly
        ...
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# macOS keyboard shortcuts & conventions (injected into planner prompts)
# ---------------------------------------------------------------------------

MACOS_KNOWLEDGE = """
macOS KEYBOARD SHORTCUTS & CONVENTIONS:
- Cmd+Space: Open Spotlight search
- Cmd+Tab: Switch between applications
- Cmd+N: New window/document (most apps)
- Cmd+Shift+N: New window (VSCode, Chrome, Finder)
- Cmd+W: Close current tab/window
- Cmd+Q: Quit application
- Cmd+O: Open file/folder dialog
- Cmd+S: Save
- Cmd+Shift+S: Save As
- Cmd+C/V/X: Copy/Paste/Cut
- Cmd+Z: Undo
- Cmd+F: Find/Search within app
- Cmd+,: Open Preferences/Settings (most apps)
- Cmd+Shift+P: Command Palette (VSCode, Cursor, Sublime Text)
- Cmd+`: Switch between windows of same app

APP-SPECIFIC PATTERNS:
- Apps with Command Palette (VSCode, Cursor, Sublime, Atom): Use Cmd+Shift+P then type command name - this is the MOST RELIABLE way to execute app commands.
- In VSCode: Use "ui.search_command" action which opens the command palette. Prefer this over clicking menus.
- Finder: Use Cmd+Shift+G for "Go to Folder" dialog, Cmd+Shift+N for new folder.
- Terminal: Use Cmd+N for new window, Cmd+T for new tab.
- Safari/Chrome: Use Cmd+L to focus address bar, Cmd+T for new tab.
- System Preferences: Use Spotlight (Cmd+Space) then type the preference name.

IMPORTANT RULES FOR macOS AUTOMATION:
1. For apps with command palette, ALWAYS prefer "ui.search_command" or Cmd+Shift+P over clicking through menus.
2. After opening an app, ALWAYS wait for it to become active (wait_for_app) before sending keyboard shortcuts.
3. When creating files/folders, use Terminal commands (mkdir, touch) or Finder shortcuts rather than navigating menus.
4. Use press_hotkey with proper key names: "command", "shift", "option", "control", "return", "escape", "tab", "space", "delete".
"""

# ---------------------------------------------------------------------------
# Per-app workflow patterns
# ---------------------------------------------------------------------------

# Key: (normalised_app_name, task_pattern_regex)
# Value: list of action dicts
_APP_WORKFLOWS: Dict[str, List[Dict[str, Any]]] = {}


def _register(app: str, pattern: str, steps: List[Dict[str, Any]]) -> None:
    """Register a workflow for a given app and task pattern."""
    key = f"{app.lower().strip()}::{pattern}"
    _APP_WORKFLOWS[key] = steps


# ---- Visual Studio Code ----
# For project/folder creation: shell commands are far more reliable than GUI

_register("visual studio code", r"new\s+(project|folder|window).*?desktop", [
    {"action": "shell.run", "command": "mkdir -p ~/Desktop/{project_name}", "_note": "Create project folder on Desktop"},
    {"action": "shell.run", "command": "code -n ~/Desktop/{project_name}", "_note": "Open folder in a new VSCode window"},
    {"action": "wait", "seconds": 1, "reason": "allow VSCode window to open"},
    {"action": "focus_app", "application": "Visual Studio Code"},
    {"action": "wait_for_app", "app": "Visual Studio Code", "timeout": 8},
    {"action": "done", "summary": "Created project on Desktop and opened in VSCode"},
])

_register("visual studio code", r"new\s+(project|folder|window).*?documents", [
    {"action": "shell.run", "command": "mkdir -p ~/Documents/{project_name}", "_note": "Create project folder in Documents"},
    {"action": "shell.run", "command": "code -n ~/Documents/{project_name}", "_note": "Open folder in a new VSCode window"},
    {"action": "wait", "seconds": 1, "reason": "allow VSCode window to open"},
    {"action": "focus_app", "application": "Visual Studio Code"},
    {"action": "wait_for_app", "app": "Visual Studio Code", "timeout": 8},
    {"action": "done", "summary": "Created project in Documents and opened in VSCode"},
])

_register("visual studio code", r"new\s+(project|folder|window)", [
    {"action": "shell.run", "command": "mkdir -p ~/Desktop/{project_name}", "_note": "Create project folder (default: Desktop)"},
    {"action": "shell.run", "command": "code -n ~/Desktop/{project_name}", "_note": "Open folder in a new VSCode window"},
    {"action": "wait", "seconds": 1, "reason": "allow VSCode window to open"},
    {"action": "focus_app", "application": "Visual Studio Code"},
    {"action": "wait_for_app", "app": "Visual Studio Code", "timeout": 8},
    {"action": "done", "summary": "Created project and opened in VSCode"},
])

_register("visual studio code", r"open\s+(file|folder|project)", [
    {"action": "shell.run", "command": "code {path}", "_note": "Open path directly in VSCode via CLI"},
    {"action": "wait_for_app", "app": "Visual Studio Code", "timeout": 5},
])

_register("visual studio code", r"(command\s*palette|search\s*command)", [
    {"action": "focus_app", "application": "Visual Studio Code"},
    {"action": "press_hotkey", "keys": ["command", "shift", "p"]},
])

_register("visual studio code", r"(new\s*file|create\s*file)", [
    {"action": "focus_app", "application": "Visual Studio Code"},
    {"action": "ui.search_command", "query": "New File"},
])

_register("visual studio code", r"(terminal|open\s*terminal)", [
    {"action": "focus_app", "application": "Visual Studio Code"},
    {"action": "press_hotkey", "keys": ["control", "`"], "_note": "Toggle integrated terminal"},
])

_register("visual studio code", r"(install\s*extension|extension)", [
    {"action": "focus_app", "application": "Visual Studio Code"},
    {"action": "press_hotkey", "keys": ["command", "shift", "x"], "_note": "Open Extensions sidebar"},
    {"action": "wait", "seconds": 1, "reason": "Wait for extensions panel"},
])

_register("visual studio code", r"(settings|preferences)", [
    {"action": "focus_app", "application": "Visual Studio Code"},
    {"action": "press_hotkey", "keys": ["command", ","]},
])

# ---- Finder ----
# Use shell commands for folder operations, then open in Finder

_register("finder", r"(new\s*folder|create\s*folder|mkdir)", [
    {"action": "shell.run", "command": "mkdir -p {path}", "_note": "Create folder via shell"},
    {"action": "shell.run", "command": "open {path}", "_note": "Open in Finder"},
])

_register("finder", r"(go\s*to|navigate|open)\s*(folder|path|directory)", [
    {"action": "shell.run", "command": "open {path}", "_note": "Open path in Finder"},
])

_register("finder", r"desktop", [
    {"action": "shell.run", "command": "open ~/Desktop"},
])

_register("finder", r"downloads", [
    {"action": "shell.run", "command": "open ~/Downloads"},
])

# ---- Safari ----

_register("safari", r"(new\s*tab|open\s*tab)", [
    {"action": "focus_app", "application": "Safari"},
    {"action": "press_hotkey", "keys": ["command", "t"]},
])

_register("safari", r"(search|navigate|go\s*to|open\s*url|address)", [
    {"action": "focus_app", "application": "Safari"},
    {"action": "press_hotkey", "keys": ["command", "l"], "_note": "Focus address bar"},
])

_register("safari", r"(private|incognito)", [
    {"action": "focus_app", "application": "Safari"},
    {"action": "press_hotkey", "keys": ["command", "shift", "n"], "_note": "New private window"},
])

# ---- Google Chrome ----

_register("google chrome", r"(new\s*tab|open\s*tab)", [
    {"action": "focus_app", "application": "Google Chrome"},
    {"action": "press_hotkey", "keys": ["command", "t"]},
])

_register("google chrome", r"(search|navigate|go\s*to|open\s*url|address)", [
    {"action": "focus_app", "application": "Google Chrome"},
    {"action": "press_hotkey", "keys": ["command", "l"]},
])

_register("google chrome", r"(incognito|private)", [
    {"action": "focus_app", "application": "Google Chrome"},
    {"action": "press_hotkey", "keys": ["command", "shift", "n"]},
])

# ---- Terminal ----

_register("terminal", r"(new\s*(window|tab)|open)", [
    {"action": "open_app", "application": "Terminal"},
    {"action": "wait_for_app", "app": "Terminal", "timeout": 3},
])

_register("terminal", r"(run|execute|command)", [
    {"action": "focus_app", "application": "Terminal"},
    {"action": "wait_for_app", "app": "Terminal", "timeout": 3},
])

# ---- Notes ----

_register("notes", r"(new\s*note|create\s*note)", [
    {"action": "open_app", "application": "Notes"},
    {"action": "wait_for_app", "app": "Notes", "timeout": 3},
    {"action": "press_hotkey", "keys": ["command", "n"], "_note": "New note"},
])

# ---- TextEdit ----

_register("textedit", r"(new|create|open)", [
    {"action": "open_app", "application": "TextEdit"},
    {"action": "wait_for_app", "app": "TextEdit", "timeout": 3},
    {"action": "press_hotkey", "keys": ["command", "n"]},
])

# ---- Spotify ----

_register("spotify", r"(play|music|song|playlist|album)", [
    {"action": "open_app", "application": "Spotify"},
    {"action": "wait_for_app", "app": "Spotify", "timeout": 5},
    {"action": "press_hotkey", "keys": ["command", "k"], "_note": "Open Spotify search"},
    {"action": "wait", "seconds": 0.5, "reason": "Wait for search field"},
])

# ---- Slack ----

_register("slack", r"(message|send|chat|channel)", [
    {"action": "open_app", "application": "Slack"},
    {"action": "wait_for_app", "app": "Slack", "timeout": 5},
    {"action": "press_hotkey", "keys": ["command", "k"], "_note": "Quick switcher"},
    {"action": "wait", "seconds": 0.5, "reason": "Wait for quick switcher"},
])

# ---- System Preferences / Settings ----

_register("system preferences", r"(open|settings|wifi|bluetooth|display|sound|network)", [
    {"action": "open_app", "application": "System Preferences"},
    {"action": "wait_for_app", "app": "System Preferences", "timeout": 5},
])

_register("system settings", r"(open|settings|wifi|bluetooth|display|sound|network)", [
    {"action": "open_app", "application": "System Settings"},
    {"action": "wait_for_app", "app": "System Settings", "timeout": 5},
])

# ---- Messages ----

_register("messages", r"(send|new|compose|message|text)", [
    {"action": "open_app", "application": "Messages"},
    {"action": "wait_for_app", "app": "Messages", "timeout": 3},
    {"action": "press_hotkey", "keys": ["command", "n"], "_note": "New message"},
])

# ---- Mail ----

_register("mail", r"(compose|new|send|write|email)", [
    {"action": "open_app", "application": "Mail"},
    {"action": "wait_for_app", "app": "Mail", "timeout": 5},
    {"action": "press_hotkey", "keys": ["command", "n"], "_note": "New message"},
])

# ---- Calendar ----

_register("calendar", r"(new\s*event|create\s*event|add\s*event|schedule)", [
    {"action": "open_app", "application": "Calendar"},
    {"action": "wait_for_app", "app": "Calendar", "timeout": 3},
    {"action": "press_hotkey", "keys": ["command", "n"], "_note": "New event"},
])

# ---- Preview ----

_register("preview", r"(open|view|image|pdf)", [
    {"action": "open_app", "application": "Preview"},
    {"action": "wait_for_app", "app": "Preview", "timeout": 3},
])

# ---- Xcode ----

_register("xcode", r"(new\s*project|create\s*project)", [
    {"action": "open_app", "application": "Xcode"},
    {"action": "wait_for_app", "app": "Xcode", "timeout": 8},
    {"action": "press_hotkey", "keys": ["command", "shift", "n"], "_note": "New project"},
    {"action": "wait", "seconds": 2, "reason": "Wait for project template chooser"},
])

_register("xcode", r"(new\s*file|create\s*file|add\s*file)", [
    {"action": "focus_app", "application": "Xcode"},
    {"action": "press_hotkey", "keys": ["command", "n"]},
])


# ---------------------------------------------------------------------------
# App name aliases
# ---------------------------------------------------------------------------

_APP_ALIASES: Dict[str, str] = {
    "vscode": "visual studio code",
    "vs code": "visual studio code",
    "code": "visual studio code",
    "chrome": "google chrome",
    "iterm": "iterm2",
    "iterm 2": "iterm2",
    "system prefs": "system preferences",
    "sys prefs": "system preferences",
    "sys settings": "system settings",
    "imessage": "messages",
    "imessages": "messages",
    "apple mail": "mail",
    "apple notes": "notes",
    "apple calendar": "calendar",
}


def _resolve_app_alias(name: str) -> str:
    """Resolve common app name aliases to canonical names."""
    lowered = name.lower().strip()
    return _APP_ALIASES.get(lowered, lowered)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def _extract_project_name(goal: str) -> str:
    """Extract a project/folder name from the goal text."""
    goal_lower = goal.lower().strip()
    # Patterns like "called homeproject", "named myapp", "project homeproject"
    patterns = [
        r'called\s+["\']?(\w[\w\-\.]*)["\']?',
        r'named\s+["\']?(\w[\w\-\.]*)["\']?',
        r'project\s+["\']?(\w[\w\-\.]*)["\']?',
        r'folder\s+["\']?(\w[\w\-\.]*)["\']?',
    ]
    for pat in patterns:
        m = re.search(pat, goal_lower)
        if m:
            name = m.group(1).strip()
            # Filter out common non-name words
            if name not in ("in", "on", "at", "the", "a", "an", "to", "new", "my",
                           "desktop", "documents", "downloads", "home", "called",
                           "named", "and", "then", "open", "create", "start"):
                return name
    return "myproject"


def _extract_path(goal: str) -> str:
    """Extract a file/folder path from the goal text."""
    # Look for explicit paths
    m = re.search(r'(~/[\w/\-\.]+|/[\w/\-\.]+)', goal)
    if m:
        return m.group(1)
    # Default to Desktop
    if "documents" in goal.lower():
        return "~/Documents"
    if "downloads" in goal.lower():
        return "~/Downloads"
    return "~/Desktop"


def _fill_placeholders(steps: List[Dict[str, Any]], goal: str) -> List[Dict[str, Any]]:
    """Replace {project_name} and {path} placeholders in workflow steps."""
    project_name = _extract_project_name(goal)
    path = _extract_path(goal)

    filled: List[Dict[str, Any]] = []
    for step in steps:
        new_step = dict(step)
        for k, v in new_step.items():
            if isinstance(v, str):
                new_step[k] = v.replace("{project_name}", project_name).replace("{path}", path)
        filled.append(new_step)
    return filled


def lookup_workflow(goal: str) -> Optional[List[Dict[str, Any]]]:
    """
    Look up a pre-seeded workflow for the given goal text.

    Returns a list of action dicts if a matching workflow is found,
    or None if no match. Placeholders like {project_name} are filled
    from the goal text.
    """
    goal_lower = goal.lower().strip()
    if not goal_lower:
        return None

    best_match: Optional[List[Dict[str, Any]]] = None
    best_score: int = 0  # number of pattern chars matched

    for key, steps in _APP_WORKFLOWS.items():
        app_name, pattern = key.split("::", 1)

        # Check if the app is mentioned in the goal (including aliases)
        app_found = False
        for alias, canonical in _APP_ALIASES.items():
            if canonical == app_name and alias in goal_lower:
                app_found = True
                break
        if not app_found and app_name in goal_lower:
            app_found = True

        if not app_found:
            continue

        # Check if the task pattern matches
        try:
            m = re.search(pattern, goal_lower)
        except re.error:
            continue

        if m:
            score = len(m.group(0))
            if score > best_score:
                best_score = score
                best_match = steps

    if best_match:
        # Deep copy and fill placeholders from goal text
        return _fill_placeholders([dict(step) for step in best_match], goal)
    return None


def get_app_hints(app_name: str) -> str:
    """
    Get app-specific hints/knowledge for the planner prompt.
    Returns a string of hints for the given app, or empty string.
    """
    canonical = _resolve_app_alias(app_name)

    hints: Dict[str, str] = {
        "visual studio code": (
            "VSCode Hints:\n"
            "- BEST: Use shell.run to create folders and open in VSCode: shell.run 'mkdir -p ~/Desktop/proj' then shell.run 'code -n ~/Desktop/proj'\n"
            "- Use 'code -n <path>' when the user asked for a new VSCode window\n"
            "- The 'code' CLI command opens any folder directly in VSCode — no GUI navigation needed\n"
            "- Use Cmd+Shift+P to open Command Palette for in-app commands\n"
            "- Use 'ui.search_command' action for command palette operations\n"
            "- Ctrl+`: Toggle integrated terminal\n"
            "- Cmd+Shift+X: Extensions sidebar\n"
            "- To create a new project: shell.run 'mkdir -p ~/Desktop/myproject' then shell.run 'code -n ~/Desktop/myproject'"
        ),
        "google chrome": (
            "Chrome Hints:\n"
            "- Cmd+L: Focus address bar\n"
            "- Cmd+T: New tab\n"
            "- Cmd+Shift+N: Incognito window\n"
            "- Cmd+Shift+J: Downloads\n"
            "- For navigation: focus address bar first, then type URL, then press Return"
        ),
        "safari": (
            "Safari Hints:\n"
            "- Cmd+L: Focus address bar\n"
            "- Cmd+T: New tab\n"
            "- Cmd+Shift+N: Private window\n"
            "- For navigation: focus address bar first, then type URL, then press Return"
        ),
        "finder": (
            "Finder Hints:\n"
            "- Cmd+Shift+G: Go to Folder dialog (type a path)\n"
            "- Cmd+Shift+N: New folder\n"
            "- Cmd+Shift+D: Go to Desktop\n"
            "- Cmd+Shift+H: Go to Home\n"
            "- Option+Cmd+L: Go to Downloads\n"
            "- Enter: Rename selected item\n"
            "- Space: Quick Look preview"
        ),
        "terminal": (
            "Terminal Hints:\n"
            "- Commands are typed directly and executed with Return\n"
            "- Use 'mkdir' to create directories, 'cd' to navigate\n"
            "- Cmd+N: New window, Cmd+T: New tab"
        ),
        "spotify": (
            "Spotify Hints:\n"
            "- Cmd+K or Cmd+L: Open search\n"
            "- Space: Play/Pause\n"
            "- After searching, press Return to see results, then click the result to play"
        ),
        "slack": (
            "Slack Hints:\n"
            "- Cmd+K: Quick channel/DM switcher\n"
            "- Cmd+N: New message\n"
            "- Type channel name in quick switcher, press Return to switch"
        ),
        "xcode": (
            "Xcode Hints:\n"
            "- Cmd+Shift+N: New project wizard\n"
            "- Cmd+N: New file\n"
            "- Cmd+R: Run\n"
            "- Cmd+B: Build"
        ),
    }

    return hints.get(canonical, "")


def get_macos_knowledge() -> str:
    """Return the macOS knowledge block for injection into planner prompts."""
    return MACOS_KNOWLEDGE


def get_all_app_hints_for_goal(goal: str) -> str:
    """Extract app names from goal and return combined hints."""
    goal_lower = goal.lower()
    all_hints: List[str] = []

    # Check all known apps and aliases
    checked: set = set()
    for alias, canonical in _APP_ALIASES.items():
        if alias in goal_lower and canonical not in checked:
            hint = get_app_hints(canonical)
            if hint:
                all_hints.append(hint)
            checked.add(canonical)

    # Also check canonical names directly
    for key in _APP_WORKFLOWS:
        app_name = key.split("::", 1)[0]
        if app_name in goal_lower and app_name not in checked:
            hint = get_app_hints(app_name)
            if hint:
                all_hints.append(hint)
            checked.add(app_name)

    return "\n\n".join(all_hints)
