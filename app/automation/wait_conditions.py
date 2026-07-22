"""
Phase 3: Wait / Assert Primitives

Reliable building blocks that let the agent (or any automation caller)
wait for the screen to reach an expected state before proceeding.

Without these, automation is "fire and forget" — you click a button but
never confirm the expected UI actually appeared.  With these primitives
the agent can:

  • wait_for_text("Search")      — poll until "Search" is visible on screen
  • wait_for_app("Spotify")      — poll until Spotify is the frontmost app
  • wait_for_change(old_state)   — poll until the screen looks different
  • assert_text_visible("Play")  — immediate check, raise on failure
  • assert_app_active("Chrome")  — immediate check, raise on failure
  • retry_action(fn, condition)  — repeat an action until a condition is met

All polling functions accept a ``timeout`` (seconds) and ``interval``
(poll frequency).  They return a ``WaitResult`` with success/failure,
elapsed time, and the final screen state for further inspection.

Integration:
    - TaskAgent uses these in ``_handle_agent_action()`` for wait_for_text,
      wait_for_app, assert_text, assert_app actions from the LLM.
    - The dispatcher can also expose them as first-class desktop actions.
    - Any caller can import them directly for scripted automation.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.automation.screen_state import ScreenState, ScreenStateCapture


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------

@dataclass
class WaitResult:
    """Outcome of a wait / assert operation."""
    success: bool
    elapsed_ms: float = 0.0
    message: str = ""
    polls: int = 0
    final_state: Optional[ScreenState] = None

    def __str__(self) -> str:
        status = "✓" if self.success else "✗"
        return f"[{status}] {self.message} ({self.elapsed_ms:.0f}ms, {self.polls} polls)"


# ---------------------------------------------------------------------------
# Condition helpers (pure functions that evaluate a ScreenState)
# ---------------------------------------------------------------------------

def _text_matches(state: ScreenState, text: str, exact: bool = False) -> bool:
    """Check whether *text* appears in the screen's visible text."""
    if not text:
        return True
    target = text.strip()
    if not target:
        return True

    for item in state.visible_text:
        if exact:
            if item.strip() == target:
                return True
        else:
            if target.lower() in item.lower():
                return True

    # Also check window title (often contains useful context)
    if not exact and target.lower() in (state.window_title or "").lower():
        return True

    return False


def _any_text_matches(state: ScreenState, texts: List[str], exact: bool = False) -> bool:
    """Return True if *any* of the given texts is visible."""
    return any(_text_matches(state, t, exact=exact) for t in texts)


def _all_texts_match(state: ScreenState, texts: List[str], exact: bool = False) -> bool:
    """Return True if *all* of the given texts are visible."""
    return all(_text_matches(state, t, exact=exact) for t in texts)


def _app_matches(state: ScreenState, app_name: str) -> bool:
    """Check whether the active app matches *app_name* (case-insensitive)."""
    if not app_name:
        return True
    target = app_name.strip().lower()
    current = (state.app_name or "").strip().lower()
    # Allow partial match — "Spotify" matches "Spotify Premium" etc.
    return target in current or current in target


def _state_changed(state: ScreenState, reference_hash: str) -> bool:
    """Check whether the current state differs from a reference hash."""
    current_hash = _hash_screen(state)
    return current_hash != reference_hash


def _element_visible(state: ScreenState, label: str, min_confidence: float = 0.3) -> bool:
    """Check whether a YOLO-detected UI element with *label* is present."""
    target = label.strip().lower()
    for elem in state.ui_elements:
        elem_label = str(elem.get("label", "")).lower()
        conf = float(elem.get("confidence", 0))
        if target in elem_label and conf >= min_confidence:
            return True
    return False


def _regex_matches(state: ScreenState, pattern: str) -> bool:
    """Check whether any visible text matches a regex pattern."""
    try:
        compiled = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return False
    for item in state.visible_text:
        if compiled.search(item):
            return True
    if compiled.search(state.window_title or ""):
        return True
    return False


def _hash_screen(state: ScreenState) -> str:
    """Quick hash of screen state for change detection."""
    parts = [state.app_name or "", state.window_title or ""]
    # Use more text items and include coordinates/size if available to detect layout shifts
    parts.extend(sorted(state.visible_text[:50]))
    if state.ui_elements:
        parts.append(str(len(state.ui_elements)))
    return "|".join(parts)


# ---------------------------------------------------------------------------
# Core polling loop
# ---------------------------------------------------------------------------

def _poll_until(
    condition: Callable[[ScreenState], bool],
    capture: ScreenStateCapture,
    timeout: float = 10.0,
    interval: float = 0.5,
    description: str = "condition",
    lightweight: bool = True,
) -> WaitResult:
    """
    Generic polling loop: capture screen, check condition, repeat.

    Args:
        condition: Callable that receives a ScreenState and returns True when
                   the desired state is reached.
        capture:   ScreenStateCapture instance used for observation.
        timeout:   Max seconds to wait before declaring failure.
        interval:  Seconds between polls.
        description: Human-readable description for logging.
        lightweight: If True use capture_lightweight() (faster, OCR only).

    Returns:
        WaitResult with success=True if condition was met within timeout.
    """
    timeout = max(0.5, min(60.0, timeout))   # clamp to sane range
    interval = max(0.2, min(5.0, interval))  # clamp
    start = time.time()
    polls = 0
    last_state: Optional[ScreenState] = None

    while True:
        elapsed = time.time() - start
        if elapsed >= timeout:
            break

        # Capture
        try:
            if lightweight:
                state = capture.capture_lightweight()
            else:
                state = capture.capture()
        except Exception:
            state = ScreenState(timestamp=time.time())

        last_state = state
        polls += 1

        if condition(state):
            return WaitResult(
                success=True,
                elapsed_ms=(time.time() - start) * 1000,
                message=f"Condition met: {description}",
                polls=polls,
                final_state=state,
            )

        # Sleep before next poll (but don't overshoot timeout)
        remaining = timeout - (time.time() - start)
        if remaining > 0:
            time.sleep(min(interval, remaining))

    return WaitResult(
        success=False,
        elapsed_ms=(time.time() - start) * 1000,
        message=f"Timeout ({timeout:.1f}s) waiting for: {description}",
        polls=polls,
        final_state=last_state,
    )


# ---------------------------------------------------------------------------
# Public wait primitives
# ---------------------------------------------------------------------------

def wait_for_text(
    text: str,
    capture: Optional[ScreenStateCapture] = None,
    timeout: float = 10.0,
    interval: float = 0.5,
    exact: bool = False,
    desktop_controller: Any = None,
) -> WaitResult:
    """
    Wait until *text* is visible on screen (OCR or window title).

    Args:
        text: The text to look for (case-insensitive substring by default).
        capture: ScreenStateCapture instance (created automatically if None).
        timeout: Max seconds to wait.
        interval: Poll frequency in seconds.
        exact: If True, require an exact match instead of substring.
        desktop_controller: Passed to ScreenStateCapture if creating one.

    Returns:
        WaitResult — success=True when text is found.

    Example::

        result = wait_for_text("Search", timeout=8)
        if result.success:
            print("Search field appeared!")
    """
    cap = capture or ScreenStateCapture(
        desktop_controller=desktop_controller, enable_ocr=True, enable_yolo=False,
    )
    return _poll_until(
        condition=lambda s: _text_matches(s, text, exact=exact),
        capture=cap,
        timeout=timeout,
        interval=interval,
        description=f"text '{text}' visible",
    )


def wait_for_any_text(
    texts: List[str],
    capture: Optional[ScreenStateCapture] = None,
    timeout: float = 10.0,
    interval: float = 0.5,
    desktop_controller: Any = None,
) -> WaitResult:
    """Wait until *any* of the given texts appears on screen."""
    cap = capture or ScreenStateCapture(
        desktop_controller=desktop_controller, enable_ocr=True, enable_yolo=False,
    )
    joined = "' or '".join(texts[:5])
    return _poll_until(
        condition=lambda s: _any_text_matches(s, texts),
        capture=cap,
        timeout=timeout,
        interval=interval,
        description=f"any text: '{joined}'",
    )


def wait_for_all_texts(
    texts: List[str],
    capture: Optional[ScreenStateCapture] = None,
    timeout: float = 10.0,
    interval: float = 0.5,
    desktop_controller: Any = None,
) -> WaitResult:
    """Wait until *all* of the given texts are visible on screen."""
    cap = capture or ScreenStateCapture(
        desktop_controller=desktop_controller, enable_ocr=True, enable_yolo=False,
    )
    joined = "' and '".join(texts[:5])
    return _poll_until(
        condition=lambda s: _all_texts_match(s, texts),
        capture=cap,
        timeout=timeout,
        interval=interval,
        description=f"all texts: '{joined}'",
    )


def wait_for_app(
    app_name: str,
    capture: Optional[ScreenStateCapture] = None,
    timeout: float = 10.0,
    interval: float = 0.5,
    desktop_controller: Any = None,
) -> WaitResult:
    """
    Wait until *app_name* is the frontmost application.

    Example::

        result = wait_for_app("Spotify", timeout=5)
    """
    cap = capture or ScreenStateCapture(
        desktop_controller=desktop_controller, enable_ocr=True, enable_yolo=False,
    )
    return _poll_until(
        condition=lambda s: _app_matches(s, app_name),
        capture=cap,
        timeout=timeout,
        interval=interval,
        description=f"app '{app_name}' active",
    )


def wait_for_change(
    reference_state: Optional[ScreenState] = None,
    capture: Optional[ScreenStateCapture] = None,
    timeout: float = 10.0,
    interval: float = 0.5,
    desktop_controller: Any = None,
) -> WaitResult:
    """
    Wait until the screen looks different from *reference_state*.

    If *reference_state* is None, a snapshot is taken immediately and used
    as the baseline — so you'd call this right after performing an action
    to wait for the UI to update.

    Example::

        # Click something, then wait for the screen to change
        desktop.click_at(100, 200)
        result = wait_for_change(timeout=5)
    """
    cap = capture or ScreenStateCapture(
        desktop_controller=desktop_controller, enable_ocr=True, enable_yolo=False,
    )
    if reference_state is None:
        try:
            reference_state = cap.capture_lightweight()
        except Exception:
            reference_state = ScreenState(timestamp=time.time())

    ref_hash = _hash_screen(reference_state)
    return _poll_until(
        condition=lambda s: _state_changed(s, ref_hash),
        capture=cap,
        timeout=timeout,
        interval=interval,
        description="screen changed",
    )


def wait_for_element(
    label: str,
    capture: Optional[ScreenStateCapture] = None,
    timeout: float = 10.0,
    interval: float = 0.5,
    min_confidence: float = 0.3,
    desktop_controller: Any = None,
) -> WaitResult:
    """
    Wait until a YOLO-detected UI element with *label* appears.

    Requires a desktop_controller with a loaded YOLO model.
    Falls back to checking visible_text if YOLO is unavailable.

    Example::

        result = wait_for_element("button", timeout=8)
    """
    cap = capture or ScreenStateCapture(
        desktop_controller=desktop_controller,
        enable_ocr=True,
        enable_yolo=bool(desktop_controller),
    )
    use_yolo = bool(desktop_controller)

    def _check(s: ScreenState) -> bool:
        if use_yolo and s.ui_elements:
            return _element_visible(s, label, min_confidence)
        # Fallback: look for the label in visible text
        return _text_matches(s, label)

    return _poll_until(
        condition=_check,
        capture=cap,
        timeout=timeout,
        interval=interval,
        description=f"element '{label}' visible",
        lightweight=not use_yolo,  # full capture needed for YOLO
    )


def wait_for_regex(
    pattern: str,
    capture: Optional[ScreenStateCapture] = None,
    timeout: float = 10.0,
    interval: float = 0.5,
    desktop_controller: Any = None,
) -> WaitResult:
    """Wait until text matching *pattern* (regex) appears on screen."""
    cap = capture or ScreenStateCapture(
        desktop_controller=desktop_controller, enable_ocr=True, enable_yolo=False,
    )
    return _poll_until(
        condition=lambda s: _regex_matches(s, pattern),
        capture=cap,
        timeout=timeout,
        interval=interval,
        description=f"regex /{pattern}/",
    )


# ---------------------------------------------------------------------------
# Immediate assertions (non-polling — check once, pass or fail)
# ---------------------------------------------------------------------------

class AssertionError(Exception):
    """Raised when a screen assertion fails."""
    def __init__(self, message: str, state: Optional[ScreenState] = None):
        super().__init__(message)
        self.state = state


def assert_text_visible(
    text: str,
    capture: Optional[ScreenStateCapture] = None,
    exact: bool = False,
    desktop_controller: Any = None,
) -> WaitResult:
    """
    Assert that *text* is visible on screen **right now**.

    Does a single screen capture and checks — no polling.
    Returns WaitResult (does NOT raise; use ``raise_on_failure=True`` pattern
    by checking ``result.success``).

    Example::

        result = assert_text_visible("Playing")
        if not result.success:
            print("Play didn't start!")
    """
    cap = capture or ScreenStateCapture(
        desktop_controller=desktop_controller, enable_ocr=True, enable_yolo=False,
    )
    start = time.time()
    try:
        state = cap.capture_lightweight()
    except Exception:
        state = ScreenState(timestamp=time.time())

    found = _text_matches(state, text, exact=exact)
    elapsed = (time.time() - start) * 1000
    return WaitResult(
        success=found,
        elapsed_ms=elapsed,
        message=f"Text '{text}' {'found' if found else 'NOT found'} on screen",
        polls=1,
        final_state=state,
    )


def assert_app_active(
    app_name: str,
    capture: Optional[ScreenStateCapture] = None,
    desktop_controller: Any = None,
) -> WaitResult:
    """
    Assert that *app_name* is the frontmost app **right now**.

    Example::

        result = assert_app_active("Spotify")
    """
    cap = capture or ScreenStateCapture(
        desktop_controller=desktop_controller, enable_ocr=True, enable_yolo=False,
    )
    start = time.time()
    try:
        state = cap.capture_lightweight()
    except Exception:
        state = ScreenState(timestamp=time.time())

    found = _app_matches(state, app_name)
    elapsed = (time.time() - start) * 1000
    return WaitResult(
        success=found,
        elapsed_ms=elapsed,
        message=f"App '{app_name}' {'is' if found else 'is NOT'} active (current: '{state.app_name}')",
        polls=1,
        final_state=state,
    )


def assert_text_not_visible(
    text: str,
    capture: Optional[ScreenStateCapture] = None,
    exact: bool = False,
    desktop_controller: Any = None,
) -> WaitResult:
    """Assert that *text* is NOT visible on screen right now."""
    cap = capture or ScreenStateCapture(
        desktop_controller=desktop_controller, enable_ocr=True, enable_yolo=False,
    )
    start = time.time()
    try:
        state = cap.capture_lightweight()
    except Exception:
        state = ScreenState(timestamp=time.time())

    found = _text_matches(state, text, exact=exact)
    elapsed = (time.time() - start) * 1000
    return WaitResult(
        success=not found,
        elapsed_ms=elapsed,
        message=f"Text '{text}' {'still visible' if found else 'confirmed absent'}",
        polls=1,
        final_state=state,
    )


# ---------------------------------------------------------------------------
# Retry-action helper
# ---------------------------------------------------------------------------

def retry_action(
    action: Callable[[], str],
    condition: Callable[[ScreenState], bool],
    capture: Optional[ScreenStateCapture] = None,
    max_retries: int = 3,
    retry_delay: float = 1.0,
    condition_timeout: float = 5.0,
    condition_interval: float = 0.5,
    description: str = "retry action",
    desktop_controller: Any = None,
) -> WaitResult:
    """
    Execute *action*, then poll for *condition*.  If the condition isn't
    met within *condition_timeout*, retry the action up to *max_retries*.

    This is the key primitive that makes automation robust:
    "click the button, wait for the dialog to appear, retry if it didn't".

    Args:
        action: Callable that performs the automation step (e.g. click).
                Should return a string result message.
        condition: Callable(ScreenState) → bool that checks if the
                   expected state was reached.
        capture: ScreenStateCapture instance.
        max_retries: How many times to retry (total attempts = max_retries + 1).
        retry_delay: Seconds to wait before retrying the action.
        condition_timeout: How long to wait for the condition after each attempt.
        condition_interval: Poll frequency while waiting for the condition.
        description: Human-readable description.
        desktop_controller: Passed to ScreenStateCapture if creating one.

    Returns:
        WaitResult — success=True if condition was met after any attempt.

    Example::

        def click_play():
            desktop.click_at(100, 200)
            return "clicked"

        result = retry_action(
            action=click_play,
            condition=lambda s: _text_matches(s, "Now Playing"),
            max_retries=3,
            condition_timeout=4,
            description="click play and verify playback started",
        )
    """
    cap = capture or ScreenStateCapture(
        desktop_controller=desktop_controller, enable_ocr=True, enable_yolo=False,
    )
    start = time.time()
    total_polls = 0
    last_result: Optional[WaitResult] = None

    for attempt in range(max_retries + 1):
        # Execute the action
        try:
            action()
        except Exception:
            pass

        # Wait for condition
        wait_result = _poll_until(
            condition=condition,
            capture=cap,
            timeout=condition_timeout,
            interval=condition_interval,
            description=f"{description} (attempt {attempt + 1})",
        )
        total_polls += wait_result.polls
        last_result = wait_result

        if wait_result.success:
            return WaitResult(
                success=True,
                elapsed_ms=(time.time() - start) * 1000,
                message=f"{description} — succeeded on attempt {attempt + 1}",
                polls=total_polls,
                final_state=wait_result.final_state,
            )

        # Wait before retrying
        if attempt < max_retries:
            time.sleep(retry_delay)

    return WaitResult(
        success=False,
        elapsed_ms=(time.time() - start) * 1000,
        message=f"{description} — failed after {max_retries + 1} attempts",
        polls=total_polls,
        final_state=last_result.final_state if last_result else None,
    )


# ---------------------------------------------------------------------------
# Convenience: capture-and-check (single shot, returns enriched state)
# ---------------------------------------------------------------------------

def check_screen(
    capture: Optional[ScreenStateCapture] = None,
    desktop_controller: Any = None,
) -> ScreenState:
    """
    Capture the current screen state and return it.
    Convenience wrapper for callers that just want a quick snapshot
    without polling.
    """
    cap = capture or ScreenStateCapture(
        desktop_controller=desktop_controller, enable_ocr=True, enable_yolo=False,
    )
    try:
        return cap.capture_lightweight()
    except Exception:
        return ScreenState(timestamp=time.time())
