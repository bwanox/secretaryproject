import threading
import queue
from typing import Any, Callable, Dict, List

from app.database import log_event


class EventBus:
    def __init__(self):
        self.subscribers: Dict[str, List[Callable[[dict], None]]] = {}
        self.background_subscribers: Dict[str, List[Callable[[dict], None]]] = {}
        self.event_queue = queue.Queue()
        self._stop_event = threading.Event()
        self.processor = BackgroundProcessor(self.event_queue, self._stop_event, self.background_subscribers)
        self.processor.start()

    def publish(self, event_type: str, data: dict):
        self.event_queue.put((event_type, data))
        for cb in self.subscribers.get(event_type, []):
            try:
                cb(data)
            except Exception as exc:
                log_event("error", f"EventBus subscriber error for {event_type}: {exc}")

    def subscribe(self, event_type: str, callback: Callable[[dict], None]):
        self.subscribers.setdefault(event_type, []).append(callback)

    def subscribe_background(self, event_type: str, callback: Callable[[dict], None]):
        self.background_subscribers.setdefault(event_type, []).append(callback)

    def stop(self):
        self._stop_event.set()
        self.processor.join()


class BackgroundProcessor(threading.Thread):
    def __init__(
        self,
        event_queue: queue.Queue,
        stop_event: threading.Event,
        handlers: Dict[str, List[Callable[[dict], None]]],
    ):
        super().__init__(daemon=True)
        self.event_queue = event_queue
        self.stop_event = stop_event
        self.handlers = handlers

    def run(self):
        while not self.stop_event.is_set():
            try:
                event_type, data = self.event_queue.get(timeout=1)
            except queue.Empty:
                continue
            try:
                for handler in self.handlers.get(event_type, []):
                    try:
                        handler(data)
                    except Exception as exc:
                        log_event("error", f"Background handler error for {event_type}: {exc}")
            except Exception as exc:
                log_event("error", f"BackgroundProcessor error for {event_type}: {exc}")
