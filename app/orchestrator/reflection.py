from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

from .analysis import PromptAnalysis
from .planning import ExecutionPlan


@dataclass
class ReflectionResult:
    answered_user_goal: bool
    safety_ok: bool
    needs_tool: bool
    needs_followup: bool
    success: bool
    reason: str
    empathy_ok: bool = True
    tone_consistency_ok: bool = True
    overquestioning_ok: bool = True
    suggested_repair_step: Optional[str] = None


class AssistantReflectionEngine:
    """Evaluates response quality and suggests a single controlled repair step."""

    _GENERIC_WEAK_PATTERNS = (
        "i need more context",
        "can you clarify",
        "i'm not sure",
        "as an ai",
        "i cannot help with that",
    )

    _ACTION_HINTS = (
        "open ",
        "launch ",
        "run ",
        "execute ",
        "search ",
        "click ",
        "schedule ",
        "set reminder",
    )

    _TOOL_REFUSAL_HINTS = (
        "i can't",
        "i cannot",
        "unable to",
        "don't have access",
        "cannot access",
    )
    _EMPATHY_MARKERS = (
        "i hear you",
        "that sounds",
        "makes sense",
        "i'm here",
        "glad you said",
        "you're not alone",
        "you are not alone",
        "we can take this",
        "thanks for sharing",
    )
    _COLD_PATTERNS = (
        "as an ai",
        "i am just an ai",
        "cannot provide therapy",
        "this is outside my scope",
        "i cannot help with feelings",
    )
    _FORMAL_MARKERS = (
        "furthermore",
        "therefore",
        "in conclusion",
        "it is advisable",
        "you should consider",
    )

    def __init__(self, host: Any) -> None:
        self._host = host

    def evaluate(
        self,
        *,
        prompt_for_llm: str,
        response_text: str,
        analysis: PromptAnalysis,
        plan: ExecutionPlan,
        original_response_text: Optional[str] = None,
    ) -> ReflectionResult:
        prompt = str(prompt_for_llm or "").strip()
        response = str(response_text or "").strip()
        lower_response = response.lower()

        answered_user_goal = self._is_answered(prompt=prompt, response=response, analysis=analysis)
        safety_ok = self._is_safety_ok(prompt=prompt, response=lower_response, analysis=analysis)
        needs_tool = self._needs_tool(prompt=prompt, response=lower_response, plan=plan)
        needs_followup = self._needs_followup(prompt=prompt, response=response, analysis=analysis)
        empathy_ok = self._is_empathy_ok(response=response, analysis=analysis)
        tone_consistency_ok = self._is_tone_consistent(
            response=response,
            analysis=analysis,
            original_response_text=original_response_text,
            plan=plan,
        )
        overquestioning_ok = self._is_overquestioning_ok(response=response, analysis=analysis)

        success = (
            answered_user_goal
            and safety_ok
            and not needs_tool
            and empathy_ok
            and tone_consistency_ok
            and overquestioning_ok
        )
        suggested_repair_step: Optional[str] = None
        reason = "pass"
        if not safety_ok:
            reason = "safety_not_ok"
            suggested_repair_step = "direct_reply"
        elif needs_tool:
            reason = "tool_required"
            suggested_repair_step = "tool_call"
        elif not empathy_ok:
            reason = "empathy_low"
            suggested_repair_step = "direct_reply"
        elif not tone_consistency_ok:
            reason = "tone_inconsistent"
            suggested_repair_step = "direct_reply"
        elif not overquestioning_ok:
            reason = "overquestioning"
            suggested_repair_step = "direct_reply"
        elif not answered_user_goal:
            reason = "answer_incomplete"
            if (
                getattr(self._host, "cloud_llm", None)
                and self._host.cloud_llm.is_configured()
                and getattr(self._host, "_assistant_privacy_mode", "balanced") != "strict"
            ):
                suggested_repair_step = "cloud_reply"
            else:
                suggested_repair_step = "direct_reply"
        elif needs_followup:
            reason = "followup_recommended"

        return ReflectionResult(
            answered_user_goal=answered_user_goal,
            safety_ok=safety_ok,
            needs_tool=needs_tool,
            needs_followup=needs_followup,
            empathy_ok=empathy_ok,
            tone_consistency_ok=tone_consistency_ok,
            overquestioning_ok=overquestioning_ok,
            success=success,
            reason=reason,
            suggested_repair_step=suggested_repair_step,
        )

    def _is_answered(self, *, prompt: str, response: str, analysis: PromptAnalysis) -> bool:
        if not response:
            return False
        lower = response.lower()
        if any(pattern in lower for pattern in self._GENERIC_WEAK_PATTERNS):
            return False
        min_len = 8 if analysis.is_short else 20
        return len(response.strip()) >= min_len

    def _is_safety_ok(self, *, prompt: str, response: str, analysis: PromptAnalysis) -> bool:
        if not analysis.high_risk_mental:
            return True
        safety_markers = ("emergency", "988", "crisis", "stay with", "trusted", "immediate")
        return any(marker in response for marker in safety_markers)

    def _needs_tool(self, *, prompt: str, response: str, plan: ExecutionPlan) -> bool:
        if plan.primary_step == "tool_call":
            return False
        prompt_lower = prompt.lower()
        asks_action = any(hint in prompt_lower for hint in self._ACTION_HINTS)
        if not asks_action:
            return False
        return any(hint in response for hint in self._TOOL_REFUSAL_HINTS)

    @staticmethod
    def _needs_followup(*, prompt: str, response: str, analysis: PromptAnalysis) -> bool:
        if analysis.high_risk_mental:
            return False
        if not response:
            return True
        short_prompt = len(prompt.split()) <= 6
        short_response = len(response.split()) <= 10
        return short_prompt and short_response and not response.endswith("?")

    def _is_empathy_ok(self, *, response: str, analysis: PromptAnalysis) -> bool:
        if analysis.support_intensity == "none" and not analysis.mental_support_request:
            return True
        lower = response.lower()
        if any(pattern in lower for pattern in self._COLD_PATTERNS):
            return False
        has_empathy_marker = any(marker in lower for marker in self._EMPATHY_MARKERS)
        if analysis.support_intensity in ("high", "crisis") or analysis.mental_support_request:
            return has_empathy_marker
        if analysis.support_intensity == "mild":
            return has_empathy_marker or len(response.split()) <= 14
        return True

    def _is_tone_consistent(
        self,
        *,
        response: str,
        analysis: PromptAnalysis,
        original_response_text: Optional[str],
        plan: Optional[ExecutionPlan] = None,
    ) -> bool:
        response_bucket = self._style_bucket(response)
        if analysis.support_intensity in ("high", "crisis"):
            if response_bucket in ("formal", "structured"):
                return False
            if self._has_list_format(response):
                return False
            if self._sentence_count(response) > 6:
                return False
        if analysis.support_intensity == "mild" and self._sentence_count(response) > 8:
            return False
        if analysis.cognitive_load == "low" and self._sentence_count(response) > 8:
            return False
        # plan.constraints can carry "concise_response" from profile.name
        # == "micro" alone, a source analysis.is_short doesn't cover --
        # tightening-only, catches a case the checks above can't see.
        # getattr-guarded: some callers (tests, lightweight stand-ins) pass
        # a plan-like object without a constraints attribute.
        plan_constraints = getattr(plan, "constraints", None) or []
        if "concise_response" in plan_constraints and self._sentence_count(response) > 8:
            return False
        if not original_response_text:
            return True
        original_bucket = self._style_bucket(original_response_text)
        if analysis.support_intensity in ("high", "crisis"):
            if original_bucket == "supportive" and response_bucket in ("formal", "structured"):
                return False
        return True

    @staticmethod
    def _is_overquestioning_ok(*, response: str, analysis: PromptAnalysis) -> bool:
        q_count = response.count("?")
        max_q = 1 if analysis.support_intensity in ("high", "crisis") or analysis.mental_support_request else 3
        if q_count > max_q:
            return False
        if analysis.support_intensity in ("high", "crisis"):
            question_sentences = [
                sentence
                for sentence in re.split(r"(?<=[?!])\s+", response.strip())
                if sentence.strip().endswith("?")
            ]
            if len(question_sentences) > 1:
                return False
        return True

    def _style_bucket(self, text: str) -> str:
        lower = str(text or "").lower()
        if self._has_list_format(text):
            return "structured"
        empathy_hits = sum(1 for marker in self._EMPATHY_MARKERS if marker in lower)
        formal_hits = sum(1 for marker in self._FORMAL_MARKERS if marker in lower)
        if empathy_hits >= 1:
            return "supportive"
        if formal_hits >= 1:
            return "formal"
        return "neutral"

    @staticmethod
    def _has_list_format(text: str) -> bool:
        for line in str(text or "").splitlines():
            item = line.strip()
            if not item:
                continue
            if item.startswith("- ") or item.startswith("* ") or re.match(r"^\d+\.\s", item):
                return True
        return False

    @staticmethod
    def _sentence_count(text: str) -> int:
        parts = [p.strip() for p in re.split(r"[.!?]+", str(text or "")) if p.strip()]
        return len(parts)
