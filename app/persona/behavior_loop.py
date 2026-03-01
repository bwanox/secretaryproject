import threading
import time
from typing import List, Dict
from app.persona.engine import PersonaManager

class BehaviorAnalyzer(threading.Thread):
    """
    Analyzes user behavior and updates psychographic traits based on window events and feedback.
    """
    def __init__(self, persona_manager: PersonaManager):
        super().__init__(daemon=True)
        self.persona_manager = persona_manager
        self.window_events: List[Dict] = []
        self.feedback_events: List[Dict] = []
        self._stop_event = threading.Event()

    def add_window_event(self, event: Dict):
        self.window_events.append(event)

    def add_feedback_event(self, event: Dict):
        self.feedback_events.append(event)

    def stop(self):
        self._stop_event.set()

    def run(self):
        while not self._stop_event.is_set():
            self._analyze_window_events()
            self._analyze_feedback_events()
            self._stop_event.wait(timeout=10.0)

    def _analyze_window_events(self):
        # Example: If user spends >2h in VS Code/Terminal, increase technical_focus and conciseness
        app_times = {}
        now = time.time()
        for event in self.window_events:
            app = event.get("app_name")
            ts = event.get("timestamp")
            if app and ts:
                app_times.setdefault(app, []).append(ts)
        # Heuristic: If VS Code/Terminal >2h
        for app in ["VS Code", "Terminal"]:
            times = app_times.get(app, [])
            if len(times) > 0:
                # Assume timestamps are ISO strings, convert to epoch
                first = self._iso_to_epoch(times[0])
                last = self._iso_to_epoch(times[-1])
                duration = last - first
                if duration > 2 * 3600:
                    self._apply_trait("conscientiousness", 0.1)
                    self._apply_trait("verbosity", -0.1)
        # Spotify/YouTube: increase tone (casual)
        for app in ["Spotify", "YouTube"]:
            times = app_times.get(app, [])
            if len(times) > 0:
                self._apply_trait("tone", 0.05)

    def _analyze_feedback_events(self):
        # Example: Negative sentiment in voice = decrease agreeableness, verbosity
        for event in self.feedback_events:
            sentiment = event.get("sentiment")
            if sentiment == "negative":
                self._apply_trait("agreeableness", -0.1)
                self._apply_trait("verbosity", -0.1)
            elif sentiment == "positive":
                self._apply_trait("agreeableness", 0.1)
        self.feedback_events.clear()

    def _apply_trait(self, trait_name: str, delta: float) -> None:
        try:
            if hasattr(self.persona_manager, "apply_trait_signal"):
                self.persona_manager.apply_trait_signal(trait_name, delta, confidence=0.6)
            else:
                self.persona_manager.update_trait(trait_name, delta)
        except Exception:
            return

    def _iso_to_epoch(self, iso_str):
        from datetime import datetime
        try:
            dt = datetime.fromisoformat(iso_str)
            return dt.timestamp()
        except Exception:
            return time.time()
