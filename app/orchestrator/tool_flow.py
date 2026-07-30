from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from app.gui.routing.classifier import classify_high_level_intent_lightweight


@dataclass
class ToolFlowOutcome:
    handled_result: Optional[Dict[str, Any]]
    router_result: Dict[str, Any]
    scores: Dict[str, float]
    decision: Dict[str, Any]
    privacy_mode: str
    is_complex: bool


class AssistantToolFlow:
    """Handles quick interceptors and tool-route decision flow."""

    def __init__(
        self,
        host: Any,
        complexity_fn: Optional[Callable[[str], bool]] = None,
        task_agent_available: bool = False,
    ) -> None:
        self._host = host
        self._complexity_fn = complexity_fn
        self._task_agent_available = bool(task_agent_available)

    def run(
        self,
        *,
        prompt_for_llm: str,
        file_refs: List[str],
        started: datetime,
        use_persona: bool,
        resolved_persona_mode: str,
        request_id: Optional[str],
        history: Optional[List[Dict[str, str]]],
        respond_with_tool_payload: Callable[..., Dict[str, Any]],
        analysis: Optional[Any] = None,
    ) -> ToolFlowOutcome:
        h = self._host

        # Safety before tools. Tool routing used to run ahead of any support
        # check, so a message like "honestly I'm pretty burnt out and behind on
        # everything" could be swallowed by the quick-automation matcher and
        # answered with a bare "Failed." -- while the real distress handling in
        # reflection.py (support_intensity / high_risk_mental / empathy checks)
        # never got to see it. Someone in distress must never be routed into
        # desktop automation, so bail out here and let the conversational path
        # own the reply.
        if analysis is not None and (
            getattr(analysis, "high_risk_mental", False)
            or getattr(analysis, "mental_support_request", False)
            or str(getattr(analysis, "support_intensity", "none")) in ("high", "crisis")
        ):
            h._append_activity(
                "[routing] support/distress detected — skipping tool routing entirely",
                level="info",
            )
            return ToolFlowOutcome(
                handled_result=None,
                router_result={},
                scores={},
                decision={},
                privacy_mode=h._assistant_privacy_mode,
                is_complex=False,
            )

        intent_hint = classify_high_level_intent_lightweight(prompt_for_llm, file_refs)
        intent_min_conf = h._env_float("SECRETARY_INTENT_ROUTE_MIN_CONF", 0.7)
        if intent_hint and float(intent_hint.get("confidence", 0.0)) >= intent_min_conf:
            route = str(intent_hint.get("route", "") or "").strip().lower()
            h._append_activity(
                f"[routing] intent_classifier route={route!r} conf={intent_hint.get('confidence')}",
                level="info",
            )
            routing_debug = {"intent": intent_hint} if h._assistant_routing_debug else None
            if route == "document_analysis":
                tool_payload = h._run_document_analysis(prompt_for_llm, file_refs)
                return ToolFlowOutcome(
                    handled_result=respond_with_tool_payload(
                        tool_payload,
                        source_override="document_analysis",
                        routing_info=routing_debug,
                    ),
                    router_result={},
                    scores={},
                    decision={},
                    privacy_mode=h._assistant_privacy_mode,
                    is_complex=False,
                )
            if route == "web_search":
                tool_payload = h._run_web_search(prompt_for_llm)
                return ToolFlowOutcome(
                    handled_result=respond_with_tool_payload(
                        tool_payload,
                        source_override="web_search",
                        routing_info=routing_debug,
                    ),
                    router_result={},
                    scores={},
                    decision={},
                    privacy_mode=h._assistant_privacy_mode,
                    is_complex=False,
                )
            if route == "system_control":
                tool_payload = h._run_system_control(prompt_for_llm)
                return ToolFlowOutcome(
                    handled_result=respond_with_tool_payload(
                        tool_payload,
                        source_override="system_control",
                        routing_info=routing_debug,
                    ),
                    router_result={},
                    scores={},
                    decision={},
                    privacy_mode=h._assistant_privacy_mode,
                    is_complex=False,
                )
            if route == "task_agent":
                agent_payload = h._run_task_agent(prompt_for_llm)
                if agent_payload is None:
                    agent_payload = h.run_automation_from_prompt(prompt_for_llm)
                return ToolFlowOutcome(
                    handled_result=respond_with_tool_payload(
                        agent_payload,
                        source_override="task_agent",
                        routing_info=routing_debug,
                    ),
                    router_result={},
                    scores={},
                    decision={},
                    privacy_mode=h._assistant_privacy_mode,
                    is_complex=False,
                )
            if route == "automation":
                tool_payload = h.run_automation_from_prompt(prompt_for_llm)
                return ToolFlowOutcome(
                    handled_result=respond_with_tool_payload(
                        tool_payload,
                        source_override="automation",
                        routing_info=routing_debug,
                    ),
                    router_result={},
                    scores={},
                    decision={},
                    privacy_mode=h._assistant_privacy_mode,
                    is_complex=False,
                )

        is_complex = bool(self._complexity_fn(prompt_for_llm)) if self._complexity_fn else False
        h._append_activity(
            f"[routing] is_complex_task={is_complex}, TASK_AGENT_AVAILABLE={self._task_agent_available}, prompt={prompt_for_llm[:100]!r}",
            level="info",
        )

        if not is_complex:
            quick_sequence = h._quick_automation_sequence(prompt_for_llm)
            if quick_sequence:
                h._append_activity(
                    f"[routing] quick_sequence matched ({len(quick_sequence)} commands) — using legacy quick path",
                    level="info",
                )
                tool_payload = h._execute_automation_sequence(
                    action_name="Quick Command Sequence",
                    commands=quick_sequence,
                    source="quick_sequence",
                )
                if not tool_payload.get("success"):
                    h._append_activity(
                        "[routing] quick path failed — escalating to agent loop",
                        level="warning",
                    )
                    agent_result = h.run_automation_from_prompt(prompt_for_llm)
                    steps = agent_result.get("steps") or []
                    if agent_result.get("success"):
                        header = f"{agent_result.get('action_name','Action')}: {agent_result.get('result','')}"
                    else:
                        header = str(agent_result.get("error") or agent_result.get("result") or "Escalated to agent loop.")
                    if steps:
                        lines = []
                        for s in steps:
                            t = s.get("time", "")
                            status = "✓" if s.get("success") else "✗"
                            action = s.get("action", s.get("command", "?"))
                            result_text = (s.get("result", "") or "")[:120]
                            dur = int(s.get("duration_ms", 0))
                            if t:
                                lines.append(f"- [{t}] [{status}] {action} → {result_text} ({dur}ms)")
                            else:
                                lines.append(f"- [{status}] {action} → {result_text} ({dur}ms)")
                        response_text = header + "\nSteps:\n" + "\n".join(lines)
                    else:
                        response_text = header
                    elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
                    result = {
                        "request_id": request_id,
                        "response": response_text,
                        "elapsed_ms": elapsed_ms,
                        "chars": len(response_text),
                        "source": "agent_fallback",
                        "use_persona": use_persona,
                        "persona_mode": resolved_persona_mode,
                        "interrupted": False,
                        "prompt_used": prompt_for_llm,
                        "execution": h._assistant_execution_info(kind="tool", detail="agent_fallback"),
                    }
                    h._emit("assistant_complete", result)
                    return ToolFlowOutcome(
                        handled_result=result,
                        router_result={},
                        scores={},
                        decision={},
                        privacy_mode=h._assistant_privacy_mode,
                        is_complex=is_complex,
                    )
                response_text = str(tool_payload.get("result", "")) or f"Executed: {tool_payload.get('action_name', 'Command')}."
                elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
                result = {
                    "request_id": request_id,
                    "response": response_text,
                    "elapsed_ms": elapsed_ms,
                    "chars": len(response_text),
                    "source": "quick_automation",
                    "use_persona": use_persona,
                    "persona_mode": resolved_persona_mode,
                    "interrupted": False,
                    "prompt_used": prompt_for_llm,
                    "execution": h._assistant_execution_info(kind="tool", detail="quick_automation"),
                }
                h._emit("assistant_complete", result)
                return ToolFlowOutcome(
                    handled_result=result,
                    router_result={},
                    scores={},
                    decision={},
                    privacy_mode=h._assistant_privacy_mode,
                    is_complex=is_complex,
                )

            quick_cmd = h._quick_automation_command(prompt_for_llm)
            if quick_cmd:
                h._append_activity(
                    f"[routing] quick_command matched: {json.dumps(quick_cmd)[:120]} — using legacy quick path",
                    level="info",
                )
                tool_payload = h.run_automation(action_name="Quick Command", command=quick_cmd)
                response_text = (
                    str(tool_payload.get("result", "")) or f"Executed: {tool_payload.get('action_name', 'Command')}."
                    if tool_payload.get("success")
                    else str(tool_payload.get("error", "Failed."))
                )
                elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
                result = {
                    "request_id": request_id,
                    "response": response_text,
                    "elapsed_ms": elapsed_ms,
                    "chars": len(response_text),
                    "source": "quick_automation",
                    "use_persona": use_persona,
                    "persona_mode": resolved_persona_mode,
                    "interrupted": False,
                    "prompt_used": prompt_for_llm,
                    "execution": h._assistant_execution_info(kind="tool", detail="quick_automation"),
                }
                h._emit("assistant_complete", result)
                return ToolFlowOutcome(
                    handled_result=result,
                    router_result={},
                    scores={},
                    decision={},
                    privacy_mode=h._assistant_privacy_mode,
                    is_complex=is_complex,
                )

            h._append_activity(
                "[routing] no quick match, proceeding to intent router",
                level="info",
            )
        else:
            h._append_activity(
                "[routing] complex task detected — skipping quick interceptors, forcing tool route to agent loop",
                level="info",
            )

        fast_mode = bool(h._env_bool("ASSISTANT_FAST_MODE", False))
        routing_plan = h._assistant_routing_engine.decide(
            prompt_for_llm,
            user_fast_mode=fast_mode,
        )
        router_result = routing_plan.router_result
        scores = routing_plan.scores
        decision = routing_plan.decision

        if is_complex and decision.get("route") != "tool":
            h._append_activity(
                f"[routing] overriding route from {decision.get('route')!r} to 'tool' because is_complex_task=True",
                level="info",
            )
            decision["route"] = "tool"

        h._append_activity(
            f"[routing] intent router decided route={decision.get('route')!r}",
            level="info",
        )

        privacy_mode = h._assistant_routing_engine.apply_runtime_overrides(
            prompt_for_llm=prompt_for_llm,
            history=history,
            decision=decision,
        )

        if decision.get("route") == "tool":
            tool_payload = h.run_automation_from_prompt(prompt_for_llm)
            routing_info = None
            if h._assistant_routing_debug:
                routing_info = {
                    "router": router_result,
                    "scores": scores,
                    "decision": decision,
                }
            handled = respond_with_tool_payload(tool_payload, routing_info=routing_info)
            return ToolFlowOutcome(
                handled_result=handled,
                router_result=router_result,
                scores=scores,
                decision=decision,
                privacy_mode=privacy_mode,
                is_complex=is_complex,
            )

        return ToolFlowOutcome(
            handled_result=None,
            router_result=router_result,
            scores=scores,
            decision=decision,
            privacy_mode=privacy_mode,
            is_complex=is_complex,
        )

