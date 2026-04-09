from app.orchestrator.analysis import PromptAnalysis
from app.orchestrator.context_builder import AssistantRequestContext
from app.orchestrator.prompt_composer import AssistantPromptComposer


class _Host:
    @staticmethod
    def _is_complex_task(prompt: str) -> bool:
        return "analyze" in (prompt or "").lower() or "complex" in (prompt or "").lower()

    @staticmethod
    def _is_identity_memory_query(prompt: str) -> bool:
        lower = (prompt or "").lower()
        return "who am i" in lower or "my name" in lower

    @staticmethod
    def _extract_memory_lines_from_context(memory_context: str):
        lines = []
        for raw in (memory_context or "").splitlines():
            item = raw.strip()
            if item.startswith("- "):
                lines.append(item[2:].strip())
        return lines


def _base_request_context() -> AssistantRequestContext:
    return AssistantRequestContext(
        prompt_for_llm="analyze this attached report and summarize findings",
        file_refs=["/tmp/a.txt"],
        resolved_persona_mode="default",
        context_parts=[],
        history=[],
        has_attachment_context=True,
        attachment_history_note=None,
        base_system_context="You are my assistant persona.",
        time_context="Current local time: 10:00",
        mode_overlay="Mode: focused",
        onboarding_context="User profile: prefers concise, practical responses.",
        attachment_instruction="Use attached content as primary source.",
        attachment_followup_instruction=None,
        file_context=(
            "File context: reports/a.txt\nRevenue increased by 12% quarter-over-quarter.\n\n"
            "File context: reports/b.txt\nChurn improved from 8% to 5%."
        ),
    )


def test_prompt_composer_enforces_precedence_and_dedupes() -> None:
    composer = AssistantPromptComposer(_Host())
    ctx = _base_request_context()
    analysis = PromptAnalysis(
        intent="task",
        emotion="neutral",
        is_short=False,
        mental_support_request=False,
        high_risk_mental=False,
    )
    result = composer.compose(
        prompt_for_llm=ctx.prompt_for_llm,
        request_context=ctx,
        analysis=analysis,
        profile="complex",
        safety_lines=["Ask at most ONE gentle question."],
        task_lines=["Focus on the user's explicit task and attached report."],
        style_lines=["Ask at most ONE gentle question.", "Be concise and direct."],
        memory_context="Long-term memory snippets:\n- User likes KPI summaries.\n- User prefers short answers.",
        decision_frame="[Decision Frame]\n- Depth: medium\n- Shape: direct_answer",
        memory_blend_requested=False,
    )

    text = result.system_context or ""
    assert "[SAFETY]" in text
    assert "[TASK]" in text
    assert "[ATTACHMENT/RAG]" in text
    assert "[PERSONA]" in text
    assert text.index("[SAFETY]") < text.index("[TASK]") < text.index("[ATTACHMENT/RAG]")
    assert text.lower().count("ask at most one gentle question") == 1


def test_prompt_composer_casual_profile_skips_memory_by_default() -> None:
    composer = AssistantPromptComposer(_Host())
    ctx = _base_request_context()
    ctx.file_refs = []
    ctx.file_context = None
    ctx.attachment_instruction = None
    analysis = PromptAnalysis(
        intent="general",
        emotion="neutral",
        is_short=True,
        mental_support_request=False,
        high_risk_mental=False,
    )
    result = composer.compose(
        prompt_for_llm="ok thanks",
        request_context=ctx,
        analysis=analysis,
        profile="casual",
        style_lines=["Be concise."],
        memory_context="Long-term memory snippets:\n- User likes KPI summaries.",
        memory_blend_requested=False,
    )
    assert "[MEMORY]" not in (result.system_context or "")


def test_prompt_composer_attachment_top_k(monkeypatch) -> None:
    monkeypatch.setenv("ASSISTANT_ATTACHMENT_TOP_K", "1")
    composer = AssistantPromptComposer(_Host())
    ctx = _base_request_context()
    analysis = PromptAnalysis(
        intent="task",
        emotion="neutral",
        is_short=False,
        mental_support_request=False,
        high_risk_mental=False,
    )
    result = composer.compose(
        prompt_for_llm="summarize churn from the attached report",
        request_context=ctx,
        analysis=analysis,
        profile="complex",
        memory_context="",
        memory_blend_requested=False,
    )
    text = result.system_context or ""
    assert text.count("File context:") <= 1
