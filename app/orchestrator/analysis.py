from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional


@dataclass
class PromptAnalysis:
    intent: str
    emotion: str
    is_short: bool
    mental_support_request: bool
    high_risk_mental: bool


class AssistantPromptAnalyzer:
    """Classifies prompt-level intent/emotion metadata for orchestration flow."""

    def __init__(
        self,
        host: Any,
        complexity_fn: Optional[Callable[[str], bool]] = None,
    ) -> None:
        self._host = host
        self._complexity_fn = complexity_fn

    def analyze(self, prompt_for_llm: str) -> PromptAnalysis:
        h = self._host
        is_complex = bool(self._complexity_fn(prompt_for_llm)) if self._complexity_fn else False
        intent = "task" if is_complex else "general"
        emotion = h._infer_sentiment_from_text(prompt_for_llm)
        mental_support_request = h._is_mental_health_support_request(prompt_for_llm)
        high_risk_mental = h._is_self_harm_risk(prompt_for_llm)

        if high_risk_mental:
            emotion = "distress"
            intent = "emotional"
        elif mental_support_request and emotion == "neutral":
            emotion = "distress"
            intent = "emotional"

        if emotion == "negative":
            if any(w in prompt_for_llm.lower() for w in ("feel", "i am", "i'm", "help", "stressed", "sad", "angry")):
                emotion = "distress"
                intent = "emotional"

        is_short = len(prompt_for_llm.split()) < 10 or len(prompt_for_llm) < 60
        return PromptAnalysis(
            intent=intent,
            emotion=emotion,
            is_short=is_short,
            mental_support_request=mental_support_request,
            high_risk_mental=high_risk_mental,
        )

