from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.gui.routing.capability_engine import compute_capability_scores
from app.gui.routing.classifier import classify_intent
from app.gui.routing.decision_engine import decide_route


@dataclass
class RoutingPlan:
    router_result: Dict[str, Any]
    scores: Dict[str, float]
    decision: Dict[str, Any]


class AssistantRoutingEngine:
    """Computes route decisions and applies runtime privacy overrides."""

    def __init__(self, host: Any) -> None:
        self._host = host

    def decide(self, prompt_for_llm: str, user_fast_mode: bool = False) -> RoutingPlan:
        router_result = classify_intent(prompt_for_llm)
        scores = compute_capability_scores(self._host, router_result, prompt_for_llm)
        decision = decide_route(router_result, scores, user_fast_mode=user_fast_mode)
        return RoutingPlan(router_result=router_result, scores=scores, decision=decision)

    def apply_runtime_overrides(
        self,
        *,
        prompt_for_llm: str,
        history: Optional[List[Dict[str, str]]],
        decision: Dict[str, Any],
    ) -> str:
        h = self._host
        privacy_mode = h._assistant_privacy_mode
        if decision.get("route") != "tool":
            if privacy_mode == "strict":
                decision["route"] = "local"
            elif privacy_mode == "cloud":
                decision["route"] = "cloud" if h.cloud_llm.is_configured() else "local"
            elif h._should_prefer_cloud_response(prompt_for_llm, history=history):
                h._append_activity(
                    "[routing] overriding route to 'cloud' for cloud-preferred generation request",
                    level="info",
                )
                decision["route"] = "cloud"
        return privacy_mode

