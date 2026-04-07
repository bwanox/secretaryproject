from __future__ import annotations

from typing import Any, Dict, Optional

from app.gui.routing.capability_engine import compute_capability_scores
from app.gui.routing.decision_engine import decide_route

from .intent_detector import IntentDetector


class AssistantOrchestrator:
    """Compatibility orchestrator facade.

    This facade does not replace the active secretary runtime flow. It provides
    a stable module path for components that expect an orchestrator object.
    """

    def __init__(self, service: Any, detector: Optional[IntentDetector] = None) -> None:
        self._service = service
        self._detector = detector or IntentDetector()

    def route(self, prompt: str, user_fast_mode: bool = False) -> Dict[str, Any]:
        router = self._detector.detect(prompt or "")
        scores = compute_capability_scores(self._service, router, prompt or "")
        decision = decide_route(router, scores, user_fast_mode=user_fast_mode)
        return {
            "router": router,
            "scores": scores,
            "decision": decision,
        }

    def route_high_level(self, prompt: str) -> Dict[str, Any]:
        return self._detector.detect_high_level(prompt or "")

    def process_prompt(
        self,
        *,
        prompt: str,
        use_persona: bool,
        persona_mode: str,
        source: str,
        request_id: Optional[str],
        publish_user_event: bool,
    ) -> Dict[str, Any]:
        """Primary compatibility entrypoint for assistant prompt execution.

        Keeps the active workflow intact by delegating to the existing service
        implementation after computing routing metadata.
        """
        routing = self.route(prompt or "")
        result = self._service._run_assistant_request(
            prompt=prompt,
            use_persona=use_persona,
            persona_mode=persona_mode,
            source=source,
            request_id=request_id,
            publish_user_event=publish_user_event,
        )
        if self._service._assistant_routing_debug and isinstance(result, dict):
            if "orchestration" not in result:
                result["orchestration"] = routing
        return result
