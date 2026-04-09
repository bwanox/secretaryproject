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
    distress_level: float = 0.0
    support_intensity: str = "none"
    cognitive_load: str = "low"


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
        prompt_text = str(prompt_for_llm or "")
        lowered = prompt_text.lower()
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
            if any(w in lowered for w in ("feel", "i am", "i'm", "help", "stressed", "sad", "angry")):
                emotion = "distress"
                intent = "emotional"

        is_short = len(prompt_for_llm.split()) < 10 or len(prompt_for_llm) < 60
        distress_level = self._estimate_distress_level(
            prompt=prompt_text,
            emotion=emotion,
            mental_support_request=mental_support_request,
            high_risk_mental=high_risk_mental,
        )
        support_intensity = self._support_intensity(
            distress_level=distress_level,
            mental_support_request=mental_support_request,
            high_risk_mental=high_risk_mental,
        )
        cognitive_load = self._estimate_cognitive_load(prompt=prompt_text, is_complex=is_complex)
        return PromptAnalysis(
            intent=intent,
            emotion=emotion,
            is_short=is_short,
            mental_support_request=mental_support_request,
            high_risk_mental=high_risk_mental,
            distress_level=distress_level,
            support_intensity=support_intensity,
            cognitive_load=cognitive_load,
        )

    @staticmethod
    def _estimate_distress_level(
        *,
        prompt: str,
        emotion: str,
        mental_support_request: bool,
        high_risk_mental: bool,
    ) -> float:
        if high_risk_mental:
            return 1.0
        lowered = str(prompt or "").lower()
        score = 0.0
        if mental_support_request:
            score += 0.45
        if emotion in ("distress", "overwhelmed"):
            score += 0.3
        elif emotion == "negative":
            score += 0.15
        distress_terms = (
            "therapist",
            "anxious",
            "anxiety",
            "depressed",
            "panic",
            "stressed",
            "overwhelmed",
            "hopeless",
            "alone",
            "can't cope",
            "can't do this",
            "burned out",
            "burnt out",
            "crying",
            "sad",
        )
        term_hits = 0
        for term in distress_terms:
            if term in lowered:
                term_hits += 1
        if term_hits:
            score += min(0.3, 0.08 * float(term_hits))
        return max(0.0, min(1.0, score))

    @staticmethod
    def _support_intensity(
        *,
        distress_level: float,
        mental_support_request: bool,
        high_risk_mental: bool,
    ) -> str:
        if high_risk_mental:
            return "crisis"
        if mental_support_request or distress_level >= 0.65:
            return "high"
        if distress_level >= 0.3:
            return "mild"
        return "none"

    @staticmethod
    def _estimate_cognitive_load(*, prompt: str, is_complex: bool) -> str:
        text = str(prompt or "")
        words = len(text.split())
        clauses = text.count(",") + text.count(";") + text.count(":")
        if is_complex or words >= 45 or clauses >= 4:
            return "high"
        if words >= 20 or clauses >= 2:
            return "medium"
        return "low"
