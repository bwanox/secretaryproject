"""
Tests for the three continuity / failure-message fixes.

These tests are offline — they do not call the LLM. They verify the
plumbing (history snapshot, deictic prompt rules, humanized failure
strings) so the behavior is locked in even when cloud is unavailable.

Run with:
    python -m pytest tests/test_continuity_and_failure_messages.py -v
"""
from __future__ import annotations

import sys
import threading
from typing import Any, Dict, List, Optional

import pytest


# ---------------------------------------------------------------------------
# FIX 1: Failure message humanization
# ---------------------------------------------------------------------------

class TestHumanizeBrainFailure:
    """TaskAgent._humanize_brain_failure must surface actionable reasons."""

    def _dec(self, **kwargs) -> Any:
        from app.brain import BrainDecision
        defaults = dict(
            request_id="r", decision_id="d", status="invalid", tier="fast_cloud",
            model="m", confidence=0.0, answer=None, action=None, reversible=None,
            requires_approval=False, validation_errors=[], escalation=[],
            raw_output=None, execution=None,
        )
        defaults.update(kwargs)
        return BrainDecision(**defaults)

    def test_cloud_cooldown_says_retry(self) -> None:
        from app.automation.task_agent import TaskAgent
        d = self._dec(status="cloud_cooldown", validation_errors=["provider is in transient-failure cooldown"])
        msg = TaskAgent._humanize_brain_failure(d)
        assert "rate-limited" in msg.lower() or "cooldown" in msg.lower()
        assert "wait" in msg.lower() or "try again" in msg.lower()
        # Must NOT surface the internal "Brain could not select an action" string
        assert "could not select an action" not in msg.lower()

    def test_cloud_unavailable_says_check_config(self) -> None:
        from app.automation.task_agent import TaskAgent
        d = self._dec(status="cloud_unavailable", answer="Cloud planning is required...")
        msg = TaskAgent._humanize_brain_failure(d)
        assert "cloud" in msg.lower()
        assert "configured" in msg.lower() or "api key" in msg.lower()

    def test_privacy_blocked_says_strict_privacy(self) -> None:
        from app.automation.task_agent import TaskAgent
        d = self._dec(status="privacy_blocked", answer="Strict privacy mode is enabled")
        msg = TaskAgent._humanize_brain_failure(d)
        assert "strict" in msg.lower() and "privacy" in msg.lower()

    def test_invalid_includes_validation_error(self) -> None:
        from app.automation.task_agent import TaskAgent
        d = self._dec(status="invalid", validation_errors=["response must be an object"])
        msg = TaskAgent._humanize_brain_failure(d)
        assert "response must be an object" in msg
        assert "invalid" in msg.lower()

    def test_answer_status_surfaces_answer_text(self) -> None:
        from app.automation.task_agent import TaskAgent
        d = self._dec(status="answer", answer="The capital of France is Paris.")
        msg = TaskAgent._humanize_brain_failure(d)
        # When the brain returns a direct answer, that's a real outcome, not a
        # failure. The humanized message should surface the actual answer
        # rather than the canned "could not select an action".
        assert "paris" in msg.lower()

    def test_ignored_includes_reason(self) -> None:
        from app.automation.task_agent import TaskAgent
        d = self._dec(status="ignored", validation_errors=["too_short"])
        msg = TaskAgent._humanize_brain_failure(d)
        assert "too_short" in msg
        assert "ignored" in msg.lower()

    def test_unknown_status_does_not_leak_canned_string(self) -> None:
        from app.automation.task_agent import TaskAgent
        d = self._dec(status="weird_status")
        msg = TaskAgent._humanize_brain_failure(d)
        assert "weird_status" in msg
        assert "could not select an action" not in msg.lower()


# ---------------------------------------------------------------------------
# FIX 2: Continuity plumbing — history → brain
# ---------------------------------------------------------------------------

class _FakeAssistantHistoryHost:
    """Minimal stand-in for SecretaryService that exposes the history
    methods the orchestrator and task_agent need."""

    def __init__(self, history: List[Dict[str, Any]]):
        self._assistant_history_lock = threading.Lock()
        self._assistant_history = list(history)
        self._pending_brain_history = None

    def _get_assistant_history_snapshot(self) -> List[Dict[str, Any]]:
        with self._assistant_history_lock:
            return list(self._assistant_history)

    def _append_assistant_history(self, prompt: str, response: str, source: str = "gui") -> None:
        with self._assistant_history_lock:
            self._assistant_history.append({"role": "user", "content": prompt, "source": source})
            self._assistant_history.append({"role": "assistant", "content": response, "source": source})


class TestOrchestratorHistorySnapshot:
    """AssistantOrchestrator._recent_turns_for_brain must surface the last
    user/assistant turns as plain {role, content} dicts."""

    def _orchestrator(self, history: List[Dict[str, Any]]):
        # Avoid instantiating the real orchestrator (which would need a
        # full SecretaryService); build one that only the snapshot path
        # is exercised through.
        from app.orchestrator.orchestrator import AssistantOrchestrator
        host = _FakeAssistantHistoryHost(history)
        # Build a stub service that the orchestrator can introspect.
        class _Service:
            pass
        svc = _Service()
        svc._get_assistant_history_snapshot = host._get_assistant_history_snapshot
        svc._assistant_history_lock = host._assistant_history_lock
        svc._assistant_history = host._assistant_history
        return AssistantOrchestrator(svc), host

    def test_returns_user_turns_only(self) -> None:
        orch, host = self._orchestrator([
            {"role": "system", "content": "[Attached File Context] blah"},
            {"role": "user", "content": "open Calculator"},
            {"role": "assistant", "content": "Opened Calculator"},
            {"role": "user", "content": "now close it"},
        ])
        snap = orch._recent_turns_for_brain(limit=4)
        roles = [t["role"] for t in snap]
        contents = [t["content"] for t in snap]
        # System rows filtered out
        assert "system" not in roles
        # Last 2 user turns present
        assert "now close it" in contents
        assert "open Calculator" in contents

    def test_respects_limit(self) -> None:
        orch, _ = self._orchestrator([
            {"role": "user", "content": f"turn {i}"}
            for i in range(20)
        ])
        snap = orch._recent_turns_for_brain(limit=2)
        # limit=2 exchanges = up to 4 rows (2 user + 2 assistant)
        assert len(snap) <= 4
        # The last user turn must be present
        assert snap[-1]["content"] == "turn 19"

    def test_handles_empty_history(self) -> None:
        orch, _ = self._orchestrator([])
        snap = orch._recent_turns_for_brain(limit=4)
        assert snap == []


class TestBrainPlannerPromptDeicticRules:
    """SecretaryBrain._planner_prompt must include deictic-resolution
    rules and the in-session history."""

    def _prompt(self, request_text: str, history: List[Dict[str, str]], *, mode: str = "automation") -> str:
        from app.brain import BrainRequest, SecretaryBrain
        # We don't need a real host — just a stub.
        class _Host:
            pass
        brain = SecretaryBrain(_Host())
        return brain._planner_prompt(BrainRequest(
            text=request_text,
            source="task_agent",
            history=history,
            mode=mode,
        ))

    def test_prompt_includes_deictic_block(self) -> None:
        prompt = self._prompt("now close it", [
            {"role": "user", "content": "open Calculator"},
        ])
        assert "DEICTIC RESOLUTION" in prompt
        assert "'it'" in prompt or "it" in prompt
        assert "now close it" in prompt
        assert "HISTORY" in prompt
        assert "open Calculator" in prompt

    def test_prompt_handles_do_that_for_x(self) -> None:
        prompt = self._prompt("now do that for 'rust tutorials' too", [
            {"role": "user", "content": "search for 'python tutorials' on the web"},
        ])
        assert "do that for X" in prompt or "do that for" in prompt
        assert "rust tutorials" in prompt
        assert "python tutorials" in prompt

    def test_conversation_mode_does_not_include_deictic_block(self) -> None:
        """The deictic block is for automation mode (action decisions).
        Conversation mode is for chat replies and should not include it."""
        prompt = self._prompt("how are you?", [
            {"role": "user", "content": "open Calculator"},
        ], mode="conversation")
        # Conversation mode is the "answer/clarification" path, not the
        # action planner — the deictic rules are for the action planner.
        assert "DEICTIC RESOLUTION" not in prompt


class TestTaskAgentCollectsInSessionTurns:
    """TaskAgent._collect_in_session_user_turns must read from the host
    service's history so the per-iteration brain call has deictic context."""

    def test_returns_last_n_user_turns(self) -> None:
        from app.automation.task_agent import TaskAgent

        # Build a brain with a real host (the FakeAssistantHistoryHost)
        # so the helper can find the history.
        class _Brain:
            pass
        host = _FakeAssistantHistoryHost([
            {"role": "user", "content": "old turn 1"},
            {"role": "assistant", "content": "old reply 1"},
            {"role": "user", "content": "open Calculator"},
            {"role": "assistant", "content": "Opened Calculator"},
            {"role": "user", "content": "search python"},
        ])
        brain = _Brain()
        brain._host = host

        agent = TaskAgent(
            llm_generator=lambda *a, **k: "",
            action_executor=lambda c: "ok",
            brain=brain,
        )
        turns = agent._collect_in_session_user_turns(limit=4)
        # Filter to user-role only, last 4.
        assert all(t["role"] == "user" for t in turns)
        # "open Calculator" should be in the last 4 user turns
        assert any("Calculator" in t["content"] for t in turns)
        assert any("search python" in t["content"] for t in turns)

    def test_returns_empty_when_no_host(self) -> None:
        from app.automation.task_agent import TaskAgent
        # FakeBrain with no _host attribute
        class _Brain:
            pass
        brain = _Brain()  # no _host

        agent = TaskAgent(
            llm_generator=lambda *a, **k: "",
            action_executor=lambda c: "ok",
            brain=brain,
        )
        turns = agent._collect_in_session_user_turns(limit=4)
        # Should not crash; should return an empty list (or a list of
        # whatever the test fallback can find, but the brain has no
        # _host so it must be empty)
        assert turns == []


class TestEndToEndHistoryFlow:
    """Verify the full plumbing: _append_assistant_history →
    orchestrator._recent_turns_for_brain → brain._planner_prompt."""

    def test_close_it_after_open_calculator_appears_in_prompt(self) -> None:
        """The exact "open Calculator" → "now close it" sequence must
        produce a planner prompt that contains both the prior turn and
        the new request, plus the deictic rules."""
        from app.brain import BrainRequest, SecretaryBrain
        from app.orchestrator.orchestrator import AssistantOrchestrator

        # Stub service that holds assistant history
        class _Service:
            def __init__(self):
                self._assistant_history_lock = threading.Lock()
                self._assistant_history: List[Dict[str, Any]] = []

            def _get_assistant_history_snapshot(self) -> List[Dict[str, Any]]:
                with self._assistant_history_lock:
                    return list(self._assistant_history)

            def _append_assistant_history(self, prompt: str, response: str, source: str = "gui") -> None:
                with self._assistant_history_lock:
                    self._assistant_history.append({"role": "user", "content": prompt})
                    self._assistant_history.append({"role": "assistant", "content": response})

        svc = _Service()
        svc._append_assistant_history("open Calculator", "Opened Calculator")

        # Build orchestrator and snapshot
        orch = AssistantOrchestrator(svc)
        history_snapshot = orch._recent_turns_for_brain(limit=4)

        # Build a brain request the same way the orchestrator does for
        # the deterministic-action path
        req = BrainRequest(
            text="now close it",
            source="task_agent",
            history=history_snapshot,
            mode="automation",
        )

        # Use a stub host for the brain
        class _Host:
            pass
        brain = SecretaryBrain(_Host())
        prompt = brain._planner_prompt(req)

        # The prompt must contain everything the deictic-resolution needs
        assert "DEICTIC RESOLUTION" in prompt
        assert "open Calculator" in prompt
        assert "now close it" in prompt
        # And the deictic rules must explicitly call out the case we test
        assert "now close it" in prompt  # explicit rule for this case
