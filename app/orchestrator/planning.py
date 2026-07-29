from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.gui.routing.classifier import classify_high_level_intent_lightweight

from .analysis import PromptAnalysis
from .prompt_composer import PromptComposerResult


PLAN_STEPS: Tuple[str, ...] = (
    "direct_reply",
    "tool_call",
    "rag_reply",
    "cloud_reply",
    "hybrid_reply",
)


@dataclass(frozen=True)
class PlanProfile:
    name: str
    memory_line_limit: int
    memory_top_k: int
    rag_top_k: int
    allow_second_pass: bool
    max_auto_continue: int
    max_retries: int
    allow_decision_frame: bool


@dataclass
class ExecutionPlan:
    plan_id: str
    primary_objective: str
    primary_step: str
    steps: List[str]
    profile: PlanProfile
    constraints: List[str] = field(default_factory=list)
    use_memory: bool = False
    use_rag: bool = False
    use_tools: bool = False
    use_cloud: bool = False
    utility: Dict[str, float] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    # Populated only for the hybrid_reply step: the real RoutingPlan
    # (router_result/scores/decision) already computed here to derive
    # use_cloud accurately, reused by _resolve_step_decision at execution
    # time instead of calling AssistantRoutingEngine.decide() a second
    # time (classify_intent() can itself fall back to a real LLM call on
    # low lexical confidence, so recomputing would double that cost).
    cached_routing_plan: Optional[Any] = None


class AssistantExecutionPlanner:
    """Builds typed execution plans and profile limits for latency control."""

    _URGENCY_HINTS: Tuple[str, ...] = (
        "urgent",
        "asap",
        "right now",
        "immediately",
        "quickly",
        "fast",
    )

    _TOOL_ROUTE_NAMES: Tuple[str, ...] = (
        "document_analysis",
        "web_search",
        "system_control",
        "task_agent",
        "automation",
    )

    def __init__(self, host: Any) -> None:
        self._host = host

    def select_profile(
        self,
        *,
        prompt_for_llm: str,
        analysis: PromptAnalysis,
        has_attachment_context: bool,
    ) -> PlanProfile:
        text = (prompt_for_llm or "").lower()
        is_urgent = any(h in text for h in self._URGENCY_HINTS)
        is_complex = bool(self._host._is_complex_task(prompt_for_llm)) or analysis.intent == "task"
        asks_depth = any(k in text for k in ("deep", "thorough", "full analysis", "step by step", "comprehensive"))

        if analysis.high_risk_mental:
            return PlanProfile(
                name="micro",
                memory_line_limit=0,
                memory_top_k=0,
                rag_top_k=0,
                allow_second_pass=False,
                max_auto_continue=0,
                max_retries=0,
                allow_decision_frame=False,
            )
        if analysis.support_intensity in ("high", "crisis"):
            return PlanProfile(
                name="micro",
                memory_line_limit=2,
                memory_top_k=2,
                rag_top_k=1,
                allow_second_pass=False,
                max_auto_continue=0,
                max_retries=1,
                allow_decision_frame=False,
            )
        if (analysis.is_short and not is_complex) or (is_urgent and not asks_depth):
            return PlanProfile(
                name="micro",
                memory_line_limit=4,
                memory_top_k=3,
                rag_top_k=1,
                allow_second_pass=False,
                max_auto_continue=0,
                max_retries=1,
                allow_decision_frame=False,
            )
        if is_complex or has_attachment_context or asks_depth:
            return PlanProfile(
                name="deep",
                memory_line_limit=14,
                memory_top_k=8,
                rag_top_k=4,
                allow_second_pass=True,
                max_auto_continue=2,
                max_retries=1,
                allow_decision_frame=True,
            )
        return PlanProfile(
            name="standard",
            memory_line_limit=8,
            memory_top_k=5,
            rag_top_k=2,
            allow_second_pass=True,
            max_auto_continue=1,
            max_retries=1,
            allow_decision_frame=False,
        )

    def trim_memory_context(self, memory_context: str, *, line_limit: int) -> str:
        if not memory_context or line_limit <= 0:
            return ""
        lines = self._host._extract_memory_lines_from_context(memory_context)
        if not lines:
            return memory_context
        kept = lines[:line_limit]
        return "Long-term memory snippets:\n" + "\n".join(f"- {line}" for line in kept)

    def build_plan(
        self,
        *,
        prompt_for_llm: str,
        analysis: PromptAnalysis,
        composer_result: PromptComposerResult,
        profile: PlanProfile,
        has_attachment_context: bool,
        file_refs: Sequence[str],
        memory_context_available: bool,
        force_direct_reply: bool = False,
        direct_reason: Optional[str] = None,
    ) -> ExecutionPlan:
        attachment_utility = float(composer_result.attachment_utility or 0.0)
        memory_utility = float(composer_result.memory_utility or 0.0)
        cloud_available = bool(
            getattr(self._host, "cloud_llm", None)
            and self._host.cloud_llm.is_configured()
            and getattr(self._host, "_assistant_privacy_mode", "balanced") != "strict"
        )

        step = "direct_reply"
        objective = "answer_user_goal"
        use_tools = False
        use_rag = False
        use_cloud = False
        cached_routing_plan: Optional[Any] = None

        if force_direct_reply:
            step = "direct_reply"
            objective = direct_reason or "direct_safety_or_support"
        elif analysis.high_risk_mental:
            step = "direct_reply"
            objective = "safety_first_response"
        elif self._looks_like_tool_request(prompt_for_llm, file_refs):
            step = "tool_call"
            objective = "execute_user_requested_action"
            use_tools = True
        elif (
            has_attachment_context
            and composer_result.attachment_blocks_used > 0
            and attachment_utility >= self._rag_threshold_for_profile(profile)
        ):
            step = "rag_reply"
            objective = "answer_from_attachment_context"
            use_rag = True
        elif cloud_available and self._host._should_prefer_cloud_response(prompt_for_llm):
            step = "cloud_reply"
            objective = "maximize_answer_quality"
            use_cloud = True
        elif cloud_available and profile.name == "deep":
            step = "hybrid_reply"
            objective = "balance_reasoning_and_latency"
            # Compute the real routing decision now (not a blind True) so
            # use_cloud actually reflects what _resolve_step_decision will
            # independently arrive at -- cache it so execution reuses this
            # same decision instead of recomputing it.
            try:
                cached_routing_plan = self._host._assistant_routing_engine.decide(
                    prompt_for_llm, user_fast_mode=False
                )
                use_cloud = cached_routing_plan.decision.get("route") == "cloud"
            except Exception:
                cached_routing_plan = None
                use_cloud = True
        else:
            step = "direct_reply"
            objective = "answer_user_goal"

        use_memory = memory_context_available and memory_utility >= self._memory_threshold_for_profile(profile)
        if self._host._is_identity_memory_query(prompt_for_llm):
            use_memory = True

        constraints = self._constraints_from_analysis(
            analysis=analysis,
            profile=profile,
            has_attachment_context=has_attachment_context,
            use_memory=use_memory,
        )

        steps = self._fallback_steps(primary=step, use_rag=use_rag, cloud_available=cloud_available)
        if step == "cloud_reply" and not cloud_available:
            step = "direct_reply"
            steps = self._fallback_steps(primary=step, use_rag=use_rag, cloud_available=False)
            use_cloud = False

        return ExecutionPlan(
            plan_id=f"plan_{uuid.uuid4().hex[:12]}",
            primary_objective=objective,
            primary_step=step,
            steps=steps,
            profile=profile,
            constraints=constraints,
            use_memory=use_memory,
            use_rag=use_rag,
            use_tools=use_tools,
            use_cloud=use_cloud,
            cached_routing_plan=cached_routing_plan,
            utility={
                "attachment": attachment_utility,
                "memory": memory_utility,
            },
            metadata={
                "composer_profile": composer_result.profile,
                "attachment_blocks_used": composer_result.attachment_blocks_used,
                "memory_lines_used": composer_result.memory_lines_used,
                "dropped_sections": list(composer_result.dropped_sections or []),
            },
        )

    def _looks_like_tool_request(self, prompt_for_llm: str, file_refs: Sequence[str]) -> bool:
        try:
            hint = classify_high_level_intent_lightweight(prompt_for_llm, list(file_refs or []))
            if hint:
                route = str(hint.get("route") or "").strip().lower()
                confidence = float(hint.get("confidence", 0.0))
                if route in self._TOOL_ROUTE_NAMES and confidence >= 0.65:
                    return True
        except Exception:
            pass

        try:
            quick_cmd = self._host._quick_automation_command(prompt_for_llm)
            if quick_cmd:
                return True
        except Exception:
            pass

        text = (prompt_for_llm or "").lower()
        action_terms = (
            "open ",
            "launch ",
            "search ",
            "find on web",
            "click ",
            "run ",
            "execute ",
            "schedule ",
            "set reminder",
        )
        return any(term in text for term in action_terms)

    @staticmethod
    def _rag_threshold_for_profile(profile: PlanProfile) -> float:
        if profile.name == "deep":
            return 0.12
        if profile.name == "micro":
            return 0.3
        return 0.2

    @staticmethod
    def _memory_threshold_for_profile(profile: PlanProfile) -> float:
        if profile.name == "deep":
            return 0.15
        if profile.name == "micro":
            return 0.45
        return 0.25

    def _constraints_from_analysis(
        self,
        *,
        analysis: PromptAnalysis,
        profile: PlanProfile,
        has_attachment_context: bool,
        use_memory: bool,
    ) -> List[str]:
        constraints: List[str] = []
        if analysis.high_risk_mental:
            constraints.append("safety_first")
        if analysis.mental_support_request:
            constraints.append("single_gentle_question_max")
        if analysis.is_short or profile.name == "micro":
            constraints.append("concise_response")
        if has_attachment_context:
            constraints.append("attachment_grounding")
        if use_memory:
            constraints.append("memory_grounding")
        # Deterministic dedupe preserving first occurrence.
        seen = set()
        out: List[str] = []
        for item in constraints:
            if item in seen:
                continue
            seen.add(item)
            out.append(item)
        return out

    def _fallback_steps(self, *, primary: str, use_rag: bool, cloud_available: bool) -> List[str]:
        ordered: List[str] = [primary]
        if primary == "tool_call":
            ordered.extend(["direct_reply"])
        elif primary == "cloud_reply":
            ordered.extend(["hybrid_reply", "direct_reply"])
        elif primary == "hybrid_reply":
            ordered.extend(["cloud_reply" if cloud_available else "direct_reply", "direct_reply"])
        elif primary == "rag_reply":
            ordered.extend(["direct_reply"])
        elif primary == "direct_reply" and use_rag:
            ordered.extend(["rag_reply"])

        seen = set()
        normalized: List[str] = []
        for step in ordered:
            clean = str(step or "").strip().lower()
            if clean not in PLAN_STEPS or clean in seen:
                continue
            seen.add(clean)
            normalized.append(clean)
        return normalized or ["direct_reply"]

    @staticmethod
    def summarize_prompt_objective(prompt_for_llm: str) -> str:
        text = re.sub(r"\s+", " ", str(prompt_for_llm or "").strip())
        if not text:
            return "answer_user_goal"
        if len(text) > 90:
            text = text[:87].rstrip() + "..."
        return text
