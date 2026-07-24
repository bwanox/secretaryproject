import queue
from typing import Dict, Optional, TYPE_CHECKING

from .audio import DragonEar
from .screen import ScreenEye

if TYPE_CHECKING:
    from app.core.event_bus import EventBus

PERCEPTION_CONTEXT_CHANGED = "PERCEPTION_CONTEXT_CHANGED"


class PerceptionManager:
    """
    Orchestrates DragonEar and ScreenEye, aggregates context.
    """
    def __init__(self, event_bus: Optional["EventBus"] = None):
        self.audio_queue = queue.Queue()
        self.screen_queue = queue.Queue()
        self.current_context = {"last_heard": None, "screen": None}
        self.event_bus = event_bus
        self.ear = DragonEar(callback=self._on_audio)
        self.eye = ScreenEye(callback=self._on_screen)

    def _publish_context_changed(self) -> None:
        if self.event_bus is None:
            return
        try:
            self.event_bus.publish(PERCEPTION_CONTEXT_CHANGED, dict(self.current_context))
        except Exception:
            pass

    def _on_audio(self, text: str):
        if text == self.current_context.get("last_heard"):
            return
        self.current_context["last_heard"] = text
        self._publish_context_changed()

    def _on_screen(self, info: Dict):
        if info == self.current_context.get("screen"):
            return
        self.current_context["screen"] = info
        self._publish_context_changed()

    def start(self):
        self.ear.start()
        self.eye.start()

    def stop(self):
        self.ear.stop()
        self.eye.stop()

    def get_live_context(self) -> str:
        screen = self.current_context.get("screen") or {}
        last_heard = self.current_context.get("last_heard") or ""
        app = screen.get("app_name", "Unknown")
        title = screen.get("window_title", "Unknown")
        return f"User is currently looking at [{title}] in [{app}]. They just said: '{last_heard}'."
