import os
import platform
import threading
from typing import Optional

try:
    import tkinter as tk
except Exception:  # pragma: no cover - runtime environment dependent
    tk = None

class SafetyGovernor:
    """
    Handles approval before automation actions.
    Modes:
      - auto  (default): use popup when safe, otherwise allow to avoid bridge crash
      - popup: force popup (falls back to deny if popup cannot be created)
      - allow: always allow
      - deny: always deny
    """
    def __init__(self):
        self.mode = str(os.getenv("AUTOMATION_APPROVAL_MODE", "auto")).strip().lower() or "auto"
        try:
            self.timeout_ms = max(1000, int(float(os.getenv("AUTOMATION_APPROVAL_TIMEOUT_SECONDS", "30")) * 1000))
        except Exception:
            self.timeout_ms = 30000

    @staticmethod
    def _can_use_tk_popup() -> bool:
        if tk is None:
            return False
        # Tk popups are unstable from non-main threads (notably on macOS under Electron bridge).
        if threading.current_thread() is not threading.main_thread():
            return False
        return True

    def _ask_permission_popup(self, action_description: str) -> Optional[bool]:
        if not self._can_use_tk_popup():
            return None
        try:
            result = False

            def on_allow():
                nonlocal result
                result = True
                root.destroy()

            def on_deny():
                nonlocal result
                result = False
                root.destroy()

            def on_timeout():
                nonlocal result
                result = False
                root.destroy()

            root = tk.Tk()
            root.title("AI Action Request")
            root.attributes("-topmost", True)
            root.geometry("440x190")
            label = tk.Label(
                root,
                text=f"The AI wants to: {action_description}",
                wraplength=410,
                font=("Arial", 12),
            )
            label.pack(pady=20)
            btn_frame = tk.Frame(root)
            btn_frame.pack(pady=10)
            allow_btn = tk.Button(btn_frame, text="ALLOW", bg="green", fg="white", width=10, command=on_allow)
            allow_btn.pack(side=tk.LEFT, padx=10)
            deny_btn = tk.Button(btn_frame, text="DENY", bg="red", fg="white", width=10, command=on_deny)
            deny_btn.pack(side=tk.LEFT, padx=10)
            root.after(self.timeout_ms, on_timeout)
            root.mainloop()
            return bool(result)
        except Exception as exc:
            print(f"[SafetyGovernor] Popup approval failed: {exc}")
            return None

    def ask_permission(self, action_description: str) -> bool:
        if self.mode == "allow":
            return True
        if self.mode == "deny":
            return False

        popup_result = self._ask_permission_popup(action_description)
        if popup_result is not None:
            return popup_result

        if self.mode == "popup":
            print("[SafetyGovernor] Popup mode requested, but popup is unavailable. Denying action.")
            return False

        # Auto mode fallback: avoid crashing bridge when popup is unavailable.
        system_name = platform.system()
        if threading.current_thread() is not threading.main_thread():
            print(
                f"[SafetyGovernor] Popup unavailable on {system_name} worker thread; auto-allowing action: "
                f"{action_description}"
            )
            return True

        print(f"[SafetyGovernor] Popup unavailable; auto-allowing action: {action_description}")
        return True

    def ask_permission_strict(self, action_description: str) -> bool:
        """
        Requires an interactive popup approval. If a popup cannot be shown,
        denies the action. This is intended for hazardous operations.
        """
        # try popup; if unavailable, deny
        popup_result = self._ask_permission_popup(action_description)
        if popup_result is None:
            # popup not available => deny
            return False
        return bool(popup_result)
