"""
Proactive notification primitive.

This does not decide *when* to notify the user -- no trigger heuristics live
here. It only provides a rate-limited way to publish a notification once
something else (a future calendar-aware reminder, a flagged-app watcher,
etc.) decides one is warranted. Routes through the existing EventBus so it
reaches the GUI via the same generic event relay already used for other
event types, rather than depending on SecretaryService internals directly.
"""
from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.event_bus import EventBus

USER_NOTIFICATION = "USER_NOTIFICATION"


class Notifier:
    """Rate-limited proactive notification dispatcher."""

    def __init__(self, event_bus: "EventBus", cooldown_seconds: float = 10.0) -> None:
        self._event_bus = event_bus
        self._cooldown_seconds = max(0.0, cooldown_seconds)
        self._last_notified_at: float = 0.0
        self._lock = threading.Lock()

    def notify_user(
        self,
        message: str,
        channel: str = "gui",
        level: str = "info",
    ) -> bool:
        """
        Publish a proactive notification if the cooldown has elapsed.
        Returns True if the notification was sent, False if suppressed.
        """
        now = time.time()
        with self._lock:
            if now - self._last_notified_at < self._cooldown_seconds:
                return False
            self._last_notified_at = now

        self._event_bus.publish(
            USER_NOTIFICATION,
            {"message": message, "channel": channel, "level": level, "timestamp": now},
        )
        return True
