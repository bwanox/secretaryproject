from typing import Any, Dict, Optional
import os
import pathlib
import json
import platform
import subprocess

try:
    from app.automation.browser import BrowserManager
    BROWSER_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:  # pragma: no cover - runtime environment dependent
    BrowserManager = None
    BROWSER_IMPORT_ERROR = exc

from app.automation.desktop import DesktopController
from app.automation.governor import SafetyGovernor
from app.automation.registry import evaluate, get_threshold
from app.automation.telemetry import record
import time

try:
    from app.automation.wait_conditions import (
        wait_for_text,
        wait_for_any_text,
        wait_for_app,
        wait_for_change,
        wait_for_element,
        wait_for_regex,
        assert_text_visible,
        assert_app_active,
        assert_text_not_visible,
        check_screen,
    )
    WAIT_CONDITIONS_AVAILABLE = True
except Exception:
    WAIT_CONDITIONS_AVAILABLE = False
try:
    from app.database import log_event
    DB_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:  # pragma: no cover - runtime environment dependent
    log_event = None
    DB_IMPORT_ERROR = exc

try:
    from app.automation.smart_fallback import (
        SmartFallbackEngine,
        ActionContext,
        get_fallback_engine,
    )
    SMART_FALLBACK_AVAILABLE = True
except Exception:
    SMART_FALLBACK_AVAILABLE = False
    SmartFallbackEngine = None
    ActionContext = None
    get_fallback_engine = None

# Environment flag to enable/disable smart fallback
SMART_FALLBACK_ENABLED = os.getenv("SMART_FALLBACK_ENABLED", "true").lower() in ("true", "1", "yes", "on")


class ActionDispatcher:
    def __init__(self):
        self.browser = None
        self.desktop = DesktopController()
        self.governor = SafetyGovernor()
        self._fallback_engine: Optional[Any] = None
        self._init_fallback_engine()

    def _init_fallback_engine(self) -> None:
        """Initialize the smart fallback engine if available."""
        if SMART_FALLBACK_AVAILABLE and SMART_FALLBACK_ENABLED:
            try:
                self._fallback_engine = get_fallback_engine()
                self._fallback_engine.set_desktop_controller(self.desktop)
            except Exception:
                self._fallback_engine = None

    def set_llm_generator(self, generator) -> None:
        """Set LLM generator for smart fallback reasoning."""
        if self._fallback_engine:
            self._fallback_engine.set_llm_generator(generator)

    def dispatch(self, command: Dict[str, Any]) -> str:
        tool = command.get("tool")
        action = command.get("action")
        params = command.get("params")
        if params is None:
            params = command.get("arguments", {})

        if tool == "open_app" and not action:
            action = "open_application"

        # sanitize string params to avoid accidental policy hits and malformed inputs
        try:
            clean_params = {}
            for k, v in (params or {}).items():
                if isinstance(v, str):
                    clean_params[k] = v.strip().strip("`")
                else:
                    clean_params[k] = v
            params = clean_params
        except Exception:
            pass

        # hazard checks: enforce allowlist/blocklist and strict approval for destructive operations
        severity, reason = self._hazard_check(tool, action, params)
        if severity == "severe":
            desc = f"{self._describe_action(tool, action, params)} [hazard: {reason}]"
            if not self.governor.ask_permission_strict(desc):
                self._log(tool, action, params, "DeniedByPolicy")
                return f"Denied by policy: {reason}"
        elif severity == "moderate":
            desc = f"{self._describe_action(tool, action, params)} [confirm: {reason}]"
            if not self.governor.ask_permission(desc):
                self._log(tool, action, params, "Denied")
                return "Denied by user."

        meta = evaluate(str(tool or ""), str(action or ""), params)
        threshold = get_threshold()
        description = self._describe_action(tool, action, params)
        # Policy gate only when risk is above configured threshold.
        # Equality should pass so baseline actions at threshold (e.g. type_text=0.6)
        # are still user-approvable instead of hard-denied.
        if meta.get("risk", 0.0) > threshold and meta.get("sensitive_hits"):
            self._log(tool, action, params, "DeniedByPolicy")
            return "Denied by policy."
        if not self.governor.ask_permission(description):
            self._log(tool, action, params, "Denied")
            return "Denied by user."
        try:
            started = time.monotonic()
            if tool == "browser":
                result = self._handle_browser(action, params)
            elif tool in ("desktop", "open_app"):
                result = self._handle_desktop(action, params)
            else:
                result = f"Unknown tool: {tool}"
            ok = "Error" not in str(result) and "Denied" not in str(result)
            latency_ms = (time.monotonic() - started) * 1000.0
            record(str(tool or ""), str(action or ""), ok, latency_ms)
            self._log(tool, action, params, "Success" if ok else "Failed")
            return result
        except Exception as e:
            self._log(tool, action, params, f"Failed: {e}")
            return f"Action failed: {e}"

    def _hazard_check(self, tool: Optional[str], action: Optional[str], params: Dict[str, Any]) -> "tuple[str, str]":
        """
        Returns (severity, reason)
        severity: 'none' | 'moderate' | 'severe'
        """
        t = (tool or "").strip()
        a = (action or "").strip()
        # path constraints
        def path_allowed(p: Optional[str]) -> bool:
            if not p:
                return False
            try:
                home = pathlib.Path(os.path.expanduser("~")).resolve()
                path = pathlib.Path(p).expanduser().resolve()
                # block system roots
                blocked_prefixes = [pathlib.Path("/System"), pathlib.Path("/Library"), pathlib.Path("/usr"),
                                    pathlib.Path("/etc"), pathlib.Path("/var"), pathlib.Path("/bin"),
                                    pathlib.Path("/sbin"), pathlib.Path("/opt")]
                if any(str(path).startswith(str(b)) for b in blocked_prefixes):
                    return False
                # allow only under home
                return str(path).startswith(str(home))
            except Exception:
                return False

        # dangerous text keywords
        def text_hazard(text: str) -> bool:
            lowered = (text or "").lower()
            keywords = [
                "rm -rf", "sudo", "killall", "shutdown", "reboot", "diskutil", "mkfs", "chmod -R /", "chown -R /",
                "defaults write com.apple.finder", "csrutil", "launchctl remove", "launchctl unload"
            ]
            return any(k in lowered for k in keywords)

        if t in ("desktop", "open_app"):
            if a == "open_application":
                return "moderate", "open application"
            if a == "open_file":
                if not path_allowed(str(params.get("path", "")).strip()):
                    return "severe", "file path outside allowed home directories"
            if a == "type_text":
                if text_hazard(str(params.get("text", "")).strip()):
                    return "severe", "dangerous command text detected"
            if a == "close_application":
                app = str(params.get("application", "")).strip()
                return "moderate", f"closing application '{app}'"
            if a == "focus_application":
                return "none", ""
        # browser generally safe
        return "none", ""

    def _handle_browser(self, action, params):
        if self.browser is None:
            if BrowserManager is None:
                error = BROWSER_IMPORT_ERROR or "playwright dependency unavailable"
                return f"Error initializing browser automation: {error}"
            self.browser = BrowserManager()

        if action == "open_page":
            return self.browser.open_page(params.get("url"))
        elif action == "extract_content":
            return self.browser.extract_content(params.get("selector", "body"))
        elif action == "scrape":
            return self.browser.scrape(
                url=params.get("url"),
                fields=params.get("fields") or params.get("selectors"),
                item_selector=params.get("item_selector"),
                max_items=int(params.get("max_items", 50) or 50),
                follow_links_selector=params.get("follow_links_selector"),
                max_pages=int(params.get("max_pages", 1) or 1),
            )
        elif action == "click_selector":
            return self.browser.click_selector(params.get("selector"))
        elif action == "click_text":
            return self.browser.click_text(params.get("text"))
        elif action == "fill_field":
            return self.browser.fill_field(params.get("field"), params.get("value"))
        elif action == "press_key":
            return self.browser.press_key(params.get("key"))
        elif action == "set_file_input":
            return self.browser.set_file_input(
                params.get("path"),
                field=params.get("field"),
                selector=params.get("selector"),
            )
        elif action == "search":
            return self.browser.google_search(params.get("query"))
        else:
            return f"Unknown browser action: {action}"

    def get_browser_state_summary(self) -> Dict[str, Any]:
        """Return a lightweight DOM + accessibility summary if the browser is active."""
        if self.browser is None:
            return {}
        summary: Dict[str, Any] = {}
        try:
            dom = self.browser.get_dom_summary()
            if dom:
                summary["dom"] = dom
        except Exception:
            pass
        try:
            ax = self.browser.get_accessibility_summary()
            if ax:
                summary["accessibility"] = ax
        except Exception:
            pass
        return summary

    def _handle_desktop(self, action, params):
        """Handle desktop action with smart fallback support."""
        # Define primary action based on action type
        primary_result = self._execute_desktop_action(action, params)
        
        # Check if primary action failed and smart fallback is available
        if self._should_use_fallback(primary_result, action):
            fallback_result = self._try_smart_fallback("desktop", action, params, primary_result)
            if fallback_result:
                return fallback_result
        
        return primary_result

    def _execute_desktop_action(self, action, params):
        """Execute the primary desktop action."""
        if action == "type_text":
            return self.desktop.type_text(params.get("text"), params.get("interval", 0.05))
        elif action == "click_at":
            return self.desktop.click_at(params.get("x"), params.get("y"))
        elif action == "press_hotkey":
            return self.desktop.press_hotkey(*params.get("keys", []))
        elif action == "open_application":
            return self.desktop.open_application(params.get("application"))
        elif action == "close_application":
            return self.desktop.close_application(params.get("application"))
        elif action == "focus_application":
            return self.desktop.focus_application(params.get("application"))
        elif action == "take_screenshot":
            return self.desktop.take_screenshot(params.get("open", True) is not False, params.get("path"))
        elif action == "open_file":
            return self.desktop.open_file(params.get("path"))
        elif action == "set_volume":
            return self.desktop.set_volume(params.get("level"), params.get("delta"))
        elif action == "create_directory":
            return self.desktop.create_directory(params.get("name"), params.get("path"))
        elif action == "stop_music":
            return self.desktop.stop_music(params.get("application"))
        elif action == "play_music":
            return self.desktop.play_music(
                application=params.get("application"),
                playlist=params.get("playlist"),
                query=params.get("query"),
            )
        elif action == "take_picture":
            return self.desktop.take_picture(
                application=params.get("application"),
                open_after=params.get("open", True) is not False,
            )
        elif action == "move_to_color_target":
            return self.desktop.move_to_color_target(params.get("color"), params.get("click", False), params.get("tolerance", 40), params.get("min_area", 300))
        elif action == "move_to_corner_color":
            return self.desktop.move_to_corner_color(params.get("color"), params.get("corner"), params.get("click", False), params.get("tolerance", 40), params.get("min_area", 200))
        elif action == "move_to_text_target":
            return self.desktop.move_to_text_target(params.get("text"), params.get("click", False), params.get("corner"), params.get("color"))
        elif action == "move_to_icon_target":
            return self.desktop.move_to_icon_target(params.get("name"), params.get("corner"), params.get("click", False))
        elif action == "move_to_shape_hint":
            return self.desktop.move_to_shape_hint(params.get("shape"), params.get("corner"), params.get("click", False))
        elif action == "move_mouse":
            return self.desktop.move_mouse(params.get("x"), params.get("y"))
        elif action == "drag_mouse":
            return self.desktop.drag_mouse(params.get("from_x"), params.get("from_y"), params.get("to_x"), params.get("to_y"))
        elif action == "right_click":
            return self.desktop.right_click(params.get("x"), params.get("y"))
        elif action == "double_click":
            return self.desktop.double_click(params.get("x"), params.get("y"))
        elif action == "scroll":
            return self.desktop.scroll(params.get("amount", 0))
        elif action == "copy":
            return self.desktop.copy()
        elif action == "paste":
            return self.desktop.paste()
        elif action == "cut":
            return self.desktop.cut()
        elif action == "select_all":
            return self.desktop.select_all()
        elif action == "create_reminder":
            return self.desktop.create_reminder(params.get("text"))
        elif action == "create_calendar_event":
            return self.desktop.create_calendar_event(params.get("text"))
        elif action == "start_timer":
            return self.desktop.start_timer(params.get("duration"))
        elif action == "get_weather":
            loc = params.get("location")
            result = self.desktop.get_weather(loc)
            rl = str(result or "").lower()
            if ("couldn't find shortcut" in rl) or ("couldn’t find shortcut" in rl) or ("shortcuts cli not found" in rl) or rl.startswith("error") or rl.startswith("not found"):
                try:
                    if hasattr(self.desktop, "get_weather_fallback"):
                        fb = self.desktop.get_weather_fallback(loc)
                        fbl = str(fb or "").lower()
                        if not (fbl.startswith("error") or "unknown" in fbl):
                            return fb
                except Exception:
                    pass
            rl2 = str(result or "").lower()
            if (not rl2) or ("error" in rl2) or ("not found" in rl2) or ("unknown" in rl2):
                via_browser = self._try_browser_weather(str(loc or ""))
                if via_browser:
                    return via_browser
            return result
        # --- Phase 3: Wait / Assert primitives ---
        elif action == "wait_for_text" and WAIT_CONDITIONS_AVAILABLE:
            result = wait_for_text(
                params.get("text", ""),
                timeout=float(params.get("timeout", 10)),
                interval=float(params.get("interval", 0.5)),
                desktop_controller=self.desktop,
            )
            return str(result)
        elif action == "wait_for_app" and WAIT_CONDITIONS_AVAILABLE:
            result = wait_for_app(
                params.get("app", "") or params.get("application", ""),
                timeout=float(params.get("timeout", 10)),
                interval=float(params.get("interval", 0.5)),
                desktop_controller=self.desktop,
            )
            return str(result)
        elif action == "wait_for_change" and WAIT_CONDITIONS_AVAILABLE:
            result = wait_for_change(
                timeout=float(params.get("timeout", 10)),
                interval=float(params.get("interval", 0.5)),
                desktop_controller=self.desktop,
            )
            return str(result)
        elif action == "wait_for_element" and WAIT_CONDITIONS_AVAILABLE:
            result = wait_for_element(
                params.get("label", ""),
                timeout=float(params.get("timeout", 10)),
                interval=float(params.get("interval", 0.5)),
                min_confidence=float(params.get("min_confidence", 0.3)),
                desktop_controller=self.desktop,
            )
            return str(result)
        elif action == "assert_text_visible" and WAIT_CONDITIONS_AVAILABLE:
            result = assert_text_visible(
                params.get("text", ""),
                desktop_controller=self.desktop,
            )
            return str(result)
        elif action == "assert_app_active" and WAIT_CONDITIONS_AVAILABLE:
            result = assert_app_active(
                params.get("app", "") or params.get("application", ""),
                desktop_controller=self.desktop,
            )
            return str(result)
        elif action == "check_screen" and WAIT_CONDITIONS_AVAILABLE:
            state = check_screen(desktop_controller=self.desktop)
            return state.to_prompt_context()
        else:
            return f"Unknown desktop action: {action}"

    def _try_browser_weather(self, location: str) -> Optional[str]:
        try:
            loc = str(location or "").strip()
            use_current = (not loc) or (loc.lower() in ("current location", "here", "my location", "current"))
            q = "weather"
            ip_disp = ""
            if use_current:
                try:
                    from urllib.request import Request, urlopen
                    req_ip = Request("https://ipapi.co/json", headers={"User-Agent": "curl/7.79.1"})
                    with urlopen(req_ip, timeout=5) as resp_ip:
                        raw_ip = resp_ip.read().decode("utf-8", "ignore")
                    j_ip = json.loads(raw_ip)
                    city = str(j_ip.get("city") or "").strip()
                    region = str(j_ip.get("region") or "").strip()
                    cc = str(j_ip.get("country_code") or "").strip()
                    disp_parts = [p for p in (city, region, cc) if p]
                    ip_disp = ", ".join(disp_parts)
                    if ip_disp:
                        q = f"weather {ip_disp}"
                except Exception:
                    # Fallback providers
                    try:
                        from urllib.request import urlopen as _urlopen
                        import json as _json
                        try:
                            raw2 = _urlopen("https://ipinfo.io/json", timeout=5).read().decode("utf-8", "ignore")
                            j2 = _json.loads(raw2)
                            city = str(j2.get("city") or "").strip()
                            region = str(j2.get("region") or "").strip()
                            cc = str(j2.get("country") or "").strip()
                            disp_parts = [p for p in (city, region, cc) if p]
                            ip_disp = ", ".join(disp_parts)
                        except Exception:
                            raw3 = _urlopen("http://ip-api.com/json", timeout=5).read().decode("utf-8", "ignore")
                            j3 = _json.loads(raw3)
                            city = str(j3.get("city") or "").strip()
                            region = str(j3.get("regionName") or "").strip()
                            cc = str(j3.get("countryCode") or "").strip()
                            disp_parts = [p for p in (city, region, cc) if p]
                            ip_disp = ", ".join(disp_parts)
                        if ip_disp:
                            q = f"weather {ip_disp}"
                        else:
                            q = "weather"
                    except Exception:
                        q = "weather"
            else:
                q = f"weather {loc}"
            from urllib.parse import quote_plus
            url = f"https://www.google.com/search?q={quote_plus(q)}&hl=en"
            # Prefer Safari UI on macOS
            if platform.system() == "Darwin":
                try:
                    self._execute_desktop_action("open_application", {"application": "Safari"})
                    self._execute_desktop_action("press_hotkey", {"keys": ["command", "l"]})
                    self._execute_desktop_action("type_text", {"text": url})
                    self._execute_desktop_action("press_hotkey", {"keys": ["enter"]})
                    try:
                        import time as _time
                        # Wait and retry JXA a few times for slow loads
                        attempts = 3
                        jxa_result_text = ""
                        for _ in range(attempts):
                            _time.sleep(1.5)
                            jxa = """
function run() {
  var app = Application('Safari');
  try {
    var win = app.windows[0];
    var tab = win.currentTab();
    var res = tab.doJavaScript(`(function() {
      const norm = (s) => (s || '').toString().trim();
      const pick = (sel) => {
        try {
          const el = document.querySelector(sel);
          return norm(el ? (el.innerText || el.textContent || el.value || '') : '');
        } catch (_) { return ''; }
      };
      const tm = pick('#wob_tm');
      const dc = pick('#wob_dc');
      const loc = pick('#wob_loc');
      const unit = pick('#wob_dts');
      return [tm, dc, loc, unit].join('||');
    })()`);
    return res || '';
  } catch (e) {
    return '';
  }
}
"""
                            r = subprocess.run(["osascript", "-l", "JavaScript", "-e", jxa], capture_output=True, text=True, timeout=6)
                            if r.returncode == 0:
                                out = (r.stdout or "").strip()
                                if out:
                                    jxa_result_text = out
                                    break
                    except Exception:
                        pass
                    if jxa_result_text:
                        try:
                            parts = jxa_result_text.split("||")
                            tm = (parts[0] if len(parts) > 0 else "").strip()
                            dc = (parts[1] if len(parts) > 1 else "").strip()
                            locn = (parts[2] if len(parts) > 2 else "").strip()
                            unit = (parts[3] if len(parts) > 3 else "").strip()
                            if tm:
                                deg = "°C" if "F" not in unit.upper() else "°F"
                                generic = {"weather", "météo", "wetter", "tiempo", "tempo", "pogoda"}
                                base_name = loc if not use_current else ip_disp
                                name = (locn if locn and (locn.strip().lower() not in generic) else (base_name or "")).strip()
                                if not name and ip_disp:
                                    name = ip_disp
                                parts_out = []
                                if name:
                                    parts_out.append(f"Weather now in {name}:")
                                else:
                                    parts_out.append("Weather now:")
                                desc_parts = []
                                if dc:
                                    desc_parts.append(dc)
                                desc_parts.append(f"{tm}{deg}")
                                parts_out.append(" ".join(desc_parts).strip())
                                text = " ".join(parts_out).strip()
                                if text:
                                    return text + " (via Safari)"
                        except Exception:
                            pass
                    # AppleScript fallback if JXA returned nothing
                    if not jxa_result_text:
                        try:
                            applescript = (
                                'tell application "Safari"\n'
                                '  tell front document\n'
                                '    set res to do JavaScript "(function() {\\n'
                                '      const norm = (s) => (s || \\"\\" ).toString().trim();\\n'
                                '      const pick = (sel) => {\\n'
                                '        try { const el = document.querySelector(sel); return norm(el ? (el.innerText || el.textContent || el.value || \\"\\" ) : \\"\\" ); } catch (e) { return \\"\\" ; }\\n'
                                '      };\\n'
                                '      const tm = pick(\\\"#wob_tm\\\");\\n'
                                '      const dc = pick(\\\"#wob_dc\\\");\\n'
                                '      const loc = pick(\\\"#wob_loc\\\");\\n'
                                '      const unit = pick(\\\"#wob_dts\\\");\\n'
                                '      return [tm, dc, loc, unit].join(\\\"||\\\");\\n'
                                '    })()"\n'
                                '    return res\n'
                                '  end tell\n'
                                'end tell'
                            )
                            r2 = subprocess.run(["osascript", "-e", applescript], capture_output=True, text=True, timeout=6)
                            if r2.returncode == 0:
                                out2 = (r2.stdout or "").strip()
                                if out2:
                                    parts = out2.split("||")
                                    tm = (parts[0] if len(parts) > 0 else "").strip()
                                    dc = (parts[1] if len(parts) > 1 else "").strip()
                                    locn = (parts[2] if len(parts) > 2 else "").strip()
                                    unit = (parts[3] if len(parts) > 3 else "").strip()
                                    if tm:
                                        deg = "°C" if "F" not in unit.upper() else "°F"
                                        generic = {"weather", "météo", "wetter", "tiempo", "tempo", "pogoda"}
                                        base_name = loc if not use_current else ip_disp
                                        name = (locn if locn and (locn.strip().lower() not in generic) else (base_name or "")).strip()
                                        if not name and ip_disp:
                                            name = ip_disp
                                        parts_out = []
                                        if name:
                                            parts_out.append(f"Weather now in {name}:")
                                        else:
                                            parts_out.append("Weather now:")
                                        desc_parts = []
                                        if dc:
                                            desc_parts.append(dc)
                                        desc_parts.append(f"{tm}{deg}")
                                        parts_out.append(" ".join(desc_parts).strip())
                                        text = " ".join(parts_out).strip()
                                        if text:
                                            return text + " (via Safari)"
                        except Exception:
                            pass
                    # Network parse fallback (no Playwright, no Chrome)
                    try:
                        from urllib.request import Request, urlopen
                        ua = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.4 Safari/605.1.15"
                        req = Request(url, headers={"User-Agent": ua})
                        with urlopen(req, timeout=6) as resp:
                            html = resp.read().decode("utf-8", "ignore")
                        import re as _re
                        def _pick(pattern: str) -> str:
                            m = _re.search(pattern, html, flags=_re.IGNORECASE | _re.DOTALL)
                            return (m.group(1).strip() if m else "")
                        tm = _pick(r'id=["\\\']wob_tm["\\\'][^>]*>(\\d+)')
                        dc = _pick(r'id=["\\\']wob_dc["\\\'][^>]*>([^<]+)')
                        locn = _pick(r'id=["\\\']wob_loc["\\\'][^>]*>([^<]+)')
                        deg = "°C" if "°F" not in html else "°F"
                        if tm:
                            generic = {"weather", "météo", "wetter", "tiempo", "tempo", "pogoda"}
                            base_name = loc if not use_current else ip_disp
                            name = (locn if locn and (locn.strip().lower() not in generic) else (base_name or "")).strip()
                            if not name and ip_disp:
                                name = ip_disp
                            parts_out = []
                            if name:
                                parts_out.append(f"Weather now in {name}:")
                            else:
                                parts_out.append("Weather now:")
                            desc_parts = []
                            if dc:
                                desc_parts.append(dc)
                            desc_parts.append(f"{tm}{deg}")
                            parts_out.append(" ".join(desc_parts).strip())
                            text = " ".join(parts_out).strip()
                            if text:
                                return text + " (via Safari)"
                    except Exception:
                        pass
                    name = loc if loc and loc.lower() not in ("current location", "here", "my location", "current") else ""
                    p1 = f"Opened Safari to weather for {name}" if name else "Opened Safari to current weather"
                    return f"Error scraping weather in Safari; {p1} (via Safari)"
                except Exception:
                    pass

            # Use scraper for accurate parsing if available (non-macOS)
            if self.browser is None:
                if BrowserManager is None:
                    # If no scraper available, at least opened Safari
                    return None
                self.browser = BrowserManager()
            r1 = self._handle_browser("open_page", {"url": url})
            data = self._handle_browser("scrape", {"fields": {"temp": "#wob_tm", "desc": "#wob_dc", "loc": "#wob_loc", "unit": "#wob_dts"}})
            if isinstance(data, str) and data.startswith("{"):
                j = json.loads(data)
                items = j.get("items") or []
                if items:
                    rec = items[0] or {}
                    temp = str(rec.get("temp") or "").strip()
                    desc = str(rec.get("desc") or "").strip()
                    locn = str(rec.get("loc") or "").strip()
                    unit = str(rec.get("unit") or "").strip()
                    if temp:
                        deg = "°C"
                        if "°F" in unit:
                            deg = "°F"
                        name = locn or (loc if loc and loc.lower() not in ("current location", "here", "my location", "current") else "")
                        parts = []
                        if name:
                            parts.append(f"Weather now in {name}:")
                        else:
                            parts.append("Weather now:")
                        d = []
                        if desc:
                            d.append(desc)
                        d.append(f"{temp}{deg}")
                        parts.append(" ".join(d).strip())
                        text = " ".join(parts).strip()
                        if text:
                            suffix = " (via Safari)" if platform.system() == "Darwin" else " (via browser)"
                            return text + suffix
            urls = self._handle_browser("search", {"query": q})
            if isinstance(urls, list) and urls:
                self._handle_browser("open_page", {"url": urls[0]})
                body = self._handle_browser("extract_content", {"selector": "body"})
                if isinstance(body, str) and body:
                    import re
                    m = re.search(r"(\\d{1,2})\\s*°\\s*([CF])", body)
                    if m:
                        t = m.group(1)
                        u = m.group(2)
                        name = loc if loc and loc.lower() not in ("current location", "here", "my location", "current") else ""
                        p1 = f"Weather now in {name}:" if name else "Weather now:"
                        suffix = " (via Safari)" if platform.system() == "Darwin" else " (via browser)"
                        return f"{p1} {t}°{u}{suffix}"
            return None
        except Exception:
            return None

    def _should_use_fallback(self, result: str, action: str) -> bool:
        """Check if we should try smart fallback based on result."""
        if not self._fallback_engine:
            return False
        if not result:
            return True
        
        result_lower = result.lower()
        failure_indicators = [
            "error", "failed", "denied", "not found", "unavailable",
            "couldn't", "could not", "unable", "no controllable",
            "unknown", "unsupported"
        ]
        return any(ind in result_lower for ind in failure_indicators)

    def _try_smart_fallback(
        self,
        tool: str,
        action: str,
        params: dict,
        original_error: str,
    ) -> Optional[str]:
        """Try smart fallback strategies for failed action."""
        if not self._fallback_engine or not SMART_FALLBACK_AVAILABLE:
            return None
        
        try:
            context = ActionContext(
                tool=tool,
                action=action,
                params=params or {},
                original_error=original_error,
            )
            
            # Define a no-op primary (since we already tried)
            def already_failed():
                return original_error
            
            result = self._fallback_engine.execute_with_fallback(context, already_failed)
            
            if result.success:
                strategy_name = result.strategy_used.value if result.strategy_used else "fallback"
                return f"{result.message} (via {strategy_name})"
            
            return None
        except Exception:
            return None

    def _describe_action(self, tool, action, params):
        if tool == "browser":
            if action == "search":
                return f"Search Google for '{params.get('query', '')}'"
            if action == "open_page":
                return f"Open page: {params.get('url', '')}"
            if action == "click_selector":
                return f"Click element: {params.get('selector', '')}"
            if action == "extract_content":
                return f"Extract content from selector: {params.get('selector', 'body')}"
        elif tool in ("desktop", "open_app"):
            if action == "type_text":
                return f"Type text: '{params.get('text', '')}'"
            if action == "click_at":
                return f"Click at ({params.get('x', '?')}, {params.get('y', '?')})"
            if action == "press_hotkey":
                return f"Press hotkey: {'+'.join(params.get('keys', []))}"
            if action == "open_application":
                return f"Open application: {params.get('application', '')}"
            if action == "close_application":
                return f"Close application: {params.get('application', '')}"
            if action == "focus_application":
                return f"Focus application: {params.get('application', '')}"
            if action == "take_screenshot":
                return f"Take a screenshot"
            if action == "open_file":
                return f"Open file: {params.get('path', '')}"
            if action == "create_directory":
                return f"Create directory '{params.get('name', '')}' at {params.get('path', '')}"
            if action == "stop_music":
                app = str(params.get("application", "") or "").strip()
                if app:
                    return f"Stop music in {app}"
                return "Stop active music playback"
            if action == "play_music":
                app = str(params.get("application", "") or "").strip()
                if app:
                    return f"Start music in {app}"
                return "Start/resume music playback"
            if action == "take_picture":
                app = str(params.get("application", "") or "").strip()
                if app:
                    return f"Take a picture using {app}"
                return "Take a picture using Photo Booth"
            if action == "move_to_color_target":
                return f"Move to color '{params.get('color', '')}' and {'click' if params.get('click') else 'hover'}"
            if action == "move_to_corner_color":
                return f"Move to color '{params.get('color', '')}' at corner {params.get('corner', '')}"
            if action == "move_to_text_target":
                return f"Move to text '{params.get('text', '')}' and {'click' if params.get('click') else 'hover'}"
            if action == "move_mouse":
                return f"Move mouse to ({params.get('x', '?')}, {params.get('y', '?')})"
            if action == "drag_mouse":
                return f"Drag mouse from ({params.get('from_x', '?')}, {params.get('from_y', '?')}) to ({params.get('to_x', '?')}, {params.get('to_y', '?')})"
            if action == "right_click":
                return f"Right-click at ({params.get('x', '?')}, {params.get('y', '?')})"
            if action == "double_click":
                return f"Double-click at ({params.get('x', '?')}, {params.get('y', '?')})"
            if action == "scroll":
                return f"Scroll by {params.get('amount', 0)}"
            if action == "copy":
                return "Copy to clipboard"
            if action == "paste":
                return "Paste from clipboard"
            if action == "cut":
                return "Cut to clipboard"
            if action == "select_all":
                return "Select all"
            if action == "wait_for_text":
                return f"Wait for text '{params.get('text', '')}' to appear on screen"
            if action == "wait_for_app":
                return f"Wait for app '{params.get('app', '') or params.get('application', '')}' to activate"
            if action == "wait_for_change":
                return f"Wait for screen to change (timeout={params.get('timeout', 10)}s)"
            if action == "wait_for_element":
                return f"Wait for UI element '{params.get('label', '')}' to appear"
            if action == "assert_text_visible":
                return f"Assert text '{params.get('text', '')}' is visible"
            if action == "assert_app_active":
                return f"Assert app '{params.get('app', '') or params.get('application', '')}' is active"
            if action == "check_screen":
                return "Check current screen state"
        return f"{tool} {action} with params {params}"

    def _log(self, tool, action, params, outcome):
        if log_event is None:
            if DB_IMPORT_ERROR is not None:
                print(f"[ActionDispatcher] Log write skipped: {DB_IMPORT_ERROR}")
            return
        try:
            log_event(
                "info",
                f"automation_{tool}_{action}",
                {"params": params, "outcome": outcome},
            )
        except Exception as exc:
            print(f"[ActionDispatcher] Log write failed: {exc}")
