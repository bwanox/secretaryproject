import queue
from typing import Dict, Optional

from .audio import DragonEar
from .screen import ScreenEye


class PerceptionManager:
    """
    Orchestrates DragonEar and ScreenEye, aggregates context.
    """
    def __init__(self):
        self.audio_queue = queue.Queue()
        self.screen_queue = queue.Queue()
        self.current_context = {"last_heard": None, "screen": None}
        self.ear = DragonEar(callback=self._on_audio)
        self.eye = ScreenEye(callback=self._on_screen)

    def _on_audio(self, text: str):
        self.current_context["last_heard"] = text

    def _on_screen(self, info: Dict):
        self.current_context["screen"] = info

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
