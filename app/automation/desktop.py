import importlib
import os
import datetime
import platform
import shutil
import subprocess
import sys
import tempfile
import base64
import io
import json
import urllib.request
import time
import re
from typing import Any, Dict, List, Optional, Tuple

try:
    import pyautogui

    pyautogui.FAILSAFE = True
except Exception:  # pragma: no cover - runtime environment dependent
    pyautogui = None

try:
    import mss
except Exception:
    mss = None

try:
    from PIL import Image
except Exception:
    Image = None

try:
    from ultralytics import YOLO as UltralyticsYOLO
except Exception:
    UltralyticsYOLO = None

_PYAUTOGUI_INSTALL_ATTEMPTED = False
_SCREENSHOT_DEPS_ATTEMPTED = False


class DesktopInputService:
    def __init__(self, host: Any) -> None:
        self._host = host

    def type_text(self, text: str, interval: float = 0.05) -> str:
        h = self._host
        unavailable = h._ensure_pyautogui()
        if unavailable:
            return unavailable
        raw_text = "" if text is None else str(text)
        if not raw_text:
            return "Typed successfully."

        if h._should_use_clipboard_typing(raw_text):
            paste_result = h._type_text_via_clipboard(raw_text)
            if paste_result is None:
                return "Typed successfully (clipboard paste)."
        try:
            pyautogui.typewrite(raw_text, interval=interval)
            return "Typed successfully."
        except Exception as e:
            return f"Error typing text: {e}"

    def click_at(self, x: int, y: int) -> str:
        h = self._host
        unavailable = h._ensure_pyautogui()
        if unavailable:
            return unavailable
        try:
            pyautogui.moveTo(x, y)
            pyautogui.click()
            return "Clicked successfully."
        except Exception as e:
            return f"Error clicking at ({x}, {y}): {e}"

    def press_hotkey(self, *keys: str) -> str:
        h = self._host
        unavailable = h._ensure_pyautogui()
        if unavailable:
            return unavailable
        try:
            pyautogui.hotkey(*keys)
            return "Hotkey pressed successfully."
        except Exception as e:
            return f"Error pressing hotkey {keys}: {e}"


_BROWSER_KEYS = ("arc", "chrome", "google chrome", "firefox", "brave", "brave browser", "safari", "edge", "microsoft edge", "opera")
_BROWSER_FALLBACK_ORDER = ("safari", "google chrome", "firefox", "brave browser", "microsoft edge", "opera", "arc")


def _is_app_installed(application: str) -> bool:
    try:
        result = subprocess.run(["open", "-Ra", application], capture_output=True, timeout=5)
        return result.returncode == 0
    except Exception:
        return False


def _fallback_installed_browser(requested: str) -> Optional[str]:
    # Called only once the requested browser has already failed to resolve
    # (see open_application below), so an installed-browser substitute keeps
    # a "search the web" / "open a browser" request working instead of
    # failing outright or triggering a slow LLM re-plan/retry loop.
    try:
        from app.automation.app_catalog import installed_apps_map

        apps = installed_apps_map()
    except Exception:
        apps = {}
    requested_key = re.sub(r"[^a-z0-9]+", " ", (requested or "").strip().lower()).strip()
    for key in _BROWSER_FALLBACK_ORDER:
        if key == requested_key:
            continue
        if key in apps:
            return apps[key]
    return None


class DesktopAppService:
    def __init__(self, host: Any) -> None:
        self._host = host

    def open_application(self, application: str) -> str:
        if not application:
            return "Error opening application: missing application name."
        try:
            system_name = platform.system()
            if system_name == "Darwin":
                target = application
                normalized = re.sub(r"[^a-z0-9]+", " ", application.strip().lower()).strip()
                if normalized in _BROWSER_KEYS and not _is_app_installed(target):
                    fallback = _fallback_installed_browser(target)
                    if fallback:
                        target = fallback
                subprocess.run(["open", "-a", target], check=True)
                application = target
                try:
                    activate_script = f'tell application "{application}" to activate'
                    subprocess.run(
                        ["osascript", "-e", activate_script],
                        check=False,
                        capture_output=True,
                        timeout=5,
                    )
                except Exception:
                    pass
            elif system_name == "Windows":
                subprocess.Popen(["cmd", "/c", "start", "", application])
            else:
                subprocess.Popen([application])
            return f"Opened application: {application}"
        except Exception as e:
            return f"Error opening application '{application}': {e}"

    def focus_application(self, application: str) -> str:
        clean_app = str(application or "").strip()
        if not clean_app:
            return "Error focusing application: missing application name."
        try:
            if platform.system() == "Darwin":
                try:
                    script = f'tell application "{clean_app}" to activate'
                    subprocess.run(
                        ["osascript", "-e", script],
                        check=True,
                        capture_output=True,
                        timeout=5,
                    )
                except Exception:
                    pass
                try:
                    ax_script = (
                        'tell application "System Events" to '
                        f'tell process "{clean_app}" to try '
                        'perform action "AXRaise" of window 1 '
                        'end try'
                    )
                    subprocess.run(
                        ["osascript", "-e", ax_script],
                        check=False,
                        capture_output=True,
                        timeout=3,
                    )
                except Exception:
                    pass
                try:
                    reopen_script = f'tell application "{clean_app}" to reopen'
                    subprocess.run(
                        ["osascript", "-e", reopen_script],
                        check=False,
                        capture_output=True,
                        timeout=3,
                    )
                except Exception:
                    pass
                return f"Focused application: {clean_app}"
            return "focus_application is only supported on macOS."
        except Exception as e:
            return f"Error focusing application '{clean_app}': {e}"

    def close_application(self, application: str) -> str:
        clean_app = str(application or "").strip()
        if not clean_app:
            return "Error closing application: missing application name."
        try:
            system_name = platform.system()
            if system_name == "Darwin":
                script = f'tell application "{clean_app}" to quit'
                subprocess.run(["osascript", "-e", script], check=True, timeout=10)
            elif system_name == "Windows":
                subprocess.run(["taskkill", "/IM", f"{clean_app}.exe", "/F"], check=True)
            else:
                subprocess.run(["pkill", "-f", clean_app], check=True)
            return f"Closed application: {clean_app}"
        except Exception as e:
            return f"Error closing application '{clean_app}': {e}"


class DesktopFileService:
    def __init__(self, host: Any) -> None:
        self._host = host

    def open_file(self, path: str) -> str:
        clean_path = str(path or "").strip()
        if not clean_path:
            return "Error opening file: missing file path."
        try:
            system_name = platform.system()
            if system_name == "Darwin":
                if self._is_image_file(clean_path):
                    try:
                        subprocess.run(["open", "-a", "Preview", clean_path], check=True)
                    except Exception:
                        subprocess.run(["open", clean_path], check=True)
                else:
                    subprocess.run(["open", clean_path], check=True)
            elif system_name == "Windows":
                subprocess.Popen(["cmd", "/c", "start", "", clean_path])
            else:
                subprocess.Popen(["xdg-open", clean_path])
            return f"Opened file: {clean_path}"
        except Exception as e:
            return f"Error opening file '{clean_path}': {e}"

    def open_url(self, url: str) -> str:
        clean_url = str(url or "").strip()
        if not clean_url:
            return "Error opening URL: missing URL."
        try:
            system_name = platform.system()
            if system_name == "Darwin":
                subprocess.run(["open", clean_url], check=True)
            elif system_name == "Windows":
                os.startfile(clean_url)
            else:
                subprocess.run(["xdg-open", clean_url], check=True)
            return f"Opened URL: {clean_url}"
        except Exception as e:
            return f"Error opening URL '{clean_url}': {e}"

    def search(self, query: str, browser: Optional[str] = None) -> str:
        """Perform a web search using the specified browser or system default."""
        clean_query = str(query or "").strip()
        if not clean_query:
            return "Error: search query is required."
        
        from urllib.parse import quote_plus
        url = f"https://www.google.com/search?q={quote_plus(clean_query)}"
        
        try:
            system_name = platform.system()
            target_browser = str(browser or "").strip().lower()
            
            if system_name == "Darwin":
                if target_browser == "safari" or "safari" in clean_query.lower():
                    # Native Safari search
                    self.open_application("Safari")
                    time.sleep(0.5)
                    # Open new window if requested or just use current
                    subprocess.run(["osascript", "-e", 'tell application "Safari" to make new document'], check=False, timeout=10)
                    self.open_url(url)
                    return f"Performed Safari search for: {clean_query}"
                
                # Default behavior for macOS: just open the URL
                self.open_url(url)
                return f"Performed search for: {clean_query}"
            
            # Windows/Linux
            self.open_url(url)
            return f"Performed search for: {clean_query}"
        except Exception as e:
            return f"Error performing search: {e}"

    def take_screenshot(self, open_after: bool = True, path: Optional[str] = None) -> str:
        h = self._host
        unavailable = h._ensure_screenshot_ready()
        if unavailable:
            return "Screenshot dependencies are installing. Try again in a moment."

        def _resolve_target_path(target: Optional[str]) -> str:
            ts = datetime.datetime.now().strftime("%Y-%m-%d %H.%M.%S")
            default_name = f"Screenshot {ts}.png"
            if not target:
                temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".png")
                return temp_file.name
            clean = os.path.expanduser(str(target).strip())
            if os.path.isdir(clean):
                return os.path.join(clean, default_name)
            lower = clean.lower()
            if lower.endswith((".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tiff", ".webp")):
                return clean
            return f"{clean}.png"

        try:
            target_path = _resolve_target_path(path)
            screenshot = pyautogui.screenshot()
            screenshot.save(target_path)
            if open_after:
                open_result = self.open_file(target_path)
                if open_result.startswith("Error"):
                    return f"{target_path} (open failed: {open_result})"
            return f"{target_path} (opened)" if open_after else target_path
        except Exception as e:
            message = str(e)
            if "pyscreeze" in message.lower() or "pillow" in message.lower():
                fallback = self._take_screenshot_fallback()
                if fallback:
                    if open_after:
                        open_result = self.open_file(fallback)
                        if open_result.startswith("Error"):
                            return f"{fallback} (open failed: {open_result})"
                    return f"{fallback} (opened)" if open_after else fallback
                deps_error = h._ensure_screenshot_ready()
                if deps_error:
                    return "Screenshot dependencies are installing. Try again in a moment."
                try:
                    target_path = _resolve_target_path(path)
                    screenshot = pyautogui.screenshot()
                    screenshot.save(target_path)
                    if open_after:
                        open_result = self.open_file(target_path)
                        if open_result.startswith("Error"):
                            return f"{target_path} (open failed: {open_result})"
                    return f"{target_path} (opened)" if open_after else target_path
                except Exception as exc:
                    return f"Error taking screenshot: {exc}"
            fallback = self._take_screenshot_fallback()
            if fallback:
                if open_after:
                    open_result = self.open_file(fallback)
                    if open_result.startswith("Error"):
                        return f"{fallback} (open failed: {open_result})"
                return f"{fallback} (opened)" if open_after else fallback
            return f"Error taking screenshot: {e}"

    def create_directory(self, name: str, path: str = "~/Desktop") -> str:
        try:
            dir_name = str(name or "").strip()
            if not dir_name:
                return "Error: Directory name is required."

            base_path = os.path.expanduser(str(path or "~/Desktop").strip())
            full_path = os.path.join(base_path, dir_name)
            os.makedirs(full_path, exist_ok=True)
            return f"Created directory: {full_path}"
        except Exception as e:
            return f"Error creating directory '{name}': {e}"

    @staticmethod
    def _is_image_file(path: str) -> bool:
        lowered = path.lower()
        return any(lowered.endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tiff", ".webp"))

    @staticmethod
    def _take_screenshot_fallback() -> Optional[str]:
        system_name = platform.system()
        if system_name == "Darwin":
            try:
                temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".png")
                subprocess.run(["screencapture", "-x", temp_file.name], check=True)
                return temp_file.name
            except Exception:
                return None
        return None


class DesktopMediaService:
    def __init__(self, host: Any) -> None:
        self._host = host

    def play_music(self, application: Any = None, playlist: Any = None, query: Any = None) -> str:
        h = self._host
        app = (application or "").lower().strip()
        q = (playlist or query or "").strip()

        if platform.system() == "Darwin":
            result = h._music_url_scheme(app, "play", q)
            if result:
                return result

            result = h._music_applescript_control(app, "play", q)
            if result:
                return result

            if not q:
                result = h._music_media_key()
                if result:
                    return result

            if app:
                result = h._music_open_and_control(app, "play")
                if result:
                    return result

            if h.SECRETARY_VISION_ENABLED:
                result = h._music_ai_vision_control(app, "play")
                if result:
                    return result

        return "Unable to start music."

    def stop_music(self, application: Optional[str] = None) -> str:
        h = self._host
        clean_app = str(application or "").strip()
        system_name = platform.system()
        errors_encountered: List[str] = []

        try:
            if system_name == "Darwin":
                result = h._music_applescript_control(clean_app, action="pause")
                if result and not result.startswith("Error"):
                    return result
                if result:
                    errors_encountered.append(result)

                result = h._music_media_key()
                if result and not result.startswith("Error"):
                    return result
                if result:
                    errors_encountered.append(result)

                if h.SECRETARY_VISION_ENABLED:
                    result = h._music_ai_vision_control(clean_app, action="pause")
                    if result and not result.startswith("Error"):
                        return result
                    if result:
                        errors_encountered.append(result)

                if errors_encountered:
                    return f"Error stopping music. Tried multiple methods: {'; '.join(errors_encountered[:3])}"
                return "Error stopping music: no controllable media app was found."

            result = h._music_media_key()
            if result and not result.startswith("Error"):
                return result

            if h.SECRETARY_VISION_ENABLED:
                result = h._music_ai_vision_control(clean_app, action="pause")
                if result and not result.startswith("Error"):
                    return result

            return "Sent media play/pause key."
        except Exception as e:
            return f"Error stopping music: {e}"

    def set_volume(self, level: Optional[int] = None, delta: Optional[int] = None) -> str:
        try:
            system_name = platform.system()
            if system_name != "Darwin":
                return "Error: Volume control is only supported on macOS."
            current = 50
            try:
                result = subprocess.run(
                    ["osascript", "-e", "output volume of (get volume settings)"],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=10,
                )
                current = int(result.stdout.strip() or "50")
            except Exception:
                pass
            target = current
            if delta is not None:
                try:
                    target = int(current + int(delta))
                except Exception:
                    return "Error: delta must be an integer."
            if level is not None:
                try:
                    target = int(level)
                except Exception:
                    return "Error: level must be an integer."
            target = max(0, min(100, target))
            script = f"set volume output volume {target}"
            subprocess.run(["osascript", "-e", script], check=True, timeout=10)
            return f"Set volume to {target}"
        except Exception as e:
            return f"Error setting volume: {e}"


class DesktopController:
    """
    Controls desktop actions using PyAutoGUI. All actions require explicit user approval.
    """
    
    # AI Vision Configuration
    SECRETARY_VISION_ENABLED = os.getenv("SECRETARY_VISION_ENABLED", "false").lower() in ("true", "1", "yes", "on")
    SECRETARY_VISION_MAX_DIM = int(os.getenv("SECRETARY_VISION_MAX_DIM", "1024") or "1024")
    SECRETARY_VISION_JPEG_QUALITY = int(os.getenv("SECRETARY_VISION_JPEG_QUALITY", "65") or "65")
    SECRETARY_VISION_MIN_CONF = float(os.getenv("SECRETARY_VISION_MIN_CONF", "0.25") or "0.25")
    SECRETARY_CORNER_COLOR_MIN_SCORE = float(os.getenv("SECRETARY_CORNER_COLOR_MIN_SCORE", "55") or "55")
    SECRETARY_USE_MSS = os.getenv("SECRETARY_USE_MSS", "true").lower() in ("true", "1", "yes", "on")
    SECRETARY_YOLO_ENABLED = os.getenv("SECRETARY_YOLO_ENABLED", "true").lower() in ("true", "1", "yes", "on")
    SECRETARY_YOLO_MODEL = os.getenv("SECRETARY_YOLO_MODEL", "yolov8n.pt")
    SECRETARY_YOLO_DEVICE = os.getenv("SECRETARY_YOLO_DEVICE", "").strip()
    SECRETARY_YOLO_CONF = float(os.getenv("SECRETARY_YOLO_CONF", "0.25") or "0.25")
    SECRETARY_YOLO_MAX_BOXES = int(os.getenv("SECRETARY_YOLO_MAX_BOXES", "20") or "20")
    SECRETARY_YOLO_RETRY_FRAMES = int(os.getenv("SECRETARY_YOLO_RETRY_FRAMES", "0") or "0")
    SECRETARY_YOLO_RETRY_INTERVAL = float(os.getenv("SECRETARY_YOLO_RETRY_INTERVAL", "0.3") or "0.3")
    SECRETARY_CLIP_ENABLED = os.getenv("SECRETARY_CLIP_ENABLED", "false").lower() in ("true", "1", "yes", "on")
    SECRETARY_CLIP_MODEL = os.getenv("SECRETARY_CLIP_MODEL", "ViT-B-32")
    SECRETARY_CLIP_DEVICE = os.getenv("SECRETARY_CLIP_DEVICE", "").strip()
    SECRETARY_OWL_VIT_ENABLED = os.getenv("SECRETARY_OWL_VIT_ENABLED", "false").lower() in ("true", "1", "yes", "on")
    SECRETARY_OWL_VIT_MODEL = os.getenv("SECRETARY_OWL_VIT_MODEL", "google/owlvit-base-patch32")
    SECRETARY_OWL_VIT_DEVICE = os.getenv("SECRETARY_OWL_VIT_DEVICE", "").strip()
    SECRETARY_OWL_VIT_MIN_SCORE = float(os.getenv("SECRETARY_OWL_VIT_MIN_SCORE", "0.12") or "0.12")
    SECRETARY_OWL_VIT_RELATIVE_RATIO = float(os.getenv("SECRETARY_OWL_VIT_RELATIVE_RATIO", "0.7") or "0.7")

    def __init__(self):
        self._clip_model = None
        self._clip_preprocess = None
        self._clip_tokenizer = None
        self._clip_device = None
        self._clip_cache = {}
        self._owl_model = None
        self._owl_processor = None
        self._owl_device = None
        self._element_memory = {}
        # _element_memory_screen_hash is no longer used for global invalidation,
        # but we keep it for now if needed, or just ignore it.
        self._element_memory_screen_hash = None
        self._input_service = DesktopInputService(self)
        self._app_service = DesktopAppService(self)
        self._file_service = DesktopFileService(self)
        self._media_service = DesktopMediaService(self)
    
    def _install_packages(self, packages: List[str]) -> Optional[str]:
        if not packages:
            return None
        try:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--upgrade", *packages],
                capture_output=True,
                text=True,
                check=False,
            )
        except Exception as exc:
            return str(exc)
        if result.returncode == 0:
            return None
        output = (result.stderr or result.stdout or "").strip()
        return output[:400] if output else "pip install failed"

    def _ensure_pyautogui(self) -> Optional[str]:
        global pyautogui, _PYAUTOGUI_INSTALL_ATTEMPTED
        if pyautogui is not None:
            return None
        if _PYAUTOGUI_INSTALL_ATTEMPTED:
            return "Error: pyautogui is not installed."
        _PYAUTOGUI_INSTALL_ATTEMPTED = True
        install_error = self._install_packages(["pyautogui", "pyscreeze", "pillow"])
        if install_error:
            return f"Error: pyautogui auto-install failed: {install_error}"
        try:
            pyautogui = importlib.import_module("pyautogui")
            pyautogui.FAILSAFE = True
            return None
        except Exception as exc:
            return f"Error: pyautogui import failed after install: {exc}"

    def _ensure_screenshot_ready(self) -> Optional[str]:
        if pyautogui is None:
            unavailable = self._ensure_pyautogui()
            if unavailable:
                return unavailable
        try:
            importlib.import_module("pyscreeze")
            importlib.import_module("PIL")
            return None
        except Exception:
            deps_error = self._ensure_screenshot_deps()
            if deps_error:
                return deps_error
        try:
            importlib.invalidate_caches()
            importlib.import_module("pyscreeze")
            importlib.import_module("PIL")
            return None
        except Exception as exc:
            return f"Error: screenshot dependencies still unavailable: {exc}"

    def _ensure_screenshot_deps(self) -> Optional[str]:
        global _SCREENSHOT_DEPS_ATTEMPTED
        if _SCREENSHOT_DEPS_ATTEMPTED:
            return "Error: screenshot dependencies are unavailable."
        _SCREENSHOT_DEPS_ATTEMPTED = True
        install_error = self._install_packages(["pyscreeze", "pillow"])
        if install_error:
            return f"Error: screenshot dependency install failed: {install_error}"
        try:
            importlib.invalidate_caches()
            importlib.import_module("pyscreeze")
            return None
        except Exception as exc:
            return f"Error: screenshot dependency import failed: {exc}"

    def type_text(self, text: str, interval: float = 0.05):
        return self._input_service.type_text(text, interval=interval)

    def click_at(self, x: int, y: int):
        return self._input_service.click_at(x, y)

    def press_hotkey(self, *keys):
        return self._input_service.press_hotkey(*keys)

    def _ensure_numpy(self) -> Optional[str]:
        try:
            return None
        except Exception:
            error = self._install_packages(["numpy"])
            if error:
                return f"Error: numpy install failed: {error}"
            try:
                importlib.invalidate_caches()
                importlib.import_module("numpy")
                return None
            except Exception as exc:
                return f"Error: numpy import failed: {exc}"

    def _ensure_cv2(self) -> Optional[str]:
        try:
            return None
        except Exception:
            error = self._install_packages(["opencv-python-headless"])
            if error:
                # Fallback to opencv-python if headless fails
                error = self._install_packages(["opencv-python"])
                if error:
                    return f"Error: opencv install failed: {error}"
            try:
                importlib.invalidate_caches()
                importlib.import_module("cv2")
                return None
            except Exception as exc:
                return f"Error: cv2 import failed: {exc}"

    @staticmethod
    def _parse_color_string(color: str) -> Optional["tuple[int,int,int]"]:
        name = (str(color or "").strip().lower())
        named = {
            "red": (255, 0, 0),
            "green": (0, 255, 0),
            "blue": (0, 0, 255),
            "yellow": (255, 255, 0),
            "orange": (255, 165, 0),
            "purple": (128, 0, 128),
            "pink": (255, 192, 203),
            "black": (0, 0, 0),
            "white": (255, 255, 255),
            "gray": (128, 128, 128),
            "grey": (128, 128, 128),
        }
        if name in named:
            return named[name]
        if name.startswith("#") and len(name) == 7:
            try:
                r = int(name[1:3], 16)
                g = int(name[3:5], 16)
                b = int(name[5:7], 16)
                return (r, g, b)
            except Exception:
                return None
        return None

    def _create_color_mask(self, arr, color_str: str, tolerance: int = 40):
        """
        Creates a boolean mask for the given color string using perceptual heuristics
        for common names, or strict RGB tolerance for hex codes.
        """
        import numpy as np
        color = color_str.lower().strip()
        # Convert to int16 to avoid overflow/underflow during arithmetic
        arr_int = arr.astype(np.int16)
        r, g, b = arr_int[:, :, 0], arr_int[:, :, 1], arr_int[:, :, 2]

        if color in ("red", "redish"):
            # Red dominant: High R, significantly higher than G and B
            # macOS close button is approx (255, 95, 87)
            # Also detect bright red buttons with relaxed tolerance
            bright_red = (r > 180) & (r > (g + 50)) & (r > (b + 50))
            standard_red = (r > 160) & (r > (g + 40)) & (r > (b + 40))
            return bright_red | standard_red
        elif color in ("green", "greenish"):
            return (g > 160) & (g > (r + 40)) & (g > (b + 40))
        elif color in ("blue", "blueish"):
            return (b > 160) & (b > (r + 40)) & (b > (g + 40))
        elif color in ("yellow", "yellowish"):
            # High R and G, low B
            return (r > 160) & (g > 160) & (b < 100) & (np.abs(r - g) < 60)
        elif color in ("white",):
            return (r > 240) & (g > 240) & (b > 240)
        elif color in ("black",):
            return (r < 30) & (g < 30) & (b < 30)
        elif color in ("gray", "grey"):
            # Low saturation, medium brightness
            return (np.abs(r - g) < 20) & (np.abs(g - b) < 20) & (np.abs(r - b) < 20) & (r > 50) & (r < 200)

        # Fallback to strict hex/tuple matching
        target = self._parse_color_string(color)
        if target:
            tr, tg, tb = target
            return (np.abs(r - tr) <= tolerance) & (np.abs(g - tg) <= tolerance) & (np.abs(b - tb) <= tolerance)
        
        return np.zeros(r.shape, dtype=bool)

    def move_to_color_target(self, color: str, click: bool = False, tolerance: int = 40, min_area: int = 300) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        np_error = self._ensure_numpy()
        if np_error:
            return np_error
        try:
            import numpy as np  # type: ignore
            shot = pyautogui.screenshot()
            shot = shot.convert("RGB")
            arr = np.array(shot)
            
            mask = self._create_color_mask(arr, color, tolerance)
            count = int(mask.sum())
            if count < int(min_area):
                vx, vy, vconf, _ = self._ai_locate_point(f"the {color} button or icon")
                min_conf = self.SECRETARY_VISION_MIN_CONF
                if vx is not None and vy is not None and vconf >= min_conf:
                    pyautogui.moveTo(vx, vy, duration=0.25)
                    if click:
                        pyautogui.click()
                    action = "Clicked" if click else "Moved"
                    return f"{action} at ({vx}, {vy}) for color '{color}' (vision confidence {vconf:.1%})."
                return "Error: target color region not found."
            ys, xs = np.nonzero(mask)
            cy = int(np.mean(ys))
            cx = int(np.mean(xs))
            pyautogui.moveTo(cx, cy, duration=0.25)
            if click:
                pyautogui.click()
            action = "Clicked" if click else "Moved"
            return f"{action} at ({cx}, {cy}) for color '{color}'."
        except Exception as e:
            return f"Error locating color target: {e}"

    def _intelligent_find_button(self, arr, color: str, corner: str, tolerance: int = 40) -> tuple:
        """
        Intelligent button detection using color, shape, and position analysis.
        Returns (x, y, confidence) or (None, None, 0) if not found.
        """
        import numpy as np
        h, w = arr.shape[:2]
        
        # Create color mask with relaxed tolerance for initial detection
        mask = self._create_color_mask(arr, color, tolerance + 20)
        
        # Apply corner quadrant filtering
        corner_key = corner.strip().lower().replace(" ", "_")
        if corner_key == "top_left":
            mask[h // 2 :, :] = False
            mask[:, w // 2 :] = False
        elif corner_key == "top_right":
            mask[h // 2 :, :] = False
            mask[:, : w // 2] = False
        elif corner_key == "bottom_left":
            mask[: h // 2, :] = False
            mask[:, w // 2 :] = False
        elif corner_key == "bottom_right":
            mask[: h // 2, :] = False
            mask[:, : w // 2] = False
        
        # Find connected components
        ys, xs = np.nonzero(mask)
        if ys.size == 0:
            return None, None, 0
        
        # Analyze each connected component
        visited = np.zeros(mask.shape, dtype=bool)
        anchor_y = 0 if corner_key.startswith("top") else (h - 1)
        anchor_x = 0 if corner_key.endswith("left") else (w - 1)
        
        best_candidate = None
        best_score = 0
        
        # Sort by distance from corner anchor
        dists = (ys - anchor_y) ** 2 + (xs - anchor_x) ** 2
        order = np.argsort(dists)
        
        for idx in order[:200]:  # Check top 200 candidates for performance
            sy, sx = int(ys[idx]), int(xs[idx])
            if visited[sy, sx] or not mask[sy, sx]:
                continue
                
            # Find connected component
            comp_pixels = []
            queue = [(sy, sx)]
            visited[sy, sx] = True
            
            while queue and len(comp_pixels) < 2000:  # Limit component size
                py, px = queue.pop(0)
                comp_pixels.append((py, px))
                
                # Check 4-connected neighbors (faster than 8-connected)
                for dy, dx in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
                    ny, nx = py + dy, px + dx
                    if 0 <= ny < mask.shape[0] and 0 <= nx < mask.shape[1]:
                        if not visited[ny, nx] and mask[ny, nx]:
                            visited[ny, nx] = True
                            queue.append((ny, nx))
            
            if len(comp_pixels) < 15:  # Too small
                continue
                
            # Analyze component properties
            ys_c = np.array([p[0] for p in comp_pixels])
            xs_c = np.array([p[1] for p in comp_pixels])
            
            min_y, max_y = int(ys_c.min()), int(ys_c.max())
            min_x, max_x = int(xs_c.min()), int(xs_c.max())
            
            bb_h = max_y - min_y + 1
            bb_w = max_x - min_x + 1
            area = len(comp_pixels)
            
            # Skip if bounding box is too large (likely background)
            if bb_w > w // 3 or bb_h > h // 3:
                continue
                
            aspect = bb_w / float(bb_h) if bb_h > 0 else 0.0
            fill_ratio = area / float(bb_w * bb_h) if bb_w * bb_h > 0 else 0.0
            
            # Calculate centroid
            centroid_y = int(ys_c.mean())
            centroid_x = int(xs_c.mean())
            
            # Scoring system
            score = 0
            
            # Distance from corner (closer is better)
            distance_score = 1.0 / (1.0 + np.sqrt(dists[idx]) / 100.0)
            score += distance_score * 30
            
            # Shape score (button-like characteristics)
            if 0.6 <= aspect <= 1.4:  # Roughly square/circular
                score += 25
            if 0.4 <= fill_ratio <= 0.9:  # Reasonable fill
                score += 20
                
            # Size score (not too small, not too large)
            if 25 <= area <= 500:  # Reasonable button size
                score += 15
                
            # Color intensity score (check actual color values at centroid)
            if 0 <= centroid_y < h and 0 <= centroid_x < w:
                r_val, g_val, b_val = arr[centroid_y, centroid_x]
                if color.lower() == "red" and r_val > g_val + 30 and r_val > b_val + 30:
                    score += 15  # Increased for red buttons
                    # Bonus for bright red (like macOS close button)
                    if r_val > 200 and g_val < 100 and b_val < 100:
                        score += 10
                elif color.lower() == "green" and g_val > r_val + 30 and g_val > b_val + 30:
                    score += 10
                elif color.lower() == "blue" and b_val > r_val + 30 and b_val > g_val + 30:
                    score += 10
            
            # Button-specific scoring for small red buttons
            if color.lower() == "red" and 15 <= area <= 200:  # Small button size
                # Check if it's roughly circular/square (common for close buttons)
                if 0.7 <= aspect <= 1.3:
                    score += 20
                # Check for consistent color within the component
                if len(comp_pixels) > 0:
                    color_variance = np.var([arr[py, px][0] for py, px in comp_pixels])
                    if color_variance < 100:  # Consistent color
                        score += 10
            
            # Position consistency score (prefer top-left area for top-left corner)
            if corner_key == "top_left":
                position_score = (1.0 - centroid_x / w) * (1.0 - centroid_y / h)
            elif corner_key == "top_right":
                position_score = (centroid_x / w) * (1.0 - centroid_y / h)
            elif corner_key == "bottom_left":
                position_score = (1.0 - centroid_x / w) * (centroid_y / h)
            else:  # bottom_right
                position_score = (centroid_x / w) * (centroid_y / h)
            score += position_score * 10
            
            if score > best_score:
                best_score = score
                best_candidate = (centroid_x, centroid_y, score)
        
        if best_candidate:
            return best_candidate
        return None, None, 0

    def move_to_corner_color(self, color: str, corner: str, click: bool = False, tolerance: int = 40, min_area: int = 200) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        np_error = self._ensure_numpy()
        if np_error:
            return np_error
        try:
            import numpy as np  # type: ignore
            corner_key = (corner or "").strip().lower()
            valid_corners = {"top_left", "top_right", "bottom_left", "bottom_right"}
            if corner_key.replace(" ", "_") not in valid_corners:
                return "Error: corner must be one of top_left, top_right, bottom_left, bottom_right."
            
            shot = pyautogui.screenshot().convert("RGB")
            arr = np.array(shot)
            
            # Use intelligent button detection
            cx, cy, confidence = self._intelligent_find_button(arr, color, corner, tolerance)
            
            min_score = self.SECRETARY_CORNER_COLOR_MIN_SCORE
            if cx is None or float(confidence or 0) < min_score:
                instruction = f"the {color} button"
                if str(color or "").strip().lower() == "red" and corner_key.replace(" ", "_") in ("top_left", "top_right"):
                    instruction = "the red close button (small circular window control)"
                vx, vy, vconf, _ = self._ai_locate_point(instruction, corner=corner_key.replace(" ", "_"))
                min_conf = self.SECRETARY_VISION_MIN_CONF
                if vx is not None and vy is not None and vconf >= min_conf:
                    pyautogui.moveTo(vx, vy, duration=0.25)
                    if click:
                        pyautogui.click()
                    return (
                        f"{'Clicked' if click else 'Moved'} to corner {corner_key} color '{color}' at ({vx},{vy}) "
                        f"(vision confidence {vconf:.1%})."
                    )
                if cx is None or confidence == 0:
                    return self._fallback_corner_color(color, corner, click, tolerance, min_area)
            
            pyautogui.moveTo(cx, cy, duration=0.25)
            if click:
                pyautogui.click()
            return f"{'Clicked' if click else 'Moved'} to corner {corner_key} color '{color}' at ({cx},{cy}) with {confidence:.1f}% confidence."
        except Exception as e:
            return f"Error locating corner color target: {e}"
    
    def _fallback_corner_color(self, color: str, corner: str, click: bool = False, tolerance: int = 40, min_area: int = 200) -> str:
        """Original corner color detection as fallback method."""
        try:
            import numpy as np  # type: ignore
            corner_key = (corner or "").strip().lower()
            
            shot = pyautogui.screenshot().convert("RGB")
            arr = np.array(shot)
            h, w = arr.shape[:2]
            
            mask = self._create_color_mask(arr, color, tolerance)
            
            if corner_key in ("top_left", "topleft"):
                mask[h // 2 :, :] = False
                mask[:, w // 2 :] = False
            elif corner_key in ("top_right", "topright"):
                mask[h // 2 :, :] = False
                mask[:, : w // 2] = False
            elif corner_key in ("bottom_left", "bottomleft"):
                mask[: h // 2, :] = False
                mask[:, w // 2 :] = False
            else:
                mask[: h // 2, :] = False
                mask[:, : w // 2] = False
                
            ys, xs = np.nonzero(mask)
            if ys.size == 0:
                return "Error: corner color region not found."
                
            anchor_y = 0 if corner_key.startswith("top") else (h - 1)
            anchor_x = 0 if corner_key.endswith("left") else (w - 1)
            dists = (ys - anchor_y) ** 2 + (xs - anchor_x) ** 2
            nearest_idx = np.argmin(dists)
            cy = int(ys[nearest_idx])
            cx = int(xs[nearest_idx])
            
            pyautogui.moveTo(cx, cy, duration=0.25)
            if click:
                pyautogui.click()
            return f"{'Clicked' if click else 'Moved'} to corner {corner_key} color '{color}' at ({cx},{cy})."
        except Exception as e:
            return f"Error in fallback corner color detection: {e}"

    def _ensure_pytesseract(self) -> Optional[str]:
        try:
            return None
        except Exception:
            error = self._install_packages(["pytesseract"])
            if error:
                return f"Error: pytesseract install failed: {error}"
            try:
                importlib.invalidate_caches()
                importlib.import_module("pytesseract")
                return None
            except Exception as exc:
                return f"Error: pytesseract import failed: {exc}"

    def _capture_screen_image(self):
        try:
            if mss and self.SECRETARY_USE_MSS and Image is not None:
                with mss.mss() as sct:
                    mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                    shot = sct.grab(mon)
                    return Image.frombytes("RGB", shot.size, shot.rgb)
            if pyautogui:
                return pyautogui.screenshot().convert("RGB")
        except Exception:
            return None
        return None

    def _get_yolo_model(self):
        if not self.SECRETARY_YOLO_ENABLED:
            return None
        if UltralyticsYOLO is None:
            return None
        model = getattr(self, "_yolo_model", None)
        if model is None:
            try:
                model = UltralyticsYOLO(self.SECRETARY_YOLO_MODEL)
                setattr(self, "_yolo_model", model)
            except Exception:
                return None
        return model

    @staticmethod
    def _normalize_text(text: str) -> str:
        cleaned = re.sub(r"[^a-z0-9# ]+", " ", str(text or "").lower())
        return re.sub(r"\s+", " ", cleaned).strip()

    def _screen_hash_for_image(self, image) -> Optional[str]:
        try:
            import hashlib
            thumb = image.resize((32, 32)).convert("L")
            return hashlib.md5(thumb.tobytes()).hexdigest()
        except Exception:
            return None

    def _element_memory_key(self, description: str, corner: Optional[str]) -> str:
        c = (corner or "").strip().lower().replace(" ", "_")
        return f"{self._normalize_text(description)}|{c}"

    def _get_cached_element(self, description: str, corner: Optional[str], screen_hash: Optional[str], screenshot=None) -> Optional[tuple]:
        if not screen_hash:
            return None
        
        key = self._element_memory_key(description, corner)
        entry = self._element_memory.get(key)
        
        if not entry:
            return None
            
        # Handle legacy tuple format
        if isinstance(entry, tuple):
            if self._element_memory_screen_hash == screen_hash:
                return entry
            # Invalid for new screen
            del self._element_memory[key]
            return None

        # New dict format with tracking support
        cached_hash = entry.get('hash')
        x, y = entry.get('x'), entry.get('y')
        conf, method = entry.get('conf'), entry.get('method')
        patch = entry.get('patch')
        
        if cached_hash == screen_hash:
            return (x, y, conf, method)
            
        # Screen changed -> Try tracking with visual patch
        if screenshot is not None and patch is not None:
            try:
                self._ensure_cv2()
                import cv2
                import numpy as np
                
                # Convert screenshot to BGR for OpenCV
                if hasattr(screenshot, 'convert'):
                    screen_arr = np.array(screenshot.convert('RGB'))
                    screen_bgr = cv2.cvtColor(screen_arr, cv2.COLOR_RGB2BGR)
                else:
                    # Assume already numpy array? safer to fail
                    return None

                patch_arr = patch
                ph, pw = patch_arr.shape[:2]
                sh, sw = screen_bgr.shape[:2]
                
                # Search region: +/- 60 pixels around last known position
                margin = 60
                x1 = max(0, x - margin)
                y1 = max(0, y - margin)
                x2 = min(sw, x + pw + margin)
                y2 = min(sh, y + ph + margin)
                
                if x2 <= x1 or y2 <= y1:
                    del self._element_memory[key]
                    return None
                    
                search_roi = screen_bgr[y1:y2, x1:x2]
                
                # Template matching
                res = cv2.matchTemplate(search_roi, patch_arr, cv2.TM_CCOEFF_NORMED)
                min_val, max_val, min_loc, max_loc = cv2.minMaxLoc(res)
                
                if max_val >= 0.8:
                    # Found match!
                    # Location in ROI
                    loc_x, loc_y = max_loc
                    # Map back to screen coords (center of patch)
                    new_x = x1 + loc_x + pw // 2
                    new_y = y1 + loc_y + ph // 2
                    
                    # Update cache entry
                    entry['x'] = new_x
                    entry['y'] = new_y
                    entry['hash'] = screen_hash
                    # Keep original patch to avoid drift
                    
                    return (new_x, new_y, conf, "tracking")
            except Exception:
                pass
        
        # Tracking failed or no patch available
        del self._element_memory[key]
        return None

    def _set_cached_element(self, description: str, corner: Optional[str], screen_hash: Optional[str], result: tuple, screenshot=None) -> None:
        if not screen_hash:
            return
        
        # Limit cache size
        if len(self._element_memory) > 100:
             self._element_memory.clear()
        
        key = self._element_memory_key(description, corner)
        x, y, conf, method = result
        
        patch = None
        if screenshot:
            try:
                self._ensure_cv2()
                import cv2
                import numpy as np
                if hasattr(screenshot, 'convert'):
                    screen_arr = np.array(screenshot.convert('RGB'))
                    screen_bgr = cv2.cvtColor(screen_arr, cv2.COLOR_RGB2BGR)
                    
                    # Crop 64x64 patch around (x,y)
                    pw, ph = 64, 64
                    sh, sw = screen_bgr.shape[:2]
                    
                    x1 = max(0, int(x - pw // 2))
                    y1 = max(0, int(y - ph // 2))
                    x2 = min(sw, int(x + pw // 2))
                    y2 = min(sh, int(y + ph // 2))
                    
                    if x2 > x1 and y2 > y1:
                        patch = screen_bgr[y1:y2, x1:x2]
            except Exception:
                pass
        
        self._element_memory[key] = {
            'x': int(x),
            'y': int(y),
            'conf': float(conf),
            'method': str(method),
            'hash': screen_hash,
            'patch': patch
        }

    def _text_match_score(self, needle: str, candidate: str) -> float:
        n = self._normalize_text(needle)
        c = self._normalize_text(candidate)
        if not n or not c:
            return 0.0
        if n == c:
            return 1.0
        if len(n) >= 4 and n in c:
            return 0.92
        if len(c) >= 4 and c in n:
            return 0.75
        n_tokens = {t for t in n.split(" ") if len(t) >= 2}
        c_tokens = {t for t in c.split(" ") if len(t) >= 2}
        if not n_tokens or not c_tokens:
            return 0.0
        overlap = float(len(n_tokens & c_tokens)) / float(max(1, len(n_tokens)))
        if overlap >= 0.75:
            return 0.8
        if overlap >= 0.5:
            return 0.62
        if overlap >= 0.34:
            return 0.46
        return 0.0

    @staticmethod
    def _corner_anchor(corner: Optional[str], width: int, height: int) -> Tuple[int, int]:
        ck = str(corner or "").strip().lower().replace(" ", "_")
        if ck == "top_left":
            return 0, 0
        if ck == "top_right":
            return width, 0
        if ck == "bottom_left":
            return 0, height
        if ck == "bottom_right":
            return width, height
        return width // 2, height // 2

    @staticmethod
    def _within_corner_region(x: int, y: int, width: int, height: int, corner: Optional[str]) -> bool:
        ck = str(corner or "").strip().lower().replace(" ", "_")
        if not ck:
            return True
        x_cut = int(width * 0.55)
        y_cut = int(height * 0.45)
        if ck == "top_left":
            return x <= (width - x_cut) and y <= y_cut
        if ck == "top_right":
            return x >= x_cut and y <= y_cut
        if ck == "bottom_left":
            return x <= (width - x_cut) and y >= (height - y_cut)
        if ck == "bottom_right":
            return x >= x_cut and y >= (height - y_cut)
        return True

    @staticmethod
    def _crop_region(img, x: int, y: int, radius: int = 42):
        w, h = img.size
        x0 = max(0, int(x - radius))
        y0 = max(0, int(y - radius))
        x1 = min(w, int(x + radius))
        y1 = min(h, int(y + radius))
        return img.crop((x0, y0, x1, y1))

    def _safe_screen_size(self, fallback_w: int, fallback_h: int) -> Tuple[int, int]:
        try:
            sw, sh = pyautogui.size()
            sw = int(sw)
            sh = int(sh)
            if sw > 0 and sh > 0:
                return sw, sh
        except Exception:
            pass
        return int(fallback_w), int(fallback_h)

    def _image_to_screen_coords(self, x: int, y: int, image_size: Tuple[int, int]) -> Tuple[int, int]:
        iw, ih = int(image_size[0]), int(image_size[1])
        sw, sh = self._safe_screen_size(iw, ih)
        if iw <= 0 or ih <= 0:
            return int(x), int(y)
        sx = int(round(float(x) * (float(sw) / float(iw))))
        sy = int(round(float(y) * (float(sh) / float(ih))))
        sx = max(0, min(sw - 1, sx))
        sy = max(0, min(sh - 1, sy))
        return sx, sy

    def _screen_to_image_coords(self, x: int, y: int, image_size: Tuple[int, int]) -> Tuple[int, int]:
        iw, ih = int(image_size[0]), int(image_size[1])
        sw, sh = self._safe_screen_size(iw, ih)
        if sw <= 0 or sh <= 0:
            return int(x), int(y)
        ix = int(round(float(x) * (float(iw) / float(sw))))
        iy = int(round(float(y) * (float(ih) / float(sh))))
        ix = max(0, min(iw - 1, ix))
        iy = max(0, min(ih - 1, iy))
        return ix, iy

    def _hover_text_verification(self, text: str, x: int, y: int, radius: int = 125) -> bool:
        try:
            import pytesseract  # type: ignore
        except Exception:
            return False
        try:
            shot = pyautogui.screenshot().convert("RGB")
            ix, iy = self._screen_to_image_coords(x, y, shot.size)
            region = self._crop_region(shot, ix, iy, radius=radius)
            extracted = str(pytesseract.image_to_string(region, config="--psm 6") or "")
            return self._text_match_score(text, extracted) >= 0.45
        except Exception:
            return False

    def _did_click_change_region(self, before_region, x: int, y: int) -> bool:
        try:
            from PIL import ImageChops, ImageStat  # type: ignore
            after = pyautogui.screenshot().convert("RGB")
            ix, iy = self._screen_to_image_coords(x, y, after.size)
            after_region = self._crop_region(after, ix, iy, radius=42)
            diff = ImageChops.difference(before_region, after_region)
            mean = ImageStat.Stat(diff).mean
            delta = float(sum(mean)) / float(max(1, len(mean)))
            return delta >= 6.0
        except Exception:
            return False

    def _rank_and_run_text_candidates(
        self,
        text: str,
        candidates: List[Tuple[int, int, float, str]],
        click: bool = False,
    ) -> Optional[str]:
        if not candidates:
            return None
        # Prefer YOLO+OCR sourced candidates, then higher confidence
        def _score(item: Tuple[int, int, float, str]) -> float:
            _, _, conf, method = item
            bias = 0.0
            m = (method or "").lower()
            if "yolo" in m and "ocr" in m:
                bias += 0.08
            elif "yolo" in m:
                bias += 0.05
            elif "ocr" in m:
                bias += 0.02
            return float(conf or 0.0) + bias
        ranked = sorted(candidates, key=_score, reverse=True)
        # Keep distinct points only.
        unique: List[Tuple[int, int, float, str]] = []
        for cx, cy, conf, method in ranked:
            duplicate = False
            for ux, uy, _, _ in unique:
                if (ux - cx) ** 2 + (uy - cy) ** 2 <= 18 ** 2:
                    duplicate = True
                    break
            if duplicate:
                continue
            unique.append((int(cx), int(cy), float(conf), str(method)))
            if len(unique) >= 3:
                break
        if not unique:
            return None

        best = unique[0]
        for cx, cy, conf, method in unique:
            pyautogui.moveTo(cx, cy, duration=0.22)
            hover_ok = self._hover_text_verification(text, cx, cy)
            if click:
                # Avoid blind clicks on unverified candidates.
                if not hover_ok:
                    continue
                before_shot = pyautogui.screenshot().convert("RGB")
                ix, iy = self._screen_to_image_coords(cx, cy, before_shot.size)
                before = self._crop_region(before_shot, ix, iy, radius=42)
                pyautogui.click()
                changed = self._did_click_change_region(before, cx, cy)
                if hover_ok or changed:
                    return (
                        f"Clicked text '{text}' at ({cx},{cy}) using {method} "
                        f"(confidence {conf:.1%}, hover_ok={str(hover_ok).lower()}, changed={str(changed).lower()})."
                    )
            else:
                if hover_ok:
                    return (
                        f"Moved to text '{text}' at ({cx},{cy}) using {method} "
                        f"(confidence {conf:.1%}, hover_ok={str(hover_ok).lower()})."
                    )
        bx, by, bconf, bmethod = best
        return (
            f"Error: found candidates for text '{text}' but none passed verification "
            f"(best at ({bx},{by}) via {bmethod}, confidence {bconf:.1%})."
        )

    def _yolo_text_candidates(
        self,
        text: str,
        corner: Optional[str] = None,
        color: Optional[str] = None,
        max_candidates: int = 3,
    ) -> Tuple[List[Tuple[int, int, float, str]], str]:
        try:
            import pytesseract  # type: ignore
        except Exception:
            return [], "ocr_unavailable"
        if not self.SECRETARY_YOLO_ENABLED:
            return [], "disabled"
        model = self._get_yolo_model()
        if model is None:
            return [], "yolo_unavailable"
        img = self._capture_screen_image()
        if img is None:
            return [], "no_screenshot"
        try:
            results = model.predict(img, device=(self.SECRETARY_YOLO_DEVICE or None), conf=self.SECRETARY_YOLO_CONF, verbose=False)
        except Exception as exc:
            return [], f"yolo_error: {exc}"
        if not results or not getattr(results[0], "boxes", None):
            return [], "no_boxes"
        boxes = results[0].boxes.xyxy
        if hasattr(boxes, "cpu"):
            boxes = boxes.cpu().numpy()
        elif hasattr(boxes, "numpy"):
            boxes = boxes.numpy()
        else:
            boxes = []

        color_key = str(color or "").strip().lower()
        shot_w, shot_h = img.size
        screen_w, screen_h = self._safe_screen_size(shot_w, shot_h)
        anchor = self._corner_anchor(corner, screen_w, screen_h)
        scored: List[Tuple[float, int, int]] = []
        for box in boxes[: max(1, self.SECRETARY_YOLO_MAX_BOXES)]:
            try:
                x1, y1, x2, y2 = [int(v) for v in box[:4]]
                crop = img.crop((x1, y1, x2, y2))
                data = pytesseract.image_to_data(crop, output_type=pytesseract.Output.DICT)
                n = len(data.get("level", []))
                bx = (x1 + x2) / 2.0
                by = (y1 + y2) / 2.0
                bdiag = max(1.0, ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5)
                for i in range(n):
                    token = str(data["text"][i] or "").strip()
                    match_score = self._text_match_score(text, token)
                    if match_score <= 0.0:
                        continue
                    lx = int(data["left"][i])
                    ty = int(data["top"][i])
                    w = int(data["width"][i])
                    h = int(data["height"][i])
                    cx = x1 + lx + (w // 2)
                    cy = y1 + ty + (h // 2)
                    sx, sy = self._image_to_screen_coords(cx, cy, img.size)
                    if corner and not self._within_corner_region(sx, sy, screen_w, screen_h, corner):
                        continue
                    conf = max(0.0, float(data.get("conf", ["0"])[i] or 0.0))
                    score = conf + (match_score * 45.0)
                    if 10 <= h <= 100 and 20 <= w <= 400:
                        score += 10.0
                    # Center proximity bonus within YOLO box — proxy for button label inside a clickable region
                    center_dist = ((cx - bx) ** 2 + (cy - by) ** 2) ** 0.5
                    center_norm = center_dist / bdiag
                    score += max(0.0, 25.0 - (center_norm * 25.0))
                    dist = ((sx - anchor[0]) ** 2 + (sy - anchor[1]) ** 2) ** 0.5
                    score += max(0.0, 80.0 - dist / 12.0)
                    if color_key:
                        try:
                            import numpy as np  # type: ignore
                            patch = self._crop_region(img, cx, cy, radius=max(20, min(70, max(w, h))))
                            arr = np.array(patch)
                            r = float(arr[:, :, 0].mean())
                            g = float(arr[:, :, 1].mean())
                            b = float(arr[:, :, 2].mean())
                            if color_key in ("green",) and g > r + 20 and g > b + 20:
                                score += 20.0
                            elif color_key in ("red",) and r > g + 20 and r > b + 20:
                                score += 20.0
                            elif color_key in ("blue",) and b > r + 20 and b > g + 20:
                                score += 20.0
                        except Exception:
                            pass
                    scored.append((score, sx, sy))
            except Exception:
                continue
        if not scored:
            return [], "text_not_found"
        scored.sort(key=lambda item: item[0], reverse=True)
        out: List[Tuple[int, int, float, str]] = []
        for score, cx, cy in scored:
            out.append((int(cx), int(cy), min(1.0, max(0.0, score / 100.0)), "yolo_ocr"))
            if len(out) >= max(1, int(max_candidates)):
                break
        return out, "yolo_ocr"

    def _yolo_text_lookup(self, text: str, corner: Optional[str] = None, color: Optional[str] = None):
        candidates, status = self._yolo_text_candidates(text, corner=corner, color=color, max_candidates=1)
        if not candidates:
            return None, None, 0.0, status
        x, y, conf, method = candidates[0]
        return x, y, conf, method
    @staticmethod
    def _truthy_env(name: str) -> bool:
        value = os.getenv(name, "")
        return str(value).strip().lower() in ("1", "true", "yes", "on")

    @staticmethod
    def _extract_json_object(text: str) -> Optional[dict]:
        raw = (text or "").strip()
        if not raw:
            return None
        start = raw.find("{")
        end = raw.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None
        candidate = raw[start : end + 1]
        try:
            obj = json.loads(candidate)
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None

    @staticmethod
    def _safe_int(value, min_value: int, max_value: int) -> Optional[int]:
        try:
            ivalue = int(float(value))
        except Exception:
            return None
        if ivalue < min_value or ivalue > max_value:
            return None
        return ivalue

    @staticmethod
    def _safe_float(value, min_value: float, max_value: float) -> Optional[float]:
        try:
            fvalue = float(value)
        except Exception:
            return None
        if fvalue < min_value:
            return min_value
        if fvalue > max_value:
            return max_value
        return fvalue

    def _ollama_base_url(self) -> str:
        preferred = os.getenv("OLLAMA_BASE_URL", "").strip()
        fallback = os.getenv("OLLAMA_FALLBACK_BASE_URL", "").strip()
        if preferred:
            return preferred
        if fallback:
            return fallback
        return "http://localhost:11434"

    def _ollama_chat_with_image(self, prompt: str, image_b64: str, timeout_s: float = 30.0) -> str:
        base_url = self._ollama_base_url().rstrip("/")
        url = f"{base_url}/api/chat"
        model = os.getenv("OLLAMA_VISION_MODEL", "").strip() or os.getenv("OLLAMA_MODEL_NAME", "").strip() or "llava"
        system = (
            "You are a GUI target locator. Return only a JSON object with keys: x, y, confidence. "
            "x and y must be integer pixel coordinates in the provided screenshot."
        )
        payload = {
            "model": model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt, "images": [image_b64]},
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = resp.read()
        decoded = json.loads(body.decode("utf-8"))
        message = decoded.get("message") or {}
        return str(message.get("content") or "").strip()

    def _ai_locate_point(self, instruction: str, corner: Optional[str] = None) -> tuple:
        if not self.SECRETARY_VISION_ENABLED and not os.getenv("OLLAMA_VISION_MODEL", "").strip():
            return None, None, 0.0, "disabled"
        unavailable = self._ensure_screenshot_ready()
        if unavailable:
            return None, None, 0.0, "no_screenshot"
        try:
            shot = pyautogui.screenshot().convert("RGB")
            orig_w, orig_h = shot.size
            w, h = orig_w, orig_h
            max_dim = self.SECRETARY_VISION_MAX_DIM
            if max_dim > 0 and (w > max_dim or h > max_dim):
                scale = float(max_dim) / float(max(w, h))
                nw = max(1, int(w * scale))
                nh = max(1, int(h * scale))
                shot = shot.resize((nw, nh))
                w, h = shot.size
            buf = io.BytesIO()
            quality = self.SECRETARY_VISION_JPEG_QUALITY
            shot.save(buf, format="JPEG", quality=max(20, min(95, quality)), optimize=True)
            image_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            corner_hint = ""
            if corner:
                corner_hint = f" Prefer targets in the {corner.strip().lower().replace('_', ' ')} corner."
            prompt = (
                f"Screenshot size: {w}x{h} pixels. You are an AI assistant that identifies UI elements. "
                f"Find the best click point for: {instruction}.{corner_hint} "
                "Analyze the screenshot carefully and identify the most likely target. "
                "For buttons, icons, and text, aim for the clickable center. "
                "Return only JSON like {\"x\":123,\"y\":456,\"confidence\":0.7,\"element_type\":\"button\",\"reason\":\"brief explanation\"}."
            )
            content = self._ollama_chat_with_image(prompt=prompt, image_b64=image_b64)
            obj = self._extract_json_object(content)
            if not obj:
                return None, None, 0.0, "ollama_vision_no_json"
            x = self._safe_int(obj.get("x"), 0, w - 1)
            y = self._safe_int(obj.get("y"), 0, h - 1)
            conf = self._safe_float(obj.get("confidence", 0.0), 0.0, 1.0) or 0.0
            if x is None or y is None:
                return None, None, 0.0, "ollama_vision_invalid"
            if w != orig_w or h != orig_h:
                mapped_x = int(round(x * (orig_w / float(w))))
                mapped_y = int(round(y * (orig_h / float(h))))
                mapped_x = max(0, min(orig_w - 1, mapped_x))
                mapped_y = max(0, min(orig_h - 1, mapped_y))
                return mapped_x, mapped_y, conf, "ollama_vision"
            return x, y, conf, "ollama_vision"
        except Exception as exc:
            error_msg = str(exc).lower()
            if "connection" in error_msg or "network" in error_msg:
                return None, None, 0.0, "ollama_vision_connection_error"
            if "timeout" in error_msg:
                return None, None, 0.0, "ollama_vision_timeout"
            if "model" in error_msg or "not found" in error_msg:
                return None, None, 0.0, "ollama_vision_model_error"
            return None, None, 0.0, f"ollama_vision_error: {exc}"

    def _ai_locate_complex_element(self, element_description: str, corner: Optional[str] = None) -> tuple:
        """Use AI to locate complex UI elements like buttons, icons, menus, etc."""
        shot = self._capture_screen_image()
        screen_hash = self._screen_hash_for_image(shot) if shot is not None else None
        cached = self._get_cached_element(str(element_description or ""), corner, screen_hash, screenshot=shot)
        if cached:
            return cached
        instruction = (
            f"the UI element described as {element_description}. "
            "Use UI hierarchy and interaction conventions to infer the best target."
        )
        x, y, conf, method = self._ai_locate_point(instruction, corner=corner)
        if x is None or y is None:
            if self.SECRETARY_OWL_VIT_ENABLED:
                ox, oy, oconf, omethod = self._owlvit_locate_element(str(element_description or ""), corner=corner)
                if ox is not None and oy is not None:
                    result = (ox, oy, oconf, omethod)
                    self._set_cached_element(str(element_description or ""), corner, screen_hash, result, screenshot=shot)
                    return result
            if self.SECRETARY_CLIP_ENABLED:
                cx, cy, cconf, cmethod = self._clip_locate_element(str(element_description or ""), corner=corner)
                result = (cx, cy, cconf, cmethod)
                self._set_cached_element(str(element_description or ""), corner, screen_hash, result, screenshot=shot)
                return result
            return x, y, conf, method
        result = (x, y, conf, "ai_complex")
        self._set_cached_element(str(element_description or ""), corner, screen_hash, result, screenshot=shot)
        return result

    def _clip_locate_element(self, description: str, corner: Optional[str] = None) -> tuple:
        try:
            import torch  # type: ignore
            import open_clip  # type: ignore
            import pytesseract
            from difflib import SequenceMatcher
        except Exception:
            return None, None, 0.0, "clip_unavailable"
        
        # 1. Load Model (Cached)
        if not hasattr(self, "_clip_model") or self._clip_model is None:
            try:
                device = (self.SECRETARY_CLIP_DEVICE or "").strip() or ("cuda" if torch.cuda.is_available() else "cpu")
                # Default to ViT-L-14 if not specified, falling back to ViT-B-32 if L-14 fails or for speed
                model_name = self.SECRETARY_CLIP_MODEL or "ViT-L-14"
                try:
                    self._clip_model, _, self._clip_preprocess = open_clip.create_model_and_transforms(model_name, pretrained="openai", device=device)
                    self._clip_tokenizer = open_clip.get_tokenizer(model_name)
                except Exception:
                    # Fallback to smaller model
                    model_name = "ViT-B-32"
                    self._clip_model, _, self._clip_preprocess = open_clip.create_model_and_transforms(model_name, pretrained="openai", device=device)
                    self._clip_tokenizer = open_clip.get_tokenizer(model_name)
                
                self._clip_device = device
                self._clip_cache = {} # {screen_hash: (candidates, embeddings, texts)}
            except Exception:
                return None, None, 0.0, "clip_init_error"

        # 2. Capture & Hash Screen
        shot = self._capture_screen_image()
        if shot is None:
            return None, None, 0.0, "clip_no_screenshot"
        
        iw, ih = shot.size
        screen_hash = self._screen_hash_for_image(shot)
        cached = self._get_cached_element(str(description or ""), corner, screen_hash, screenshot=shot)
        if cached:
            return cached

        candidates = []
        embeddings = None
        candidate_texts = []

        # 3. Check Cache
        if screen_hash in self._clip_cache:
            candidates, embeddings, candidate_texts = self._clip_cache[screen_hash]
        else:
            # 4. Generate Candidates (YOLO + Grid)
            candidates = []
            try:
                yolo_elems = self._detect_ui_elements(shot)
                for e in yolo_elems[: self.SECRETARY_YOLO_MAX_BOXES]:
                    x1, y1, x2, y2 = int(e.get("x1", 0)), int(e.get("y1", 0)), int(e.get("x2", 0)), int(e.get("y2", 0))
                    if x2 > x1 and y2 > y1:
                        candidates.append((x1, y1, x2, y2))
            except Exception:
                pass
            
            # Grid fallback
            tiles = 4
            tile_w, tile_h = iw // tiles, ih // tiles
            for ty in range(tiles):
                for tx in range(tiles):
                    candidates.append((tx * tile_w, ty * tile_h, min(iw, (tx + 1) * tile_w), min(ih, (ty + 1) * tile_h)))
            
            # Limit candidates to avoid OOM
            candidates = candidates[:64]

            # 5. Run OCR (for Hybrid Scoring)
            ocr_data = {}
            try:
                ocr_data = pytesseract.image_to_data(shot, output_type=pytesseract.Output.DICT)
            except Exception:
                pass
            
            # Map OCR text to candidates
            candidate_texts = [""] * len(candidates)
            if ocr_data and "text" in ocr_data:
                n_ocr = len(ocr_data["text"])
                for i, (cx1, cy1, cx2, cy2) in enumerate(candidates):
                    texts_in_box = []
                    for j in range(n_ocr):
                        txt = str(ocr_data["text"][j]).strip()
                        if not txt: continue
                        ox, oy, ow, oh = ocr_data["left"][j], ocr_data["top"][j], ocr_data["width"][j], ocr_data["height"][j]
                        # Simple center inclusion check
                        if cx1 <= ox + ow/2 <= cx2 and cy1 <= oy + oh/2 <= cy2:
                            texts_in_box.append(txt)
                    candidate_texts[i] = " ".join(texts_in_box)

            # 6. Compute Image Embeddings
            try:
                images = []
                for (x1, y1, x2, y2) in candidates:
                    crop = shot.crop((x1, y1, x2, y2)).convert("RGB")
                    images.append(self._clip_preprocess(crop))
                
                if images:
                    image_input = torch.stack(images).to(self._clip_device)
                    with torch.no_grad():
                        img_features = self._clip_model.encode_image(image_input)
                        embeddings = torch.nn.functional.normalize(img_features, dim=-1)
                    
                    # Update Cache (Limit size to 20 to prevent memory leaks)
                    if len(self._clip_cache) > 20:
                        self._clip_cache.clear()
                    self._clip_cache[screen_hash] = (candidates, embeddings, candidate_texts)
            except Exception:
                return None, None, 0.0, "clip_processing_error"

        if not candidates or embeddings is None:
             return None, None, 0.0, "clip_no_candidates"

        # 7. Compute Scores (Hybrid)
        try:
            text_tokens = self._clip_tokenizer([str(description or "")])
            with torch.no_grad():
                text_features = self._clip_model.encode_text(text_tokens.to(self._clip_device))
                text_features = torch.nn.functional.normalize(text_features, dim=-1)
                
                # CLIP Similarity (Cosine)
                clip_scores = (embeddings @ text_features.T).squeeze()
                if clip_scores.ndim == 0: clip_scores = clip_scores.unsqueeze(0)
                
            best_idx = -1
            best_val = -1.0
            
            for i, score in enumerate(clip_scores):
                clip_sim = float(score.item())
                
                # OCR Similarity
                ocr_sim = 0.0
                if candidate_texts[i]:
                    ocr_sim = SequenceMatcher(None, description.lower(), candidate_texts[i].lower()).ratio()
                
                # Hybrid Score: 0.6 * CLIP + 0.4 * OCR
                final_score = 0.6 * clip_sim + 0.4 * ocr_sim
                
                # Corner Penalty
                if corner:
                     cx, cy = (candidates[i][0] + candidates[i][2]) // 2, (candidates[i][1] + candidates[i][3]) // 2
                     if not self._within_corner_region(cx, cy, iw, ih, corner):
                         final_score *= 0.8

                if final_score > best_val:
                    best_val = final_score
                    best_idx = i
            
            if best_idx >= 0:
                bx1, by1, bx2, by2 = candidates[best_idx]
                cx, cy = (bx1 + bx2) // 2, (by1 + by2) // 2
                sx, sy = self._image_to_screen_coords(cx, cy, (iw, ih))
                conf = max(0.0, min(1.0, (best_val + 1.0) / 2.0)) if best_val < 0 else best_val
                result = (sx, sy, conf, "clip_hybrid")
                self._set_cached_element(str(description or ""), corner, screen_hash, result, screenshot=shot)
                return result

        except Exception:
            pass
            
        return None, None, 0.0, "clip_no_match"

    def _owlvit_locate_element(self, description: str, corner: Optional[str] = None) -> tuple:
        try:
            import torch  # type: ignore
            from transformers import OwlViTProcessor, OwlViTForObjectDetection  # type: ignore
        except Exception:
            return None, None, 0.0, "owlvit_unavailable"
        try:
            if self._owl_model is None or self._owl_processor is None:
                device = (self.SECRETARY_OWL_VIT_DEVICE or "").strip() or ("cuda" if torch.cuda.is_available() else "cpu")
                self._owl_device = device
                self._owl_processor = OwlViTProcessor.from_pretrained(self.SECRETARY_OWL_VIT_MODEL)
                self._owl_model = OwlViTForObjectDetection.from_pretrained(self.SECRETARY_OWL_VIT_MODEL).to(device)
        except Exception:
            return None, None, 0.0, "owlvit_init_error"
        shot = self._capture_screen_image()
        if shot is None:
            return None, None, 0.0, "owlvit_no_screenshot"
        iw, ih = shot.size
        screen_hash = self._screen_hash_for_image(shot)
        cached = self._get_cached_element(str(description or ""), corner, screen_hash, screenshot=shot)
        if cached:
            return cached
        try:
            inputs = self._owl_processor(text=[str(description or "")], images=shot, return_tensors="pt")
            inputs = {k: v.to(self._owl_device) if hasattr(v, "to") else v for k, v in inputs.items()}
            with torch.no_grad():
                outputs = self._owl_model(**inputs)
            target_sizes = torch.tensor([shot.size[::-1]], device=self._owl_device)
            results = self._owl_processor.post_process(outputs=outputs, target_sizes=target_sizes)
            boxes = results[0]["boxes"]
            scores = results[0]["scores"]
            best_idx = -1
            best_score = -1.0
            max_score = 0.0
            for i in range(len(scores)):
                s = float(scores[i].item())
                x1, y1, x2, y2 = [int(v.item()) for v in boxes[i]]
                cx = (x1 + x2) // 2
                cy = (y1 + y2) // 2
                if corner and not self._within_corner_region(cx, cy, iw, ih, corner):
                    s *= 0.8
                if s > max_score:
                    max_score = s
                if s > best_score:
                    best_score = s
                    best_idx = i
            accept = False
            if best_idx >= 0:
                if best_score >= self.SECRETARY_OWL_VIT_MIN_SCORE:
                    accept = True
                elif max_score > 0.0 and best_score >= (self.SECRETARY_OWL_VIT_RELATIVE_RATIO * max_score):
                    accept = True
            if best_idx >= 0 and accept:
                x1, y1, x2, y2 = [int(v.item()) for v in boxes[best_idx]]
                cx = (x1 + x2) // 2
                cy = (y1 + y2) // 2
                sx, sy = self._image_to_screen_coords(cx, cy, (iw, ih))
                conf = max(0.0, min(1.0, best_score))
                result = (sx, sy, conf, "owlvit")
                self._set_cached_element(str(description or ""), corner, screen_hash, result, screenshot=shot)
                return result
            return None, None, 0.0, "owlvit_no_match"
        except Exception:
            return None, None, 0.0, "owlvit_error"

    def _intelligent_text_detection(self, text: str, corner: Optional[str] = None, color: Optional[str] = None) -> tuple:
        """
        Enhanced text detection with visual context analysis.
        Returns (x, y, confidence, method) or (None, None, 0, "none") if not found.
        """
        try:
            import pytesseract  # type: ignore
            import numpy as np
            
            shot = pyautogui.screenshot().convert("RGB")
            proc = shot
            scale = 1
            if color:
                try:
                    import numpy as np
                    from PIL import Image
                    arr = np.array(proc)
                    r = arr[:, :, 0].astype(float)
                    g = arr[:, :, 1].astype(float)
                    b = arr[:, :, 2].astype(float)
                    mask = None
                    ck = str(color or "").strip().lower()
                    if ck.startswith("#") and len(ck) == 7:
                        tr = int(ck[1:3], 16)
                        tg = int(ck[3:5], 16)
                        tb = int(ck[5:7], 16)
                        dist = np.sqrt((r - tr) ** 2 + (g - tg) ** 2 + (b - tb) ** 2)
                        mask = dist < 80.0
                    elif ck in ("green",):
                        mask = (g > r + 20) & (g > b + 20)
                    elif ck in ("red",):
                        mask = (r > g + 20) & (r > b + 20)
                    elif ck in ("blue",):
                        mask = (b > r + 20) & (b > g + 20)
                    elif ck in ("yellow",):
                        mask = (r > 140) & (g > 140) & (b < 140)
                    elif ck in ("white",):
                        mask = (r > 200) & (g > 200) & (b > 200)
                    elif ck in ("black",):
                        mask = (r < 60) & (g < 60) & (b < 60)
                    elif ck in ("gray", "grey"):
                        mask = (np.abs(r - g) < 15) & (np.abs(g - b) < 15) & (r >= 60) & (r <= 200)
                    if mask is not None:
                        dark = (arr * 0.25).astype(np.uint8)
                        boosted = np.clip(arr * 1.2, 0, 255).astype(np.uint8)
                        arr2 = np.where(mask[..., None], boosted, dark)
                        proc = Image.fromarray(arr2)
                        scale = 2
                        proc = proc.resize((proc.size[0] * scale, proc.size[1] * scale), resample=Image.LANCZOS)
                except Exception:
                    pass
            data = pytesseract.image_to_data(proc, output_type=pytesseract.Output.DICT, config="--psm 6")
            
            targets = []
            needle = (text or "").strip().lower()
            n = int(data.get("level", [0]) and len(data["level"]))
            
            for i in range(n):
                s = str(data["text"][i] or "").strip()
                if not s:
                    continue
                
                # Fuzzy matching - allow partial matches
                if needle in s.lower() or s.lower() in needle:
                    x = int(data["left"][i] // max(1, scale))
                    y = int(data["top"][i] // max(1, scale))
                    w = int(data["width"][i] // max(1, scale))
                    h = int(data["height"][i] // max(1, scale))
                    cx = x + w // 2
                    cy = y + h // 2
                    conf = float(data.get("conf", ["0"])[i] or 0.0)
                    
                    # Enhanced scoring
                    score = conf
                    
                    # Size bonus for reasonable text size (not too small/large)
                    if 10 <= h <= 100 and 20 <= w <= 400:
                        score += 10
                    
                    # Corner proximity bonus
                    if corner:
                        corner_key = corner.strip().lower().replace(" ", "_")
                        shot_w, shot_h = shot.size
                        if corner_key == "top_left":
                            anchor = (0, 0)
                        elif corner_key == "top_right":
                            anchor = (shot_w, 0)
                        elif corner_key == "bottom_left":
                            anchor = (0, shot_h)
                        else:  # bottom_right
                            anchor = (shot_w, shot_h)
                        
                        # Distance penalty (closer to corner = better)
                        dist = np.sqrt((cx - anchor[0])**2 + (cy - anchor[1])**2)
                        distance_score = max(0, 100 - dist / 10)  # Max 100 points
                        score += distance_score
                    
                    if color:
                        try:
                            color_key = str(color or "").strip().lower()
                            if color_key:
                                x0 = max(0, x - 2)
                                y0 = max(0, y - 2)
                                x1 = min(shot.size[0], x + w + 2)
                                y1 = min(shot.size[1], y + h + 2)
                                patch = shot.crop((x0, y0, x1, y1))
                                arr = np.array(patch)
                                r = float(arr[:, :, 0].mean())
                                g = float(arr[:, :, 1].mean())
                                b = float(arr[:, :, 2].mean())
                                if color_key.startswith("#") and len(color_key) == 7:
                                    tr = int(color_key[1:3], 16)
                                    tg = int(color_key[3:5], 16)
                                    tb = int(color_key[5:7], 16)
                                    dist = ((r - tr) ** 2 + (g - tg) ** 2 + (b - tb) ** 2) ** 0.5
                                    adj = max(-40.0, 60.0 - dist / 2.0)
                                    score += adj
                                elif color_key in ("green",):
                                    if g > r + 20 and g > b + 20:
                                        score += 35
                                    else:
                                        score -= 25
                                elif color_key in ("red",):
                                    if r > g + 20 and r > b + 20:
                                        score += 35
                                    else:
                                        score -= 25
                                elif color_key in ("blue",):
                                    if b > r + 20 and b > g + 20:
                                        score += 35
                                    else:
                                        score -= 25
                                elif color_key in ("yellow",):
                                    if r > 140 and g > 140 and b < 140:
                                        score += 25
                                    else:
                                        score -= 20
                                elif color_key in ("white",):
                                    if r > 200 and g > 200 and b > 200:
                                        score += 20
                                    else:
                                        score -= 15
                                elif color_key in ("black",):
                                    if r < 60 and g < 60 and b < 60:
                                        score += 20
                                    else:
                                        score -= 15
                                elif color_key in ("gray", "grey"):
                                    if abs(r - g) < 15 and abs(g - b) < 15 and 60 <= r <= 200:
                                        score += 15
                                    else:
                                        score -= 10
                        except Exception:
                            pass
                    
                    targets.append((cx, cy, w, h, score))
            
            if not targets:
                return None, None, 0, "none"
            
            # Sort by score (highest first)
            targets.sort(key=lambda t: t[4], reverse=True)
            
            # Return best match
            best_cx, best_cy, best_w, best_h, best_score = targets[0]
            
            # Normalize score to percentage
            confidence = min(100, best_score) / 100.0
            
            return best_cx, best_cy, confidence, "ocr"
            
        except Exception as e:
            return None, None, 0, f"ocr_error: {e}"

    def _ocr_text_candidates(
        self,
        text: str,
        corner: Optional[str] = None,
        color: Optional[str] = None,
        max_candidates: int = 3,
    ) -> List[Tuple[int, int, float, str]]:
        try:
            import pytesseract  # type: ignore
            import numpy as np  # type: ignore
        except Exception:
            return []
        try:
            shot = pyautogui.screenshot().convert("RGB")
            shot_w, shot_h = shot.size
            screen_w, screen_h = self._safe_screen_size(shot_w, shot_h)
            anchor = self._corner_anchor(corner, screen_w, screen_h)
            color_key = str(color or "").strip().lower()
            data = pytesseract.image_to_data(shot, output_type=pytesseract.Output.DICT, config="--psm 6")
            n = len(data.get("level", []))
            scored: List[Tuple[float, int, int]] = []
            for i in range(n):
                token = str(data["text"][i] or "").strip()
                match = self._text_match_score(text, token)
                if match <= 0.0:
                    continue
                x = int(data["left"][i])
                y = int(data["top"][i])
                w = int(data["width"][i])
                h = int(data["height"][i])
                cx = x + (w // 2)
                cy = y + (h // 2)
                sx, sy = self._image_to_screen_coords(cx, cy, shot.size)
                if corner and not self._within_corner_region(sx, sy, screen_w, screen_h, corner):
                    continue
                conf = max(0.0, float(data.get("conf", ["0"])[i] or 0.0))
                score = conf + (match * 45.0)
                if 10 <= h <= 100 and 20 <= w <= 450:
                    score += 8.0
                dist = ((sx - anchor[0]) ** 2 + (sy - anchor[1]) ** 2) ** 0.5
                score += max(0.0, 70.0 - dist / 14.0)
                if color_key:
                    try:
                        patch = self._crop_region(shot, cx, cy, radius=max(18, min(64, max(w, h))))
                        arr = np.array(patch)
                        r = float(arr[:, :, 0].mean())
                        g = float(arr[:, :, 1].mean())
                        b = float(arr[:, :, 2].mean())
                        if color_key in ("green",) and g > r + 20 and g > b + 20:
                            score += 16.0
                        elif color_key in ("red",) and r > g + 20 and r > b + 20:
                            score += 16.0
                        elif color_key in ("blue",) and b > r + 20 and b > g + 20:
                            score += 16.0
                    except Exception:
                        pass
                scored.append((score, sx, sy))
            if not scored:
                return []
            scored.sort(key=lambda item: item[0], reverse=True)
            out: List[Tuple[int, int, float, str]] = []
            for score, cx, cy in scored:
                out.append((int(cx), int(cy), min(1.0, max(0.0, score / 100.0)), "ocr"))
                if len(out) >= max(1, int(max_candidates)):
                    break
            return out
        except Exception:
            return []

    def move_to_text_target(self, text: str, click: bool = False, corner: Optional[str] = None, color: Optional[str] = None) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        tess_error = self._ensure_pytesseract()
        if tess_error:
            return tess_error + " (Tesseract OCR binary may be required on your system.)"
        try:
            candidates: List[Tuple[int, int, float, str]] = []
            yolo_candidates, _ = self._yolo_text_candidates(text, corner=corner, color=color, max_candidates=3)
            candidates.extend(yolo_candidates)

            rf = max(0, int(self.SECRETARY_YOLO_RETRY_FRAMES))
            iv = max(0.05, float(self.SECRETARY_YOLO_RETRY_INTERVAL))
            for _ in range(rf):
                time.sleep(iv)
                extra_candidates, _ = self._yolo_text_candidates(text, corner=corner, color=color, max_candidates=2)
                candidates.extend(extra_candidates)
                if candidates:
                    break

            candidates.extend(self._ocr_text_candidates(text, corner=corner, color=color, max_candidates=3))
            cx, cy, confidence, method = self._intelligent_text_detection(text, corner, color)
            if cx is not None and cy is not None and float(confidence or 0) > 0:
                screen_w, screen_h = pyautogui.size()
                if self._within_corner_region(int(cx), int(cy), int(screen_w), int(screen_h), corner):
                    candidates.append((int(cx), int(cy), float(confidence), str(method or "ocr")))

            ranked_result = self._rank_and_run_text_candidates(text, candidates, click=click)
            if ranked_result:
                return ranked_result

            fallback = self._fallback_text_target(text, click, corner)
            if isinstance(fallback, str) and fallback.startswith("Error") and self.SECRETARY_VISION_ENABLED:
                vx, vy, vconf, _ = self._ai_locate_point(f"text '{text}'", corner=corner)
                min_conf = self.SECRETARY_VISION_MIN_CONF
                if vx is not None and vy is not None and vconf >= min_conf:
                    pyautogui.moveTo(vx, vy, duration=0.25)
                    if click:
                        pyautogui.click()
                    return f"{'Clicked' if click else 'Moved'} to text '{text}' at ({vx},{vy}) (AI vision confidence {vconf:.1%})."
            return fallback
        except Exception as e:
            return f"Could not locate '{text}' - {e}"
    
    def _fallback_text_target(self, text: str, click: bool = False, corner: Optional[str] = None) -> str:
        """Original text detection as fallback method."""
        try:
            import pytesseract  # type: ignore
            shot = pyautogui.screenshot().convert("RGB")
            data = pytesseract.image_to_data(shot, output_type=pytesseract.Output.DICT)
            targets = []
            needle = (text or "").strip().lower()
            n = int(data.get("level", [0]) and len(data["level"]))
            for i in range(n):
                s = str(data["text"][i] or "").strip()
                if not s:
                    continue
                if needle in s.lower():
                    x = int(data["left"][i])
                    y = int(data["top"][i])
                    w = int(data["width"][i])
                    h = int(data["height"][i])
                    cx = x + w // 2
                    cy = y + h // 2
                    conf = float(data.get("conf", ["0"])[i] or 0.0)
                    targets.append((cx, cy, w, h, conf))
            if not targets:
                return f"Error: text '{text}' not found."
            if corner:
                corner_key = corner.strip().lower().replace(" ", "_")
                # pick nearest to corner anchor
                shot_w, shot_h = shot.size
                if corner_key == "top_left":
                    anchor = (0, 0)
                elif corner_key == "top_right":
                    anchor = (shot_w, 0)
                elif corner_key == "bottom_left":
                    anchor = (0, shot_h)
                else:
                    anchor = (shot_w, shot_h)
                cx, cy, *_ = min(targets, key=lambda t: (t[0] - anchor[0]) ** 2 + (t[1] - anchor[1]) ** 2)
            else:
                # pick highest confidence, then largest area
                cx, cy, *_ = sorted(targets, key=lambda t: (-t[4], -(t[2] * t[3])))[0]
            pyautogui.moveTo(cx, cy, duration=0.25)
            if click:
                pyautogui.click()
            return f"{'Clicked' if click else 'Moved'} to text '{text}' at ({cx},{cy})."
        except Exception as e:
            return f"Error in fallback text detection: {e}"
    def move_to_icon_target(self, name: str, corner: Optional[str] = None, click: bool = False) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        clean = (name or "").strip().lower()
        corner_key = (corner or "").strip().lower().replace(" ", "_")
        try:
            # macOS Apple menu heuristic (always top-left)
            if platform.system() == "Darwin" and "apple" in clean:
                x, y = 20, 14
                pyautogui.moveTo(x, y, duration=0.25)
                if click:
                    pyautogui.click()
                return f"{'Clicked' if click else 'Moved'} to Apple menu icon at ({x},{y})."
            # macOS date/time heuristic
            if platform.system() == "Darwin" and any(k in clean for k in ("date", "time", "clock", "calendar")):
                self._ensure_pytesseract()
                shot = pyautogui.screenshot().convert("RGB")
                w, h = shot.size
                rx0, ry0, rx1, ry1 = w // 2, 0, w, max(20, int(h * 0.12))
                region = shot.crop((rx0, ry0, rx1, ry1))
                cx_res, cy_res = None, None
                try:
                    import pytesseract  # type: ignore
                    import re  # type: ignore

                    data = pytesseract.image_to_data(region, output_type=pytesseract.Output.DICT)
                    n = len(data.get("text", []))
                    for i in range(n):
                        txt = str(data["text"][i] or "").strip()
                        conf = float(str(data["conf"][i] or "0").split()[-1] or 0)
                        if conf < 55 or not txt:
                            continue
                        if re.search(r"\b\d{1,2}:\d{2}\b", txt) or re.search(
                            r"\b(mon|tue|wed|thu|fri|sat|sun)\b", txt, flags=re.IGNORECASE
                        ):
                            x = int(data["left"][i]) + int(data["width"][i]) // 2
                            y = int(data["top"][i]) + int(data["height"][i]) // 2
                            cx_res = rx0 + x
                            cy_res = ry0 + y
                            break
                except Exception:
                    cx_res, cy_res = None, None
                if cx_res is None or cy_res is None:
                    cx_res = max(10, w - 80)
                    cy_res = 14
                pyautogui.moveTo(int(cx_res), int(cy_res), duration=0.25)
                if click:
                    pyautogui.click()
                return f"{'Clicked' if click else 'Moved'} to {name} at ({int(cx_res)},{int(cy_res)})."
            # macOS Docker menu bar heuristic
            if platform.system() == "Darwin" and "docker" in clean:
                shot = pyautogui.screenshot().convert("RGB")
                w, h = shot.size
                cx_res = max(10, w - 180)
                cy_res = 14
                pyautogui.moveTo(int(cx_res), int(cy_res), duration=0.25)
                if click:
                    pyautogui.click()
                return f"{'Clicked' if click else 'Moved'} to icon '{name}' at ({int(cx_res)},{int(cy_res)})."

            # Try AI complex element detection when enabled (after heuristics)
            if self.SECRETARY_VISION_ENABLED:
                vx, vy, vconf, method = self._ai_locate_complex_element(clean or "icon", corner=corner_key or None)
                min_conf = self.SECRETARY_VISION_MIN_CONF
                if vx is not None and vy is not None and float(vconf or 0) >= min_conf:
                    pyautogui.moveTo(vx, vy, duration=0.25)
                    if click:
                        pyautogui.click()
                    return f"{'Clicked' if click else 'Moved'} to icon '{name}' at ({vx},{vy}) (AI vision {vconf:.1%})."

            ai_video = self._ai_click_video_target(clean, corner_key, click=click)
            if ai_video is not None:
                return ai_video

            # YOLO: choose nearest box to corner if available (generic icon guess)
            model = self._get_yolo_model()
            img = self._capture_screen_image()
            if model and img:
                results = model.predict(
                    img,
                    device=(self.SECRETARY_YOLO_DEVICE or None),
                    conf=self.SECRETARY_YOLO_CONF,
                    verbose=False,
                )
                boxes = getattr(results[0], "boxes", None)
                if boxes and getattr(boxes, "xyxy", None) is not None:
                    arr = boxes.xyxy
                    if hasattr(arr, "cpu"):
                        arr = arr.cpu().numpy()
                    elif hasattr(arr, "numpy"):
                        arr = arr.numpy()
                    shot_w, shot_h = img.size
                    if corner_key == "top_left":
                        anchor = (0, 0)
                    elif corner_key == "top_right":
                        anchor = (shot_w, 0)
                    elif corner_key == "bottom_left":
                        anchor = (0, shot_h)
                    else:
                        anchor = (shot_w, shot_h)
                    best = None
                    best_dist = None
                    for b in arr[: max(1, self.SECRETARY_YOLO_MAX_BOXES)]:
                        try:
                            x1, y1, x2, y2 = [int(v) for v in b[:4]]
                            cx = x1 + (x2 - x1) // 2
                            cy = y1 + (y2 - y1) // 2
                            dist = (cx - anchor[0]) ** 2 + (cy - anchor[1]) ** 2
                            if best is None or dist < best_dist:
                                best = (cx, cy)
                                best_dist = dist
                        except Exception:
                            continue
                    if best:
                        pyautogui.moveTo(best[0], best[1], duration=0.25)
                        if click:
                            pyautogui.click()
                        return f"{'Clicked' if click else 'Moved'} to icon '{name}' at ({best[0]},{best[1]}) using YOLO proposal."

            heuristic = self._fallback_icon_layout_target(clean, corner_key, click=click)
            if heuristic is not None:
                return heuristic
            return f"Error: icon '{name}' not found."
        except Exception as e:
            return f"Error locating icon '{name}': {e}"

    def _ai_click_video_target(self, clean_name: str, corner_key: str, click: bool = False) -> Optional[str]:
        lowered = str(clean_name or "").strip().lower()
        wants_video = any(k in lowered for k in ("video thumbnail", "first video", "video card"))
        if not wants_video:
            return None
        if not self.SECRETARY_VISION_ENABLED and not os.getenv("OLLAMA_VISION_MODEL", "").strip():
            return None
        try:
            min_conf = max(0.12, float(self.SECRETARY_VISION_MIN_CONF) * 0.7)
            prompts = [
                "the first video thumbnail on the current YouTube page",
                "the top-left clickable YouTube video card",
                "the first clickable video result that opens a watch page",
            ]
            if click:
                prompts.insert(0, "the first YouTube video thumbnail that should open a watch page")
            seen_points: List[Tuple[int, int]] = []
            for prompt in prompts:
                x, y, conf, method = self._ai_locate_point(prompt, corner=corner_key or "top_left")
                if x is None or y is None:
                    continue
                if float(conf or 0.0) < min_conf:
                    continue
                duplicate = False
                for sx, sy in seen_points:
                    if (sx - int(x)) ** 2 + (sy - int(y)) ** 2 <= 24 ** 2:
                        duplicate = True
                        break
                if duplicate:
                    continue
                seen_points.append((int(x), int(y)))
                pyautogui.moveTo(int(x), int(y), duration=0.2)
                if not click:
                    return f"Moved to icon 'video thumbnail' at ({int(x)},{int(y)}) using AI video locator (confidence {float(conf):.1%})."

                before = pyautogui.screenshot().convert("RGB")
                ix, iy = self._screen_to_image_coords(int(x), int(y), before.size)
                before_region = self._crop_region(before, ix, iy, radius=64)
                pyautogui.click()
                time.sleep(0.35)
                watch_ok = self._is_youtube_watch_url(self._read_active_url_via_clipboard())
                changed = self._did_click_change_region(before_region, int(x), int(y))
                if watch_ok:
                    return (
                        f"Clicked icon 'video thumbnail' at ({int(x)},{int(y)}) using AI video locator "
                        f"(confidence {float(conf):.1%}, watch_url=true, changed={str(changed).lower()})."
                    )
            return None
        except Exception:
            return None

    def _fallback_icon_layout_target(self, clean_name: str, corner_key: str, click: bool = False) -> Optional[str]:
        lowered = str(clean_name or "").strip().lower()
        wants_video = any(k in lowered for k in ("video thumbnail", "first video", "video card"))
        wants_result = any(k in lowered for k in ("search result", "first result", "first link"))
        if not wants_video and not wants_result:
            return None
        try:
            shot = pyautogui.screenshot().convert("RGB")
            iw, ih = shot.size
            is_right = str(corner_key or "").endswith("right")
            is_bottom = str(corner_key or "").startswith("bottom")
            if wants_video:
                ratios: List[Tuple[float, float]] = [
                    (0.28, 0.30),
                    (0.42, 0.30),
                    (0.28, 0.42),
                    (0.42, 0.42),
                    (0.56, 0.30),
                ]
                label = "video thumbnail"
            else:
                ratios = [
                    (0.20, 0.24),
                    (0.24, 0.24),
                    (0.28, 0.24),
                    (0.20, 0.30),
                    (0.24, 0.30),
                    (0.28, 0.30),
                    (0.20, 0.36),
                    (0.24, 0.36),
                    (0.28, 0.36),
                    (0.34, 0.30),
                    (0.38, 0.30),
                ]
                label = "search result"

            attempted: List[Tuple[int, int, bool]] = []
            for rx, ry in ratios:
                ax = (1.0 - rx) if is_right else rx
                ay = min(0.92, ry + 0.32) if is_bottom else ry
                ix = max(1, min(iw - 2, int(round(iw * ax))))
                iy = max(1, min(ih - 2, int(round(ih * ay))))
                sx, sy = self._image_to_screen_coords(ix, iy, shot.size)
                pyautogui.moveTo(sx, sy, duration=0.2)
                if not click:
                    return f"Moved to icon '{label}' at ({sx},{sy}) using layout heuristic."
                before = self._crop_region(shot, ix, iy, radius=64)
                pyautogui.click()
                if wants_result:
                    time.sleep(0.35)
                changed = self._did_click_change_region(before, sx, sy)
                watch_ok = False
                if wants_video:
                    time.sleep(0.35)
                    watch_ok = self._is_youtube_watch_url(self._read_active_url_via_clipboard())
                attempted.append((sx, sy, changed and (watch_ok or not wants_video)))
                if wants_video:
                    if watch_ok:
                        return (
                            f"Clicked icon '{label}' at ({sx},{sy}) using layout heuristic "
                            f"(changed={str(changed).lower()}, watch_url=true)."
                        )
                elif changed:
                    return (
                        f"Clicked icon '{label}' at ({sx},{sy}) using layout heuristic "
                        f"(changed=true)."
                    )
                time.sleep(0.10)

            if attempted:
                sx, sy, success = attempted[0]
                if wants_video and not success:
                    return (
                        f"Error: icon '{label}' click attempts did not open a video watch page."
                    )
                return (
                    f"Clicked icon '{label}' at ({sx},{sy}) using layout heuristic "
                    f"(changed=false)."
                )
            return None
        except Exception:
            return None
    def move_to_shape_hint(self, shape: str, corner: Optional[str] = None, click: bool = False) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        np_error = self._ensure_numpy()
        if np_error:
            return np_error
        try:
            import numpy as np  # type: ignore
            shot = pyautogui.screenshot().convert("RGB")
            arr = np.array(shot)
            h, w = arr.shape[:2]
            shape_key = (shape or "").strip().lower()
            corner_key = (corner or "top_left").strip().lower().replace(" ", "_")
            y0, y1, x0, x1 = 0, h, 0, w
            if corner_key == "top_left":
                y1 = h // 2
                x1 = w // 2
            elif corner_key == "top_right":
                y1 = h // 2
                x0 = w // 2
            elif corner_key == "bottom_left":
                y0 = h // 2
                x1 = w // 2
            elif corner_key == "bottom_right":
                y0 = h // 2
                x0 = w // 2
            region = arr[y0:y1, x0:x1]
            if shape_key in ("close", "x", "close_button", "close icon"):
                # Use robust red detection
                mask = self._create_color_mask(region, "red", tolerance=60)
                ys, xs = np.nonzero(mask)
                if ys.size == 0:
                    return "Error: close-shaped red icon not found."
                anchor_y = 0 if corner_key.startswith("top") else (y1 - y0 - 1)
                anchor_x = 0 if corner_key.endswith("left") else (x1 - x0 - 1)
                dists = (ys - anchor_y) ** 2 + (xs - anchor_x) ** 2
                order = np.argsort(dists)
                visited = np.zeros(mask.shape, dtype=bool)
                target_cx, target_cy = None, None
                for idx in order[:500]:
                    sy, sx = int(ys[idx]), int(xs[idx])
                    if visited[sy, sx]:
                        continue
                    if not mask[sy, sx]:
                        continue
                    comp_pixels = []
                    queue = [(sy, sx)]
                    visited[sy, sx] = True
                    while queue and len(comp_pixels) < 5000:
                        py, px = queue.pop()
                        comp_pixels.append((py, px))
                        for dy in (-1, 0, 1):
                            for dx in (-1, 0, 1):
                                ny, nx = py + dy, px + dx
                                if 0 <= ny < mask.shape[0] and 0 <= nx < mask.shape[1]:
                                    if not visited[ny, nx] and mask[ny, nx]:
                                        visited[ny, nx] = True
                                        queue.append((ny, nx))
                    if len(comp_pixels) < 20:
                        continue
                    ys_c = np.array([p[0] for p in comp_pixels])
                    xs_c = np.array([p[1] for p in comp_pixels])
                    min_y, max_y = int(ys_c.min()), int(ys_c.max())
                    min_x, max_x = int(xs_c.min()), int(xs_c.max())
                    bb_h = max_y - min_y + 1
                    bb_w = max_x - min_x + 1
                    area = len(comp_pixels)
                    aspect = bb_w / float(bb_h) if bb_h > 0 else 0.0
                    fill_ratio = area / float(bb_w * bb_h) if bb_w * bb_h > 0 else 0.0
                    if 0.7 <= aspect <= 1.35 and 0.55 <= fill_ratio <= 0.95 and 40 <= area <= 2500:
                        cy = int(ys_c.mean())
                        cx = int(xs_c.mean())
                        target_cx = x0 + cx
                        target_cy = y0 + cy
                        break
                if target_cx is None or target_cy is None:
                    return "Error: close-shaped red icon not found."
                pyautogui.moveTo(int(target_cx), int(target_cy), duration=0.25)
                if click:
                    pyautogui.click()
                return f"{'Clicked' if click else 'Moved'} to close icon at ({int(target_cx)},{int(target_cy)})."
            return f"Error: unsupported shape hint '{shape}'."
        except Exception as e:
            return f"Error locating shape hint '{shape}': {e}"
    def move_mouse(self, x: int, y: int) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        try:
            pyautogui.moveTo(int(x), int(y), duration=0.2)
            return f"Mouse moved to ({x}, {y})."
        except Exception as e:
            return f"Error moving mouse to ({x}, {y}): {e}"

    def drag_mouse(self, from_x: int, from_y: int, to_x: int, to_y: int) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        try:
            pyautogui.moveTo(int(from_x), int(from_y))
            pyautogui.mouseDown()
            pyautogui.moveTo(int(to_x), int(to_y), duration=0.3)
            pyautogui.mouseUp()
            return f"Dragged from ({from_x}, {from_y}) to ({to_x}, {to_y})."
        except Exception as e:
            return f"Error dragging mouse: {e}"

    def right_click(self, x: Optional[int] = None, y: Optional[int] = None) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        try:
            if x is not None and y is not None:
                pyautogui.moveTo(int(x), int(y))
            pyautogui.click(button="right")
            return "Right-clicked."
        except Exception as e:
            return f"Error right-clicking: {e}"

    def double_click(self, x: Optional[int] = None, y: Optional[int] = None) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        try:
            if x is not None and y is not None:
                pyautogui.moveTo(int(x), int(y))
            pyautogui.click(clicks=2)
            return "Double-clicked."
        except Exception as e:
            return f"Error double-clicking: {e}"

    def scroll(self, amount: int) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        try:
            pyautogui.scroll(int(amount))
            return f"Scrolled by {amount}."
        except Exception as e:
            return f"Error scrolling: {e}"

    def _os_mod_key(self) -> str:
        system_name = platform.system()
        return "command" if system_name == "Darwin" else "ctrl"

    @staticmethod
    def _should_use_clipboard_typing(text: str) -> bool:
        value = str(text or "")
        # Use clipboard for URLs
        if re.search(r"https?://|www\.", value, flags=re.IGNORECASE):
            return True
        # Use clipboard for anything moderately long to avoid layout/speed issues
        if len(value) >= 10:
            return True
        # Use clipboard for special characters that often fail in pyautogui
        if re.search(r"[@:/=_%#?&,+`~^|<>\\]", value):
            return True
        return False

    def _get_clipboard_text(self) -> Optional[str]:
        system_name = platform.system()
        try:
            if system_name == "Darwin":
                result = subprocess.run(
                    ["pbpaste"],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                return result.stdout
            if system_name == "Windows":
                result = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                return result.stdout
            if shutil.which("wl-paste"):
                result = subprocess.run(
                    ["wl-paste", "--no-newline"],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                return result.stdout
            if shutil.which("xclip"):
                result = subprocess.run(
                    ["xclip", "-selection", "clipboard", "-o"],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                return result.stdout
            if shutil.which("xsel"):
                result = subprocess.run(
                    ["xsel", "--clipboard", "--output"],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                return result.stdout
        except Exception:
            return None
        return None

    def _set_clipboard_text(self, text: str) -> bool:
        system_name = platform.system()
        try:
            if system_name == "Darwin":
                subprocess.run(
                    ["pbcopy"],
                    input=str(text or ""),
                    check=True,
                    text=True,
                )
                return True
            if system_name == "Windows":
                # Use PowerShell to avoid quoting issues with special characters.
                cmd = "$input | Set-Clipboard"
                subprocess.run(
                    ["powershell", "-NoProfile", "-Command", cmd],
                    input=str(text or ""),
                    check=True,
                    text=True,
                )
                return True
            if shutil.which("wl-copy"):
                subprocess.run(
                    ["wl-copy"],
                    input=str(text or ""),
                    check=True,
                    text=True,
                )
                return True
            if shutil.which("xclip"):
                subprocess.run(
                    ["xclip", "-selection", "clipboard"],
                    input=str(text or ""),
                    check=True,
                    text=True,
                )
                return True
            if shutil.which("xsel"):
                subprocess.run(
                    ["xsel", "--clipboard", "--input"],
                    input=str(text or ""),
                    check=True,
                    text=True,
                )
                return True
        except Exception:
            return False
        return False

    def _type_text_via_clipboard(self, text: str) -> Optional[str]:
        previous_clipboard = self._get_clipboard_text()
        if not self._set_clipboard_text(text):
            return "Clipboard unavailable"
        try:
            pyautogui.hotkey(self._os_mod_key(), "v")
            time.sleep(0.03)
            return None
        except Exception as exc:
            return str(exc)
        finally:
            if previous_clipboard is not None:
                self._set_clipboard_text(previous_clipboard)

    def _read_active_url_via_clipboard(self) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return ""
        previous_clipboard = self._get_clipboard_text()
        try:
            mod = self._os_mod_key()
            pyautogui.hotkey(mod, "l")
            time.sleep(0.06)
            pyautogui.hotkey(mod, "c")
            time.sleep(0.08)
            copied = str(self._get_clipboard_text() or "").strip()
            try:
                pyautogui.press("esc")
            except Exception:
                pass
            return copied
        except Exception:
            return ""
        finally:
            if previous_clipboard is not None:
                self._set_clipboard_text(previous_clipboard)

    @staticmethod
    def _is_youtube_watch_url(url: str) -> bool:
        value = str(url or "").strip().lower()
        if not value:
            return False
        return "youtube.com/watch" in value or "youtu.be/" in value

    def copy(self) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        try:
            pyautogui.hotkey(self._os_mod_key(), "c")
            return "Copied to clipboard."
        except Exception as e:
            return f"Error copying: {e}"

    def paste(self) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        try:
            pyautogui.hotkey(self._os_mod_key(), "v")
            return "Pasted from clipboard."
        except Exception as e:
            return f"Error pasting: {e}"

    def cut(self) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        try:
            pyautogui.hotkey(self._os_mod_key(), "x")
            return "Cut to clipboard."
        except Exception as e:
            return f"Error cutting: {e}"

    def select_all(self) -> str:
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        try:
            pyautogui.hotkey(self._os_mod_key(), "a")
            return "Selected all."
        except Exception as e:
            return f"Error selecting all: {e}"

    def open_application(self, application: str) -> str:
        return self._app_service.open_application(application)

    def focus_application(self, application: str) -> str:
        return self._app_service.focus_application(application)

    def close_application(self, application: str) -> str:
        return self._app_service.close_application(application)

    @staticmethod
    def _parse_time_components(text: str) -> Tuple[int, int, bool]:
        s = (text or "").strip()
        m_ampm = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", s, flags=re.IGNORECASE)
        if m_ampm:
            hh = int(m_ampm.group(1))
            mm = int(m_ampm.group(2) or "0")
            ap = m_ampm.group(3).lower()
            if hh == 12:
                hh = 0
            if ap == "pm":
                hh += 12
            return hh, mm, True
        m_24 = re.search(r"\b(\d{1,2}):(\d{2})\b", s)
        if m_24:
            return int(m_24.group(1)), int(m_24.group(2)), True
        m_hour = re.search(r"\bat\s+(\d{1,2})\b", s, flags=re.IGNORECASE)
        if m_hour:
            return int(m_hour.group(1)) % 24, 0, True
        return 9, 0, False

    @staticmethod
    def _weekday_index(name: str) -> Optional[int]:
        w = {
            "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
            "friday": 4, "saturday": 5, "sunday": 6,
            "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3,
            "fri": 4, "sat": 5, "sun": 6,
        }
        key = (name or "").strip().lower()
        return w.get(key)

    @staticmethod
    def _month_index(name: str) -> Optional[int]:
        m = {
            "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
            "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
            "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
        }
        key = (name or "").strip().lower()
        return m.get(key)

    @staticmethod
    def _strip_ordinals(s: str) -> str:
        return re.sub(r"\b(\d{1,2})(st|nd|rd|th)\b", r"\1", s, flags=re.IGNORECASE)

    @classmethod
    def _nlp_datetime_from_text(cls, text: str) -> Optional[datetime.datetime]:
        now = datetime.datetime.now()
        s = cls._strip_ordinals(text or "")
        m_rel = re.search(r"\bin\s+(\d+)\s*(minute|minutes|hour|hours|day|days|week|weeks)\b", s, flags=re.IGNORECASE)
        if m_rel:
            n = int(m_rel.group(1))
            unit = m_rel.group(2).lower()
            if "minute" in unit:
                return now + datetime.timedelta(minutes=n)
            if "hour" in unit:
                return now + datetime.timedelta(hours=n)
            if "day" in unit:
                return now + datetime.timedelta(days=n)
            if "week" in unit:
                return now + datetime.timedelta(weeks=n)
        if re.search(r"\btoday\b", s, flags=re.IGNORECASE):
            hh, mm, have = cls._parse_time_components(s)
            base = datetime.datetime(now.year, now.month, now.day, hh, mm, 0)
            if not have:
                if base < now:
                    base = base + datetime.timedelta(hours=1)
            return base
        if re.search(r"\btomorrow\b", s, flags=re.IGNORECASE):
            hh, mm, _ = cls._parse_time_components(s)
            base = now + datetime.timedelta(days=1)
            return datetime.datetime(base.year, base.month, base.day, hh, mm, 0)
        m_daft = re.search(r"\bday after tomorrow\b", s, flags=re.IGNORECASE)
        if m_daft:
            hh, mm, _ = cls._parse_time_components(s)
            base = now + datetime.timedelta(days=2)
            return datetime.datetime(base.year, base.month, base.day, hh, mm, 0)
        m_wd = re.search(r"\b(next\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)\b", s, flags=re.IGNORECASE)
        if m_wd:
            next_flag = bool(m_wd.group(1))
            wd = cls._weekday_index(m_wd.group(2))
            if wd is not None:
                hh, mm, _ = cls._parse_time_components(s)
                days_ahead = wd - now.weekday()
                if days_ahead <= 0 or next_flag:
                    days_ahead += 7
                base = now + datetime.timedelta(days=days_ahead)
                return datetime.datetime(base.year, base.month, base.day, hh, mm, 0)
        m_iso = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", s)
        if m_iso:
            y = int(m_iso.group(1))
            mo = int(m_iso.group(2))
            d = int(m_iso.group(3))
            hh, mm, _ = cls._parse_time_components(s)
            try:
                dt = datetime.datetime(y, mo, d, hh, mm, 0)
                if dt < now:
                    return dt
                return dt
            except Exception:
                return None
        m_slash = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", s)
        if m_slash:
            a = int(m_slash.group(1))
            b = int(m_slash.group(2))
            y = int(m_slash.group(3)) if m_slash.group(3) else now.year
            mo = a
            d = b
            hh, mm, _ = cls._parse_time_components(s)
            try:
                dt = datetime.datetime(y, mo, d, hh, mm, 0)
                if dt < now and not m_slash.group(3):
                    dt = datetime.datetime(y + 1, mo, d, hh, mm, 0)
                return dt
            except Exception:
                return None
        m_month = re.search(r"\b([A-Za-z]{3,9})\s+(\d{1,2})(?:,\s*(\d{4}))?\b", s)
        if m_month:
            mo = cls._month_index(m_month.group(1))
            d = int(m_month.group(2))
            y = int(m_month.group(3)) if m_month.group(3) else now.year
            if mo:
                hh, mm, _ = cls._parse_time_components(s)
                try:
                    dt = datetime.datetime(y, mo, d, hh, mm, 0)
                    if dt < now and not m_month.group(3):
                        dt = datetime.datetime(y + 1, mo, d, hh, mm, 0)
                    return dt
                except Exception:
                    return None
        m_rev = re.search(r"\b(\d{1,2})\s+([A-Za-z]{3,9})(?:,\s*(\d{4}))?\b", s)
        if m_rev:
            d = int(m_rev.group(1))
            mo = cls._month_index(m_rev.group(2))
            y = int(m_rev.group(3)) if m_rev.group(3) else now.year
            if mo:
                hh, mm, _ = cls._parse_time_components(s)
                try:
                    dt = datetime.datetime(y, mo, d, hh, mm, 0)
                    if dt < now and not m_rev.group(3):
                        dt = datetime.datetime(y + 1, mo, d, hh, mm, 0)
                    return dt
                except Exception:
                    return None
        hh, mm, have = cls._parse_time_components(s)
        if have:
            base = datetime.datetime(now.year, now.month, now.day, hh, mm, 0)
            if base < now:
                base = base + datetime.timedelta(days=1)
            return base
        return None

    def _as_applescript_date(self, dt: datetime.datetime) -> str:
        """Helper to create a locale-independent AppleScript date object."""
        now = datetime.datetime.now()
        diff_seconds = int((dt - now).total_seconds())
        return f"((current date) + {diff_seconds})"

    def create_reminder(self, text: Optional[str]) -> str:
        try:
            if platform.system() != "Darwin":
                return "Error: create_reminder is only supported on macOS."
            t = (text or "").strip()
            recurring_daily = bool(re.search(r"\b(daily|every\s+day|each\s+day|everyday)\b", t, flags=re.IGNORECASE))
            m_weekly = re.search(
                r"\bevery\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)\b",
                t,
                flags=re.IGNORECASE,
            )
            recurring_weekly = bool(m_weekly)
            if (recurring_daily or recurring_weekly) and shutil.which("shortcuts"):
                sc_name = "Create Recurring Reminder"
                r = subprocess.run(["shortcuts", "run", sc_name, "-i", t], capture_output=True, text=True)
                if r.returncode == 0:
                    out = (r.stdout or "").strip()
                    return out or "Recurring reminder created."
            dt = self._nlp_datetime_from_text(t)
            esc_name = t.replace('"', '\\"')
            if dt:
                as_date = self._as_applescript_date(dt)
                script = (
                    'tell application "Reminders" '
                    f'to make new reminder with properties {{name:"{esc_name}", due date:{as_date}}}'
                )
            else:
                script = f'tell application "Reminders" to make new reminder with properties {{name:"{esc_name}"}}'
            r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
            if r.returncode == 0:
                if recurring_daily or recurring_weekly:
                    return "Reminder created (non-recurring: Shortcuts unavailable)."
                return "Reminder created."
            msg = (r.stderr or r.stdout or "").strip() or "unknown error"
            return f"Error creating reminder: {msg}"
        except Exception as e:
            return f"Error creating reminder: {e}"

    def create_calendar_event(self, text: Optional[str]) -> str:
        try:
            if platform.system() != "Darwin":
                return "Error: create_calendar_event is only supported on macOS."
            t = (text or "").strip()
            recurring_daily = bool(re.search(r"\b(daily|every\s+day|each\s+day|everyday)\b", t, flags=re.IGNORECASE))
            m_weekly = re.search(
                r"\bevery\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)\b",
                t,
                flags=re.IGNORECASE,
            )
            target_weekday = self._weekday_index(m_weekly.group(1)) if m_weekly else None
            weekdays_flag = bool(re.search(r"\b(every\s+weekday|weekdays|business\s+days)\b", t, flags=re.IGNORECASE))
            m_monthly = re.search(r"\b(monthly|every\s+month|each\s+month)(?:\s+on\s+the\s+(\d{1,2})(?:st|nd|rd|th)?)?\b", t, flags=re.IGNORECASE)
            monthly_flag = bool(m_monthly)
            monthly_dom = int(m_monthly.group(2)) if (m_monthly and m_monthly.group(2)) else None
            dt = self._nlp_datetime_from_text(t)
            if target_weekday is not None and dt is not None:
                delta = target_weekday - dt.weekday()
                if delta <= 0:
                    delta += 7
                dt = dt + datetime.timedelta(days=delta)
            if monthly_dom is not None:
                now = datetime.datetime.now()
                hh = dt.hour if dt else 9
                mm = dt.minute if dt else 0
                y, mo = now.year, now.month
                import calendar as _cal
                dim = _cal.monthrange(y, mo)[1]
                dom = min(monthly_dom, dim)
                candidate = datetime.datetime(y, mo, dom, hh, mm, 0)
                if candidate <= now:
                    if mo == 12:
                        y += 1
                        mo = 1
                    else:
                        mo += 1
                    dim = _cal.monthrange(y, mo)[1]
                    dom = min(monthly_dom, dim)
                    candidate = datetime.datetime(y, mo, dom, hh, mm, 0)
                dt = candidate
            alert_seconds = None
            m_alert = re.search(r"\b(\d+)\s*(minute|minutes|hour|hours)\s+before\b", t, flags=re.IGNORECASE)
            if m_alert:
                n = int(m_alert.group(1))
                unit = m_alert.group(2).lower()
                if "hour" in unit:
                    alert_seconds = -(n * 3600)
                else:
                    alert_seconds = -(n * 60)
            location = None
            m_loc = re.search(r"(?:,\s*|\s+)at\s+([A-Za-z0-9 ,.'\-]+)$", t)
            if m_loc:
                tail = m_loc.group(1).strip()
                if not re.search(r"\b(\d{1,2})(?::\d{2})?\s*(am|pm)?\b", tail, flags=re.IGNORECASE):
                    location = tail
            esc_summary = t.replace('"', '\\"')
            if weekdays_flag:
                now = datetime.datetime.now()
                base_dt = dt or datetime.datetime(now.year, now.month, now.day, 9, 0, 0)
                created = 0
                errors = []
                for wd in range(0, 5):
                    delta = wd - base_dt.weekday()
                    if delta <= 0:
                        delta += 7
                    start_dt = base_dt + datetime.timedelta(days=delta)
                    start = self._as_applescript_date(start_dt)
                    end_dt = start_dt + datetime.timedelta(hours=1)
                    ending = self._as_applescript_date(end_dt)
                    lines = [
                        'tell application "Calendar"',
                        'set cal to first calendar whose writable is true',
                    ]
                    prop_parts = [f'summary:"{esc_summary}"', f'start date:{start}', f'end date:{ending}']
                    if location:
                        esc_loc = location.replace('"', '\\"')
                        prop_parts.append(f'location:"{esc_loc}"')
                    props_str = "{ " + ", ".join(prop_parts) + " }"
                    lines.append('set theEvent to make new event at end of events of cal with properties ' + props_str)
                    lines.append('tell theEvent to make new recurrence rule at end of recurrence rules with properties {frequency:weekly, interval:1}')
                    if alert_seconds is not None:
                        lines.append(f'tell theEvent to make new display alarm at end of display alarms with properties {{trigger interval:{alert_seconds}}}')
                    lines.append('end tell')
                    script = "\n".join(lines)
                    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
                    if r.returncode == 0:
                        created += 1
                    else:
                        errors.append((wd, (r.stderr or r.stdout or "").strip()))
                if created == 5:
                    return "Calendar weekday recurring events created."
                if created > 0:
                    return f"Calendar weekday events partially created ({created}/5)."
                err = errors[0][1] if errors else "unknown error"
                return f"Error creating weekday events: {err}"
            if dt:
                start = self._as_applescript_date(dt)
                end_dt = dt + datetime.timedelta(hours=1)
                ending = self._as_applescript_date(end_dt)
                lines = [
                    'tell application "Calendar"',
                    'set cal to first calendar whose writable is true',
                ]
                prop_parts = [f'summary:"{esc_summary}"', f'start date:{start}', f'end date:{ending}']
                if location:
                    esc_loc = location.replace('"', '\\"')
                    prop_parts.append(f'location:"{esc_loc}"')
                props_str = "{ " + ", ".join(prop_parts) + " }"
                lines.append('set theEvent to make new event at end of events of cal with properties ' + props_str)
                if recurring_daily:
                    lines.append('tell theEvent to make new recurrence rule at end of recurrence rules with properties {frequency:daily, interval:1}')
                elif target_weekday is not None:
                    lines.append('tell theEvent to make new recurrence rule at end of recurrence rules with properties {frequency:weekly, interval:1}')
                elif monthly_flag:
                    lines.append('tell theEvent to make new recurrence rule at end of recurrence rules with properties {frequency:monthly, interval:1}')
                if alert_seconds is not None:
                    lines.append(f'tell theEvent to make new display alarm at end of display alarms with properties {{trigger interval:{alert_seconds}}}')
                lines.append('end tell')
                script = "\n".join(lines)
            else:
                script = (
                    'tell application "Calendar"\n'
                    'set cal to first calendar whose writable is true\n'
                    f'make new event at end of events of cal with properties {{summary:"{esc_summary}", start date:(current date) + 900, end date:(current date) + 4500}}\n'
                    "end tell"
                )
            r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
            if r.returncode == 0:
                if recurring_daily or target_weekday is not None:
                    return "Calendar recurring event created."
                return "Calendar event created."
            msg = (r.stderr or r.stdout or "").strip() or "unknown error"
            return f"Error creating calendar event: {msg}"
        except Exception as e:
            return f"Error creating calendar event: {e}"

    def start_timer(self, duration: Optional[str]) -> str:
        try:
            if platform.system() != "Darwin":
                return "Error: start_timer is only supported on macOS."
            d = (duration or "").strip()
            if not shutil.which("shortcuts"):
                return "Error: Shortcuts CLI not found."
            r = subprocess.run(["shortcuts", "run", "Start Timer", "-i", d], capture_output=True, text=True)
            if r.returncode == 0:
                out = (r.stdout or "").strip()
                return out or "Timer started."
            msg = (r.stderr or r.stdout or "").strip() or "unknown error"
            return f"Error starting timer: {msg}"
        except Exception as e:
            return f"Error starting timer: {e}"

    def _run_applescript(self, script: str, timeout: int = 10) -> str:
        """
        Shared AppleScript executor. Returns stdout ("OK" if empty) on
        success, or an "Error: ..." string on failure -- never raises.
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

    @staticmethod
    def _applescript_escape(text: str) -> str:
        return (text or "").replace("\\", "\\\\").replace('"', '\\"')

    def create_note(self, title: Optional[str], body: Optional[str] = "") -> str:
        """Create a note in Notes.app. Low risk: local content only, no external effect."""
        if platform.system() != "Darwin":
            return "Error: create_note is only supported on macOS."
        t = self._applescript_escape((title or "").strip())
        b = self._applescript_escape((body or "").strip())
        if not t:
            return "Error: note title is required."
        script = f'tell application "Notes" to make new note with properties {{name:"{t}", body:"{b}"}}'
        result = self._run_applescript(script)
        if result.startswith("Error:"):
            return f"Error creating note: {result[7:].strip()}"
        return "Note created."

    def create_email_draft(self, to: Optional[str], subject: Optional[str], body: Optional[str] = "") -> str:
        """
        Open Mail.app with a populated, unsent draft. Moderate risk: opens Mail
        and fills in a recipient, but the user must still click Send themselves.
        """
        if platform.system() != "Darwin":
            return "Error: create_email_draft is only supported on macOS."
        recipient = self._applescript_escape((to or "").strip())
        subj = self._applescript_escape((subject or "").strip())
        content = self._applescript_escape((body or "").strip())
        if not recipient:
            return "Error: recipient email address is required."
        script = (
            'tell application "Mail"\n'
            f'  set newMessage to make new outgoing message with properties {{subject:"{subj}", content:"{content}", visible:true}}\n'
            "  tell newMessage\n"
            f'    make new to recipient at end of to recipients with properties {{address:"{recipient}"}}\n'
            "  end tell\n"
            "  activate\n"
            "end tell"
        )
        result = self._run_applescript(script)
        if result.startswith("Error:"):
            return f"Error creating email draft: {result[7:].strip()}"
        return f"Email draft created for {to}."

    def send_email(self, to: Optional[str], subject: Optional[str], body: Optional[str] = "") -> str:
        """
        Send an email via Mail.app. HIGH RISK: irreversible, externally visible.
        Callers must route this through governor/hazard-check approval --
        see dispatcher._hazard_check, which treats this action as severe
        unconditionally.
        """
        if platform.system() != "Darwin":
            return "Error: send_email is only supported on macOS."
        recipient = self._applescript_escape((to or "").strip())
        subj = self._applescript_escape((subject or "").strip())
        content = self._applescript_escape((body or "").strip())
        if not recipient:
            return "Error: recipient email address is required."
        script = (
            'tell application "Mail"\n'
            f'  set newMessage to make new outgoing message with properties {{subject:"{subj}", content:"{content}", visible:false}}\n'
            "  tell newMessage\n"
            f'    make new to recipient at end of to recipients with properties {{address:"{recipient}"}}\n'
            "  end tell\n"
            "  send newMessage\n"
            "end tell"
        )
        result = self._run_applescript(script)
        if result.startswith("Error:"):
            return f"Error sending email: {result[7:].strip()}"
        return f"Email sent to {to}."

    def send_imessage(self, to: Optional[str], message: Optional[str]) -> str:
        """
        Send an iMessage via Messages.app. HIGH RISK: irreversible, externally
        visible. Callers must route this through governor/hazard-check
        approval -- see dispatcher._hazard_check, which treats this action
        as severe unconditionally.
        """
        if platform.system() != "Darwin":
            return "Error: send_imessage is only supported on macOS."
        recipient = self._applescript_escape((to or "").strip())
        text = self._applescript_escape((message or "").strip())
        if not recipient:
            return "Error: recipient is required."
        if not text:
            return "Error: message text is required."
        script = (
            'tell application "Messages"\n'
            '  set targetService to 1st service whose service type = iMessage\n'
            f'  set targetBuddy to buddy "{recipient}" of targetService\n'
            f'  send "{text}" to targetBuddy\n'
            "end tell"
        )
        result = self._run_applescript(script)
        if result.startswith("Error:"):
            return f"Error sending iMessage: {result[7:].strip()}"
        return f"Message sent to {to}."

    def get_weather(self, location: Optional[str]) -> str:
        def _fallback_wttr(loc: str) -> str:
            try:
                from urllib.parse import quote_plus
                from urllib.request import Request, urlopen
                import json

                loc_raw = (loc or "").strip()
                loc_lower = loc_raw.lower()
                if loc_lower in ("", "current location", "here", "my location", "current"):
                    loc_clean = ""
                else:
                    loc_clean = loc_raw
                base = "https://wttr.in"
                path = "" if not loc_clean else f"/{quote_plus(loc_clean)}"
                url_json = f"{base}{path}?format=j1"
                req_json = Request(url_json, headers={"User-Agent": "curl/7.79.1"})
                with urlopen(req_json, timeout=8) as resp:
                    raw = resp.read().decode("utf-8", "ignore")
                    j = json.loads(raw)
                    area = ""
                    try:
                        area = str(((j.get("nearest_area") or [{}])[0].get("areaName") or [{}])[0].get("value") or "").strip()
                        if not area:
                            area = str(((j.get("nearest_area") or [{}])[0].get("region") or [{}])[0].get("value") or "").strip()
                    except Exception:
                        pass
                    cond = ""
                    temp_c = ""
                    feels_c = ""
                    try:
                        cc = (j.get("current_condition") or [{}])[0]
                        cond = str(((cc.get("weatherDesc") or [{}])[0].get("value") or "")).strip()
                        temp_c = str(cc.get("temp_C") or "").strip()
                        feels_c = str(cc.get("FeelsLikeC") or "").strip()
                    except Exception:
                        pass
                    if area or cond or temp_c:
                        parts = []
                        if area:
                            parts.append(f"Weather now in {area}:")
                        else:
                            parts.append("Weather now:")
                        desc_parts = []
                        if cond:
                            desc_parts.append(cond)
                        if temp_c:
                            desc_parts.append(f"{temp_c}°C")
                        if feels_c and feels_c != temp_c:
                            desc_parts.append(f"feels like {feels_c}°C")
                        parts.append(" ".join(desc_parts).strip())
                        text = " ".join(parts).strip()
                        if text:
                            return text
                        return "Error getting weather (fallback): empty response"
                url_line = f"{base}{path}?format=3"
                req_line = Request(url_line, headers={"User-Agent": "curl/7.79.1"})
                with urlopen(req_line, timeout=8) as resp2:
                    data2 = resp2.read().decode("utf-8", "ignore").strip()
                    data2 = data2.replace("+", " ")
                    if not data2:
                        return "Error getting weather (fallback): empty response"
                    low = data2.lower()
                    if low.startswith("not found"):
                        return f"Error getting weather (fallback): {data2}"
                    return data2
            except Exception as e:
                try:
                    if shutil.which("curl"):
                        loc_raw = (loc or "").strip()
                        loc_lower = loc_raw.lower()
                        if loc_lower in ("", "current location", "here", "my location", "current"):
                            loc_clean = ""
                        else:
                            loc_clean = loc_raw
                        base = "https://wttr.in"
                        path = "" if not loc_clean else f"/{quote_plus(loc_clean)}"
                        url_line = f"{base}{path}?format=3"
                        r = subprocess.run(["curl", "-sS", url_line], capture_output=True, text=True, timeout=8)
                        if r.returncode == 0:
                            out = (r.stdout or "").strip()
                            if out:
                                return out.replace("+", " ")
                        msg = (r.stderr or r.stdout or "").strip() or str(e)
                        return f"Error getting weather (fallback): {msg}"
                except Exception as e2:
                    return f"Error getting weather (fallback): {e2}"
                return f"Error getting weather (fallback): {e}"

        def _geo_from_text(name: str):
            try:
                from urllib.parse import quote_plus
                from urllib.request import Request, urlopen
                import json
                q = quote_plus(str(name or "").strip())
                url = f"https://geocoding-api.open-meteo.com/v1/search?name={q}&count=1&language=en&format=json"
                req = Request(url, headers={"User-Agent": "curl/7.79.1"})
                with urlopen(req, timeout=8) as resp:
                    raw = resp.read().decode("utf-8", "ignore")
                    j = json.loads(raw)
                    items = j.get("results") or []
                    if items:
                        it = items[0]
                        lat = float(it.get("latitude"))
                        lon = float(it.get("longitude"))
                        name = str(it.get("name") or "").strip()
                        cc = str(it.get("country_code") or "").strip()
                        disp = f"{name}, {cc}" if name and cc else (name or "")
                        return lat, lon, disp
            except Exception:
                return None
            return None

        def _geo_from_ip():
            try:
                from urllib.request import Request, urlopen
                import json
                req = Request("https://ipapi.co/json", headers={"User-Agent": "curl/7.79.1"})
                with urlopen(req, timeout=6) as resp:
                    raw = resp.read().decode("utf-8", "ignore")
                    j = json.loads(raw)
                    lat = float(j.get("latitude"))
                    lon = float(j.get("longitude"))
                    city = str(j.get("city") or "").strip()
                    cc = str(j.get("country_code") or "").strip()
                    disp = f"{city}, {cc}" if city and cc else (city or "")
                    return lat, lon, disp
            except Exception:
                return None
            return None

        def _open_meteo_current(lat: float, lon: float, name_hint: str) -> str:
            try:
                from urllib.request import Request, urlopen
                import json
                url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,weather_code"
                req = Request(url, headers={"User-Agent": "curl/7.79.1"})
                with urlopen(req, timeout=8) as resp:
                    raw = resp.read().decode("utf-8", "ignore")
                    j = json.loads(raw)
                    cur = j.get("current") or {}
                    temp = cur.get("temperature_2m")
                    code = cur.get("weather_code")
                    desc_map = {
                        0: "Clear sky",
                        1: "Mainly clear",
                        2: "Partly cloudy",
                        3: "Overcast",
                        45: "Fog",
                        48: "Rime fog",
                        51: "Light drizzle",
                        53: "Moderate drizzle",
                        55: "Dense drizzle",
                        56: "Light freezing drizzle",
                        57: "Dense freezing drizzle",
                        61: "Slight rain",
                        63: "Moderate rain",
                        65: "Heavy rain",
                        66: "Light freezing rain",
                        67: "Heavy freezing rain",
                        71: "Slight snow",
                        73: "Moderate snow",
                        75: "Heavy snow",
                        77: "Snow grains",
                        80: "Slight rain showers",
                        81: "Moderate rain showers",
                        82: "Violent rain showers",
                        85: "Slight snow showers",
                        86: "Heavy snow showers",
                        95: "Thunderstorm",
                        96: "Thunderstorm with slight hail",
                        99: "Thunderstorm with heavy hail",
                    }
                    desc = desc_map.get(int(code or -1), "")
                    name = str(name_hint or "").strip()
                    parts = []
                    if name:
                        parts.append(f"Weather now in {name}:")
                    else:
                        parts.append("Weather now:")
                    d = []
                    if desc:
                        d.append(desc)
                    if temp is not None:
                        try:
                            t = float(temp)
                            d.append(f"{t:.0f}°C")
                        except Exception:
                            d.append(f"{temp}°C")
                    parts.append(" ".join(d).strip())
                    text = " ".join(parts).strip()
                    if text:
                        return text
                    return "Error getting weather (fallback): invalid response"
            except Exception as e:
                return f"Error getting weather (fallback): {e}"

        try:
            system_name = platform.system()
            loc = (location or "").strip()

            if system_name == "Darwin" and shutil.which("shortcuts"):
                shortcut_exists = False
                try:
                    lr = subprocess.run(["shortcuts", "list"], capture_output=True, text=True, timeout=5)
                    if lr.returncode == 0:
                        names = [(lr.stdout or "")].pop(0).splitlines() if False else (lr.stdout or "").splitlines()
                        shortcut_exists = any((n or "").strip().lower() == "get weather" for n in names)
                except Exception:
                    shortcut_exists = False

                if shortcut_exists:
                    arg = loc if loc else "current location"
                    r = subprocess.run(
                        ["shortcuts", "run", "Get Weather", "-i", arg],
                        capture_output=True,
                        text=True,
                    )
                    if r.returncode == 0:
                        out = (r.stdout or "").strip()
                        if out:
                            return out
                    msg = (r.stderr or r.stdout or "").strip() or "unknown error"
                    fb = _fallback_wttr(loc)
                    low = fb.lower()
                    if ("error" in low) or ("not found" in low) or ("unknown" in low):
                        om = self.get_weather_fallback(loc)
                        lom = str(om or "").lower()
                        if not (lom.startswith("error") or "unknown" in lom or lom.strip() == ""):
                            return om
                        return f"Error getting weather: {msg}"
                    return fb

            fb = _fallback_wttr(loc)
            low = fb.lower()
            if ("error" in low) or ("not found" in low) or ("unknown" in low):
                om = self.get_weather_fallback(loc)
                lom = str(om or "").lower()
                if not (lom.startswith("error") or "unknown" in lom or lom.strip() == ""):
                    return om
                # Prefer explicit fallback error over ambiguous 'not found' from wttr
                if lom:
                    return om
                return "Error getting weather (fallback): unable to determine location. Try: get weather in Paris"
            return fb
        except Exception as e:
            return f"Error getting weather: {e}"

    def get_weather_fallback(self, location: Optional[str]) -> str:
        try:
            loc_raw = (location or "").strip()
            loc_lower = loc_raw.lower()
            if loc_lower in ("", "current location", "here", "my location", "current"):
                loc = ""
            else:
                loc = loc_raw
            def _geo_text(name: str):
                try:
                    from urllib.parse import quote_plus
                    from urllib.request import Request, urlopen
                    import json
                    q = quote_plus(str(name or "").strip())
                    url = f"https://geocoding-api.open-meteo.com/v1/search?name={q}&count=1&language=en&format=json"
                    req = Request(url, headers={"User-Agent": "curl/7.79.1"})
                    with urlopen(req, timeout=8) as resp:
                        raw = resp.read().decode("utf-8", "ignore")
                        j = json.loads(raw)
                        items = j.get("results") or []
                        if items:
                            it = items[0]
                            lat = float(it.get("latitude"))
                            lon = float(it.get("longitude"))
                            nm = str(it.get("name") or "").strip()
                            cc = str(it.get("country_code") or "").strip()
                            admin = str(it.get("admin1") or "").strip()
                            disp = ", ".join([p for p in (nm, admin, cc) if p])
                            return lat, lon, disp
                except Exception:
                    return None
                return None
            def _geo_ip():
                try:
                    from urllib.request import Request, urlopen
                    import json
                    req = Request("https://ipapi.co/json", headers={"User-Agent": "curl/7.79.1"})
                    with urlopen(req, timeout=6) as resp:
                        raw = resp.read().decode("utf-8", "ignore")
                        j = json.loads(raw)
                        lat = float(j.get("latitude"))
                        lon = float(j.get("longitude"))
                        city = str(j.get("city") or "").strip()
                        region = str(j.get("region") or "").strip()
                        cc = str(j.get("country_code") or "").strip()
                        disp = ", ".join([p for p in (city, region, cc) if p])
                        if not disp:
                            disp = f"{lat:.3f},{lon:.3f}"
                        return lat, lon, disp
                except Exception:
                    return None
                return None
            def _om(lat: float, lon: float, name_hint: str) -> str:
                try:
                    from urllib.request import Request, urlopen
                    import json
                    url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,weather_code&timezone=auto"
                    req = Request(url, headers={"User-Agent": "curl/7.79.1"})
                    with urlopen(req, timeout=8) as resp:
                        raw = resp.read().decode("utf-8", "ignore")
                        j = json.loads(raw)
                        cur = j.get("current") or {}
                        t = cur.get("temperature_2m")
                        code = cur.get("weather_code")
                        if (t is None) and (code is None):
                            return "Error getting weather (fallback): invalid response"
                        desc = {
                            0: "Clear sky",
                            1: "Mainly clear",
                            2: "Partly cloudy",
                            3: "Overcast",
                            45: "Fog",
                            48: "Rime fog",
                            51: "Light drizzle",
                            53: "Moderate drizzle",
                            55: "Dense drizzle",
                            56: "Light freezing drizzle",
                            57: "Dense freezing drizzle",
                            61: "Slight rain",
                            63: "Moderate rain",
                            65: "Heavy rain",
                            66: "Light freezing rain",
                            67: "Heavy freezing rain",
                            71: "Slight snow",
                            73: "Moderate snow",
                            75: "Heavy snow",
                            77: "Snow grains",
                            80: "Slight rain showers",
                            81: "Moderate rain showers",
                            82: "Violent rain showers",
                            85: "Slight snow showers",
                            86: "Heavy snow showers",
                            95: "Thunderstorm",
                            96: "Thunderstorm with slight hail",
                            99: "Thunderstorm with heavy hail",
                        }.get(int(code or -1), "")
                        parts = []
                        if name_hint:
                            parts.append(f"Weather now in {name_hint}:")
                        else:
                            parts.append("Weather now:")
                        d = []
                        if desc:
                            d.append(desc)
                        if t is not None:
                            try:
                                d.append(f"{float(t):.0f}°C")
                            except Exception:
                                d.append(f"{t}°C")
                        parts.append(" ".join(d).strip())
                        text = " ".join(parts).strip()
                        if not text or text.endswith(":"):
                            return "Error getting weather (fallback): invalid response"
                        return text
                except Exception as e:
                    return f"Error getting weather (fallback): {e}"
            geo = _geo_text(loc) if loc else _geo_ip()
            if not geo:
                if loc:
                    return "Error getting weather (fallback): couldn't find that location. Try: get weather in Paris"
                return "Error getting weather (fallback): couldn't determine your location. Try: get weather in Paris"
            lat, lon, disp = geo
            om = _om(lat, lon, disp)
            return om
        except Exception as e:
            return f"Error getting weather (fallback): {e}"
    def open_file(self, path: str) -> str:
        clean_path = str(path or "").strip()
        if not clean_path:
            return "Error opening file: missing file path."
        try:
            system_name = platform.system()
            if system_name == "Darwin":
                if self._is_image_file(clean_path):
                    try:
                        subprocess.run(["open", "-a", "Preview", clean_path], check=True)
                    except Exception:
                        subprocess.run(["open", clean_path], check=True)
                else:
                    subprocess.run(["open", clean_path], check=True)
            elif system_name == "Windows":
                subprocess.Popen(["cmd", "/c", "start", "", clean_path])
            else:
                subprocess.Popen(["xdg-open", clean_path])
            return f"Opened file: {clean_path}"
        except Exception as e:
            return f"Error opening file '{clean_path}': {e}"

    def take_screenshot(self, open_after: bool = True, path: Optional[str] = None) -> str:
        return self._file_service.take_screenshot(open_after=open_after, path=path)

    @staticmethod
    def _is_image_file(path: str) -> bool:
        return DesktopFileService._is_image_file(path)

    def _take_screenshot_fallback(self) -> Optional[str]:
        return self._file_service._take_screenshot_fallback()

    def create_directory(self, name: str, path: str = "~/Desktop") -> str:
        return self._file_service.create_directory(name, path=path)

    def take_picture(self, application: Optional[str] = None, open_after: bool = True) -> str:
        """
        Take a picture using Photo Booth (or another camera app) on macOS.

        Strategy:
          1. Open Photo Booth (or the requested app).
          2. Wait for the camera to initialise.
          3. Trigger the shutter via AppleScript keystroke / AI vision.
          4. Return the path of the captured image (if determinable).

        Args:
            application: Camera app to use (default: Photo Booth).
            open_after: Whether to reveal the captured image afterwards.
        """
        clean_app = str(application or "Photo Booth").strip()
        system_name = platform.system()

        if system_name != "Darwin":
            return "Error: take_picture is only supported on macOS."

        steps: List[str] = []

        # ---- Step 1: Open the camera app ----
        try:
            subprocess.run(["open", "-a", clean_app], check=True, capture_output=True, timeout=5)
            steps.append(f"Opened {clean_app}")
        except Exception as e:
            return f"Error opening {clean_app}: {e}"

        # Give the camera time to warm up
        time.sleep(3.0)

        # Bring app to front
        try:
            subprocess.run(
                ["osascript", "-e", f'tell application "{clean_app}" to activate'],
                check=True, capture_output=True, timeout=3,
            )
        except Exception:
            pass

        time.sleep(1.0)

        # ---- Step 2: Trigger the shutter ----
        # Photo Booth responds to the "Take Photo" menu item or simply
        # pressing Return / the spacebar while focused.
        photo_taken = False

        # Strategy A: AppleScript – click the "Take Photo" menu item
        try:
            script = (
                'tell application "System Events"\n'
                f'  tell process "{clean_app}"\n'
                '    click menu item "Take Photo" of menu "File" of menu bar 1\n'
                '  end tell\n'
                'end tell'
            )
            subprocess.run(
                ["osascript", "-e", script],
                check=True, capture_output=True, timeout=5,
            )
            steps.append("Triggered shutter via menu item")
            photo_taken = True
        except Exception:
            pass

        # Strategy B: Keystroke Return (Photo Booth's default shutter key)
        if not photo_taken:
            try:
                script = (
                    'tell application "System Events"\n'
                    f'  tell process "{clean_app}"\n'
                    '    keystroke return\n'
                    '  end tell\n'
                    'end tell'
                )
                subprocess.run(
                    ["osascript", "-e", script],
                    check=True, capture_output=True, timeout=5,
                )
                steps.append("Triggered shutter via Return keystroke")
                photo_taken = True
            except Exception:
                pass

        # Strategy C: AI Vision – find and click the shutter button
        if not photo_taken:
            vision_available = (
                self.SECRETARY_VISION_ENABLED
                or bool(os.getenv("OLLAMA_VISION_MODEL", "").strip())
            )
            if vision_available:
                try:
                    unavailable = self._ensure_pyautogui()
                    if not unavailable:
                        x, y, conf, method = self._ai_locate_point(
                            "the red shutter / capture / take photo button in Photo Booth"
                        )
                        min_conf = max(0.15, float(self.SECRETARY_VISION_MIN_CONF) * 0.8)
                        if x is not None and y is not None and conf >= min_conf:
                            pyautogui.moveTo(x, y, duration=0.25)
                            time.sleep(0.15)
                            pyautogui.click()
                            steps.append(f"Clicked shutter button via AI vision at ({x},{y})")
                            photo_taken = True
                except Exception:
                    pass

        # Strategy D: pyautogui Return key as last resort
        if not photo_taken:
            try:
                unavailable = self._ensure_pyautogui()
                if not unavailable:
                    pyautogui.press("return")
                    steps.append("Sent Return key via pyautogui")
                    photo_taken = True
            except Exception:
                pass

        if not photo_taken:
            return f"Error: could not trigger the shutter in {clean_app}."

        # Photo Booth has a countdown (≈3 s) + capture animation
        time.sleep(5.0)
        steps.append("Waited for photo capture")

        # ---- Step 3: Try to locate the captured image ----
        photo_booth_dir = os.path.expanduser(
            "~/Pictures/Photo Booth Library/Pictures"
        )
        captured_path: Optional[str] = None
        try:
            if os.path.isdir(photo_booth_dir):
                files = sorted(
                    (
                        os.path.join(photo_booth_dir, f)
                        for f in os.listdir(photo_booth_dir)
                        if f.lower().endswith((".jpg", ".jpeg", ".png", ".tiff"))
                    ),
                    key=lambda p: os.path.getmtime(p),
                    reverse=True,
                )
                if files:
                    newest = files[0]
                    # Only count it if it was created in the last 30 seconds
                    if time.time() - os.path.getmtime(newest) < 30:
                        captured_path = newest
        except Exception:
            pass

        if captured_path:
            steps.append(f"Photo saved to {captured_path}")
            if open_after:
                try:
                    self.open_file(captured_path)
                except Exception:
                    pass
        else:
            steps.append(f"Photo captured in {clean_app} (check the app for the result)")

        numbered = [f"step {i}: {s}" for i, s in enumerate(steps, 1)]
        return "; ".join(numbered)

    def play_music(self, application=None, playlist=None, query=None):
        return self._media_service.play_music(application=application, playlist=playlist, query=query)
    def stop_music(self, application: Optional[str] = None) -> str:
        return self._media_service.stop_music(application=application)

    def verify_music_playing(self, application: Optional[str] = None, playlist: Optional[str] = None, query: Optional[str] = None) -> bool:
        app = str(application or "").strip().lower()
        q = str(playlist or query or "").strip()
        try:
            if platform.system() != "Darwin":
                return False
            if not app or "spotify" in app:
                if q:
                    return self._spotify_is_playing_query(q)
                return self._spotify_is_playing()
            if "music" in app or "apple music" in app:
                script = (
                    'tell application "Music"\n'
                    '  set pstate to player state as string\n'
                    '  set tname to name of current track as string\n'
                    '  return pstate & "|" & tname\n'
                    'end tell'
                )
                result = subprocess.run(
                    ["osascript", "-e", script],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                output = (result.stdout or "").strip().lower()
                if "playing" not in output:
                    return False
                if not q:
                    return True
                words = [w for w in q.lower().split() if len(w) > 2]
                if not words:
                    return True
                return any(w in output for w in words)
            return False
        except Exception:
            return False

    def _music_applescript_control(self, app_hint: str, action: str = "play", playlist: str = "") -> Optional[str]:
        """Control music app via AppleScript. Returns result or None if failed."""
        if platform.system() != "Darwin":
            return None
        
        # Build candidate list
        candidates = []
        if app_hint:
            candidates.append(app_hint)
        lowered = app_hint.lower() if app_hint else ""
        if not app_hint or "spotify" in lowered:
            candidates.append("Spotify")
        if not app_hint or lowered in ("music", "apple music", ""):
            candidates.append("Music")
        
        tried = set()
        for app_name in candidates:
            name = str(app_name or "").strip()
            if not name:
                continue
            key = name.lower()
            if key in tried:
                continue
            tried.add(key)
            
            # If playlist requested, use search-and-play for Spotify
            if playlist and "spotify" in key:
                result = self._spotify_search_and_play(playlist)
                if result and not result.startswith("Error"):
                    return result
                # Search-and-play failed — do NOT fall through to the
                # generic "tell Spotify to play" below, because that would
                # just resume the previously-loaded song, not the requested
                # playlist.  Skip to the next candidate app instead.
                continue
            
            # AppleScript command (only used when no specific playlist was requested,
            # or for non-Spotify apps)
            cmd = "play" if action == "play" else "pause"
            script = f'if application "{name}" is running then tell application "{name}" to {cmd}'
            
            try:
                result = subprocess.run(
                    ["osascript", "-e", script],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                action_word = "Started" if action == "play" else "Stopped"
                return f"{action_word} music in {name}."
            except subprocess.TimeoutExpired:
                continue
            except Exception:
                continue
        
        return None

    def _music_url_scheme(self, app_hint: str, action: str = "play", query: str = "") -> Optional[str]:
        """Use URL schemes to control music apps."""
        if platform.system() != "Darwin":
            return None
        
        lowered = (app_hint or "").lower()
        
        # Spotify URL schemes
        if not app_hint or "spotify" in lowered:
            try:
                # If we have a search query, use Spotify search URI
                if query:
                    result = self._spotify_search_and_play(query)
                    if result and not result.startswith("Error"):
                        return result
                    # Search-and-play was attempted but didn't confirm the
                    # right content is playing — don't fall through to the
                    # generic "tell Spotify to play" which would resume the
                    # old song.
                    return None
                
                # No specific query — just activate Spotify and resume
                subprocess.run(
                    ["open", "spotify:"],
                    check=True,
                    capture_output=True,
                    timeout=3,
                )
                time.sleep(0.5)  # Wait for app to activate
                
                # Now try AppleScript play command
                script = 'tell application "Spotify" to play'
                subprocess.run(["osascript", "-e", script], check=True, capture_output=True, timeout=3)
                return "Started music in Spotify via URL scheme."
            except Exception:
                pass
        
        # Apple Music URL scheme
        if not app_hint or lowered in ("music", "apple music"):
            try:
                subprocess.run(
                    ["open", "music://"],
                    check=True,
                    capture_output=True,
                    timeout=3,
                )
                time.sleep(0.5)
                script = 'tell application "Music" to play'
                subprocess.run(["osascript", "-e", script], check=True, capture_output=True, timeout=3)
                return "Started music in Music via URL scheme."
            except Exception:
                pass
        
        return None

    def _spotify_play_via_applescript(self) -> bool:
        """Tell Spotify to play via AppleScript. Returns True if successful."""
        try:
            subprocess.run(
                ["osascript", "-e", 'tell application "Spotify" to play'],
                check=True, capture_output=True, timeout=3,
            )
            return True
        except Exception:
            return False

    def _spotify_is_playing(self) -> bool:
        """Check if Spotify is currently playing via AppleScript."""
        try:
            result = subprocess.run(
                ["osascript", "-e", 'tell application "Spotify" to player state as string'],
                check=True, capture_output=True, text=True, timeout=3,
            )
            return "playing" in (result.stdout or "").strip().lower()
        except Exception:
            return False

    def _spotify_current_track_uri(self) -> str:
        """Return the Spotify URI of the currently loaded track (or empty string)."""
        try:
            # 'current track' gives us the track object; 'id' is the spotify URI
            result = subprocess.run(
                ["osascript", "-e",
                 'tell application "Spotify" to return (id of current track) as string'],
                check=True, capture_output=True, text=True, timeout=3,
            )
            return (result.stdout or "").strip()
        except Exception:
            return ""

    def _spotify_current_context(self) -> str:
        """Return a fingerprint of what Spotify is currently playing/loaded.
        Combines track URI + player position so we can detect whether the
        context genuinely changed after a navigation attempt."""
        try:
            # Get track URI + name in one AppleScript call
            script = (
                'tell application "Spotify"\n'
                '  set tid to (id of current track) as string\n'
                '  set tname to (name of current track) as string\n'
                '  return tid & "|" & tname\n'
                'end tell'
            )
            result = subprocess.run(
                ["osascript", "-e", script],
                check=True, capture_output=True, text=True, timeout=3,
            )
            return (result.stdout or "").strip()
        except Exception:
            return ""

    def _spotify_is_playing_query(self, query: str) -> bool:
        """Check whether the currently playing Spotify context looks like it
        matches *query* (fuzzy — checks track name AND context/playlist)."""
        try:
            script = (
                'tell application "Spotify"\n'
                '  set pstate to player state as string\n'
                '  set tname to name of current track as string\n'
                '  set talbum to album of current track as string\n'
                '  set tartist to artist of current track as string\n'
                '  return pstate & "|" & tname & "|" & talbum & "|" & tartist\n'
                'end tell'
            )
            result = subprocess.run(
                ["osascript", "-e", script],
                check=True, capture_output=True, text=True, timeout=3,
            )
            output = (result.stdout or "").strip().lower()
            if "playing" not in output:
                return False
            # Check if query words appear in the track/context info
            q_words = [w for w in str(query).lower().split() if len(w) > 2]
            if not q_words:
                return "playing" in output
            matches = sum(1 for w in q_words if w in output)
            return matches >= 1  # At least one meaningful word matches
        except Exception:
            return False

    def _spotify_search_and_play(self, query: str) -> Optional[str]:
        """
        Search for and play music in Spotify by name (playlist, album, artist, track).
        
        Strategy order:
          1. Open spotify:search: URI to load search results page
          2. AI Vision (if available) — screenshot, locate top result, click,
             then find and click the green Play button
          3. If no vision: open search page for user and report honestly
        
        We intentionally do NOT do blind keyboard Tab+Enter navigation
        because it doesn't reliably select search results and causes
        'tell Spotify to play' to resume the old/wrong song.
        
        Returns a step-by-step description string, or None on failure.
        """
        if platform.system() != "Darwin":
            return None

        if not query:
            return None

        clean_query = str(query).strip()
        if not clean_query:
            return None

        import urllib.parse
        encoded_query = urllib.parse.quote(clean_query)

        # Accumulate human-readable step descriptions
        steps: List[str] = []

        def _build_result(final_note: str = "") -> str:
            if final_note:
                steps.append(final_note)
            numbered = [f"step {i}: {s}" for i, s in enumerate(steps, 1)]
            return "; ".join(numbered)

        # ---- Launch Spotify & open search results ----
        try:
            subprocess.run(["open", "-a", "Spotify"],
                           check=True, capture_output=True, timeout=5)
            time.sleep(1.0)
            steps.append("Launched Spotify")
        except Exception:
            steps.append("Spotify launch skipped (may already be running)")

        search_uri = f"spotify:search:{encoded_query}"
        try:
            subprocess.run(["open", search_uri],
                           check=True, capture_output=True, timeout=5)
            time.sleep(4.0)
            steps.append(f"Opened search for '{clean_query}'")
        except Exception:
            steps.append(f"Failed to open search URI for '{clean_query}'")

        # Bring Spotify to foreground (required for screenshots & clicks)
        try:
            subprocess.run(
                ["osascript", "-e", 'tell application "Spotify" to activate'],
                check=True, capture_output=True, timeout=3)
            time.sleep(0.5)
        except Exception:
            pass

        # ---- AI Vision strategy (primary) ----
        vision_available = (
            self.SECRETARY_VISION_ENABLED
            or bool(os.getenv("OLLAMA_VISION_MODEL", "").strip())
        )

        if vision_available:
            try:
                unavailable = self._ensure_pyautogui()
                if not unavailable:
                    vision_result = self._spotify_vision_click_result(clean_query, steps)
                    if vision_result:
                        return vision_result
                    steps.append("AI vision did not confirm playback of the correct content")
            except Exception:
                steps.append("AI vision encountered an error")

        # ---- OCR-based text click strategy ----
        # Use OCR to find the search result text and click on it directly.
        # This is more reliable than blind keyboard navigation because we
        # actually READ what's on screen and click the matching result.
        ocr_result = self._spotify_ocr_click_result(clean_query, search_uri, steps)
        if ocr_result:
            return ocr_result

        # ---- System Events keyboard navigation (non-vision fallback) ----
        # Use macOS accessibility (System Events) to inject keystrokes
        # directly into Spotify.  This is more reliable than pyautogui
        # because it routes through the OS accessibility layer.
        gui_result = self._spotify_system_events_navigate(clean_query, steps)
        if gui_result:
            return gui_result

        # ---- All strategies exhausted — tell user to pick manually ----
        # Re-open search URI so the user sees the results page
        try:
            subprocess.run(["open", search_uri],
                           check=True, capture_output=True, timeout=5)
        except Exception:
            pass

        return _build_result(
            f"Opened Spotify search for '{clean_query}' — please select a result to play"
        )

    # ------------------------------------------------------------------
    # AI‑vision helper for Spotify search‑and‑play
    # ------------------------------------------------------------------
    def _spotify_vision_click_result(self, query: str, steps: Optional[List[str]] = None) -> Optional[str]:
        """
        Use AI vision to locate the top matching search result in Spotify,
        click it to open the playlist/album/artist page, then locate and
        click the large green Play button.  Returns a detailed success
        message or None if vision could not complete the action.

        *steps* is a mutable list that accumulates human-readable step
        descriptions for the caller.
        """
        if steps is None:
            steps = []
        min_conf = self.SECRETARY_VISION_MIN_CONF

        # Record context before vision navigation
        context_before = self._spotify_current_context()

        def _build(final: str) -> str:
            steps.append(final)
            numbered = [f"step {i}: {s}" for i, s in enumerate(steps, 1)]
            return "; ".join(numbered)

        def _verify_playback_changed() -> bool:
            """Check that playback started AND the context actually changed."""
            if not self._spotify_is_playing():
                return False
            context_after = self._spotify_current_context()
            # If context changed, we're playing new content
            if context_after != context_before and context_after:
                return True
            # If we can match the query in the now-playing info, accept it
            return self._spotify_is_playing_query(query)

        # --- Phase A: Find and click the top search result ---
        result_prompts = [
            (
                f"the first/top search result in the Spotify search results page "
                f"that best matches '{query}'. It could be a playlist card, album "
                f"card, artist card, or song row. Click the title or the card "
                f"thumbnail—not the search bar itself."
            ),
            (
                f"the top result section or first item in the Spotify search "
                f"results list for '{query}'. Look for the largest or most "
                f"prominent card near the top of the content area."
            ),
        ]

        clicked_result = False
        for prompt in result_prompts:
            x, y, conf, method = self._ai_locate_point(prompt)
            if x is not None and y is not None and conf >= min_conf:
                steps.append(
                    f"AI vision located top result for '{query}' at ({x},{y}) "
                    f"with {conf:.0%} confidence"
                )
                pyautogui.moveTo(x, y, duration=0.25)
                time.sleep(0.15)
                pyautogui.click()
                time.sleep(2.5)  # Wait for the playlist/album page to load
                steps.append("Clicked top search result — loading page")
                clicked_result = True
                break

        if not clicked_result:
            # Try double-click on the top result (sometimes needed for song rows)
            x, y, conf, method = self._ai_locate_point(
                f"the first song or top result row in Spotify search results for '{query}'. "
                f"Look for the song title text or album artwork in the main content area."
            )
            if x is not None and y is not None and conf >= min_conf:
                steps.append(
                    f"AI vision found song row for '{query}' at ({x},{y}) "
                    f"with {conf:.0%} confidence"
                )
                pyautogui.moveTo(x, y, duration=0.25)
                time.sleep(0.15)
                pyautogui.doubleClick()
                time.sleep(1.5)
                steps.append("Double-clicked song row to start playback")
                # A double-click on a song row starts playback immediately
                if _verify_playback_changed():
                    return _build(f"Now playing '{query}' in Spotify (AI vision)")
            else:
                steps.append("AI vision could not locate a search result")
                return None  # Vision couldn't find anything

        # --- Phase B: Find and click the green Play / shuffle-play button ---
        play_prompts = [
            (
                "the large green circular Play button on the Spotify playlist or "
                "album page. It is usually a bright green circle with a white "
                "triangle/play icon, located near the top of the track list."
            ),
            (
                "the green Play or Shuffle Play button on this Spotify page. "
                "It is a prominent green button above the song list."
            ),
        ]

        for prompt in play_prompts:
            px, py, pconf, pmethod = self._ai_locate_point(prompt)
            if px is not None and py is not None and pconf >= min_conf:
                steps.append(
                    f"AI vision located green Play button at ({px},{py}) "
                    f"with {pconf:.0%} confidence"
                )
                pyautogui.moveTo(px, py, duration=0.25)
                time.sleep(0.15)
                pyautogui.click()
                time.sleep(1.5)
                steps.append("Clicked Play button")

                if _verify_playback_changed():
                    return _build(f"Now playing '{query}' in Spotify (AI vision)")
                steps.append("Playback not confirmed after clicking Play button")

        # --- Phase C: AppleScript play as last resort after vision navigation ---
        # We navigated to the right page via vision, so AppleScript play should
        # now start the correct content (not the old song).
        steps.append("Triggering playback via AppleScript on the navigated page")
        self._spotify_play_via_applescript()
        time.sleep(1.0)
        if _verify_playback_changed():
            return _build(f"Now playing '{query}' in Spotify (AI vision + AppleScript)")

        return None

    # ------------------------------------------------------------------
    # OCR-based helper for Spotify search-and-play
    # ------------------------------------------------------------------
    def _spotify_ocr_click_result(self, query: str, search_uri: str, steps: Optional[List[str]] = None) -> Optional[str]:
        """
        Use OCR (pytesseract) to find the search result matching *query*
        on the Spotify search results page and click it, then start
        playback.  Returns a step description string on success, or None.

        This is the primary non-vision strategy — it actually reads
        what's on screen instead of doing blind keyboard navigation.
        """
        if steps is None:
            steps = []

        unavailable = self._ensure_pyautogui()
        if unavailable:
            return None

        try:
            import pytesseract as _tess
        except ImportError:
            steps.append("OCR unavailable (pytesseract not installed)")
            return None

        def _build(final: str) -> str:
            steps.append(final)
            numbered = [f"step {i}: {s}" for i, s in enumerate(steps, 1)]
            return "; ".join(numbered)

        context_before = self._spotify_current_context()

        def _verify() -> bool:
            if not self._spotify_is_playing():
                return False
            ctx_after = self._spotify_current_context()
            if ctx_after != context_before and ctx_after:
                return True
            return self._spotify_is_playing_query(query)

        # --- Take screenshot and OCR it ---
        try:
            shot = pyautogui.screenshot().convert("RGB")
        except Exception:
            steps.append("OCR: could not take screenshot")
            return None

        try:
            data = _tess.image_to_data(shot, output_type=_tess.Output.DICT)
        except Exception:
            steps.append("OCR: tesseract failed")
            return None

        # --- Find text regions matching the query ---
        query_lower = query.lower().strip()
        query_words = [w for w in query_lower.split() if len(w) > 2]
        if not query_words:
            query_words = query_lower.split()

        n = len(data.get("text", []))
        # Build phrase-level candidates by grouping adjacent words on the
        # same line (Spotify search results often have multi-word titles).
        line_groups: Dict[Tuple[int, int], List[Tuple[str, int, int, int, int, float]]] = {}
        for i in range(n):
            word = str(data["text"][i] or "").strip()
            conf = float(data.get("conf", [0])[i] or 0)
            if not word or conf < 30:
                continue
            line_key = (int(data.get("block_num", [0])[i] or 0),
                        int(data.get("line_num", [0])[i] or 0))
            x = int(data["left"][i])
            y = int(data["top"][i])
            w = int(data["width"][i])
            h = int(data["height"][i])
            line_groups.setdefault(line_key, []).append((word, x, y, w, h, conf))

        # Score each line-group by how well it matches the query
        scored_lines: List[Tuple[float, int, int, str]] = []
        screen_w, screen_h = shot.size
        for _key, words_in_line in line_groups.items():
            phrase = " ".join(w[0] for w in words_in_line).strip()
            phrase_lower = phrase.lower()
            if len(phrase) < 3:
                continue
            # Compute match score
            matched_words = sum(1 for qw in query_words if qw in phrase_lower)
            if matched_words == 0:
                continue
            score = matched_words / max(len(query_words), 1)
            # Bonus for exact substring match
            if query_lower in phrase_lower:
                score += 0.5
            # Compute center of the phrase's bounding box
            x_min = min(w[1] for w in words_in_line)
            y_min = min(w[2] for w in words_in_line)
            x_max = max(w[1] + w[3] for w in words_in_line)
            y_max = max(w[2] + w[4] for w in words_in_line)
            cx = (x_min + x_max) // 2
            cy = (y_min + y_max) // 2
            # Penalize items in the very top (menu bar) or very bottom
            if cy < 60 or cy > screen_h - 40:
                continue
            # Penalize items in the extreme left sidebar if too narrow
            # (sidebar items are usually navigation, not search results)
            if x_max < 220 and screen_w > 800:
                score -= 0.2
            scored_lines.append((score, cx, cy, phrase))

        if not scored_lines:
            steps.append("OCR: no text matching the query found on screen")
            return None

        # Sort by score descending, take the best match
        scored_lines.sort(key=lambda t: -t[0])
        best_score, best_cx, best_cy, best_phrase = scored_lines[0]

        if best_score < 0.3:
            steps.append(f"OCR: best match '{best_phrase}' score {best_score:.2f} too low")
            return None

        steps.append(
            f"OCR found '{best_phrase}' at ({best_cx},{best_cy}) "
            f"matching '{query}' (score {best_score:.2f})"
        )

        # --- Click the matching result ---
        try:
            pyautogui.moveTo(best_cx, best_cy, duration=0.25)
            time.sleep(0.15)
            # Double-click to open/play the result
            pyautogui.doubleClick()
            time.sleep(3.0)  # Wait for the playlist/album page to load
            steps.append(f"Double-clicked '{best_phrase}'")
        except Exception as e:
            steps.append(f"OCR: click failed — {e}")
            return None

        # Check if double-click already started playback
        if _verify():
            return _build(f"Now playing '{query}' in Spotify (OCR click)")

        # --- Try to start playback via AppleScript on the newly opened page ---
        self._spotify_play_via_applescript()
        time.sleep(1.0)
        if _verify():
            return _build(f"Now playing '{query}' in Spotify (OCR click + AppleScript)")

        # --- Try clicking a "Play" or "Shuffle Play" button via OCR ---
        play_clicked = False
        for play_label in ["Play", "Shuffle Play", "PLAY", "Shuffle play"]:
            try:
                result = self.move_to_text_target(play_label, click=True)
                if result and "Clicked" in result:
                    time.sleep(1.5)
                    play_clicked = True
                    steps.append(f"Clicked '{play_label}' button")
                    break
            except Exception:
                continue

        if play_clicked and _verify():
            return _build(f"Now playing '{query}' in Spotify (OCR click + Play button)")

        # --- Last resort: press Space to toggle play on the opened page ---
        try:
            pyautogui.press("space")
            time.sleep(1.0)
        except Exception:
            pass

        if _verify():
            return _build(f"Now playing '{query}' in Spotify (OCR click + Space)")

        steps.append("OCR: navigated to result but could not confirm playback started")
        return None

    def _music_media_key(self) -> Optional[str]:
        """Send media play/pause key."""
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        
        try:
            pyautogui.press("playpause")
            return "Sent media play/pause key."
        except Exception as e:
            return f"Error sending media key: {e}"

    def _music_ai_vision_control(self, app_hint: str, action: str = "play") -> Optional[str]:
        """Use AI vision to find and click play/pause button."""
        if not self.SECRETARY_VISION_ENABLED:
            return None
        
        unavailable = self._ensure_pyautogui()
        if unavailable:
            return unavailable
        
        try:
            # Determine what we're looking for
            if action == "play":
                search_terms = [
                    "play button",
                    "green play button",
                    "triangle play icon",
                    "resume playback button",
                ]
            else:
                search_terms = [
                    "pause button",
                    "pause icon",
                    "two vertical bars pause button",
                ]
            
            # Add app-specific hints
            app_lower = (app_hint or "").lower()
            if "spotify" in app_lower:
                if action == "play":
                    search_terms.insert(0, "Spotify large green circular play button in the center")
                else:
                    search_terms.insert(0, "Spotify pause button")
            
            # Try each search term with AI vision
            for term in search_terms[:3]:  # Limit attempts
                x, y, conf, method = self._ai_locate_point(
                    f"the {term} for music playback control"
                )
                
                min_conf = self.SECRETARY_VISION_MIN_CONF
                if x is not None and y is not None and conf >= min_conf:
                    pyautogui.moveTo(x, y, duration=0.2)
                    time.sleep(0.1)
                    pyautogui.click()
                    action_word = "Started" if action == "play" else "Paused"
                    return f"{action_word} music via AI vision (clicked at {x},{y}, confidence {conf:.0%})."
            
            # Try OCR-based text detection for "Play" or "Pause" text
            try:
                text_to_find = "Play" if action == "play" else "Pause"
                result = self.move_to_text_target(text_to_find, click=True)
                if result and "Clicked" in result:
                    action_word = "Started" if action == "play" else "Paused"
                    return f"{action_word} music by clicking '{text_to_find}' text."
            except Exception:
                pass
            
            return None
            
        except Exception as e:
            return f"Error with AI vision music control: {e}"

    def _music_open_and_control(self, app_name: str, action: str = "play") -> Optional[str]:
        """Open a music app and try to control it."""
        if not app_name:
            return None
        
        try:
            # First, open the app
            open_result = self.open_application(app_name)
            if "Error" in open_result:
                return None
            
            # Wait for app to open
            time.sleep(1.5)
            
            # Try AppleScript control now that app is open
            if platform.system() == "Darwin":
                cmd = "play" if action == "play" else "pause"
                script = f'tell application "{app_name}" to {cmd}'
                try:
                    subprocess.run(
                        ["osascript", "-e", script],
                        check=True,
                        capture_output=True,
                        timeout=5,
                    )
                    action_word = "Started" if action == "play" else "Stopped"
                    return f"Opened {app_name} and {action_word.lower()} music."
                except Exception:
                    pass
            
            # Try media key after opening
            time.sleep(0.5)
            result = self._music_media_key()
            if result and not result.startswith("Error"):
                action_word = "Started" if action == "play" else "Stopped"
                return f"Opened {app_name} and sent media key to {action} music."
            
            # Try AI vision as last resort
            if self.SECRETARY_VISION_ENABLED:
                result = self._music_ai_vision_control(app_name, action)
                if result and not result.startswith("Error"):
                    return f"Opened {app_name}. {result}"
            
            return f"Opened {app_name} but could not {action} music automatically."
            
        except Exception as e:
            return f"Error opening and controlling {app_name}: {e}"

    def set_volume(self, level: Optional[int] = None, delta: Optional[int] = None) -> str:
        return self._media_service.set_volume(level=level, delta=delta)

    # ------------------------------------------------------------------
    # System Events (Accessibility) keyboard navigation for Spotify
    # ------------------------------------------------------------------
    def _spotify_system_events_navigate(self, query: str, steps: Optional[List[str]] = None) -> Optional[str]:
        """
        Use macOS System Events (accessibility keystroke injection) to
        navigate Spotify search results and start playback — without AI
        vision.

        The search results page should already be loaded (caller opened
        the ``spotify:search:`` URI).  We inject keystrokes via::

            tell application "System Events"
              tell process "Spotify"
                keystroke …  /  key code …
              end tell
            end tell

        Strategy:
          A. Press Escape to dismiss any popover / deselect the search
             field, then Tab into the results area, then Return to open
             the top result.  Wait for the page to load, then trigger
             playback (Space or AppleScript ``play``).  Verify context
             changed.
          B. If (A) didn't work, try pressing Down Arrow several times
             to reach the first result row, then Return.
          C. If still no change, try using Spotify's Cmd+Shift+Space
             shortcut which starts playing the highlighted item in some
             Spotify versions.

        Returns a step-by-step description string on success, or None.
        """
        if steps is None:
            steps = []

        def _build(final: str) -> str:
            steps.append(final)
            numbered = [f"step {i}: {s}" for i, s in enumerate(steps, 1)]
            return "; ".join(numbered)

        context_before = self._spotify_current_context()

        def _verify() -> bool:
            """Check that playback started with new/correct content."""
            if not self._spotify_is_playing():
                return False
            ctx_after = self._spotify_current_context()
            if ctx_after != context_before and ctx_after:
                return True
            return self._spotify_is_playing_query(query)

        def _se_keys(keystroke_script_body: str, delay_after: float = 0.3) -> bool:
            """Run a System Events keystroke script against Spotify.
            *keystroke_script_body* is placed inside:
              tell application "System Events"
                tell process "Spotify"
                  <here>
                end tell
              end tell
            Returns True if osascript succeeded.
            """
            script = (
                'tell application "System Events"\n'
                '  tell process "Spotify"\n'
                f'    {keystroke_script_body}\n'
                '  end tell\n'
                'end tell'
            )
            try:
                subprocess.run(
                    ["osascript", "-e", script],
                    check=True, capture_output=True, timeout=5,
                )
                if delay_after > 0:
                    time.sleep(delay_after)
                return True
            except Exception:
                return False

        # Make sure Spotify is frontmost (System Events needs it focused)
        try:
            subprocess.run(
                ["osascript", "-e",
                 'tell application "Spotify" to activate'],
                check=True, capture_output=True, timeout=3)
            time.sleep(0.5)
        except Exception:
            pass

        # ── Strategy A: Escape → Tab → Return → wait → play ──────────
        steps.append("Attempting keyboard navigation via System Events")

        # Escape to deselect search bar / close any popup
        _se_keys('key code 53', 0.3)  # 53 = Escape

        # Tab once to move focus into the results area
        _se_keys('key code 48', 0.4)  # 48 = Tab

        # Return to open the top result (playlist/album/artist page)
        _se_keys('key code 36', 3.0)  # 36 = Return; wait for page load

        # Try to start playback via AppleScript play command.
        # If we navigated to a playlist/album page, this will start that
        # content (not the old song) because Spotify auto-loads context
        # when you open a page via keyboard nav + Enter.
        self._spotify_play_via_applescript()
        time.sleep(1.0)

        if _verify():
            return _build(f"Now playing '{query}' in Spotify (keyboard navigation)")

        # ── Strategy B: Down arrows then Return ──────────────────────
        # Re-open search to reset position
        import urllib.parse
        search_uri = f"spotify:search:{urllib.parse.quote(query)}"
        try:
            subprocess.run(["open", search_uri],
                           check=True, capture_output=True, timeout=5)
            time.sleep(3.0)
        except Exception:
            pass

        try:
            subprocess.run(
                ["osascript", "-e",
                 'tell application "Spotify" to activate'],
                check=True, capture_output=True, timeout=3)
            time.sleep(0.5)
        except Exception:
            pass

        # Escape first, then Down arrow into results
        _se_keys('key code 53', 0.3)  # Escape

        # Press Down arrow a few times to reach first result row
        for _ in range(3):
            _se_keys('key code 125', 0.2)  # 125 = Down Arrow

        # Return to open/play
        _se_keys('key code 36', 3.0)  # Return

        self._spotify_play_via_applescript()
        time.sleep(1.0)

        if _verify():
            return _build(f"Now playing '{query}' in Spotify (keyboard navigation, strategy B)")

        # ── Strategy C: Cmd+Shift+Space (Spotify "play highlighted") ──
        # Some Spotify versions support this to play the selected item
        _se_keys('keystroke " " using {command down, shift down}', 1.5)

        if _verify():
            return _build(f"Now playing '{query}' in Spotify (keyboard shortcut)")

        steps.append("Keyboard navigation could not confirm correct playback")
        return None

    # ------------------------------------------------------------------
    # AI‑vision helper for Spotify search‑and‑play
    # ------------------------------------------------------------------
    def _spotify_vision_click_result(self, query: str, steps: Optional[List[str]] = None) -> Optional[str]:
        """
        Use AI vision to locate the top matching search result in Spotify,
        click it to open the playlist/album/artist page, then locate and
        click the large green Play button.  Returns a detailed success
        message or None if vision could not complete the action.

        *steps* is a mutable list that accumulates human-readable step
        descriptions for the caller.
        """
        if steps is None:
            steps = []
        min_conf = self.SECRETARY_VISION_MIN_CONF

        # Record context before vision navigation
        context_before = self._spotify_current_context()

        def _build(final: str) -> str:
            steps.append(final)
            numbered = [f"step {i}: {s}" for i, s in enumerate(steps, 1)]
            return "; ".join(numbered)

        def _verify_playback_changed() -> bool:
            """Check that playback started AND the context actually changed."""
            if not self._spotify_is_playing():
                return False
            context_after = self._spotify_current_context()
            # If context changed, we're playing new content
            if context_after != context_before and context_after:
                return True
            # If we can match the query in the now-playing info, accept it
            return self._spotify_is_playing_query(query)

        # --- Phase A: Find and click the top search result ---
        result_prompts = [
            (
                f"the first/top search result in the Spotify search results page "
                f"that best matches '{query}'. It could be a playlist card, album "
                f"card, artist card, or song row. Click the title or the card "
                f"thumbnail—not the search bar itself."
            ),
            (
                f"the top result section or first item in the Spotify search "
                f"results list for '{query}'. Look for the largest or most "
                f"prominent card near the top of the content area."
            ),
        ]

        clicked_result = False
        for prompt in result_prompts:
            x, y, conf, method = self._ai_locate_point(prompt)
            if x is not None and y is not None and conf >= min_conf:
                steps.append(
                    f"AI vision located top result for '{query}' at ({x},{y}) "
                    f"with {conf:.0%} confidence"
                )
                pyautogui.moveTo(x, y, duration=0.25)
                time.sleep(0.15)
                pyautogui.click()
                time.sleep(2.5)  # Wait for the playlist/album page to load
                steps.append("Clicked top search result — loading page")
                clicked_result = True
                break

        if not clicked_result:
            # Try double-click on the top result (sometimes needed for song rows)
            x, y, conf, method = self._ai_locate_point(
                f"the first song or top result row in Spotify search results for '{query}'. "
                f"Look for the song title text or album artwork in the main content area."
            )
            if x is not None and y is not None and conf >= min_conf:
                steps.append(
                    f"AI vision found song row for '{query}' at ({x},{y}) "
                    f"with {conf:.0%} confidence"
                )
                pyautogui.moveTo(x, y, duration=0.25)
                time.sleep(0.15)
                pyautogui.doubleClick()
                time.sleep(1.5)
                steps.append("Double-clicked song row to start playback")
                # A double-click on a song row starts playback immediately
                if _verify_playback_changed():
                    return _build(f"Now playing '{query}' in Spotify (AI vision)")
            else:
                steps.append("AI vision could not locate a search result")
                return None  # Vision couldn't find anything

        # --- Phase B: Find and click the green Play / shuffle-play button ---
        play_prompts = [
            (
                "the large green circular Play button on the Spotify playlist or "
                "album page. It is usually a bright green circle with a white "
                "triangle/play icon, located near the top of the track list."
            ),
            (
                "the green Play or Shuffle Play button on this Spotify page. "
                "It is a prominent green button above the song list."
            ),
        ]

        for prompt in play_prompts:
            px, py, pconf, pmethod = self._ai_locate_point(prompt)
            if px is not None and py is not None and pconf >= min_conf:
                steps.append(
                    f"AI vision located green Play button at ({px},{py}) "
                    f"with {pconf:.0%} confidence"
                )
                pyautogui.moveTo(px, py, duration=0.25)
                time.sleep(0.15)
                pyautogui.click()
                time.sleep(1.5)
                steps.append("Clicked Play button")

                if _verify_playback_changed():
                    return _build(f"Now playing '{query}' in Spotify (AI vision)")
                steps.append("Playback not confirmed after clicking Play button")

        # --- Phase C: AppleScript play as last resort after vision navigation ---
        # We navigated to the right page via vision, so AppleScript play should
        # now start the correct content (not the old song).
        steps.append("Triggering playback via AppleScript on the navigated page")
        self._spotify_play_via_applescript()
        time.sleep(1.0)
        if _verify_playback_changed():
            return _build(f"Now playing '{query}' in Spotify (AI vision + AppleScript)")

        return None
