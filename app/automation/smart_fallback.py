"""
Intelligent LLM-First Fallback System for automation commands.

When primary automation methods fail, this system uses LLM intelligence to:
1. Analyze what went wrong and understand the intent
2. Plan the optimal recovery strategy using available capabilities
3. Generate specific commands (AppleScript, shortcuts, vision prompts)
4. Execute the plan with smart fallbacks

The LLM acts as the PRIMARY intelligence layer, not a last resort.
"""
from __future__ import annotations

import platform
import subprocess
import time
import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum

from app.automation.safety import is_dangerous_text


class FallbackStrategy(Enum):
    """Available fallback strategies."""
    APPLESCRIPT = "applescript"
    URL_SCHEME = "url_scheme"
    KEYBOARD_SHORTCUT = "keyboard_shortcut"
    AI_VISION = "ai_vision"
    SPOTLIGHT_SEARCH = "spotlight_search"
    MEDIA_KEY = "media_key"
    LLM_REASONING = "llm_reasoning"
    RETRY_WITH_DELAY = "retry_with_delay"


@dataclass
class FallbackResult:
    """Result of a fallback attempt."""
    success: bool
    message: str
    strategy_used: Optional[FallbackStrategy] = None
    attempts: int = 0
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ActionContext:
    """Context for the action being attempted."""
    tool: str
    action: str
    params: Dict[str, Any]
    original_error: Optional[str] = None
    user_intent: Optional[str] = None  # Natural language description


# Known app URL schemes for deep linking
APP_URL_SCHEMES: Dict[str, Dict[str, str]] = {
    "spotify": {
        "play": "spotify:play",
        "pause": "spotify:pause",
        "open": "spotify://",
        "search": "spotify:search:{query}",
        "playlist": "spotify:playlist:{id}",
    },
    "music": {
        "open": "music://",
        "play": "music://play",
    },
    "safari": {
        "open": "x-web-search://?",
        "search": "x-web-search://?{query}",
    },
    "chrome": {
        "open": "googlechrome://",
    },
    "slack": {
        "open": "slack://",
        "channel": "slack://channel?team={team}&id={channel}",
    },
    "zoom": {
        "open": "zoommtg://",
        "join": "zoommtg://zoom.us/join?confno={id}",
    },
    "vscode": {
        "open": "vscode://",
        "file": "vscode://file/{path}",
    },
    "terminal": {
        "open": "x-terminal://",
    },
    "notes": {
        "open": "mobilenotes://",
    },
    "reminders": {
        "open": "x-apple-reminder://",
    },
    "calendar": {
        "open": "calshow://",
    },
    "maps": {
        "open": "maps://",
        "search": "maps://?q={query}",
    },
    "messages": {
        "open": "imessage://",
    },
    "facetime": {
        "open": "facetime://",
    },
}

# Common keyboard shortcuts by action type
ACTION_SHORTCUTS: Dict[str, List[Tuple[str, ...]]] = {
    "play_pause": [("space",), ("playpause",), ("k",)],
    "stop": [("playpause",), ("s",)],
    "next_track": [("nexttrack",), ("shift", "right"), ("n",)],
    "prev_track": [("prevtrack",), ("shift", "left"), ("p",)],
    "volume_up": [("volumeup",), ("command", "up")],
    "volume_down": [("volumedown",), ("command", "down")],
    "mute": [("volumemute",), ("m",)],
    "fullscreen": [("command", "ctrl", "f"), ("f",), ("command", "return")],
    "close_window": [("command", "w",)],
    "close_app": [("command", "q",)],
    "new_window": [("command", "n",)],
    "new_tab": [("command", "t",)],
    "refresh": [("command", "r",)],
    "copy": [("command", "c",)],
    "paste": [("command", "v",)],
    "cut": [("command", "x",)],
    "undo": [("command", "z",)],
    "redo": [("command", "shift", "z",)],
    "select_all": [("command", "a",)],
    "save": [("command", "s",)],
    "find": [("command", "f",)],
    "spotlight": [("command", "space",)],
    "screenshot": [("command", "shift", "3",)],
    "screenshot_area": [("command", "shift", "4",)],
    "minimize": [("command", "m",)],
    "hide": [("command", "h",)],
    "switch_app": [("command", "tab",)],
}

# AppleScript templates for common actions
APPLESCRIPT_TEMPLATES: Dict[str, Dict[str, str]] = {
    "media_control": {
        "play": '''
            tell application "{app}"
                if it is running then
                    play
                else
                    activate
                    delay 1
                    play
                end if
            end tell
        ''',
        "pause": '''
            tell application "{app}"
                if it is running then pause
            end tell
        ''',
        "next": '''
            tell application "{app}"
                if it is running then next track
            end tell
        ''',
        "previous": '''
            tell application "{app}"
                if it is running then previous track
            end tell
        ''',
        "toggle": '''
            tell application "{app}"
                if it is running then playpause
            end tell
        ''',
    },
    "app_control": {
        "activate": '''
            tell application "{app}"
                activate
            end tell
        ''',
        "quit": '''
            tell application "{app}"
                if it is running then quit
            end tell
        ''',
        "hide": '''
            tell application "{app}"
                if it is running then
                    set visible to false
                end if
            end tell
        ''',
        "is_running": '''
            tell application "System Events"
                return (name of processes) contains "{app}"
            end tell
        ''',
    },
    "window_control": {
        "minimize": '''
            tell application "System Events"
                tell process "{app}"
                    try
                        click button 3 of window 1
                    end try
                end tell
            end tell
        ''',
        "maximize": '''
            tell application "System Events"
                tell process "{app}"
                    try
                        click button 2 of window 1
                    end try
                end tell
            end tell
        ''',
        "close": '''
            tell application "System Events"
                tell process "{app}"
                    try
                        click button 1 of window 1
                    end try
                end tell
            end tell
        ''',
    },
    "system": {
        "volume_set": '''
            set volume output volume {level}
        ''',
        "volume_get": '''
            output volume of (get volume settings)
        ''',
        "mute": '''
            set volume output muted true
        ''',
        "unmute": '''
            set volume output muted false
        ''',
        "brightness_set": '''
            tell application "System Events"
                repeat {times} times
                    key code {key}
                end repeat
            end tell
        ''',
    },
    "finder": {
        "open_folder": '''
            tell application "Finder"
                open POSIX file "{path}"
                activate
            end tell
        ''',
        "new_folder": '''
            tell application "Finder"
                make new folder at POSIX file "{path}" with properties {{name:"{name}"}}
            end tell
        ''',
        "move_to_trash": '''
            tell application "Finder"
                delete POSIX file "{path}"
            end tell
        ''',
    },
}

# AI Vision prompts for locating UI elements
VISION_PROMPTS: Dict[str, str] = {
    "play_button": "Find the play button (triangle pointing right, or text 'Play')",
    "pause_button": "Find the pause button (two vertical bars, or text 'Pause')",
    "stop_button": "Find the stop button (square icon, or text 'Stop')",
    "close_button": "Find the close button (X icon, usually in top left/right of window)",
    "minimize_button": "Find the minimize button (- icon or yellow button on macOS)",
    "maximize_button": "Find the maximize/fullscreen button (green button on macOS or expand icon)",
    "search_field": "Find the search input field or search bar",
    "menu_button": "Find the menu button (three lines/hamburger icon or three dots)",
    "settings_button": "Find the settings button (gear/cog icon)",
    "next_button": "Find the next/forward button (arrow pointing right, >> icon)",
    "previous_button": "Find the previous/back button (arrow pointing left, << icon)",
    "volume_slider": "Find the volume slider or volume control",
    "text_input": "Find an active text input field",
}

# System capabilities description for LLM
SYSTEM_CAPABILITIES = """
Available automation capabilities on this system:

1. APPLESCRIPT (macOS only):
   - App control: tell application "AppName" to activate/quit/hide
   - Media: tell application "Spotify" to play/pause/next track
   - Windows: tell application "System Events" to click/keystroke
   - Finder: open folders, create files, move items
   - System: set volume, display notification, clipboard operations
   - Safari/Chrome: open URLs, run JavaScript, get page content
   - Any app: activate, quit, hide, get properties

2. URL_SCHEMES (open with 'open <url>'):
   - spotify: / spotify:play / spotify:search:query
   - music:// (Apple Music)
   - zoommtg://zoom.us/join?confno=ID (Zoom)
   - slack://channel?team=X&id=Y (Slack)
   - vscode://file/path (VS Code)
   - x-apple-reminder:// (Reminders)
   - calshow:// (Calendar)
   - maps://?q=query (Maps)
   - tel:number (Phone)
   - mailto:email (Mail)
   - messages://send?text= (iMessage)
   - facetime://user (FaceTime)
   - x-web-search:// (Web search)

3. KEYBOARD_SHORTCUTS (via pyautogui.hotkey):
   - Media: playpause, nexttrack, prevtrack, volumeup, volumedown, volumemute
   - System: command+space (Spotlight), command+tab (app switch), command+h (hide)
   - Window: command+w (close), command+q (quit), command+m (minimize), command+n (new)
   - Edit: command+c/v/x/z/a (copy/paste/cut/undo/select all), command+s (save)
   - Navigation: command+[ / command+] (back/forward), command+r (refresh)
   - Finder: command+shift+g (go to folder), command+shift+. (show hidden)

4. AI_VISION (screenshot + Ollama vision model):
   - Locate any UI element by description
   - Find buttons, icons, text labels, images, menus
   - Click at detected coordinates
   - Best for: specific UI elements that can't be controlled via API
   - Examples: "Find the red X close button", "Find the 'Submit' button", "Find the gear settings icon"

5. SPOTLIGHT_SEARCH (macOS):
   - Open ANY app by typing its name
   - Find files and folders
   - Do calculations and conversions
   - Sequence: command+space, type query, enter

6. TERMINAL_COMMAND (shell):
   - open -a "App Name" (launch apps)
   - open /path/to/file (open files)
   - open https://url (open URLs)
   - osascript -e 'applescript' (run AppleScript)
   - Any shell command the system supports
"""


class SmartFallbackEngine:
    """
    LLM-First Intelligent Fallback Engine.
    
    Uses LLM as the PRIMARY intelligence to:
    1. Analyze failed actions and understand intent
    2. Plan optimal recovery using available capabilities
    3. Generate specific executable commands
    4. Execute with smart fallback chain
    """
    
    def __init__(
        self,
        desktop_controller: Any = None,
        llm_generator: Optional[Callable[[str, Optional[str]], str]] = None,
        max_retries: int = 3,
        enable_ai_vision: bool = True,
        enable_llm_planning: bool = True,
        governor: Any = None,
    ) -> None:
        self.desktop = desktop_controller
        self._llm_generator = llm_generator
        self.max_retries = max_retries
        self.enable_ai_vision = enable_ai_vision
        self.enable_llm_planning = enable_llm_planning
        self.governor = governor
        self._system = platform.system()
        self._is_macos = self._system == "Darwin"
        # Cache for LLM-generated plans
        self._plan_cache: Dict[str, List[Dict[str, Any]]] = {}

    def set_desktop_controller(self, controller: Any) -> None:
        """Set the desktop controller for vision/automation."""
        self.desktop = controller

    def set_llm_generator(self, generator: Callable[[str, Optional[str]], str]) -> None:
        """Set the LLM generator for intelligent planning."""
        self._llm_generator = generator

    def set_governor(self, governor: Any) -> None:
        """Set the safety governor used to gate LLM-suggested shell/AppleScript/URL commands."""
        self.governor = governor

    def _check_hazard_gate(self, command: str, label: str) -> Optional["FallbackResult"]:
        """
        Guards LLM-generated commands before they reach subprocess/AppleScript.
        Returns a failed FallbackResult if execution should be blocked, or None
        to proceed. Fails closed: a flagged command with no governor available
        is blocked rather than silently allowed.
        """
        if not is_dangerous_text(command):
            return None
        if self.governor is None:
            return FallbackResult(
                success=False,
                message=f"Blocked potentially dangerous {label} command (no safety governor available): {command!r}",
            )
        if not self.governor.ask_permission_strict(
            f"Run {label} command suggested by automated recovery plan: {command}"
        ):
            return FallbackResult(
                success=False,
                message=f"User denied potentially dangerous {label} command: {command!r}",
            )
        return None
    
    def execute_with_fallback(
        self,
        context: ActionContext,
        primary_action: Callable[[], str],
    ) -> FallbackResult:
        """
        Execute an action with LLM-first intelligent fallback.
        
        Flow:
        1. Try primary action
        2. If fails, ask LLM to plan optimal recovery strategy
        3. Execute LLM-generated plan steps
        4. Fall back to heuristic strategies if LLM unavailable
        
        Args:
            context: The action context with tool, action, params
            primary_action: The primary action callable to try first
            
        Returns:
            FallbackResult with success status and details
        """
        attempts = 0
        last_error = None
        strategies_tried = []
        
        # Try primary action first
        try:
            result = primary_action()
            if self._is_success(result):
                return FallbackResult(
                    success=True,
                    message=result,
                    attempts=1,
                    details={"method": "primary"}
                )
            last_error = result
        except Exception as e:
            last_error = str(e)
        
        attempts += 1
        context.original_error = last_error
        
        # === LLM-FIRST PLANNING ===
        # Ask LLM to analyze failure and plan optimal recovery
        if self.enable_llm_planning and self._llm_generator:
            try:
                llm_plan = self._llm_plan_recovery(context)
                if llm_plan:
                    for step in llm_plan:
                        if attempts >= self.max_retries + 2:  # Allow extra attempts for LLM plan
                            break
                        
                        attempts += 1
                        strategy_name = step.get("strategy", "unknown")
                        strategies_tried.append(strategy_name)
                        
                        try:
                            result = self._execute_llm_plan_step(step, context)
                            if result.success:
                                result.attempts = attempts
                                result.details["llm_planned"] = True
                                return result
                            last_error = result.message
                        except Exception as e:
                            last_error = str(e)
            except Exception as e:
                last_error = f"LLM planning failed: {e}"
        
        # === HEURISTIC FALLBACK ===
        # If LLM planning unavailable or failed, use heuristic strategies
        strategies = self._get_fallback_strategies(context)
        
        for strategy in strategies:
            if attempts >= self.max_retries:
                break
            
            # Skip if already tried via LLM plan
            if strategy.value in strategies_tried:
                continue
                
            attempts += 1
            strategies_tried.append(strategy.value)
            
            try:
                result = self._execute_strategy(strategy, context)
                if result.success:
                    result.attempts = attempts
                    result.strategy_used = strategy
                    return result
                last_error = result.message
            except Exception as e:
                last_error = str(e)
        
        return FallbackResult(
            success=False,
            message=f"All fallback strategies failed. Last error: {last_error}",
            attempts=attempts,
            details={"strategies_tried": strategies_tried}
        )
    
    def _llm_plan_recovery(self, context: ActionContext) -> Optional[List[Dict[str, Any]]]:
        """
        Use LLM to analyze the failure and plan optimal recovery.
        
        Returns a list of plan steps, each with:
        - strategy: the strategy type (applescript, vision, shortcut, etc.)
        - command: the specific command to execute
        - vision_prompt: (for AI vision) what to look for
        - reason: why this approach was chosen
        """
        if not self._llm_generator:
            return None
        
        # Build context for LLM
        intent_info = f"- User Intent: {context.user_intent}\n" if context.user_intent else ""
        prompt = f"""You are an intelligent automation recovery planner. An automation action failed and you need to plan the best recovery strategy.

{intent_info}FAILED ACTION:
- Tool: {context.tool}
- Action: {context.action}
- Parameters: {json.dumps(context.params)}
- Error: {context.original_error}
- System: {self._system}

{SYSTEM_CAPABILITIES}

TASK: Generate 2-3 alternative approaches to accomplish this task, ordered from most likely to succeed to least. 

CRITICAL: Your recovery plan MUST target the same application or goal as the failed action. Do NOT suggest unrelated actions (like playing music if the goal was browser navigation).

Return ONLY a JSON array of plan steps. Each step should have:
- "strategy": one of "applescript", "url_scheme", "keyboard_shortcut", "ai_vision", "spotlight", "terminal"
- "command": the exact command to run (AppleScript code, URL, shortcut keys, shell command)
- "vision_prompt": (only for ai_vision) detailed description of UI element to find and click
- "reason": brief explanation of why this approach might work

Example response for "search for a file":
[
  {{"strategy": "applescript", "command": "tell application \\"Finder\\" to reveal POSIX file \\"/path/to/file\\"", "reason": "Direct AppleScript control is most reliable"}},
  {{"strategy": "spotlight", "command": "filename", "reason": "Spotlight search is a robust system-wide fallback"}},
  {{"strategy": "ai_vision", "vision_prompt": "Find the magnifying glass icon in the top right corner", "reason": "Visual detection of search icon"}}
]

Return only the JSON array, no other text."""

        try:
            response = self._llm_generator(prompt, None)
            if not response:
                return None
            
            # Parse the LLM response
            plan = self._extract_json_array(response)
            if plan and isinstance(plan, list) and len(plan) > 0:
                return plan
            
            return None
        except Exception:
            return None
    
    def _execute_llm_plan_step(
        self,
        step: Dict[str, Any],
        context: ActionContext,
    ) -> FallbackResult:
        """Execute a single step from the LLM-generated plan."""
        strategy = step.get("strategy", "").lower()
        command = step.get("command", "")
        vision_prompt = step.get("vision_prompt", "")
        reason = step.get("reason", "")
        
        try:
            if strategy == "applescript":
                if not self._is_macos:
                    return FallbackResult(success=False, message="AppleScript only on macOS")
                gate = self._check_hazard_gate(command, "AppleScript")
                if gate is not None:
                    return gate
                result = self._run_applescript(command)
                if "error" not in result.lower():
                    return FallbackResult(
                        success=True,
                        message=f"LLM-planned AppleScript succeeded: {reason}",
                        strategy_used=FallbackStrategy.APPLESCRIPT,
                        details={"command": command}
                    )
                return FallbackResult(success=False, message=result)
            
            elif strategy == "url_scheme":
                gate = self._check_hazard_gate(command, "URL scheme")
                if gate is not None:
                    return gate
                try:
                    if self._is_macos:
                        subprocess.run(["open", command], check=True, capture_output=True, timeout=5)
                    else:
                        import webbrowser
                        webbrowser.open(command)
                    return FallbackResult(
                        success=True,
                        message=f"LLM-planned URL scheme succeeded: {reason}",
                        strategy_used=FallbackStrategy.URL_SCHEME,
                        details={"url": command}
                    )
                except Exception as e:
                    return FallbackResult(success=False, message=f"URL scheme failed: {e}")
            
            elif strategy == "keyboard_shortcut":
                keys = [k.strip() for k in command.replace("+", " ").split()]
                try:
                    import pyautogui
                    pyautogui.hotkey(*keys)
                    return FallbackResult(
                        success=True,
                        message=f"LLM-planned keyboard shortcut succeeded: {reason}",
                        strategy_used=FallbackStrategy.KEYBOARD_SHORTCUT,
                        details={"keys": keys}
                    )
                except Exception as e:
                    return FallbackResult(success=False, message=f"Shortcut failed: {e}")
            
            elif strategy == "ai_vision":
                if not self.enable_ai_vision or not self.desktop:
                    return FallbackResult(success=False, message="AI vision not available")
                
                # Use the vision prompt from LLM
                search_prompt = vision_prompt or command
                if hasattr(self.desktop, '_ai_locate_point'):
                    x, y, conf, method = self.desktop._ai_locate_point(search_prompt)
                    if x is not None and y is not None and conf > 0.25:
                        import pyautogui
                        pyautogui.click(x, y)
                        return FallbackResult(
                            success=True,
                            message=f"LLM-planned AI vision succeeded: clicked at ({x},{y}) with {conf:.0%} confidence",
                            strategy_used=FallbackStrategy.AI_VISION,
                            details={"x": x, "y": y, "confidence": conf, "prompt": search_prompt}
                        )
                return FallbackResult(success=False, message="AI vision could not locate target")
            
            elif strategy == "spotlight":
                if not self._is_macos:
                    return FallbackResult(success=False, message="Spotlight only on macOS")
                try:
                    import pyautogui
                    pyautogui.hotkey("command", "space")
                    time.sleep(0.4)
                    pyautogui.typewrite(command, interval=0.03)
                    time.sleep(0.3)
                    pyautogui.press("return")
                    return FallbackResult(
                        success=True,
                        message=f"LLM-planned Spotlight search succeeded: {reason}",
                        strategy_used=FallbackStrategy.SPOTLIGHT_SEARCH,
                        details={"query": command}
                    )
                except Exception as e:
                    return FallbackResult(success=False, message=f"Spotlight failed: {e}")
            
            elif strategy == "terminal":
                gate = self._check_hazard_gate(command, "terminal")
                if gate is not None:
                    return gate
                try:
                    result = subprocess.run(
                        command,
                        shell=True,
                        capture_output=True,
                        text=True,
                        timeout=10
                    )
                    if result.returncode == 0:
                        return FallbackResult(
                            success=True,
                            message=f"LLM-planned terminal command succeeded: {reason}",
                            details={"command": command, "output": result.stdout[:200]}
                        )
                    return FallbackResult(success=False, message=f"Command failed: {result.stderr}")
                except Exception as e:
                    return FallbackResult(success=False, message=f"Terminal command failed: {e}")
            
            elif strategy == "media_key":
                try:
                    import pyautogui
                    pyautogui.press(command)
                    return FallbackResult(
                        success=True,
                        message=f"LLM-planned media key succeeded: {reason}",
                        strategy_used=FallbackStrategy.MEDIA_KEY,
                        details={"key": command}
                    )
                except Exception as e:
                    return FallbackResult(success=False, message=f"Media key failed: {e}")
            
            else:
                return FallbackResult(success=False, message=f"Unknown strategy: {strategy}")
                
        except Exception as e:
            return FallbackResult(success=False, message=f"Plan step execution failed: {e}")
    
    def _extract_json_array(self, text: str) -> Optional[List[Dict[str, Any]]]:
        """Extract JSON array from LLM response."""
        if not text:
            return None
        
        # Try direct parse
        try:
            result = json.loads(text.strip())
            if isinstance(result, list):
                return result
        except Exception:
            pass
        
        # Try to find JSON array in text
        patterns = [
            r'\[[\s\S]*?\]',
            r'```json\s*(\[[\s\S]*?\])\s*```',
            r'```\s*(\[[\s\S]*?\])\s*```',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.DOTALL)
            if match:
                try:
                    json_str = match.group(1) if '```' in pattern else match.group(0)
                    result = json.loads(json_str)
                    if isinstance(result, list):
                        return result
                except Exception:
                    continue
        
        return None
    
    def _is_success(self, result: str) -> bool:
        """Check if a result indicates success."""
        if not result:
            return False
        result_lower = result.lower()
        failure_indicators = [
            "error", "failed", "denied", "not found", "unavailable",
            "couldn't", "could not", "unable", "no controllable"
        ]
        return not any(ind in result_lower for ind in failure_indicators)
    
    def _get_fallback_strategies(self, context: ActionContext) -> List[FallbackStrategy]:
        """Determine which fallback strategies to try based on context."""
        strategies = []
        action = context.action.lower()

        # Media-related actions
        if action in ("play_music", "stop_music", "pause_music", "next_track", "prev_track"):
            if self._is_macos:
                strategies.append(FallbackStrategy.APPLESCRIPT)
            strategies.append(FallbackStrategy.URL_SCHEME)
            strategies.append(FallbackStrategy.MEDIA_KEY)
            if self.enable_ai_vision:
                strategies.append(FallbackStrategy.AI_VISION)
        
        # App control actions
        elif action in ("open_application", "close_application", "activate_app"):
            if self._is_macos:
                strategies.append(FallbackStrategy.APPLESCRIPT)
            strategies.append(FallbackStrategy.SPOTLIGHT_SEARCH)
            strategies.append(FallbackStrategy.URL_SCHEME)
            strategies.append(FallbackStrategy.KEYBOARD_SHORTCUT)
        
        # Volume control
        elif action in ("set_volume", "volume_up", "volume_down", "mute"):
            if self._is_macos:
                strategies.append(FallbackStrategy.APPLESCRIPT)
            strategies.append(FallbackStrategy.MEDIA_KEY)
            strategies.append(FallbackStrategy.KEYBOARD_SHORTCUT)
        
        # File/Folder operations
        elif action in ("open_file", "create_directory", "open_folder"):
            if self._is_macos:
                strategies.append(FallbackStrategy.APPLESCRIPT)
            strategies.append(FallbackStrategy.SPOTLIGHT_SEARCH)
        
        # Click/interaction actions
        elif action in ("click_at", "click", "double_click", "right_click"):
            if self.enable_ai_vision:
                strategies.append(FallbackStrategy.AI_VISION)
            strategies.append(FallbackStrategy.RETRY_WITH_DELAY)
        
        # Window control
        elif action in ("minimize", "maximize", "fullscreen", "close_window"):
            strategies.append(FallbackStrategy.KEYBOARD_SHORTCUT)
            if self._is_macos:
                strategies.append(FallbackStrategy.APPLESCRIPT)
            if self.enable_ai_vision:
                strategies.append(FallbackStrategy.AI_VISION)
        
        # Default strategies
        else:
            strategies.append(FallbackStrategy.RETRY_WITH_DELAY)
            if self._is_macos:
                strategies.append(FallbackStrategy.APPLESCRIPT)
            strategies.append(FallbackStrategy.KEYBOARD_SHORTCUT)
            if self.enable_ai_vision:
                strategies.append(FallbackStrategy.AI_VISION)
        
        return strategies
    
    def _execute_strategy(
        self,
        strategy: FallbackStrategy,
        context: ActionContext,
    ) -> FallbackResult:
        """Execute a specific fallback strategy."""
        if strategy == FallbackStrategy.APPLESCRIPT:
            return self._try_applescript(context)
        elif strategy == FallbackStrategy.URL_SCHEME:
            return self._try_url_scheme(context)
        elif strategy == FallbackStrategy.KEYBOARD_SHORTCUT:
            return self._try_keyboard_shortcut(context)
        elif strategy == FallbackStrategy.MEDIA_KEY:
            return self._try_media_key(context)
        elif strategy == FallbackStrategy.AI_VISION:
            return self._try_ai_vision(context)
        elif strategy == FallbackStrategy.SPOTLIGHT_SEARCH:
            return self._try_spotlight_search(context)
        elif strategy == FallbackStrategy.RETRY_WITH_DELAY:
            return self._try_retry_with_delay(context)
        else:
            return FallbackResult(success=False, message=f"Unknown strategy: {strategy}")
    
    def _try_applescript(self, context: ActionContext) -> FallbackResult:
        """Try AppleScript-based control."""
        if not self._is_macos:
            return FallbackResult(success=False, message="AppleScript only available on macOS")
        
        action = context.action.lower()
        params = context.params
        app_name = params.get("application", "").strip()
        
        script = None
        
        # Media control
        if action == "play_music":
            candidates = self._get_media_app_candidates(app_name)
            for app in candidates:
                script = APPLESCRIPT_TEMPLATES["media_control"]["play"].format(app=app)
                result = self._run_applescript(script)
                if "error" not in result.lower():
                    return FallbackResult(
                        success=True,
                        message=f"Started music in {app} via AppleScript",
                        strategy_used=FallbackStrategy.APPLESCRIPT
                    )
            return FallbackResult(success=False, message="AppleScript play failed for all apps")
        
        elif action == "stop_music":
            candidates = self._get_media_app_candidates(app_name)
            for app in candidates:
                script = APPLESCRIPT_TEMPLATES["media_control"]["pause"].format(app=app)
                result = self._run_applescript(script)
                if "error" not in result.lower():
                    return FallbackResult(
                        success=True,
                        message=f"Stopped music in {app} via AppleScript",
                        strategy_used=FallbackStrategy.APPLESCRIPT
                    )
            return FallbackResult(success=False, message="AppleScript pause failed for all apps")
        
        elif action == "open_application":
            script = APPLESCRIPT_TEMPLATES["app_control"]["activate"].format(app=app_name)
            result = self._run_applescript(script)
            if "error" not in result.lower():
                return FallbackResult(success=True, message=f"Opened {app_name} via AppleScript")
            return FallbackResult(success=False, message=result)
        
        elif action == "close_application":
            script = APPLESCRIPT_TEMPLATES["app_control"]["quit"].format(app=app_name)
            result = self._run_applescript(script)
            if "error" not in result.lower():
                return FallbackResult(success=True, message=f"Closed {app_name} via AppleScript")
            return FallbackResult(success=False, message=result)
        
        elif action == "set_volume":
            level = params.get("level", 50)
            script = APPLESCRIPT_TEMPLATES["system"]["volume_set"].format(level=level)
            result = self._run_applescript(script)
            if "error" not in result.lower():
                return FallbackResult(success=True, message=f"Set volume to {level} via AppleScript")
            return FallbackResult(success=False, message=result)
        
        return FallbackResult(success=False, message=f"No AppleScript template for action: {action}")
    
    def _try_url_scheme(self, context: ActionContext) -> FallbackResult:
        """Try URL scheme-based app control."""
        action = context.action.lower()
        params = context.params
        app_name = params.get("application", "").strip().lower()
        
        # Map action to URL scheme action
        action_map = {
            "play_music": "play",
            "stop_music": "pause",
            "open_application": "open",
        }
        scheme_action = action_map.get(action, "open")
        
        # Find matching URL scheme
        app_key = None
        for key in APP_URL_SCHEMES:
            if key in app_name or app_name in key:
                app_key = key
                break
        
        if not app_key:
            # Try common music apps
            if action in ("play_music", "stop_music"):
                for app_key in ["spotify", "music"]:
                    if app_key in APP_URL_SCHEMES:
                        break
        
        if app_key and app_key in APP_URL_SCHEMES:
            schemes = APP_URL_SCHEMES[app_key]
            if scheme_action in schemes:
                url = schemes[scheme_action]
                # Handle query parameters
                query = params.get("query", "")
                if query and "{query}" in url:
                    url = url.format(query=query)
                
                try:
                    if self._is_macos:
                        subprocess.run(["open", url], check=True, capture_output=True)
                    else:
                        # Linux/Windows would need different handling
                        import webbrowser
                        webbrowser.open(url)
                    
                    return FallbackResult(
                        success=True,
                        message=f"Opened {app_key} via URL scheme: {url}",
                        strategy_used=FallbackStrategy.URL_SCHEME
                    )
                except Exception as e:
                    return FallbackResult(success=False, message=f"URL scheme failed: {e}")
        
        return FallbackResult(success=False, message="No URL scheme found for this action")
    
    def _try_keyboard_shortcut(self, context: ActionContext) -> FallbackResult:
        """Try keyboard shortcut-based control."""
        action = context.action.lower()
        
        # Map action to shortcut category
        shortcut_map = {
            "play_music": "play_pause",
            "stop_music": "play_pause",
            "next_track": "next_track",
            "prev_track": "prev_track",
            "volume_up": "volume_up",
            "volume_down": "volume_down",
            "mute": "mute",
            "fullscreen": "fullscreen",
            "close_application": "close_app",
            "close_window": "close_window",
            "minimize": "minimize",
            "copy": "copy",
            "paste": "paste",
            "cut": "cut",
            "select_all": "select_all",
        }
        
        shortcut_key = shortcut_map.get(action)
        if not shortcut_key or shortcut_key not in ACTION_SHORTCUTS:
            return FallbackResult(success=False, message=f"No shortcut defined for: {action}")
        
        shortcuts = ACTION_SHORTCUTS[shortcut_key]
        
        for keys in shortcuts:
            try:
                if self.desktop:
                    result = self.desktop.press_hotkey(list(keys))
                    if self._is_success(result):
                        return FallbackResult(
                            success=True,
                            message=f"Executed via keyboard shortcut: {'+'.join(keys)}",
                            strategy_used=FallbackStrategy.KEYBOARD_SHORTCUT
                        )
                else:
                    # Fallback to direct pyautogui
                    try:
                        import pyautogui
                        pyautogui.hotkey(*keys)
                        return FallbackResult(
                            success=True,
                            message=f"Executed via keyboard shortcut: {'+'.join(keys)}",
                            strategy_used=FallbackStrategy.KEYBOARD_SHORTCUT
                        )
                    except Exception:
                        continue
            except Exception:
                continue
        
        return FallbackResult(success=False, message="All keyboard shortcuts failed")
    
    def _try_media_key(self, context: ActionContext) -> FallbackResult:
        """Try media key-based control."""
        action = context.action.lower()
        
        media_key_map = {
            "play_music": "playpause",
            "stop_music": "playpause",
            "next_track": "nexttrack",
            "prev_track": "prevtrack",
            "volume_up": "volumeup",
            "volume_down": "volumedown",
            "mute": "volumemute",
        }
        
        key = media_key_map.get(action)
        if not key:
            return FallbackResult(success=False, message=f"No media key for: {action}")
        
        try:
            import pyautogui
            pyautogui.press(key)
            return FallbackResult(
                success=True,
                message=f"Sent media key: {key}",
                strategy_used=FallbackStrategy.MEDIA_KEY
            )
        except Exception as e:
            return FallbackResult(success=False, message=f"Media key failed: {e}")
    
    def _try_ai_vision(self, context: ActionContext) -> FallbackResult:
        """Try AI vision-based UI element location and interaction."""
        if not self.desktop:
            return FallbackResult(success=False, message="No desktop controller available")
        
        action = context.action.lower()
        
        # Map action to vision target
        vision_target_map = {
            "play_music": "play_button",
            "stop_music": "pause_button",
            "close_window": "close_button",
            "minimize": "minimize_button",
            "maximize": "maximize_button",
            "fullscreen": "maximize_button",
        }
        
        target_key = vision_target_map.get(action)
        if not target_key or target_key not in VISION_PROMPTS:
            # Try to generate a reasonable prompt
            target_key = action.replace("_", " ")
        
        prompt = VISION_PROMPTS.get(target_key, f"Find the {target_key} element")
        
        try:
            # Use AI vision to locate element
            if hasattr(self.desktop, '_ai_locate_point'):
                x, y, conf, method = self.desktop._ai_locate_point(prompt)
                
                if x is not None and y is not None and conf > 0.3:
                    # Click the located element
                    if hasattr(self.desktop, 'click_at'):
                        result = self.desktop.click_at(x, y)
                        if self._is_success(result):
                            return FallbackResult(
                                success=True,
                                message=f"AI Vision located and clicked element at ({x}, {y}) with {conf:.0%} confidence",
                                strategy_used=FallbackStrategy.AI_VISION,
                                details={"x": x, "y": y, "confidence": conf}
                            )
                    else:
                        import pyautogui
                        pyautogui.click(x, y)
                        return FallbackResult(
                            success=True,
                            message=f"AI Vision clicked at ({x}, {y})",
                            strategy_used=FallbackStrategy.AI_VISION
                        )
            
            return FallbackResult(success=False, message="AI Vision could not locate target")
        except Exception as e:
            return FallbackResult(success=False, message=f"AI Vision failed: {e}")
    
    def _try_spotlight_search(self, context: ActionContext) -> FallbackResult:
        """Try Spotlight search to find and open apps/files."""
        if not self._is_macos:
            return FallbackResult(success=False, message="Spotlight only available on macOS")
        
        params = context.params

        target = params.get("application", "") or params.get("path", "") or params.get("query", "")
        if not target:
            return FallbackResult(success=False, message="No target for Spotlight search")
        
        try:
            import pyautogui
            
            # Open Spotlight
            pyautogui.hotkey("command", "space")
            time.sleep(0.5)
            
            # Type search query
            pyautogui.typewrite(target, interval=0.05)
            time.sleep(0.5)
            
            # Press Enter to open
            pyautogui.press("return")
            time.sleep(0.3)
            
            # Press Escape to close Spotlight if still open
            pyautogui.press("escape")
            
            return FallbackResult(
                success=True,
                message=f"Opened '{target}' via Spotlight",
                strategy_used=FallbackStrategy.SPOTLIGHT_SEARCH
            )
        except Exception as e:
            return FallbackResult(success=False, message=f"Spotlight search failed: {e}")
    
    def _try_retry_with_delay(self, context: ActionContext) -> FallbackResult:
        """Retry the action with a delay (for timing-sensitive operations)."""
        time.sleep(0.5)  # Wait for UI to settle
        
        # This is a placeholder - the actual retry would need to re-invoke the primary action
        return FallbackResult(
            success=False,
            message="Retry with delay - requires re-invocation of primary action",
            strategy_used=FallbackStrategy.RETRY_WITH_DELAY
        )
    
    def _try_llm_reasoning(
        self,
        context: ActionContext,
        strategies_tried: List[FallbackStrategy],
        last_error: str,
    ) -> FallbackResult:
        """Use LLM to reason about alternative approaches."""
        if not self._llm_generator:
            return FallbackResult(success=False, message="No LLM available")
        
        prompt = f"""I'm trying to perform an automation action but it's failing.

Action: {context.tool}.{context.action}
Parameters: {json.dumps(context.params)}
Error: {last_error}
Strategies already tried: {[s.value for s in strategies_tried]}
System: {self._system}

What alternative approaches could I try? Provide specific, actionable suggestions.
For macOS, you can suggest AppleScript commands, keyboard shortcuts, or URL schemes.
Return a JSON object with:
- "approach": description of what to try
- "type": "applescript" | "shortcut" | "url" | "terminal_command"
- "command": the actual command or script to run
"""
        
        try:
            response = self._llm_generator(prompt, None)
            if not response:
                return FallbackResult(success=False, message="LLM returned empty response")
            
            # Try to parse and execute LLM suggestion
            suggestion = self._extract_json_object(response)
            if suggestion:
                approach_type = suggestion.get("type", "").lower()
                command = suggestion.get("command", "")
                
                if approach_type == "applescript" and command and self._is_macos:
                    gate = self._check_hazard_gate(command, "AppleScript")
                    if gate is not None:
                        return gate
                    result = self._run_applescript(command)
                    if "error" not in result.lower():
                        return FallbackResult(
                            success=True,
                            message=f"LLM-suggested AppleScript succeeded: {suggestion.get('approach', '')}",
                            strategy_used=FallbackStrategy.LLM_REASONING
                        )
                
                elif approach_type == "shortcut" and command:
                    keys = [k.strip() for k in command.split("+")]
                    try:
                        import pyautogui
                        pyautogui.hotkey(*keys)
                        return FallbackResult(
                            success=True,
                            message=f"LLM-suggested shortcut succeeded: {command}",
                            strategy_used=FallbackStrategy.LLM_REASONING
                        )
                    except Exception:
                        pass
                
                elif approach_type == "url" and command:
                    gate = self._check_hazard_gate(command, "URL scheme")
                    if gate is not None:
                        return gate
                    try:
                        subprocess.run(["open", command], check=True, capture_output=True)
                        return FallbackResult(
                            success=True,
                            message=f"LLM-suggested URL scheme succeeded: {command}",
                            strategy_used=FallbackStrategy.LLM_REASONING
                        )
                    except Exception:
                        pass
            
            return FallbackResult(
                success=False,
                message=f"LLM suggestion could not be executed: {response[:200]}"
            )
        except Exception as e:
            return FallbackResult(success=False, message=f"LLM reasoning failed: {e}")
    
    def _get_media_app_candidates(self, app_name: str) -> List[str]:
        """Get list of media apps to try, prioritizing user-specified app."""
        candidates = []
        clean = app_name.lower().strip()
        
        if clean:
            # Add user-specified app first
            candidates.append(app_name)
        
        # Add common music apps
        if not clean or "spotify" in clean:
            candidates.append("Spotify")
        if not clean or clean in ("music", "apple music"):
            candidates.append("Music")
        if not clean or "itunes" in clean:
            candidates.append("iTunes")
        
        return candidates
    
    def _run_applescript(self, script: str) -> str:
        """Run an AppleScript and return the result."""
        try:
            result = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=10
            )
            if result.returncode == 0:
                return result.stdout.strip() or "OK"
            return f"Error: {result.stderr.strip() or 'Unknown error'}"
        except subprocess.TimeoutExpired:
            return "Error: AppleScript timed out"
        except Exception as e:
            return f"Error: {e}"
    
    def _extract_json_object(self, text: str) -> Optional[Dict[str, Any]]:
        """Extract JSON object from text."""
        if not text:
            return None
        
        # Try direct parse
        try:
            return json.loads(text.strip())
        except Exception:
            pass
        
        # Try to find JSON in text
        patterns = [
            r'\{[^{}]*\}',
            r'```json\s*(\{[^`]*\})\s*```',
            r'```\s*(\{[^`]*\})\s*```',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.DOTALL)
            if match:
                try:
                    json_str = match.group(1) if '```' in pattern else match.group(0)
                    return json.loads(json_str)
                except Exception:
                    continue
        
        return None


# Singleton instance
_fallback_engine: Optional[SmartFallbackEngine] = None


def get_fallback_engine() -> SmartFallbackEngine:
    """Get or create the global fallback engine."""
    global _fallback_engine
    if _fallback_engine is None:
        _fallback_engine = SmartFallbackEngine()
    return _fallback_engine


def execute_with_smart_fallback(
    tool: str,
    action: str,
    params: Dict[str, Any],
    primary_action: Callable[[], str],
    user_intent: Optional[str] = None,
) -> str:
    """
    Convenience function to execute an action with smart fallback.
    
    Returns the result message (success or failure).
    """
    engine = get_fallback_engine()
    context = ActionContext(
        tool=tool,
        action=action,
        params=params,
        user_intent=user_intent,
    )
    result = engine.execute_with_fallback(context, primary_action)
    return result.message
