"""
Phase 1: Screen State Awareness

Captures and describes the current screen state for LLM planning context.
Combines:
  - Active app / window title (via macOS APIs or ScreenEye)
  - OCR text visible on screen (via pytesseract)
  - YOLO-detected UI element bounding boxes
  - Accessibility snapshot (macOS System Events)
  - Browser DOM + accessibility summaries (Playwright)
  - Optional AI vision description

This module gives the LLM "eyes" — it knows what's on screen before
generating automation plans, dramatically improving accuracy.
"""
from __future__ import annotations

import base64
import io
import json
import os
import platform
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Callable

try:
    import pyautogui
except Exception:
    pyautogui = None

try:
    from PIL import Image
except Exception:
    Image = None

try:
    import pytesseract  # type: ignore
except Exception:
    pytesseract = None

try:
    import mss
except Exception:
    mss = None

DEFAULT_ACCESSIBILITY_ENABLED = str(os.getenv("SECRETARY_ACCESSIBILITY_ENABLED", "true")).strip().lower() in (
    "true", "1", "yes", "on",
)
DEFAULT_DOM_ENABLED = str(os.getenv("SECRETARY_DOM_ENABLED", "true")).strip().lower() in (
    "true", "1", "yes", "on",
)
ACCESSIBILITY_MAX_ITEMS = int(os.getenv("SECRETARY_ACCESSIBILITY_MAX_ITEMS", "30") or "30")
DOM_MAX_ITEMS = int(os.getenv("SECRETARY_DOM_MAX_ITEMS", "30") or "30")


@dataclass
class UIButton:
    text: str = ""
    x: int = 0
    y: int = 0
    confidence: float = 0.0

@dataclass
class UIInput:
    placeholder: str = ""
    x: int = 0
    y: int = 0
    confidence: float = 0.0

@dataclass
class UIIcon:
    name: str = ""
    x: int = 0
    y: int = 0
    confidence: float = 0.0

@dataclass
class UIMenu:
    label: str = ""
    x: int = 0
    y: int = 0
    confidence: float = 0.0

@dataclass
class UIWindow:
    title: str = ""
    app: str = ""
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0

@dataclass
class ScreenState:
    """Snapshot of the current screen state."""
    app_name: str = ""
    window_title: str = ""
    visible_text: List[str] = field(default_factory=list)
    ui_elements: List[Dict[str, Any]] = field(default_factory=list)
    buttons: List[UIButton] = field(default_factory=list)
    inputs: List[UIInput] = field(default_factory=list)
    icons: List[UIIcon] = field(default_factory=list)
    menus: List[UIMenu] = field(default_factory=list)
    windows: List[UIWindow] = field(default_factory=list)
    accessibility: Dict[str, List[str]] = field(default_factory=dict)
    dom: Dict[str, Any] = field(default_factory=dict)
    browser_accessibility: Dict[str, Any] = field(default_factory=dict)
    screen_size: Tuple[int, int] = (0, 0)
    timestamp: float = 0.0
    ai_description: str = ""
    screenshot_b64: str = ""  # compressed JPEG for LLM vision

    def to_prompt_context(self, include_image: bool = False, max_text_items: int = 40) -> str:
        """Format screen state as text context for LLM planning prompts."""
        lines: List[str] = []
        lines.append("=== CURRENT SCREEN STATE ===")
        lines.append(f"Active App: {self.app_name or 'Unknown'}")
        lines.append(f"Window Title: {self.window_title or 'Unknown'}")
        lines.append(f"Screen Size: {self.screen_size[0]}x{self.screen_size[1]}")

        if self.visible_text:
            deduplicated = _deduplicate_text(self.visible_text)
            truncated = deduplicated[:max_text_items]
            lines.append(f"Visible Text on Screen ({len(truncated)} items):")
            for t in truncated:
                lines.append(f"  - \"{t}\"")

        if self.buttons:
            lines.append(f"Buttons ({len(self.buttons)}):")
            for b in self.buttons[:12]:
                lines.append(f"  - {b.text or '(unnamed)'} at ({b.x},{b.y}) conf={b.confidence:.0%}")
        if self.inputs:
            lines.append(f"Inputs ({len(self.inputs)}):")
            for i in self.inputs[:12]:
                lines.append(f"  - {i.placeholder or '(input)'} at ({i.x},{i.y}) conf={i.confidence:.0%}")
        if self.icons:
            lines.append(f"Icons ({len(self.icons)}):")
            for ic in self.icons[:12]:
                lines.append(f"  - {ic.name or '(icon)'} at ({ic.x},{ic.y}) conf={ic.confidence:.0%}")
        if self.menus:
            lines.append(f"Menus ({len(self.menus)}):")
            for m in self.menus[:12]:
                lines.append(f"  - {m.label or '(menu)'} at ({m.x},{m.y}) conf={m.confidence:.0%}")
        if self.windows:
            lines.append(f"Windows ({len(self.windows)}):")
            for w in self.windows[:6]:
                lines.append(f"  - {w.app or 'App'}: {w.title or '(untitled)'} size={w.width}x{w.height}")
        elif self.ui_elements:
            lines.append(f"Detected UI Elements ({len(self.ui_elements)}):")
            for elem in self.ui_elements[:15]:
                label = elem.get("label", elem.get("class", "element"))
                conf = elem.get("confidence", 0)
                x, y = elem.get("x", 0), elem.get("y", 0)
                lines.append(f"  - {label} at ({x},{y}) conf={conf:.0%}")

        ax = self.accessibility or {}
        dom = self.dom or {}
        bax = self.browser_accessibility or {}

        structured_buttons = _dedupe_list(
            [b.text for b in self.buttons]
            + ax.get("buttons", [])
            + dom.get("buttons", [])
            + bax.get("buttons", [])
        )
        structured_inputs = _dedupe_list(
            [i.placeholder for i in self.inputs]
            + ax.get("inputs", [])
            + dom.get("inputs", [])
            + bax.get("inputs", [])
        )
        structured_links = _dedupe_list(
            ax.get("links", []) + dom.get("links", []) + bax.get("links", [])
        )

        if structured_buttons:
            lines.append(f"Structured Buttons: {structured_buttons[:12]}")
        if structured_inputs:
            lines.append(f"Structured Inputs: {structured_inputs[:12]}")
        if structured_links:
            lines.append(f"Structured Links: {structured_links[:12]}")

        if ax:
            if ax.get("buttons") or ax.get("inputs") or ax.get("links"):
                lines.append("Accessibility Snapshot:")
                if ax.get("buttons"):
                    lines.append(f"  - AX Buttons: {ax.get('buttons', [])[:12]}")
                if ax.get("inputs"):
                    lines.append(f"  - AX Inputs: {ax.get('inputs', [])[:12]}")
                if ax.get("links"):
                    lines.append(f"  - AX Links: {ax.get('links', [])[:12]}")

        if dom:
            lines.append("DOM Snapshot:")
            url = str(dom.get("url", "") or "").strip()
            title = str(dom.get("title", "") or "").strip()
            if url:
                lines.append(f"  - URL: {url}")
            if title:
                lines.append(f"  - Title: {title}")
            if dom.get("buttons"):
                lines.append(f"  - DOM Buttons: {dom.get('buttons', [])[:12]}")
            if dom.get("inputs"):
                lines.append(f"  - DOM Inputs: {dom.get('inputs', [])[:12]}")
            if dom.get("links"):
                lines.append(f"  - DOM Links: {dom.get('links', [])[:12]}")

        if bax:
            if bax.get("buttons") or bax.get("inputs") or bax.get("links"):
                lines.append("Browser Accessibility Snapshot:")
                if bax.get("buttons"):
                    lines.append(f"  - AX Buttons: {bax.get('buttons', [])[:12]}")
                if bax.get("inputs"):
                    lines.append(f"  - AX Inputs: {bax.get('inputs', [])[:12]}")
                if bax.get("links"):
                    lines.append(f"  - AX Links: {bax.get('links', [])[:12]}")

        if self.ai_description:
            lines.append(f"AI Scene Description: {self.ai_description}")

        lines.append("=== END SCREEN STATE ===")
        return "\n".join(lines)

    def to_dict(self) -> Dict[str, Any]:
        def _trim_list(val: Any, limit: int = 30) -> Any:
            if isinstance(val, list):
                return val[:limit]
            return val

        def _trim_map(src: Dict[str, Any]) -> Dict[str, Any]:
            out: Dict[str, Any] = {}
            for k, v in (src or {}).items():
                out[str(k)] = _trim_list(v)
            return out

        return {
            "app_name": self.app_name,
            "window_title": self.window_title,
            "visible_text": self.visible_text[:50],
            "ui_elements": self.ui_elements[:20],
            "buttons": [b.__dict__ for b in self.buttons[:20]],
            "inputs": [i.__dict__ for i in self.inputs[:20]],
            "icons": [ic.__dict__ for ic in self.icons[:20]],
            "menus": [m.__dict__ for m in self.menus[:20]],
            "windows": [w.__dict__ for w in self.windows[:10]],
            "accessibility": _trim_map(self.accessibility),
            "dom": _trim_map(self.dom),
            "browser_accessibility": _trim_map(self.browser_accessibility),
            "screen_size": list(self.screen_size),
            "timestamp": self.timestamp,
            "ai_description": self.ai_description,
        }


def _deduplicate_text(items: List[str]) -> List[str]:
    """Remove near-duplicate OCR fragments."""
    seen: set = set()
    result: List[str] = []
    for item in items:
        key = item.strip().lower()
        if not key or len(key) < 2:
            continue
        if key in seen:
            continue
        # Skip if this is a substring of an already-seen item
        is_sub = False
        for s in seen:
            if key in s or s in key:
                is_sub = True
                break
        if is_sub:
            continue
        seen.add(key)
        result.append(item.strip())
    return result


def _dedupe_list(items: List[str]) -> List[str]:
    seen: set = set()
    result: List[str] = []
    for item in items or []:
        text = str(item or "").strip()
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


class ScreenStateCapture:
    """
    Captures the current screen state using available perception tools.

    Usage:
        capture = ScreenStateCapture(desktop_controller=dc)
        state = capture.capture()
        prompt_context = state.to_prompt_context()
    """

    # Compression settings for LLM vision
    VISION_MAX_DIM = int(os.getenv("SECRETARY_VISION_MAX_DIM", "1024") or "1024")
    VISION_JPEG_QUALITY = int(os.getenv("SECRETARY_VISION_JPEG_QUALITY", "65") or "65")

    def __init__(
        self,
        desktop_controller: Any = None,
        enable_ocr: bool = True,
        enable_yolo: bool = True,
        enable_ai_description: bool = False,
        enable_accessibility: Optional[bool] = None,
        enable_dom: Optional[bool] = None,
        browser_state_provider: Optional[Callable[[], Dict[str, Any]]] = None,
    ) -> None:
        self._desktop = desktop_controller
        self._enable_ocr = enable_ocr
        self._enable_yolo = enable_yolo
        self._enable_ai_description = enable_ai_description
        self._enable_accessibility = DEFAULT_ACCESSIBILITY_ENABLED if enable_accessibility is None else bool(enable_accessibility)
        self._enable_dom = DEFAULT_DOM_ENABLED if enable_dom is None else bool(enable_dom)
        self._browser_state_provider = browser_state_provider

    def capture(self, include_screenshot_b64: bool = False) -> ScreenState:
        """Take a full snapshot of the current screen state."""
        state = ScreenState(timestamp=time.time())

        # 1) Active app / window
        app_info = self._get_active_app()
        state.app_name = app_info.get("app_name", "")
        state.window_title = app_info.get("window_title", "")

        # 2) Screenshot
        screenshot = self._take_screenshot()
        if screenshot is not None:
            state.screen_size = screenshot.size
            # 3-6) Parallel perception: OCR, YOLO, Vision LLM
            try:
                from concurrent.futures import ThreadPoolExecutor
            except Exception:
                ThreadPoolExecutor = None  # type: ignore
            
            if ThreadPoolExecutor is not None:
                with ThreadPoolExecutor(max_workers=4) as ex:
                    fut_ocr = ex.submit(self._extract_text, screenshot) if self._enable_ocr else None
                    fut_yolo = ex.submit(self._detect_ui_elements, screenshot) if self._enable_yolo else None
                    fut_comp = ex.submit(self._compress_screenshot, screenshot) if (include_screenshot_b64 or self._enable_ai_description) else None
                    
                    if fut_ocr is not None:
                        try:
                            state.visible_text = fut_ocr.result(timeout=8)
                        except Exception:
                            state.visible_text = []
                    if fut_yolo is not None:
                        try:
                            state.ui_elements = fut_yolo.result(timeout=8)
                        except Exception:
                            state.ui_elements = []
                    if fut_comp is not None:
                        try:
                            state.screenshot_b64 = fut_comp.result(timeout=6)
                        except Exception:
                            state.screenshot_b64 = ""
                    
                    if self._enable_ai_description and state.screenshot_b64:
                        try:
                            fut_desc = ex.submit(self._describe_screen, state.screenshot_b64, screenshot.size)
                            state.ai_description = fut_desc.result(timeout=12)
                        except Exception:
                            state.ai_description = ""
            else:
                # Fallback sequential
                if self._enable_ocr:
                    state.visible_text = self._extract_text(screenshot)
                if self._enable_yolo:
                    state.ui_elements = self._detect_ui_elements(screenshot)
                if include_screenshot_b64 or self._enable_ai_description:
                    state.screenshot_b64 = self._compress_screenshot(screenshot)
                if self._enable_ai_description and state.screenshot_b64:
                    state.ai_description = self._describe_screen(state.screenshot_b64, screenshot.size)

        if self._enable_accessibility:
            try:
                state.accessibility = self._extract_accessibility_snapshot()
            except Exception:
                state.accessibility = {}

        if self._enable_dom and self._browser_state_provider:
            try:
                browser_state = self._browser_state_provider()
                if isinstance(browser_state, dict):
                    state.dom = browser_state.get("dom", {}) or {}
                    state.browser_accessibility = browser_state.get("accessibility", {}) or {}
            except Exception:
                state.dom = {}
                state.browser_accessibility = {}

        self._populate_ui_model(state)
        return state

    def capture_lightweight(self) -> ScreenState:
        """Quick capture: just app info + OCR, no YOLO or vision."""
        state = ScreenState(timestamp=time.time())
        app_info = self._get_active_app()
        state.app_name = app_info.get("app_name", "")
        state.window_title = app_info.get("window_title", "")
        screenshot = self._take_screenshot()
        if screenshot is not None:
            state.screen_size = screenshot.size
            if self._enable_ocr:
                state.visible_text = self._extract_text(screenshot)
        if self._enable_accessibility:
            try:
                state.accessibility = self._extract_accessibility_snapshot()
            except Exception:
                state.accessibility = {}
        if self._enable_dom and self._browser_state_provider:
            try:
                browser_state = self._browser_state_provider()
                if isinstance(browser_state, dict):
                    state.dom = browser_state.get("dom", {}) or {}
                    state.browser_accessibility = browser_state.get("accessibility", {}) or {}
            except Exception:
                state.dom = {}
                state.browser_accessibility = {}
        return state

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _get_active_app() -> Dict[str, str]:
        """Get the currently active application and window title."""
        if platform.system() != "Darwin":
            return {"app_name": "Unknown", "window_title": "Unknown"}
        try:
            from AppKit import NSWorkspace  # type: ignore
            from Quartz import (  # type: ignore
                CGWindowListCopyWindowInfo,
                kCGWindowListOptionOnScreenOnly,
                kCGNullWindowID,
            )
            ws = NSWorkspace.sharedWorkspace()
            app = ws.frontmostApplication()
            app_name = app.localizedName() or "Unknown"
            pid = app.processIdentifier()
            window_title = "Unknown"
            window_list = CGWindowListCopyWindowInfo(
                kCGWindowListOptionOnScreenOnly, kCGNullWindowID
            )
            for win in window_list:
                if win.get("kCGWindowOwnerPID") == pid:
                    title = win.get("kCGWindowName")
                    if title:
                        window_title = str(title)
                        break
            try:
                bundle_id = ""
                if hasattr(app, "bundleIdentifier"):
                    bid = app.bundleIdentifier()
                    if isinstance(bid, str):
                        bundle_id = bid
            except Exception:
                bundle_id = ""
            if str(app_name) == "Electron":
                if "Spotify" in window_title or (bundle_id and "com.spotify.client" in bundle_id):
                    app_name = "Spotify"

            return {"app_name": str(app_name), "window_title": window_title}
        except Exception:
            # Fallback using osascript
            try:
                result = subprocess.run(
                    [
                        "osascript",
                        "-e",
                        'tell application "System Events" to get name of first application process whose frontmost is true',
                    ],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                app_name = (result.stdout or "").strip() or "Unknown"
                if app_name == "Electron":
                    try:
                        bid_proc = subprocess.run(
                            [
                                "osascript",
                                "-e",
                                'tell application "System Events" to get bundle identifier of first application process whose frontmost is true',
                            ],
                            capture_output=True,
                            text=True,
                            timeout=3,
                        )
                        bundle_id = (bid_proc.stdout or "").strip()
                        if "com.spotify.client" in bundle_id:
                            app_name = "Spotify"
                    except Exception:
                        pass
                return {"app_name": app_name, "window_title": "Unknown"}
            except Exception:
                return {"app_name": "Unknown", "window_title": "Unknown"}

    @staticmethod
    def _extract_accessibility_snapshot() -> Dict[str, List[str]]:
        if platform.system() != "Darwin":
            return {}
        try:
            max_items = max(5, int(ACCESSIBILITY_MAX_ITEMS or 30))
            script = f"""
tell application \"System Events\"
  set frontApp to first application process whose frontmost is true

  set btnNames to {{}}
  set btns to buttons of frontApp
  set btnCount to count of btns
  repeat with i from 1 to btnCount
    if i > {max_items} then exit repeat
    try
      set end of btnNames to name of item i of btns
    end try
  end repeat

  set tfNames to {{}}
  set tfs to text fields of frontApp
  set tfCount to count of tfs
  repeat with i from 1 to tfCount
    if i > {max_items} then exit repeat
    try
      set v to value of item i of tfs
      if v is not missing value then
        set end of tfNames to v as string
      else
        set end of tfNames to name of item i of tfs
      end if
    end try
  end repeat

  set taNames to {{}}
  set tas to text areas of frontApp
  set taCount to count of tas
  repeat with i from 1 to taCount
    if i > {max_items} then exit repeat
    try
      set end of taNames to name of item i of tas
    end try
  end repeat

  set linkNames to {{}}
  try
    set links to links of frontApp
    set linkCount to count of links
    repeat with i from 1 to linkCount
      if i > {max_items} then exit repeat
      try
        set end of linkNames to name of item i of links
      end try
    end repeat
  end try

  return \"BUTTONS=\" & (btnNames as string) & \"\\nINPUTS=\" & (tfNames as string) & \"\\nTEXTAREAS=\" & (taNames as string) & \"\\nLINKS=\" & (linkNames as string)
end tell
"""
            result = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=3,
            )
            output = (result.stdout or "").strip()
            if not output:
                return {}

            def _parse_list(raw: str) -> List[str]:
                raw = raw.strip()
                if not raw:
                    return []
                parts = []
                for p in raw.split(","):
                    p = p.strip().strip('"').strip("'")
                    if p:
                        parts.append(p)
                return _dedupe_list(parts)[:max_items]

            parsed: Dict[str, List[str]] = {}
            for line in output.splitlines():
                if "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip().lower()
                value = value.strip()
                if key == "buttons":
                    parsed["buttons"] = _parse_list(value)
                elif key == "inputs":
                    parsed["inputs"] = _parse_list(value)
                elif key == "textareas":
                    parsed["inputs"] = _parse_list(value) if not parsed.get("inputs") else _dedupe_list(parsed.get("inputs", []) + _parse_list(value))[:max_items]
                elif key == "links":
                    parsed["links"] = _parse_list(value)
            return parsed
        except Exception:
            return {}

    @staticmethod
    def _take_screenshot() -> Optional[Any]:
        """Take a screenshot, preferring mss for speed."""
        try:
            if mss is not None and Image is not None:
                with mss.mss() as sct:
                    mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                    shot = sct.grab(mon)
                    return Image.frombytes("RGB", shot.size, shot.rgb)
        except Exception:
            pass
        try:
            if pyautogui is not None:
                return pyautogui.screenshot().convert("RGB")
        except Exception:
            pass
        return None

    @staticmethod
    def _extract_text(screenshot: Any) -> List[str]:
        """Run OCR on screenshot and return unique text fragments."""
        if pytesseract is None:
            return []
        try:
            data = pytesseract.image_to_data(
                screenshot, output_type=pytesseract.Output.DICT, config="--psm 11"
            )
            texts: List[str] = []
            n = len(data.get("text", []))
            for i in range(n):
                word = str(data["text"][i] or "").strip()
                conf = int(data.get("conf", [0])[i] or 0)
                if word and conf > 40 and len(word) >= 2:
                    texts.append(word)
            # Group consecutive words into phrases
            phrases = _group_ocr_words_into_phrases(data)
            # Combine individual words + phrases, deduplicate
            combined = list(set(phrases + texts))
            return combined[:80]
        except Exception:
            return []

    def _detect_ui_elements(self, screenshot: Any) -> List[Dict[str, Any]]:
        if self._desktop is None:
            return []
        try:
            model = self._desktop._get_yolo_model()
            if model is None:
                return []
            device = self._desktop.SECRETARY_YOLO_DEVICE or None
            conf = self._desktop.SECRETARY_YOLO_CONF
            results = model.predict(screenshot, device=device, conf=conf, verbose=False)
            if not results or not getattr(results[0], "boxes", None):
                return []
            boxes = results[0].boxes
            elements: List[Dict[str, Any]] = []
            xyxy = boxes.xyxy
            if hasattr(xyxy, "cpu"):
                xyxy = xyxy.cpu().numpy()
            elif hasattr(xyxy, "numpy"):
                xyxy = xyxy.numpy()
            confs = boxes.conf
            if hasattr(confs, "cpu"):
                confs = confs.cpu().numpy()
            elif hasattr(confs, "numpy"):
                confs = confs.numpy()
            cls_ids = boxes.cls
            if hasattr(cls_ids, "cpu"):
                cls_ids = cls_ids.cpu().numpy()
            elif hasattr(cls_ids, "numpy"):
                cls_ids = cls_ids.numpy()
            names = getattr(results[0], "names", {}) or {}
            max_boxes = self._desktop.SECRETARY_YOLO_MAX_BOXES
            ocr_enabled = str(os.getenv("SECRETARY_ELEMENT_OCR_ENABLED", "true")).strip().lower() in ("true", "1", "yes", "on")
            w, h = (screenshot.size if hasattr(screenshot, "size") else (0, 0))
            for idx in range(min(len(xyxy), max_boxes)):
                x1, y1, x2, y2 = [int(v) for v in xyxy[idx][:4]]
                cx = (x1 + x2) // 2
                cy = (y1 + y2) // 2
                c = float(confs[idx]) if idx < len(confs) else 0.0
                cls_id = int(cls_ids[idx]) if idx < len(cls_ids) else -1
                nm = str(names.get(cls_id, "element"))
                elem: Dict[str, Any] = {
                    "class": nm,
                    "label": nm,
                    "x": cx,
                    "y": cy,
                    "x1": x1,
                    "y1": y1,
                    "x2": x2,
                    "y2": y2,
                    "confidence": c,
                }
                if ocr_enabled and Image is not None and pytesseract is not None and w and h:
                    rx1 = max(0, min(x1, w - 1))
                    ry1 = max(0, min(y1, h - 1))
                    rx2 = max(0, min(x2, w))
                    ry2 = max(0, min(y2, h))
                    if rx2 > rx1 and ry2 > ry1:
                        try:
                            crop = screenshot.crop((rx1, ry1, rx2, ry2))
                            texts = self._extract_text(crop) or []
                            if texts:
                                elem["text"] = str(texts[0])[:80]
                        except Exception:
                            pass
                elements.append(elem)
            return elements
        except Exception:
            return []

    def _populate_ui_model(self, state: ScreenState) -> None:
        buttons: List[UIButton] = []
        inputs: List[UIInput] = []
        icons: List[UIIcon] = []
        menus: List[UIMenu] = []
        windows: List[UIWindow] = []
        if state.app_name or state.window_title:
            w = UIWindow(title=state.window_title, app=state.app_name, x=0, y=0, width=state.screen_size[0], height=state.screen_size[1])
            windows.append(w)
        for elem in state.ui_elements or []:
            cls = str(elem.get("class") or elem.get("label") or "").lower()
            tx = str(elem.get("text", "") or "").strip()
            x = int(elem.get("x", 0))
            y = int(elem.get("y", 0))
            conf = float(elem.get("confidence", 0.0))
            if "button" in cls or (tx and tx.lower() in ("play", "pause", "stop", "next", "previous")):
                buttons.append(UIButton(text=tx or cls, x=x, y=y, confidence=conf))
            elif "input" in cls or "textbox" in cls or "search" in cls or (tx and "search" in tx.lower()):
                inputs.append(UIInput(placeholder=tx or cls, x=x, y=y, confidence=conf))
            elif "menu" in cls:
                menus.append(UIMenu(label=tx or cls, x=x, y=y, confidence=conf))
            elif "icon" in cls or ("button" not in cls and tx == "" and cls):
                icons.append(UIIcon(name=cls, x=x, y=y, confidence=conf))
        state.buttons = buttons
        state.inputs = inputs
        state.icons = icons
        state.menus = menus
        state.windows = windows

    def _compress_screenshot(self, screenshot: Any) -> str:
        """Compress screenshot to base64 JPEG for LLM vision."""
        if Image is None:
            return ""
        try:
            img = screenshot
            w, h = img.size
            max_dim = self.VISION_MAX_DIM
            if max_dim > 0 and (w > max_dim or h > max_dim):
                scale = float(max_dim) / float(max(w, h))
                nw = max(1, int(w * scale))
                nh = max(1, int(h * scale))
                img = img.resize((nw, nh))
            buf = io.BytesIO()
            quality = max(20, min(95, self.VISION_JPEG_QUALITY))
            img.save(buf, format="JPEG", quality=quality, optimize=True)
            return base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            return ""

    def _describe_screen(self, screenshot_b64: str, original_size: Tuple[int, int]) -> str:
        """Use Ollama vision model to describe what's on screen."""
        if not screenshot_b64:
            return ""
        try:
            import urllib.request

            base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
            model = (
                os.getenv("OLLAMA_VISION_MODEL", "").strip()
                or os.getenv("OLLAMA_MODEL_NAME", "").strip()
                or "llava"
            )
            prompt = (
                f"Screenshot size: {original_size[0]}x{original_size[1]}. "
                "Briefly describe what application is shown, what page/view is visible, "
                "and list the main interactive elements you can see (buttons, menus, text fields, "
                "navigation items). Be concise — max 4 sentences."
            )
            payload = {
                "model": model,
                "stream": False,
                "messages": [
                    {
                        "role": "system",
                        "content": "You are a screen description assistant. Describe UI elements concisely.",
                    },
                    {
                        "role": "user",
                        "content": prompt,
                        "images": [screenshot_b64],
                    },
                ],
            }
            req = urllib.request.Request(
                f"{base_url}/api/chat",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = resp.read()
            decoded = json.loads(body.decode("utf-8"))
            message = decoded.get("message") or {}
            return str(message.get("content") or "").strip()[:500]
        except Exception:
            return ""


def _group_ocr_words_into_phrases(data: Dict[str, Any]) -> List[str]:
    """Group OCR words that are on the same line into short phrases."""
    phrases: List[str] = []
    n = len(data.get("text", []))
    current_phrase: List[str] = []
    last_line = -1
    last_block = -1

    for i in range(n):
        word = str(data["text"][i] or "").strip()
        conf = int(data.get("conf", [0])[i] or 0)
        line_num = int(data.get("line_num", [0])[i] or 0)
        block_num = int(data.get("block_num", [0])[i] or 0)

        if not word or conf < 40:
            if current_phrase:
                phrase = " ".join(current_phrase)
                if len(phrase) >= 3:
                    phrases.append(phrase)
                current_phrase = []
            continue

        if line_num != last_line or block_num != last_block:
            if current_phrase:
                phrase = " ".join(current_phrase)
                if len(phrase) >= 3:
                    phrases.append(phrase)
                current_phrase = []

        current_phrase.append(word)
        last_line = line_num
        last_block = block_num

    if current_phrase:
        phrase = " ".join(current_phrase)
        if len(phrase) >= 3:
            phrases.append(phrase)

    return phrases
