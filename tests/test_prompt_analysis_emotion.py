from app.orchestrator.analysis import AssistantPromptAnalyzer


class _Host:
    @staticmethod
    def _infer_sentiment_from_text(prompt: str) -> str:
        text = (prompt or "").lower()
        if any(k in text for k in ("sad", "stressed", "overwhelmed", "therapist")):
            return "negative"
        return "neutral"

    @staticmethod
    def _is_mental_health_support_request(prompt: str) -> bool:
        text = (prompt or "").lower()
        return "therapist" in text or "emotional support" in text

    @staticmethod
    def _is_self_harm_risk(prompt: str) -> bool:
        return "hurt myself" in (prompt or "").lower()


def test_prompt_analysis_models_support_intensity_for_therapy_prompt() -> None:
    analyzer = AssistantPromptAnalyzer(_Host(), complexity_fn=lambda _p: False)
    analysis = analyzer.analyze("i need a therapist help")

    assert analysis.mental_support_request is True
    assert analysis.distress_level >= 0.45
    assert analysis.support_intensity in ("high", "mild")


def test_prompt_analysis_models_cognitive_load_for_long_prompt() -> None:
    analyzer = AssistantPromptAnalyzer(_Host(), complexity_fn=lambda _p: True)
    analysis = analyzer.analyze(
        "Please analyze this situation in depth, compare options, evaluate tradeoffs, "
        "and propose a structured plan with clear steps and risk controls."
    )

    assert analysis.intent == "task"
    assert analysis.cognitive_load in ("medium", "high")
