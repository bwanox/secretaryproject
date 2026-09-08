from types import SimpleNamespace

import app.automation.task_agent as task_agent_module
import app.gui.services.automation_service as automation_service_module
from app.automation.screen_state import ScreenState
from app.automation.task_agent import DriverRouter, TaskAgent
from app.brain import BrainDecision, BrainRequest, SecretaryBrain
from app.gui.services.automation_service import AutomationService
from app.llm_client import GeminiClient


class FakeHost:
    def __init__(self, cloud_llm=None):
        self.cloud_llm = cloud_llm
        self.events = []

    def _emit(self, name, payload):
        self.events.append((name, payload))

    def _append_activity(self, message):
        self.events.append(("activity", message))


class FakeCloud:
    model = "fast-cloud"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def is_configured(self):
        return True

    def generate_text(self, prompt, fallback_to_local=True):
        self.calls.append(fallback_to_local)
        return self.responses.pop(0)


def test_gemini_client_sends_response_schema(monkeypatch):
    captured = {}

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "candidates": [
                    {"content": {"parts": [{"text": '{"kind":"answer","answer":"Ready","confidence":0.9}'}]}}
                ]
            }

    def post(url, json, timeout):
        captured["url"] = url
        captured["json"] = json
        captured["timeout"] = timeout
        return Response()

    schema = {"type": "OBJECT", "properties": {"answer": {"type": "STRING"}}}
    monkeypatch.setattr("app.llm_client.requests.post", post)

    result = GeminiClient(api_key="test-key", model="gemini-test", timeout=9).generate_text(
        "Decide",
        response_schema=schema,
    )

    assert result == '{"kind":"answer","answer":"Ready","confidence":0.9}'
    assert "models/gemini-test:generateContent" in captured["url"]
    assert captured["timeout"] == 9
    assert captured["json"]["generationConfig"] == {
        "responseMimeType": "application/json",
        "responseSchema": schema,
    }


def test_noise_is_ignored_and_logged():
    host = FakeHost()
    decision = SecretaryBrain(host).decide(BrainRequest(text="..."))

    assert decision.status == "ignored"
    assert host.events[0][0] == "brain_decision"


def test_deterministic_action_is_validated_without_cloud():
    cloud = FakeCloud([])
    host = FakeHost(cloud)
    decision = SecretaryBrain(host).decide(BrainRequest(text="open Spotify"))

    assert decision.status == "action"
    assert decision.tier == "deterministic"
    assert decision.action == {"action": "open_app", "application": "Spotify"}
    assert cloud.calls == []


def test_strict_privacy_blocks_planning_explicitly():
    cloud = FakeCloud([])
    decision = SecretaryBrain(FakeHost(cloud)).decide(
        BrainRequest(text="Find my next meeting and prepare my notes", strict_privacy=True)
    )

    assert decision.status == "privacy_blocked"
    assert cloud.calls == []


def test_cloud_planning_disables_local_fallback():
    cloud = FakeCloud(['{"kind":"action","action":{"action":"open_app","application":"Calendar"},"confidence":0.9}'])
    decision = SecretaryBrain(FakeHost(cloud)).decide(BrainRequest(text="What is on my calendar today?"))

    assert decision.status == "action"
    assert cloud.calls == [False]


def test_invalid_fast_tier_escalates_to_strong_tier():
    fast = FakeCloud(["not json"])
    strong = FakeCloud(['{"kind":"answer","answer":"Done","confidence":0.95}'])
    strong.model = "strong-cloud"
    brain = SecretaryBrain(FakeHost(fast), fast_cloud=fast, strong_cloud=strong)

    decision = brain.decide(BrainRequest(text="Explain what is on my screen"))

    assert decision.status == "answer"
    assert decision.tier == "strong_cloud"
    assert fast.calls == [False]
    assert strong.calls == [False]


def test_transient_error_retries_once_then_succeeds():
    class TransientCloud(FakeCloud):
        def __init__(self):
            super().__init__(['{"kind":"answer","answer":"Ready","confidence":0.9}'])
            self.failed = False

        def generate_text(self, prompt, fallback_to_local=True):
            self.calls.append(fallback_to_local)
            if not self.failed:
                self.failed = True
                raise RuntimeError("HTTP 503 service unavailable")
            return self.responses.pop(0)

    cloud = TransientCloud()
    decision = SecretaryBrain(FakeHost(cloud)).decide(BrainRequest(text="Summarize my current work context"))

    assert decision.status == "answer"
    assert decision.escalation == [{"tier": "fast_cloud", "status": "retried_transient_error", "retry_count": 1}]
    assert cloud.calls == [False, False]


def test_brain_requests_structured_schema_from_cloud_client():
    class SchemaCloud(FakeCloud):
        def __init__(self):
            super().__init__(['{"kind":"answer","answer":"Ready","confidence":0.9}'])
            self.schema = None

        def generate_text(self, prompt, fallback_to_local=True, response_schema=None):
            self.calls.append(fallback_to_local)
            self.schema = response_schema
            return self.responses.pop(0)

    cloud = SchemaCloud()
    decision = SecretaryBrain(FakeHost(cloud)).decide(BrainRequest(text="What should I focus on?"))

    assert decision.status == "answer"
    assert cloud.schema["properties"]["kind"]["enum"] == ["answer", "clarification", "action"]


def test_conversation_mode_answers_without_deterministic_automation():
    cloud = FakeCloud(['{"kind":"answer","answer":"I can talk about Spotify without opening it.","confidence":0.9}'])
    brain = SecretaryBrain(FakeHost(None), fast_cloud=cloud, strong_cloud=None)

    decision = brain.decide(BrainRequest(text="open Spotify", mode="conversation"))

    assert decision.status == "answer"
    assert decision.action is None
    assert cloud.calls == [False]


def test_conversation_mode_accepts_clarification_field():
    cloud = FakeCloud(['{"kind":"clarification","clarification":"Which calendar should I discuss?","confidence":0.85}'])
    brain = SecretaryBrain(FakeHost(None), fast_cloud=cloud, strong_cloud=None)

    decision = brain.decide(BrainRequest(text="Tell me about my calendar", mode="conversation"))

    assert decision.status == "clarify"
    assert decision.answer == "Which calendar should I discuss?"


def test_conversation_mode_rejects_actions():
    cloud = FakeCloud(['{"kind":"action","action":{"action":"open_app","application":"Spotify"},"confidence":0.95}'])
    brain = SecretaryBrain(FakeHost(None), fast_cloud=cloud, strong_cloud=None)

    decision = brain.decide(BrainRequest(text="open Spotify", mode="conversation"))

    assert decision.status == "invalid"
    assert "conversation mode" in decision.validation_errors[0]


def test_repeated_transient_provider_failure_enters_cooldown():
    class FailingCloud(FakeCloud):
        def generate_text(self, prompt, fallback_to_local=True, response_schema=None):
            self.calls.append(fallback_to_local)
            raise RuntimeError("HTTP 503 service unavailable")

    cloud = FailingCloud([])
    brain = SecretaryBrain(FakeHost(cloud))
    first = brain.decide(BrainRequest(text="Give me a difficult summary"))
    second = brain.decide(BrainRequest(text="Give me another difficult summary"))

    assert first.status == "cloud_cooldown"
    assert second.status == "cloud_cooldown"
    assert len(cloud.calls) == 2


def test_invalid_json_does_not_retry_before_escalation():
    fast = FakeCloud(["not json"])
    strong = FakeCloud(['{"kind":"answer","answer":"Ready","confidence":0.9}'])
    brain = SecretaryBrain(FakeHost(fast), fast_cloud=fast, strong_cloud=strong)

    decision = brain.decide(BrainRequest(text="Summarize my current work context"))

    assert decision.status == "answer"
    assert fast.calls == [False]
    assert strong.calls == [False]


def test_observed_gemini_open_app_envelope_is_normalized():
    decision = SecretaryBrain(FakeHost())._parse_cloud_payload(
        {
            "kind": "action",
            "action": {"name": "open_application", "parameters": {"app_name": "Safari"}},
            "confidence": 0.95,
        },
        "r", "d", "fast_cloud", FakeCloud([]),
    )

    assert decision.status == "action"
    assert decision.action == {"action": "open_app", "application": "Safari"}


def test_observed_gemini_send_email_envelope_is_normalized_and_gated():
    decision = SecretaryBrain(FakeHost())._parse_cloud_payload(
        {
            "kind": "action",
            "action": {
                "name": "send_email",
                "parameters": {
                    "to": "alex@example.com",
                    "subject": "Meeting",
                    "body": "I will be five minutes late",
                },
            },
            "confidence": 1.0,
        },
        "r", "d", "fast_cloud", FakeCloud([]),
    )

    assert decision.status == "action"
    assert decision.action["action"] == "send_email"
    assert decision.requires_approval is True
    assert decision.reversible is False


def test_observed_gemini_is_app_open_envelope_uses_distinct_semantics():
    decision = SecretaryBrain(FakeHost())._parse_cloud_payload(
        {
            "kind": "action",
            "action": {"name": "is_app_open", "parameters": {"app_name": "Calendar"}},
            "confidence": 0.95,
        },
        "r", "d", "fast_cloud", FakeCloud([]),
    )

    assert decision.status == "action"
    assert decision.action == {"action": "is_app_open", "app": "Calendar"}
    assert decision.action["action"] != "assert_app"


def test_unsupported_action_is_rejected():
    decision = SecretaryBrain(FakeHost())._validated_action_decision(
        "r", "d", "fast_cloud", "model", {"action": "invented_action"}, 0.9
    )

    assert decision.status == "invalid"
    assert "unsupported action" in decision.validation_errors[0]


def test_multiple_actions_are_rejected():
    decision = SecretaryBrain(FakeHost())._parse_cloud_payload(
        {"kind": "action", "action": [{"action": "screenshot"}, {"action": "done"}], "confidence": 0.9},
        "r", "d", "fast_cloud", FakeCloud([]),
    )

    assert decision.status == "invalid"


def test_observation_is_sent_to_cloud_prompt():
    cloud = FakeCloud(['{"kind":"action","action":{"action":"screenshot"},"confidence":0.9}'])
    brain = SecretaryBrain(FakeHost(), fast_cloud=cloud, strong_cloud=cloud)
    decision = brain.decide(BrainRequest(text="Inspect the current screen", observation={"active_app": "Calendar"}))

    assert decision.status == "action"


def test_task_agent_requests_one_brain_action_per_observation_cycle():
    class FakeBrain:
        def __init__(self): self.calls = []
        def decide(self, request):
            self.calls.append(request.observation)
            if len(self.calls) == 1:
                return SecretaryBrain(FakeHost())._validated_action_decision("r", "d", "fast_cloud", "model", {"action": "press_key", "key": "enter"}, 0.9)
            return SecretaryBrain(FakeHost())._validated_action_decision("r", "d", "fast_cloud", "model", {"action": "done", "summary": "complete"}, 0.9)

    agent = TaskAgent(
        llm_generator=lambda *_args, **_kwargs: "",
        action_executor=lambda _command: "success",
        planning_enabled=False,
        max_iterations=3,
        brain=FakeBrain(),
    )
    agent._screen_capture.capture = lambda **_kwargs: ScreenState(app_name="Calendar", timestamp=1.0)
    result = agent.run("Confirm the calendar is ready")

    assert result.success is True
    assert len(agent._brain.calls) == 2
    assert agent._brain.calls[0]["active_app"] == "Calendar"


def test_task_agent_halts_brain_approval_before_executor():
    class ApprovalBrain:
        def decide(self, _request):
            return SecretaryBrain(FakeHost())._validated_action_decision("r", "d", "fast_cloud", "model", {"action": "send_email", "to": "a@example.com", "send": True}, 0.9)

    calls = []
    agent = TaskAgent(
        llm_generator=lambda *_args, **_kwargs: "",
        action_executor=lambda command: calls.append(command) or "success",
        planning_enabled=False,
        max_iterations=1,
        brain=ApprovalBrain(),
    )
    agent._screen_capture.capture = lambda **_kwargs: ScreenState(app_name="Mail", timestamp=1.0)
    result = agent.run("Send the email")

    assert result.success is False
    assert "Approval required" in result.summary
    assert calls == []


def test_task_agent_is_app_open_is_read_only_and_platform_guarded(monkeypatch):
    import app.automation.task_agent as task_agent_module

    monkeypatch.setattr(task_agent_module.platform, "system", lambda: "Linux")
    agent = TaskAgent(
        llm_generator=lambda *_args, **_kwargs: "",
        action_executor=lambda _command: "executed",
        planning_enabled=False,
    )

    result = agent._handle_agent_action({"action": "is_app_open", "app": "Calendar"})

    assert result == "Error: is_app_open is only implemented on macOS."


def test_task_agent_preloop_procedure_replay_validates_candidate_before_executor():
    class Procedure:
        def generalize_and_replay(self, goal, action_executor, event_emitter=None):
            result = action_executor({
                "tool": "desktop",
                "action": "open_app",
                "params": {"application": "Calculator"},
            })
            return SimpleNamespace(
                success=True,
                message=result,
                duration_ms=1,
                procedure_id="procedure-1",
                failed_at_step=None,
            )

    host = FakeHost()
    brain = SecretaryBrain(host)
    executor_calls = []
    agent = TaskAgent(
        llm_generator=lambda *_args, **_kwargs: "",
        action_executor=lambda command: executor_calls.append(command) or "Opened application: Calculator",
        planning_enabled=False,
        brain=brain,
        procedure_memory=Procedure(),
        max_iterations=1,
        event_emitter=host._emit,
    )

    result = agent.run("Run my saved calculator procedure")

    decisions = [payload for name, payload in host.events if name == "brain_decision"]
    assert result.success is True
    assert len(executor_calls) == 1
    assert decisions[-1]["decision"]["action"] == {"action": "open_app", "application": "Calculator"}
    assert decisions[-1]["decision"]["validation_errors"] == []
    assert decisions[-1]["source"] == "procedure_replay"


def test_automation_service_procedure_replay_blocks_approval_before_executor(monkeypatch):
    class Host:
        _assistant_privacy_mode = "balanced"

        def __init__(self):
            self.events = []
            self.executor_calls = []
            self.brain = SecretaryBrain(self)

        def _emit(self, name, payload):
            self.events.append((name, payload))

        def _append_activity(self, *_args, **_kwargs):
            pass

        def run_automation(self, **kwargs):
            self.executor_calls.append(kwargs)
            raise AssertionError("procedure executor was reached before approval")

        def _generate_plan_actions(self, *_args, **_kwargs):
            return []

        def _run_task_agent(self, *_args, **_kwargs):
            return None

        def _quick_automation_sequence(self, *_args, **_kwargs):
            return None

        def _quick_automation_command(self, *_args, **_kwargs):
            return None

        def generate_automation_command(self, *_args, **_kwargs):
            return {"success": False, "error": "blocked"}

        def _automation_clarifications(self, *_args, **_kwargs):
            return []

        def _generate_automation_workaround_sequence(self, *_args, **_kwargs):
            return {"success": False, "error": "blocked"}

    class Procedure:
        def generalize_and_replay(self, goal, action_executor, event_emitter=None):
            result = action_executor({
                "tool": "desktop",
                "action": "send_email",
                "params": {"to": "recipient@example.com", "subject": "Test", "body": "Test", "send": True},
            })
            return SimpleNamespace(success=False, message=result, duration_ms=1, procedure_id="procedure-approval", failed_at_step=1)

    monkeypatch.setattr(automation_service_module, "ProcedureMemory", lambda: Procedure())
    monkeypatch.setattr(automation_service_module, "is_complex_task", lambda _prompt: True)
    host = Host()

    result = AutomationService(host).run_automation_from_prompt(
        "Send the prepared email using my saved procedure",
        allow_decomposition=False,
    )

    decisions = [payload for name, payload in host.events if name == "brain_decision"]
    assert result["success"] is False
    assert len(host.executor_calls) == 0
    assert decisions[-1]["decision"]["requires_approval"] is True
    assert decisions[-1]["decision"]["reversible"] is False
    assert decisions[-1]["source"] == "automation_procedure_replay"


def test_in_loop_run_procedure_validates_replayed_action_and_blocks_approval():
    class Procedure:
        def generalize_and_replay(self, goal, action_executor, event_emitter=None):
            result = action_executor({
                "tool": "desktop",
                "action": "send_email",
                "params": {"to": "recipient@example.com", "subject": "Test", "body": "Test", "send": True},
            })
            return SimpleNamespace(success=False, message=result, duration_ms=1, procedure_id="procedure-in-loop", failed_at_step=1)

    class Brain:
        def __init__(self):
            self.host = FakeHost()
            self.real_brain = SecretaryBrain(self.host)
            self.requests = []

        def decide(self, request):
            self.requests.append(request)
            return BrainDecision(
                request_id="in-loop-request",
                decision_id="in-loop-decision",
                status="action",
                tier="deterministic",
                model="lookup",
                confidence=0.99,
                action={"action": "run_procedure", "goal": "saved email"},
            )

        def decide_candidate(self, action, **kwargs):
            return self.real_brain.decide_candidate(action, **kwargs)

    brain = Brain()
    executor_calls = []
    agent = TaskAgent(
        llm_generator=lambda *_args, **_kwargs: "",
        action_executor=lambda command: executor_calls.append(command) or "executed",
        planning_enabled=False,
        brain=brain,
        procedure_memory=Procedure(),
        max_iterations=1,
        event_emitter=lambda *_args, **_kwargs: None,
    )
    agent._driver_router = DriverRouter(agent)
    agent._screen_capture.capture = lambda **_kwargs: ScreenState(app_name="Mail", window_title="Inbox", timestamp=1.0)

    result = agent._run_react_loop("Use my saved email procedure", max_iterations=1)

    assert result.success is False
    assert "Brain approval required before send_email" in result.steps[0].action_result
    assert len(brain.requests) == 1
    assert len(executor_calls) == 0


def test_safari_shortcut_aborts_after_blocked_click_candidate(monkeypatch):
    class NoDriverSupport:
        def __init__(self, _parent):
            pass

        def supports(self, *_args, **_kwargs):
            return False

    monkeypatch.setattr(task_agent_module, "DriverRouter", NoDriverSupport)
    host = FakeHost()
    brain = SecretaryBrain(host)
    executor_calls = []
    agent = TaskAgent(
        llm_generator=lambda *_args, **_kwargs: "",
        action_executor=lambda command: executor_calls.append(command) or "success changed=true",
        planning_enabled=False,
        brain=brain,
        procedure_memory=None,
        max_iterations=1,
        event_emitter=host._emit,
    )
    agent._screen_capture.capture = lambda **_kwargs: ScreenState(app_name="Safari", window_title="Safari", timestamp=1.0)
    agent._screen_capture.capture_lightweight = lambda **_kwargs: ScreenState(app_name="Safari", window_title="Safari", timestamp=1.0)
    agent._handle_agent_action = lambda _action: "success"

    result = agent.run("Open Safari and search for example documentation and click the first result")

    decisions = [payload["decision"] for name, payload in host.events if name == "brain_decision"]
    assert result.success is False
    assert len(executor_calls) == 3
    assert all(command.get("action") != "scroll" for command in executor_calls)
    assert any(
        decision.get("action")
        and decision["action"].get("action") == "click_icon"
        and decision["requires_approval"]
        for decision in decisions
    )
    assert "clicked the first result" not in result.summary


def test_workflow_library_guard_fails_loudly_without_brain_routing(monkeypatch):
    monkeypatch.setattr(task_agent_module, "APP_WORKFLOWS_AVAILABLE", True)
    monkeypatch.setattr(task_agent_module, "lookup_workflow", lambda _goal: [{"action": "send_email"}])
    agent = TaskAgent(llm_generator=lambda *_args, **_kwargs: "", action_executor=lambda _command: "executed")

    try:
        agent._generate_plan("reactivate workflow", "screen")
    except RuntimeError as exc:
        assert "SecretaryBrain.decide_candidate" in str(exc)
    else:
        raise AssertionError("workflow-library guard did not fail loudly")
