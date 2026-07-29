import app.context.fetchers as fetchers_module
from app.core.notifications import Notifier
from app.gui.secretary_service import SecretaryService


def _make_service(*, event_bus=None, tts_active=False) -> SecretaryService:
    svc = SecretaryService.__new__(SecretaryService)
    svc._proactive_notified_keys = set()
    svc.event_bus = event_bus
    svc._notifier = None
    svc._notifier_bus_ref = None
    svc._activity_log = []
    svc._is_tts_active = lambda: tts_active
    svc._append_activity = lambda message, level="info": svc._activity_log.append(message)
    return svc


def test_check_proactive_calendar_notifies_and_dedupes(monkeypatch) -> None:
    svc = _make_service()
    spoken = []
    svc._speak_text_async = lambda text, request_id=None: spoken.append(text)

    monkeypatch.setattr(
        fetchers_module.CalendarContextFetcher,
        "fetch_imminent",
        staticmethod(lambda lookahead_minutes=15: [{"title": "Team Standup", "minutes_until": 10, "kind": "event"}]),
    )

    svc._check_proactive_calendar(lookahead_minutes=15, voice_enabled=True)

    assert len(svc._activity_log) == 1
    assert "Team Standup" in svc._activity_log[0]
    assert "starts" in svc._activity_log[0]
    assert spoken == [svc._activity_log[0]]

    # Second check with the same imminent item must not re-notify.
    svc._check_proactive_calendar(lookahead_minutes=15, voice_enabled=True)
    assert len(svc._activity_log) == 1
    assert len(spoken) == 1


def test_check_proactive_calendar_reminder_uses_due_verb(monkeypatch) -> None:
    svc = _make_service()
    svc._speak_text_async = lambda text, request_id=None: None

    monkeypatch.setattr(
        fetchers_module.CalendarContextFetcher,
        "fetch_imminent",
        staticmethod(lambda lookahead_minutes=15: [{"title": "Buy milk", "minutes_until": 1, "kind": "reminder"}]),
    )

    svc._check_proactive_calendar(lookahead_minutes=15, voice_enabled=False)

    assert len(svc._activity_log) == 1
    assert "due in about 1 minute." in svc._activity_log[0]  # singular, no trailing 's'


def test_check_proactive_calendar_skips_voice_when_tts_active(monkeypatch) -> None:
    svc = _make_service(tts_active=True)
    spoken = []
    svc._speak_text_async = lambda text, request_id=None: spoken.append(text)

    monkeypatch.setattr(
        fetchers_module.CalendarContextFetcher,
        "fetch_imminent",
        staticmethod(lambda lookahead_minutes=15: [{"title": "Dentist", "minutes_until": 5, "kind": "event"}]),
    )

    svc._check_proactive_calendar(lookahead_minutes=15, voice_enabled=True)

    assert len(svc._activity_log) == 1  # still logged
    assert spoken == []  # but not spoken, since TTS was already active


def test_get_notifier_returns_none_without_event_bus() -> None:
    svc = _make_service(event_bus=None)
    assert svc._get_notifier() is None


def test_get_notifier_reuses_instance_for_same_event_bus() -> None:
    class _FakeBus:
        def publish(self, *args, **kwargs):
            pass

    bus = _FakeBus()
    svc = _make_service(event_bus=bus)

    first = svc._get_notifier()
    second = svc._get_notifier()
    assert first is second
    assert isinstance(first, Notifier)


def test_get_notifier_rebuilds_when_event_bus_instance_changes() -> None:
    class _FakeBus:
        def publish(self, *args, **kwargs):
            pass

    svc = _make_service(event_bus=_FakeBus())
    first = svc._get_notifier()

    svc.event_bus = _FakeBus()  # simulate stop_event_bus()/start_event_bus() swapping instances
    second = svc._get_notifier()

    assert first is not second
