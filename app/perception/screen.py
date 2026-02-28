import threading
import time
from datetime import datetime
from typing import Dict, Optional

from AppKit import NSWorkspace
from Quartz import CGWindowListCopyWindowInfo, kCGWindowListOptionOnScreenOnly, kCGNullWindowID


class ScreenEye(threading.Thread):
    """
    Polls the active window and application every second.
    """
    def __init__(self, callback=None):
        super().__init__(daemon=True)
        self.callback = callback
        self._stop_event = threading.Event()
        self.latest_info: Optional[Dict] = None

    def stop(self):
        self._stop_event.set()

    def run(self):
        while not self._stop_event.is_set():
            try:
                info = self._get_active_window_info()
                self.latest_info = info
                if self.callback:
                    self.callback(info)
            except Exception as e:
                print(f"[ScreenEye] Error: {e}")
                if "AX" in str(e) or "access" in str(e).lower():
                    print("[ScreenEye] Missing Accessibility Permissions. Please grant terminal access in System Settings.")
            time.sleep(1.0)

    def _get_active_window_info(self) -> Dict:
        options = kCGWindowListOptionOnScreenOnly
        window_list = CGWindowListCopyWindowInfo(options, kCGNullWindowID)
        frontmost_pid = NSWorkspace.sharedWorkspace().frontmostApplication().processIdentifier()
        app_name = NSWorkspace.sharedWorkspace().frontmostApplication().localizedName()
        window_title = None
        for win in window_list:
            if win.get('kCGWindowOwnerPID') == frontmost_pid:
                window_title = win.get('kCGWindowName')
                break
        return {
            "app_name": app_name or "Unknown",
            "window_title": window_title or "Unknown",
            "timestamp": datetime.now().isoformat(),
        }
