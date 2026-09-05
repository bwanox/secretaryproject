"""Single decision boundary for assistant engagement and next actions."""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.automation.actions import AutomationAction

try:
    from pydantic import TypeAdapter

    def _validate_action(value: Dict[str, Any]) -> Dict[str, Any]:
        action = TypeAdapter(AutomationAction).validate_python(value)
        if hasattr(action, "model_dump"):
            return action.model_dump()
        return action.dict()
except ImportError:
    from pydantic import parse_obj_as

    def _validate_action(value: Dict[str, Any]) -> Dict[str, Any]:
        action = parse_obj_as(AutomationAction, value)
        if hasattr(action, "model_dump"):
            return action.model_dump()
        return action.dict()


@dataclass
class BrainRequest:
    text: str
    source: str = "gui"
    request_id: Optional[str] = None
    observation: Optional[Dict[str, Any]] = None
    history: Optional[List[Dict[str, str]]] = None
    memory_context: str = ""
    strict_privacy: bool = False


@dataclass
class BrainDecision:
    request_id: str
    decision_id: str
    status: str
    tier: str
    model: str
    confidence: float = 0.0
    answer: Optional[str] = None
    action: Optional[Dict[str, Any]] = None
    reversible: Optional[bool] = None
    requires_approval: bool = False
    validation_errors: List[str] = field(default_factory=list)
    escalation: List[Dict[str, Any]] = field(default_factory=list)
    raw_output: Optional[str] = None
    execution: Optional[Dict[str, Any]] = None

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


class SecretaryBrain:
    """Owns the gate, cloud next-action decision, and decision telemetry."""

    _ACTION_RE = re.compile(r"^\s*(?:please\s+)?open\s+(.+?)\s*$", re.IGNORECASE)
    _IRREVERSIBLE_ACTIONS = {
        "send_email",
        "post_message",
        "upload_file",
        "fill_form",
        "reset_password",
        "browser.set_file_input",
        "n8n.run_workflow",
    }
    _APPROVAL_ACTIONS = _IRREVERSIBLE_ACTIONS | {"type_text", "click_at", "click_text", "click_icon"}
    _ACTION_ALIASES = {
        "take_screenshot": "screenshot",
        "open_application": "open_app",
        "focus_application": "focus_app",
        "close_application": "close_app",
    }
    _SUPPORTED_ACTIONS = {
        "open_app", "focus_app", "close_app", "click_text", "click_icon", "type_text", "press_key",
        "press_hotkey", "scroll", "open_url", "browser.click_text", "browser.click_selector",
        "browser.click_first_href_containing", "browser.fill_field", "browser.press_key",
        "browser.set_file_input", "browser.scrape", "safari.search", "safari.click_element", "n8n.run_workflow", "play_music", "stop_music",
        "set_volume", "wait", "wait_for_text", "wait_for_app", "wait_for_change", "assert_text",
        "assert_app", "is_app_open", "click_at", "screenshot", "login_to_website", "download_file", "send_email",
        "post_message", "upload_file", "fill_form", "reset_password", "done", "stuck",
    }

    def __init__(
        self,
        host: Any,
        fast_cloud: Optional[Any] = None,
        strong_cloud: Optional[Any] = None,
        execute_action: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        gate: Optional[Callable[[str], Tuple[bool, float, str]]] = None,
    ) -> None:
        self._host = host
        self._fast_cloud = fast_cloud or getattr(host, "cloud_llm", None)
        self._strong_cloud = strong_cloud or getattr(host, "cloud_llm", None)
        self._execute_action = execute_action
        self._gate = gate or self._default_gate

    def decide(self, request: BrainRequest) -> BrainDecision:
        request_id = request.request_id or str(uuid.uuid4())
        decision_id = str(uuid.uuid4())
        text = (request.text or "").strip()
        engaged, gate_confidence, gate_reason = self._gate(text)
        if not engaged:
            return self._finish(
                BrainDecision(request_id, decision_id, "ignored", "gate", "", gate_confidence),
                request,
                {"engaged": False, "confidence": gate_confidence, "reason": gate_reason},
            )

        deterministic = self._deterministic_candidate(text)
        if deterministic is not None:
            decision = self._validated_action_decision(
                request_id, decision_id, "deterministic", "lookup", deterministic, 0.99
            )
            return self._finish(decision, request, {"engaged": True, "reason": gate_reason})

        if request.strict_privacy:
            decision = BrainDecision(
                request_id,
                decision_id,
                "privacy_blocked",
                "privacy",
                "",
                gate_confidence,
                answer="This request needs cloud planning, but strict privacy mode is enabled. Approve a one-time exception or take the action manually.",
            )
            return self._finish(decision, request, {"engaged": True, "reason": gate_reason})

        if self._fast_cloud is None or not self._is_configured(self._fast_cloud):
            decision = BrainDecision(
                request_id,
                decision_id,
                "cloud_unavailable",
                "fast_cloud",
                "",
                0.0,
                answer="Cloud planning is required for this request, but no cloud model is configured.",
            )
            return self._finish(decision, request, {"engaged": True, "reason": gate_reason})

        decision = self._cloud_decision(request, request_id, decision_id, self._fast_cloud, "fast_cloud")
        fast_attempt = {
            "tier": "fast_cloud",
            "status": decision.status,
            "confidence": decision.confidence,
            "validation_errors": list(decision.validation_errors),
            "retry_events": list(decision.escalation),
            "raw_output": decision.raw_output,
        }
        if decision.status == "invalid" or decision.confidence < 0.65:
            if self._strong_cloud is not None and self._is_configured(self._strong_cloud):
                decision = self._cloud_decision(request, request_id, decision_id, self._strong_cloud, "strong_cloud")
                decision.escalation = [
                    fast_attempt,
                    {"tier": "strong_cloud", "status": decision.status, "confidence": decision.confidence, "validation_errors": list(decision.validation_errors)},
                ]
                decision.escalation[0]["escalated_to"] = "strong_cloud"
        return self._finish(decision, request, {"engaged": True, "reason": gate_reason})

    def execute(self, decision: BrainDecision) -> BrainDecision:
        if decision.status != "action" or decision.action is None:
            return decision
        if decision.requires_approval:
            decision.execution = {"status": "needs-approval"}
            self._emit_decision(decision, None)
            return decision
        if self._execute_action is None:
            decision.execution = {"status": "not-executed"}
            self._emit_decision(decision, None)
            return decision
        try:
            result = self._execute_action(decision.action)
            decision.execution = {"status": "success", "result": result}
        except Exception as exc:
            decision.execution = {"status": "fail", "error": str(exc)}
        self._emit_decision(decision, None)
        return decision

    def decide_candidate(
        self,
        action: Dict[str, Any],
        *,
        text: str,
        source: str = "automation_candidate",
        request_id: Optional[str] = None,
    ) -> BrainDecision:
        """Gate and validate an already-selected deterministic action."""
        request = BrainRequest(
            text=text,
            source=source,
            request_id=request_id,
            strict_privacy=getattr(self._host, "_assistant_privacy_mode", "") == "strict",
        )
        resolved_request_id = request.request_id or str(uuid.uuid4())
        decision_id = str(uuid.uuid4())
        engaged, confidence, reason = self._gate(text.strip())
        if not engaged:
            return self._finish(
                BrainDecision(resolved_request_id, decision_id, "ignored", "gate", "", confidence),
                request,
                {"engaged": False, "reason": reason},
            )
        if request.strict_privacy:
            return self._finish(
                BrainDecision(
                    resolved_request_id,
                    decision_id,
                    "privacy_blocked",
                    "privacy",
                    "",
                    confidence,
                    answer="This request needs cloud planning, but strict privacy mode is enabled. Approve a one-time exception or take the action manually.",
                ),
                request,
                {"engaged": True, "reason": reason},
            )
        decision = self._validated_action_decision(
            resolved_request_id, decision_id, "deterministic", "lookup", action, 0.99
        )
        return self._finish(decision, request, {"engaged": True, "reason": reason, "candidate": True})

    def _cloud_decision(
        self,
        request: BrainRequest,
        request_id: str,
        decision_id: str,
        client: Any,
        tier: str,
    ) -> BrainDecision:
        prompt = self._planner_prompt(request)
        retry_count = 0
        try:
            try:
                raw = client.generate_text(prompt, fallback_to_local=False)
            except Exception as exc:
                if not self._is_transient_error(exc):
                    raise
                retry_count = 1
                time.sleep(0.5)
                raw = client.generate_text(prompt, fallback_to_local=False)
            payload = self._parse_json(raw)
            decision = self._parse_cloud_payload(payload, request_id, decision_id, tier, client)
            decision.raw_output = str(raw or "")
            if retry_count:
                decision.escalation.append({"tier": tier, "status": "retried_transient_error", "retry_count": retry_count})
            return decision
        except Exception as exc:
            decision = BrainDecision(
                request_id,
                decision_id,
                "invalid",
                tier,
                str(getattr(client, "model", "")),
                0.0,
                validation_errors=[self._safe_error(exc)],
            )
            if retry_count:
                decision.escalation.append({"tier": tier, "status": "retried_transient_error", "retry_count": retry_count, "outcome": "failed"})
            return decision

    def _parse_cloud_payload(
        self,
        payload: Any,
        request_id: str,
        decision_id: str,
        tier: str,
        client: Any,
    ) -> BrainDecision:
        model = str(getattr(client, "model", ""))
        if not isinstance(payload, dict):
            return BrainDecision(request_id, decision_id, "invalid", tier, model, validation_errors=["response must be an object"])
        kind = str(payload.get("kind", "")).strip().lower()
        confidence = self._confidence(payload.get("confidence", 0.0))
        if kind == "answer" and isinstance(payload.get("answer"), str):
            return BrainDecision(request_id, decision_id, "answer", tier, model, confidence, answer=payload["answer"])
        if kind == "clarification" and isinstance(payload.get("question"), str):
            return BrainDecision(request_id, decision_id, "clarify", tier, model, confidence, answer=payload["question"])
        if kind != "action" or not isinstance(payload.get("action"), dict):
            return BrainDecision(request_id, decision_id, "invalid", tier, model, confidence, validation_errors=["expected answer, clarification, or one action"])
        return self._validated_action_decision(
            request_id, decision_id, tier, model, self._normalize_incoming_action(payload["action"]), confidence
        )

    @classmethod
    def _normalize_incoming_action(cls, action: Dict[str, Any]) -> Dict[str, Any]:
        """Adapt provider action envelopes to the internal action contract."""
        normalized = dict(action)
        if "name" in normalized and "action" not in normalized:
            name = str(normalized.pop("name") or "").strip()
            parameters = normalized.pop("parameters", {})
            if isinstance(parameters, dict):
                normalized = {**parameters, **normalized}
            normalized["action"] = name
        action_name = str(normalized.get("action", "")).strip()
        normalized["action"] = cls._ACTION_ALIASES.get(action_name, action_name)
        if normalized["action"] in {"open_app", "focus_app", "close_app"} and "app_name" in normalized:
            normalized["application"] = normalized.pop("app_name")
        elif normalized["action"] == "is_app_open" and "app_name" in normalized:
            normalized["app"] = normalized.pop("app_name")
        return normalized

    def _validated_action_decision(
        self,
        request_id: str,
        decision_id: str,
        tier: str,
        model: str,
        action: Dict[str, Any],
        confidence: float,
    ) -> BrainDecision:
        action = self._normalize_incoming_action(action)
        action_name = str(action.get("action", "")).strip()
        if action["action"] not in self._SUPPORTED_ACTIONS:
            return BrainDecision(
                request_id, decision_id, "invalid", tier, model, confidence,
                validation_errors=[f"unsupported action: {action_name}"],
            )
        try:
            validated = _validate_action(action)
        except Exception as exc:
            return BrainDecision(request_id, decision_id, "invalid", tier, model, confidence, validation_errors=[str(exc)])
        action_name = str(validated.get("action", ""))
        reversible = action_name not in self._IRREVERSIBLE_ACTIONS
        return BrainDecision(
            request_id,
            decision_id,
            "action",
            tier,
            model,
            confidence,
            action=validated,
            reversible=reversible,
            requires_approval=action_name in self._APPROVAL_ACTIONS,
        )

    @classmethod
    def _default_gate(cls, text: str) -> Tuple[bool, float, str]:
        if not text:
            return False, 1.0, "empty"
        if len(text) < 2:
            return False, 0.95, "too_short"
        if not re.search(r"[A-Za-z0-9]", text):
            return False, 0.95, "no_alphanumeric_content"
        return True, 0.9, "meaningful_text"

    @classmethod
    def _deterministic_candidate(cls, text: str) -> Optional[Dict[str, Any]]:
        match = cls._ACTION_RE.match(text)
        if match:
            application = match.group(1).strip().rstrip(".!?")
            compound_markers = (" and ", " then ", " whether ", " if ", ";", ",")
            if application and len(application) <= 40 and not any(marker in application.lower() for marker in compound_markers):
                return {"action": "open_app", "application": application}
        if re.match(r"^\s*(?:please\s+)?take\s+a\s+screenshot\s*$", text, re.IGNORECASE):
            return {"action": "screenshot"}
        return None

    @staticmethod
    def _parse_json(raw: Any) -> Any:
        text = str(raw or "").strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
        return json.loads(text)

    @staticmethod
    def _confidence(value: Any) -> float:
        try:
            return max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _is_transient_error(exc: Exception) -> bool:
        text = str(exc).lower()
        return (
            "429" in text
            or "rate limit" in text
            or re.search(r"\b5\d\d\b", text) is not None
            or "timeout" in text
            or "timed out" in text
        )

    @staticmethod
    def _safe_error(exc: Exception) -> str:
        message = str(exc)
        for key_name in ("GEMINI_API_KEY", "OPENAI_API_KEY"):
            secret = os.getenv(key_name, "").strip()
            if secret:
                message = message.replace(secret, "[REDACTED]")
        return re.sub(r"([?&](?:key|api_key)=)[^&\s]+", r"\1[REDACTED]", message, flags=re.IGNORECASE)

    @staticmethod
    def _is_configured(client: Any) -> bool:
        checker = getattr(client, "is_configured", None)
        return bool(checker()) if callable(checker) else True

    def _planner_prompt(self, request: BrainRequest) -> str:
        observation = json.dumps(request.observation or {}, ensure_ascii=True, default=str)
        return (
            "Decide the single next step for this request. Return JSON only. Never return a plan or more than one action. "
            "Use exactly one of: {kind: answer, answer: string, confidence: number}, "
            "{kind: clarification, question: string, confidence: number}, or "
            "{kind: action, action: object, confidence: number}. The action must be one existing supported action. "
            "For checking whether one application is running, use {action: is_app_open, app: 'Calendar'}; "
            "use assert_app only to verify that an application is frontmost. Do not invent get_running_apps.\n\n"
            f"REQUEST: {request.text}\nOBSERVATION: {observation}\nMEMORY: {request.memory_context[:6000]}"
        )

    def _finish(self, decision: BrainDecision, request: BrainRequest, gate: Dict[str, Any]) -> BrainDecision:
        self._emit_decision(decision, {"request": request.text, "source": request.source, "gate": gate})
        return decision

    def _emit_decision(self, decision: BrainDecision, context: Optional[Dict[str, Any]]) -> None:
        event = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "decision": decision.as_dict(),
        }
        if context:
            event.update(context)
        emitter = getattr(self._host, "_emit", None)
        if callable(emitter):
            emitter("brain_decision", event)
        logger = getattr(self._host, "_append_activity", None)
        if callable(logger):
            logger("[brain] " + json.dumps(event, ensure_ascii=True, default=str))
