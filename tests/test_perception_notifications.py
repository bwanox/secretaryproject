"""
app.perception.manager imports platform-specific hardware libraries
(pyaudio, AppKit/Quartz) at module level via its audio/screen submodules,
which aren't installable on a headless Linux CI runner. Stub those two
submodules in sys.modules before importing the manager so we can exercise
its real event-bus-publishing logic without touching real hardware.
"""
import sys
import types



def _install_perception_hardware_stubs():
    audio_stub = types.ModuleType("app.perception.audio")

    class _StubDragonEar:
        def __init__(self, callback=None):
            self.callback = callback

        def start(self):
            pass

        def stop(self):
            pass

    audio_stub.DragonEar = _StubDragonEar

    screen_stub = types.ModuleType("app.perception.screen")

    class _StubScreenEye:
        def __init__(self, callback=None):
            self.callback = callback

        def start(self):
            pass

        def stop(self):
            pass

    screen_stub.ScreenEye = _StubScreenEye

    sys.modules["app.perception.audio"] = audio_stub
    sys.modules["app.perception.screen"] = screen_stub


_install_perception_hardware_stubs()

from app.perception.manager import PerceptionManager, PERCEPTION_CONTEXT_CHANGED  # noqa: E402


class _FakeEventBus:
    def __init__(self):
        self.published = []

    def publish(self, event_type, data):
        self.published.append((event_type, data))


def test_on_screen_publishes_when_context_changes():
    bus = _FakeEventBus()
    manager = PerceptionManager(event_bus=bus)

    manager._on_screen({"app_name": "Spotify", "window_title": "Now Playing"})

    assert len(bus.published) == 1
    event_type, data = bus.published[0]
    assert event_type == PERCEPTION_CONTEXT_CHANGED
    assert data["screen"]["app_name"] == "Spotify"


def test_on_screen_does_not_publish_when_context_unchanged():
    bus = _FakeEventBus()
    manager = PerceptionManager(event_bus=bus)

    info = {"app_name": "Spotify", "window_title": "Now Playing"}
    manager._on_screen(info)
    manager._on_screen(dict(info))  # identical content, new dict instance

    assert len(bus.published) == 1


def test_on_audio_publishes_only_on_new_text():
    bus = _FakeEventBus()
    manager = PerceptionManager(event_bus=bus)

    manager._on_audio("open spotify")
    manager._on_audio("open spotify")
    manager._on_audio("play the next track")

    assert [d["last_heard"] for _, d in bus.published] == ["open spotify", "play the next track"]


def test_perception_manager_without_event_bus_does_not_raise():
    manager = PerceptionManager()
    manager._on_screen({"app_name": "Chrome"})
    manager._on_audio("hello")
    assert manager.current_context["screen"]["app_name"] == "Chrome"


from app.core.event_bus import EventBus  # noqa: E402
from app.core.notifications import Notifier, USER_NOTIFICATION  # noqa: E402


def test_notify_user_sends_and_then_suppresses_within_cooldown():
    bus = EventBus()
    try:
        received = []
        bus.subscribe(USER_NOTIFICATION, lambda data: received.append(data))
        notifier = Notifier(bus, cooldown_seconds=60.0)

        sent_first = notifier.notify_user("Meeting in 10 minutes")
        sent_second = notifier.notify_user("Another message right after")

        assert sent_first is True
        assert sent_second is False
        assert len(received) == 1
        assert received[0]["message"] == "Meeting in 10 minutes"
    finally:
        bus.stop()


def test_notify_user_allows_a_second_send_after_cooldown_elapses(monkeypatch):
    bus = EventBus()
    try:
        notifier = Notifier(bus, cooldown_seconds=5.0)

        assert notifier.notify_user("first") is True
        assert notifier.notify_user("too soon") is False

        # Simulate cooldown having elapsed.
        notifier._last_notified_at -= 10.0

        assert notifier.notify_user("after cooldown") is True
    finally:
        bus.stop()
