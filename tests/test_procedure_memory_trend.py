from app.automation.procedure_memory import Procedure, ProcedureMemory, ProcedureStep
from app.automation.task_agent import AgentResult, TaskAgent


def _make_pm(tmp_path) -> ProcedureMemory:
    return ProcedureMemory(storage_dir=str(tmp_path))


def test_successful_replay_refreshes_index_reliability(tmp_path) -> None:
    pm = _make_pm(tmp_path)

    proc = Procedure(
        id="proc123",
        goal="open spotify",
        goal_template="open {app}",
        tags=["spotify"],
        steps=[ProcedureStep(action="open_app", params={"application": "Spotify"})],
        success_count=1,
        fail_count=2,
        created_at="2026-01-01T00:00:00",
        last_used_at="2026-01-01T00:00:00",
        avg_duration_ms=1000.0,
    )
    pm._save_procedure(proc)

    # Simulate a stale index cache (as if it was last updated after a
    # failure and never refreshed since) -- lower than the procedure's
    # real current reliability.
    index = pm._load_index()
    index.setdefault("procedures", {})[proc.id] = {
        "goal": proc.goal,
        "template": proc.goal_template,
        "tags": proc.tags,
        "reliability": 0.1,
        "embedding": {},
    }
    pm._save_index()

    result = pm._replay_procedure(proc, action_executor=lambda cmd: "OK", event_emitter=None)

    assert result.success is True
    refreshed_index = pm._load_index()
    stored_reliability = refreshed_index["procedures"][proc.id]["reliability"]
    # success_count went 1 -> 2, fail_count stays 2, so reliability should
    # now be 2/4 = 0.5, not the stale 0.1 the index previously held.
    assert stored_reliability == 0.5


def test_get_performance_trend_reports_no_data_when_empty(tmp_path) -> None:
    pm = _make_pm(tmp_path)
    trend = pm.get_performance_trend()
    assert trend["total_episodes"] == 0
    assert trend["trend"] == "no_data"
    assert trend["recent_episodes"] == []


def test_record_episode_and_get_performance_trend_aggregate(tmp_path) -> None:
    pm = _make_pm(tmp_path)

    for success in (True, True, False, True):
        pm.record_episode(goal="open spotify", steps_count=3, duration_ms=2000.0, success=success)

    trend = pm.get_performance_trend(recent_window=2)

    assert trend["total_episodes"] == 4
    assert trend["overall_success_rate"] == 0.75
    # Episodes were (True, True, False, True); the last 2 (window=2) are
    # (False, True) -> 1 success out of 2.
    assert trend["recent_success_rate"] == 0.5
    assert len(trend["recent_episodes"]) <= 10
    assert trend["trend"] in ("not_enough_data", "improving", "declining", "stable")


def test_task_agent_record_episode_forwards_to_procedure_memory() -> None:
    agent = TaskAgent.__new__(TaskAgent)
    calls = {}

    class _FakeProcedureMemory:
        def record_episode(self, goal, steps_count, duration_ms, success):
            calls["goal"] = goal
            calls["steps_count"] = steps_count
            calls["duration_ms"] = duration_ms
            calls["success"] = success

    agent._procedure_memory = _FakeProcedureMemory()

    result = AgentResult(
        success=True,
        summary="done",
        steps=[object(), object()],
        total_iterations=2,
        total_duration_ms=1234.0,
        goal="open spotify",
    )
    agent._record_episode("open spotify", result)

    assert calls == {
        "goal": "open spotify",
        "steps_count": 2,
        "duration_ms": 1234.0,
        "success": True,
    }
