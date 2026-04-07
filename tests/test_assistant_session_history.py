import threading
from datetime import datetime, timezone
from types import SimpleNamespace

from app.gui.secretary_service import SecretaryService
from app.gui.services.assistant_service import AssistantService


def _make_service_with_cutoff(cutoff=None):
    service = SecretaryService.__new__(SecretaryService)
    service._assistant_session_cutoff_at = cutoff
    service._assistant_settings_enabled = False
    service._set_assistant_setting = lambda *args, **kwargs: True
    service._now_local = lambda: datetime(2026, 3, 28, 21, 30, tzinfo=timezone.utc)
    return service


def test_history_entry_after_session_cutoff_uses_timestamp() -> None:
    cutoff = datetime(2026, 3, 28, 21, 0, tzinfo=timezone.utc)
    service = _make_service_with_cutoff(cutoff)

    older = {"timestamp": "2026-03-28T20:59:00+00:00"}
    newer = {"timestamp": "2026-03-28T21:01:00+00:00"}

    assert service._history_entry_after_session_cutoff(older) is False
    assert service._history_entry_after_session_cutoff(newer) is True


def test_reset_assistant_session_sets_cutoff_and_clears_live_history() -> None:
    host = SimpleNamespace()
    host._assistant_history = [{"role": "user", "content": "old"}]
    host._assistant_history_lock = threading.Lock()
    host._last_assistant_response = "old reply"
    host._assistant_settings_enabled = False
    host._set_assistant_setting = lambda *args, **kwargs: True
    host._assistant_session_cutoff_at = None
    host._append_activity = lambda *args, **kwargs: None
    host._now_local = lambda: datetime(2026, 3, 28, 21, 14, tzinfo=timezone.utc)
    host._set_assistant_session_cutoff = lambda cutoff: setattr(host, "_assistant_session_cutoff_at", cutoff)

    service = AssistantService(host)
    result = service.reset_assistant_session()

    assert host._assistant_history == []
    assert host._last_assistant_response == ""
    assert host._assistant_session_cutoff_at == datetime(2026, 3, 28, 21, 14, tzinfo=timezone.utc)
    assert result["cleared"] is True


def test_recent_assistant_history_hides_rows_before_last_clear() -> None:
    cutoff = datetime(2026, 3, 28, 21, 0, tzinfo=timezone.utc)
    rows = [
        {
            "role": "user",
            "content": "old user",
            "source": "gui",
            "memory_kind": "moment",
            "timestamp": "2026-03-28T20:50:00+00:00",
            "created_at": datetime(2026, 3, 28, 20, 50, tzinfo=timezone.utc),
        },
        {
            "role": "assistant",
            "content": "old assistant",
            "source": "gui",
            "memory_kind": "moment",
            "timestamp": "2026-03-28T20:51:00+00:00",
            "created_at": datetime(2026, 3, 28, 20, 51, tzinfo=timezone.utc),
        },
        {
            "role": "user",
            "content": "new user",
            "source": "gui",
            "memory_kind": "moment",
            "timestamp": "2026-03-28T21:05:00+00:00",
            "created_at": datetime(2026, 3, 28, 21, 5, tzinfo=timezone.utc),
        },
        {
            "role": "assistant",
            "content": "new assistant",
            "source": "gui",
            "memory_kind": "moment",
            "timestamp": "2026-03-28T21:06:00+00:00",
            "created_at": datetime(2026, 3, 28, 21, 6, tzinfo=timezone.utc),
        },
    ]

    host = SimpleNamespace(
        _assistant_memory_enabled=True,
        ASSISTANT_UI_HISTORY_WINDOW=60,
        _assistant_session_cutoff_at=cutoff,
        _get_memory_cache_snapshot=lambda: rows,
        _history_entry_after_session_cutoff=_make_service_with_cutoff(cutoff)._history_entry_after_session_cutoff,
        _normalize_memory_source=lambda value: str(value or "gui"),
        _normalize_memory_kind=lambda value: str(value or "moment"),
    )

    history = AssistantService(host).get_recent_assistant_history(limit=10)

    assert [item["content"] for item in history] == ["new user", "new assistant"]
