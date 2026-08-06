import app.context.fetchers as fetchers_module
from app.context.fetchers import CalendarContextFetcher
from app.context.manager import ContextManager
from app.context.models import ContextType
from app.gui.secretary_service import SecretaryService


def test_fetch_today_events_parses_applescript_output(monkeypatch) -> None:
    def _fake_run(script, timeout=4):
        return "true###Team Standup|7/29/2026 9:00:00 AM\nDentist|7/29/2026 5:00:00 PM"

    monkeypatch.setattr(fetchers_module, "_run_applescript", _fake_run)

    events, is_busy = CalendarContextFetcher._fetch_today_events()

    assert is_busy is True
    assert events == [
        {"title": "Team Standup", "start_time": "7/29/2026 9:00:00 AM"},
        {"title": "Dentist", "start_time": "7/29/2026 5:00:00 PM"},
    ]


def test_fetch_today_events_degrades_gracefully_on_error(monkeypatch) -> None:
    monkeypatch.setattr(fetchers_module, "_run_applescript", lambda script, timeout=4: "Error: AppleScript timed out")

    events, is_busy = CalendarContextFetcher._fetch_today_events()

    assert events == []
    assert is_busy is False


def test_fetch_pending_reminders_parses_and_caps_output(monkeypatch) -> None:
    lines = "\n".join(f"Reminder {i}|" for i in range(30))
    monkeypatch.setattr(fetchers_module, "_run_applescript", lambda script, timeout=4: lines)

    reminders = CalendarContextFetcher._fetch_pending_reminders()

    assert len(reminders) == 20  # capped
    assert reminders[0] == {"title": "Reminder 0", "start_time": ""}


def test_fetch_returns_real_calendar_context_shape(monkeypatch) -> None:
    monkeypatch.setattr(fetchers_module.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(
        CalendarContextFetcher,
        "_fetch_today_events",
        staticmethod(lambda: ([{"title": "Standup", "start_time": "9:00 AM"}], True)),
    )
    monkeypatch.setattr(
        CalendarContextFetcher,
        "_fetch_pending_reminders",
        staticmethod(lambda: [{"title": "Buy milk", "start_time": ""}]),
    )

    ctx = CalendarContextFetcher.fetch()

    assert ctx.today_events == [{"title": "Standup", "start_time": "9:00 AM"}]
    assert ctx.upcoming_meetings == [{"title": "Buy milk", "start_time": ""}]
    assert ctx.free_busy_status == "busy"


def test_collect_context_skips_calendar_fetcher_when_not_requested(monkeypatch) -> None:
    manager = ContextManager(enable_conversation=False, enable_system_state=False)
    calls = {"calendar": 0}

    def _tracked_fetch():
        calls["calendar"] += 1
        return None

    monkeypatch.setattr(manager.calendar_fetcher, "fetch", _tracked_fetch)

    manager._collect_context(context_types={ContextType.TEMPORAL})
    assert calls["calendar"] == 0

    manager._collect_context(context_types={ContextType.CALENDAR})
    assert calls["calendar"] == 1

    manager._collect_context(context_types=None)
    assert calls["calendar"] == 2


def test_get_context_only_fetches_requested_types_when_history_provided(monkeypatch) -> None:
    manager = ContextManager(enable_conversation=False, enable_system_state=False)
    calls = {"calendar": 0}

    def _tracked_fetch():
        calls["calendar"] += 1
        return None

    monkeypatch.setattr(manager.calendar_fetcher, "fetch", _tracked_fetch)

    manager.get_context(goal="what's the weather", context_types={ContextType.TEMPORAL}, history=[{"role": "user", "content": "hi"}])
    assert calls["calendar"] == 0

    manager.get_context(goal="am I free today", context_types={ContextType.CALENDAR}, history=[{"role": "user", "content": "hi"}])
    assert calls["calendar"] == 1


def test_task_agent_needs_calendar_context_detects_scheduling_prompts() -> None:
    assert SecretaryService._task_agent_needs_calendar_context("what's on my calendar today") is True
    assert SecretaryService._task_agent_needs_calendar_context("am I free at 3pm") is True
    assert SecretaryService._task_agent_needs_calendar_context("set a reminder to call mom") is True
    assert SecretaryService._task_agent_needs_calendar_context("write a poem about the ocean") is False
    assert SecretaryService._task_agent_needs_calendar_context("") is False
