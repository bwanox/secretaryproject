from datetime import datetime, timedelta

from app.memory.models import RetrievalBudget, TaskMemory, TaskStatus
from app.memory.retrieval import BudgetedRetriever, RetrievedContext


def test_task_memory_round_trip():
    due = datetime.utcnow() + timedelta(days=1)
    task = TaskMemory(user_key="alice", content="Follow up with vendor", priority=5, due_at=due)

    restored = TaskMemory.from_dict(task.to_dict())

    assert restored.id == task.id
    assert restored.user_key == "alice"
    assert restored.content == "Follow up with vendor"
    assert restored.priority == 5
    assert restored.status == TaskStatus.OPEN
    assert restored.due_at is not None
    assert abs((restored.due_at - due).total_seconds()) < 1


def test_task_memory_mark_done_sets_status_and_completed_at():
    task = TaskMemory(content="Ship the report")
    assert task.is_open is True
    assert task.completed_at is None

    task.mark_done()

    assert task.status == TaskStatus.DONE
    assert task.is_open is False
    assert task.completed_at is not None


def test_task_memory_mark_cancelled():
    task = TaskMemory(content="Obsolete task")
    task.mark_cancelled()
    assert task.status == TaskStatus.CANCELLED
    assert task.is_open is False


def test_task_memory_from_dict_defaults_unknown_status_to_open():
    restored = TaskMemory.from_dict({"content": "x", "status": "not-a-real-status"})
    assert restored.status == TaskStatus.OPEN


def test_retrieval_budget_has_open_tasks_slot():
    budget = RetrievalBudget()
    assert budget.open_tasks == 3
    assert budget.to_dict()["open_tasks"] == 3


def test_budgeted_retriever_reads_task_budget_from_env(monkeypatch):
    monkeypatch.setenv("MEMORY_BUDGET_TASKS", "7")
    retriever = BudgetedRetriever(
        raw_lane=None,
        fact_lane=None,
        summary_lane=None,
        belief_lane=None,
        state_lane=None,
        task_lane=None,
    )
    assert retriever.budget.open_tasks == 7


def test_retrieve_tasks_returns_empty_when_no_task_lane():
    retriever = BudgetedRetriever(
        raw_lane=None,
        fact_lane=None,
        summary_lane=None,
        belief_lane=None,
        state_lane=None,
        task_lane=None,
    )
    tasks, chars = retriever._retrieve_tasks("alice", limit=3, max_chars=500)
    assert tasks == []
    assert chars == 0


def test_retrieved_context_formats_open_tasks_in_prompt_text():
    ctx = RetrievedContext(
        user_state=None,
        identity_memories=[],
        task_facts=[],
        beliefs=[],
        recent_conversation=[],
        open_tasks=[{"content": "Renew passport", "due_at": "2026-08-01T00:00:00"}],
        total_tokens=0,
    )
    text = ctx.to_prompt_text()
    assert "### Open Tasks" in text
    assert "Renew passport" in text
    assert "2026-08-01" in text
    assert ctx.to_dict()["open_tasks"] == ctx.open_tasks
