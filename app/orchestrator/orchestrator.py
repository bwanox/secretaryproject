from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.brain import BrainRequest, SecretaryBrain

from .analysis import AssistantPromptAnalyzer
from .context_builder import AssistantContextBuilder
from .intent_detector import IntentDetector
from .routing import AssistantRoutingEngine


class AssistantOrchestrator:
    """Compatibility orchestrator facade.

    This facade does not replace the active secretary runtime flow. It provides
    a stable module path for components that expect an orchestrator object.
    """

    def __init__(self, service: Any, detector: Optional[IntentDetector] = None) -> None:
        self._service = service
        self._detector = detector or IntentDetector()
        self._context_builder = AssistantContextBuilder(service)
        self._prompt_analyzer = AssistantPromptAnalyzer(service)
        self._routing_engine = AssistantRoutingEngine(service)

    def route(self, prompt: str, user_fast_mode: bool = False) -> Dict[str, Any]:
        plan = self._routing_engine.decide(prompt or "", user_fast_mode=user_fast_mode)
        return {
            "router": plan.router_result,
            "scores": plan.scores,
            "decision": plan.decision,
        }

    def route_high_level(self, prompt: str) -> Dict[str, Any]:
        return self._detector.detect_high_level(prompt or "")

    def analyze_prompt(self, prompt: str) -> Dict[str, Any]:
        analysis = self._prompt_analyzer.analyze(prompt or "")
        return {
            "intent": analysis.intent,
            "emotion": analysis.emotion,
            "is_short": analysis.is_short,
            "mental_support_request": analysis.mental_support_request,
            "high_risk_mental": analysis.high_risk_mental,
        }

    def build_context(self, prompt: str, use_persona: bool, persona_mode: str) -> Dict[str, Any]:
        ctx = self._context_builder.build(
            prompt=prompt,
            use_persona=use_persona,
            persona_mode=persona_mode,
        )
        return {
            "prompt_for_llm": ctx.prompt_for_llm,
            "file_refs": list(ctx.file_refs),
            "resolved_persona_mode": ctx.resolved_persona_mode,
            "context_parts": list(ctx.context_parts),
            "history": list(ctx.history),
            "has_attachment_context": bool(ctx.has_attachment_context),
            "attachment_history_note": ctx.attachment_history_note,
        }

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
        brain = getattr(self._service, "brain", None)
        # Recent in-session turns (last 4 user/assistant exchanges) so the brain
        # can resolve deictic references like "now close it" against the prior
        # turn's opened app. Without this, every request starts from zero and
        # pronouns are unresolvable.
        history_snapshot = self._recent_turns_for_brain(limit=4)
        if isinstance(brain, SecretaryBrain) and SecretaryBrain._deterministic_candidate(prompt or "") is not None:
            brain_decision = brain.decide(
                BrainRequest(
                    text=prompt or "",
                    source=source,
                    request_id=request_id,
                    history=history_snapshot,
                    strict_privacy=getattr(self._service, "_assistant_privacy_mode", "") == "strict",
                )
            )
            executed = brain.execute(brain_decision)
            if executed.status == "action" and executed.execution:
                outcome = executed.execution.get("result") or executed.execution.get("error") or executed.execution.get("status")
                return {
                    "response_text": str(outcome),
                    "interrupted": False,
                    "selected_llm": executed.model,
                    "execution_info": executed.as_dict(),
                    "brain_decision": executed.as_dict(),
                    "history_used": len(history_snapshot),
                }

        routing = self.route(prompt or "")
        # Stash the snapshot on the service so downstream flows (tool_flow,
        # task_agent) can read it instead of re-reading history themselves.
        # This is the only way the history makes it into the planner prompt
        # for the automation / tool_call route, which the brain's planner
        # prompt now uses for deictic resolution.
        try:
            setattr(self._service, "_pending_brain_history", list(history_snapshot))
        except Exception:
            pass
        result = self._service._run_assistant_request(
            prompt=prompt,
            use_persona=use_persona,
            persona_mode=persona_mode,
            source=source,
            request_id=request_id,
            publish_user_event=publish_user_event,
        )
        try:
            setattr(self._service, "_pending_brain_history", None)
        except Exception:
            pass
        if self._service._assistant_routing_debug and isinstance(result, dict):
            if "orchestration" not in result:
                result["orchestration"] = routing
        return result

    def _recent_turns_for_brain(self, *, limit: int) -> List[Dict[str, str]]:
        """Return the last N user/assistant turns as plain {role, content}.

        System notes (file context, attachments) are filtered out — only the
        conversational turns are useful for deictic resolution. Falls back to
        a snapshot from the assistant service if the in-memory list is empty.
        """
        try:
            raw = self._service._get_assistant_history_snapshot()
        except Exception:
            raw = []
        if not raw:
            try:
                raw = self._service._assistant_service.get_recent_assistant_history(limit=limit * 4)
            except Exception:
                raw = []
        if not raw:
            return []
        # Keep last `limit` exchanges (each = 1 user + 1 assistant = 2 rows).
        # We do not want system-only rows.
        conversational: List[Dict[str, str]] = []
        for row in raw:
            role = str(row.get("role", "")).strip().lower()
            content = str(row.get("content", "")).strip()
            if role in ("user", "assistant") and content:
                conversational.append({"role": role, "content": content[:1500]})
        return conversational[-limit * 2:]
