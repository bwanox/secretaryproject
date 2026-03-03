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
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.automation.screen_state import ScreenState, ScreenStateCapture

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
    timestamp: float = 0.0
    duration_ms: float = 0.0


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

DEFAULT_MAX_ITERATIONS = 15
DEFAULT_STEP_DELAY = 1.0  # seconds between steps for UI to settle
DEFAULT_VISION_ENABLED = os.getenv("SECRETARY_VISION_ENABLED", "false").lower() in (
    "true", "1", "yes", "on",
)

AGENT_SYSTEM_PROMPT = """You are an intelligent desktop automation agent. You control a macOS computer to accomplish tasks step by step, exactly like a human sitting at the keyboard.

CURRENT SCREEN STATE:
{screen_state}

TASK GOAL: {goal}

STEPS COMPLETED SO FAR:
{history}

AVAILABLE ACTIONS (use exactly these JSON schemas):
- Open an app: {{"action": "open_app", "application": "App Name"}}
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
- Resume/toggle music (NO specific content): {{"action": "play_music", "application": "Spotify"}}
- Stop music: {{"action": "stop_music", "application": "Spotify"}}
- Set volume: {{"action": "set_volume", "level": 50}}
- Close an app: {{"action": "close_app", "application": "App Name"}}

SPECIAL RESPONSES:
- Task completed: {{"action": "done", "summary": "what was accomplished"}}
- Cannot proceed: {{"action": "stuck", "reason": "why you can't continue"}}

CRITICAL RULES — READ CAREFULLY:
1. Return ONLY a single JSON object for the NEXT action. No markdown, no extra text.
2. LOOK at the screen state carefully — what app is active? What text is visible?
3. Use click_text with the EXACT text shown on screen (case-sensitive).
4. After every action, the next iteration shows you the updated screen — READ IT.
5. If the screen didn't change after an action, try a DIFFERENT approach.
6. If the goal is already achieved (based on screen state), return done immediately.
7. Maximum {max_iterations} iterations. Be efficient but thorough.

NAVIGATION STRATEGY — HOW TO FIND & PLAY SPECIFIC CONTENT:
8. NEVER use play_music with a query to find specific playlists, albums, or songs.
   play_music ONLY resumes whatever is currently loaded — it cannot search or navigate.
9. To play a SPECIFIC playlist/album/song, you MUST navigate manually:
   a) Open the app (open_app)
   b) Wait for it to activate (wait_for_app)
   c) Click the search field or use the search shortcut (Spotify: Cmd+K or click "Search")
   d) Type the search query (type_text)
   e) Wait for search results to appear (wait_for_change or wait_for_text)
   f) READ the screen — find the correct result in the visible text
   g) Click on the EXACT matching result text (click_text with the playlist/album name)
   h) Wait for the page to load (wait_for_change)
   i) Click the Play/Shuffle button or press Space to start playback
   j) Verify playback started, then return done
10. After opening an app, ALWAYS use wait_for_app before interacting with it.
11. After clicking something that loads new content, use wait_for_change or wait_for_text.
12. Use assert_text to verify you're on the right page before proceeding.
13. When you see search results, pick the result whose text BEST MATCHES the goal.
    Do NOT just click the first random thing — READ the visible text items.
14. For Spotify: use Cmd+K to open search. For Chrome: Cmd+L for address bar.
    For Finder: Cmd+Shift+G for "Go to Folder". Use app-native shortcuts.
15. If you need to take a photo (Photo Booth, camera apps): open the app, wait for
    it to load, then look for a capture/shutter button and click it.

Return only the JSON action object:"""


# ---------------------------------------------------------------------------
# TaskAgent
# ---------------------------------------------------------------------------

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
        governor: Any = None,
        event_emitter: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        procedure_memory: Any = None,
    ) -> None:
        self._llm = llm_generator
        self._execute = action_executor
        self._desktop = desktop_controller
        self._max_iterations = max_iterations
        self._step_delay = step_delay
        self._governor = governor
        self._emit = event_emitter
        self._procedure_memory = procedure_memory
        self._screen_capture = ScreenStateCapture(
            desktop_controller=desktop_controller,
            enable_ocr=True,
            enable_yolo=bool(desktop_controller),
            enable_ai_description=enable_vision,
        )
        # Track repeated states for stuck detection
        self._state_hashes: List[str] = []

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

        # --- Full observe-act loop ---
        steps: List[AgentStep] = []
        start_time = time.time()

        self._emit_event("task_agent_started", {"goal": goal})

        for iteration in range(1, self._max_iterations + 1):
            step_start = time.time()

            # 1) OBSERVE — capture current screen state
            screen_state = self._observe()
            state_text = screen_state.to_prompt_context()

            # Stuck detection: if screen hasn't changed 3 times in a row
            state_hash = self._hash_state(screen_state)
            self._state_hashes.append(state_hash)
            if self._is_stuck():
                step = AgentStep(
                    iteration=iteration,
                    screen_state_summary=f"[{screen_state.app_name}] {screen_state.window_title}",
                    llm_response="",
                    timestamp=time.time(),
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

            # 2) PLAN — ask LLM for next action
            history_text = self._format_history(steps)
            prompt = AGENT_SYSTEM_PROMPT.format(
                screen_state=state_text,
                goal=goal,
                history=history_text or "(none yet)",
                max_iterations=self._max_iterations,
            )

            llm_response = ""
            try:
                llm_response = self._call_llm(prompt)
            except Exception as exc:
                llm_response = f'{{"action": "stuck", "reason": "LLM error: {exc}"}}'

            # 3) PARSE the LLM response
            parsed = self._parse_action(llm_response)
            if parsed is None:
                # LLM returned garbage — try to recover
                parsed = {"action": "stuck", "reason": f"Could not parse LLM response: {llm_response[:200]}"}

            action_name = parsed.get("action", "")

            # 4) Handle terminal actions
            if action_name == "done":
                step = AgentStep(
                    iteration=iteration,
                    screen_state_summary=f"[{screen_state.app_name}] {screen_state.window_title}",
                    llm_response=llm_response,
                    parsed_action=parsed,
                    action_result="Task completed",
                    success=True,
                    timestamp=time.time(),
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
                    timestamp=time.time(),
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
            self._emit_event("task_agent_step", {
                "goal": goal,
                "iteration": iteration,
                "action": action_name,
                "params": {k: v for k, v in parsed.items() if k != "action"},
            })

            action_result = ""
            try:
                dispatcher_cmd = self._translate_to_dispatcher_command(parsed)
                if dispatcher_cmd is not None:
                    action_result = self._execute(dispatcher_cmd)
                else:
                    # Handle agent-specific actions (wait, screenshot)
                    action_result = self._handle_agent_action(parsed)
            except Exception as exc:
                action_result = f"Error executing action: {exc}"

            action_success = self._is_success(action_result)

            step = AgentStep(
                iteration=iteration,
                screen_state_summary=f"[{screen_state.app_name}] {screen_state.window_title}",
                llm_response=llm_response,
                parsed_action=parsed,
                action_result=action_result,
                success=action_success,
                timestamp=time.time(),
                duration_ms=(time.time() - step_start) * 1000,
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
                "open_app", "open_url", "click_text", "click_icon",
                "play_music", "close_app",
            ):
                # Smart wait: poll until screen changes (up to a max)
                max_wait = 3.0 if action_name in ("open_app", "open_url", "play_music") else 2.0
                try:
                    wait_for_change(
                        reference_state=screen_state,
                        capture=self._screen_capture,
                        timeout=max_wait,
                        interval=0.4,
                    )
                except Exception:
                    time.sleep(self._step_delay)
            else:
                # Fallback: simple delay
                time.sleep(self._step_delay)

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
        response = self._llm(prompt, None)
        return str(response or "").strip()

    # ------------------------------------------------------------------
    # Action parsing
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_action(text: str) -> Optional[Dict[str, Any]]:
        """Extract a JSON action object from LLM response."""
        raw = (text or "").strip()
        if not raw:
            return None

        # Try direct parse
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and "action" in obj:
                return obj
        except Exception:
            pass

        # Find JSON in text (skip markdown fences)
        for pattern in [
            r"```(?:json)?\s*(\{[\s\S]*?\})\s*```",
            r"(\{[^{}]*\"action\"[^{}]*\})",
            r"(\{[\s\S]*\})",
        ]:
            match = re.search(pattern, raw, re.DOTALL)
            if match:
                try:
                    candidate = match.group(1) if match.lastindex else match.group(0)
                    obj = json.loads(candidate)
                    if isinstance(obj, dict) and "action" in obj:
                        return obj
                except Exception:
                    continue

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
    # History formatting
    # ------------------------------------------------------------------

    @staticmethod
    def _format_history(steps: List[AgentStep]) -> str:
        """Format previous steps as context for LLM."""
        if not steps:
            return ""
        lines: List[str] = []
        for step in steps[-8:]:  # last 8 steps for better context
            action_desc = "unknown"
            if step.parsed_action:
                action_desc = step.parsed_action.get("action", "unknown")
                params = {k: v for k, v in step.parsed_action.items()
                          if k != "action" and v}
                if params:
                    action_desc += f" {json.dumps(params)}"
            status = "✓" if step.success else "✗"
            result_short = (step.action_result or "")[:200]
            lines.append(
                f"  Step {step.iteration}: [{status}] {action_desc} → {result_short}"
            )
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
        fail_words = [
            "error", "failed", "denied", "not found", "unavailable",
            "couldn't", "could not", "unable", "unknown",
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
        r"\b(?:open|launch|start)\b\s+.+\s+\band\b\s+(?:take|record|capture|snap|send|write|compose|create|make|play|search|find|type|click|select|download|upload|save|delete|close|enable|disable|set|change|toggle|turn|run|execute|browse|navigate|go)",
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
    ]
    verb_count = sum(1 for v in action_verbs if v in lower)
    if verb_count >= 3:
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
