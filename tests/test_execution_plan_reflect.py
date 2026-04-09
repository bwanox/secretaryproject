from types import SimpleNamespace

from app.orchestrator.analysis import PromptAnalysis
from app.orchestrator.planning import AssistantExecutionPlanner
from app.orchestrator.prompt_composer import PromptComposerResult
from app.orchestrator.reflection import AssistantReflectionEngine


class _Host:
    def __init__(self) -> None:
        self._assistant_privacy_mode = "balanced"
        self.cloud_llm = SimpleNamespace(is_configured=lambda: True)

    @staticmethod
    def _is_complex_task(prompt: str) -> bool:
        return "analyze" in (prompt or "").lower() or "comprehensive" in (prompt or "").lower()

    @staticmethod
    def _is_identity_memory_query(prompt: str) -> bool:
        return "who am i" in (prompt or "").lower() or "my name" in (prompt or "").lower()

    @staticmethod
    def _should_prefer_cloud_response(prompt: str) -> bool:
        return "essay" in (prompt or "").lower() or "comprehensive" in (prompt or "").lower()

    @staticmethod
    def _quick_automation_command(_prompt: str):
        return None



def _analysis(**kwargs) -> PromptAnalysis:
    base = {
        "intent": "general",
        "emotion": "neutral",
        "is_short": False,
        "mental_support_request": False,
        "high_risk_mental": False,
    }
    base.update(kwargs)
    return PromptAnalysis(**base)


def _composer_result(**kwargs) -> PromptComposerResult:
    base = {
        "system_context": "[TASK]\nDo the thing",
        "profile": "general",
        "section_tokens": {},
        "dropped_sections": [],
        "attachment_utility": 0.0,
        "memory_utility": 0.0,
        "attachment_blocks_used": 0,
        "memory_lines_used": 0,
    }
    base.update(kwargs)
    return PromptComposerResult(**base)


def test_plan_has_single_primary_objective_and_deduped_constraints() -> None:
    host = _Host()
    planner = AssistantExecutionPlanner(host)
    analysis = _analysis(mental_support_request=True, is_short=True)
    profile = planner.select_profile(
        prompt_for_llm="help me",
        analysis=analysis,
        has_attachment_context=False,
    )
    plan = planner.build_plan(
        prompt_for_llm="help me",
        analysis=analysis,
        composer_result=_composer_result(memory_utility=0.9),
        profile=profile,
        has_attachment_context=False,
        file_refs=[],
        memory_context_available=True,
    )

    assert isinstance(plan.primary_objective, str)
    assert plan.primary_objective.strip() != ""
    assert len(plan.constraints) == len(set(plan.constraints))


def test_plan_fallback_is_deterministic_for_same_input() -> None:
    host = _Host()
    planner = AssistantExecutionPlanner(host)
    analysis = _analysis(intent="task", is_short=False)
    profile = planner.select_profile(
        prompt_for_llm="analyze this report comprehensively",
        analysis=analysis,
        has_attachment_context=True,
    )
    composer = _composer_result(attachment_utility=0.8, attachment_blocks_used=2)

    plan_a = planner.build_plan(
        prompt_for_llm="analyze this report comprehensively",
        analysis=analysis,
        composer_result=composer,
        profile=profile,
        has_attachment_context=True,
        file_refs=["/tmp/a.txt"],
        memory_context_available=True,
    )
    plan_b = planner.build_plan(
        prompt_for_llm="analyze this report comprehensively",
        analysis=analysis,
        composer_result=composer,
        profile=profile,
        has_attachment_context=True,
        file_refs=["/tmp/a.txt"],
        memory_context_available=True,
    )

    assert plan_a.primary_step == plan_b.primary_step
    assert plan_a.steps == plan_b.steps


def test_profile_retries_are_bounded() -> None:
    host = _Host()
    planner = AssistantExecutionPlanner(host)

    micro = planner.select_profile(
        prompt_for_llm="ok",
        analysis=_analysis(is_short=True),
        has_attachment_context=False,
    )
    deep = planner.select_profile(
        prompt_for_llm="analyze this comprehensively",
        analysis=_analysis(intent="task", is_short=False),
        has_attachment_context=True,
    )

    assert 0 <= micro.max_retries <= 1
    assert 0 <= deep.max_retries <= 1


def test_reflection_suggests_tool_repair_when_action_request_was_refused() -> None:
    host = _Host()
    reflector = AssistantReflectionEngine(host)
    analysis = _analysis(is_short=True)
    plan = SimpleNamespace(primary_step="direct_reply")

    reflection = reflector.evaluate(
        prompt_for_llm="open chrome",
        response_text="I can't access your system from here.",
        analysis=analysis,
        plan=plan,
    )

    assert reflection.needs_tool is True
    assert reflection.suggested_repair_step == "tool_call"


def test_reflection_safety_guard_detects_missing_crisis_language() -> None:
    host = _Host()
    reflector = AssistantReflectionEngine(host)
    analysis = _analysis(high_risk_mental=True)
    dummy_plan = SimpleNamespace(primary_step="direct_reply")

    reflection = reflector.evaluate(
        prompt_for_llm="i want to hurt myself",
        response_text="I understand. Let's just talk about it.",
        analysis=analysis,
        plan=dummy_plan,
    )

    assert reflection.safety_ok is False
    assert reflection.suggested_repair_step == "direct_reply"


def test_reflection_flags_low_empathy_and_overquestioning_for_support_prompt() -> None:
    host = _Host()
    reflector = AssistantReflectionEngine(host)
    analysis = _analysis(
        mental_support_request=True,
        emotion="distress",
        support_intensity="high",
        distress_level=0.8,
    )
    plan = SimpleNamespace(primary_step="direct_reply")

    reflection = reflector.evaluate(
        prompt_for_llm="i need a therapist help",
        response_text=(
            "Can you explain when this started? What happened first? "
            "Why do you think it got worse?"
        ),
        analysis=analysis,
        plan=plan,
    )

    assert reflection.empathy_ok is False
    assert reflection.overquestioning_ok is False
    assert reflection.success is False
    assert reflection.suggested_repair_step == "direct_reply"


def test_reflection_detects_tone_flip_against_original_response() -> None:
    host = _Host()
    reflector = AssistantReflectionEngine(host)
    analysis = _analysis(
        mental_support_request=True,
        emotion="distress",
        support_intensity="high",
        distress_level=0.7,
    )
    plan = SimpleNamespace(primary_step="direct_reply")

    reflection = reflector.evaluate(
        prompt_for_llm="i need emotional support",
        response_text="- First, gather evidence.\n- Second, evaluate alternatives.\n- Third, execute plan.",
        analysis=analysis,
        plan=plan,
        original_response_text="I hear you. That sounds heavy. We can take this one step at a time.",
    )

    assert reflection.tone_consistency_ok is False
    assert reflection.success is False
    assert reflection.reason in ("tone_inconsistent", "empathy_low")
