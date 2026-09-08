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
    mode: str = "automation"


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
    # Set by _cloud_decision when the call hit a transient provider failure
    # (429 / 5xx / timeout). Used by SecretaryBrain.decide() to decide
    # whether to escalate to the cross-provider fallback tier (OpenRouter).
    # Validation failures (bad JSON, schema mismatch) leave this False --
    # the model responded, it just responded badly, and falling back to a
    # different model is unlikely to help.
    transient_failure: bool = False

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
    _DECISION_SCHEMA = {
        "type": "OBJECT",
        "properties": {
            "kind": {"type": "STRING", "enum": ["answer", "clarification", "action"]},
            "answer": {"type": "STRING"},
            "clarification": {"type": "STRING"},
            "question": {"type": "STRING"},
            "action": {
                "type": "OBJECT",
                "properties": {
                    "action": {"type": "STRING"},
                    "name": {"type": "STRING"},
                    "application": {"type": "STRING"},
                    "app": {"type": "STRING"},
                    "app_name": {"type": "STRING"},
                    "url": {"type": "STRING"},
                    "text": {"type": "STRING"},
                    "key": {"type": "STRING"},
                    "keys": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "query": {"type": "STRING"},
                    "selector": {"type": "STRING"},
                    "summary": {"type": "STRING"},
                    "reason": {"type": "STRING"},
                    "to": {"type": "STRING"},
                    "subject": {"type": "STRING"},
                    "body": {"type": "STRING"},
                },
            },
            "confidence": {"type": "NUMBER", "minimum": 0, "maximum": 1},
        },
        "required": ["kind", "confidence"],
    }

    def __init__(
        self,
        host: Any,
        fast_cloud: Optional[Any] = None,
        strong_cloud: Optional[Any] = None,
        fallback_cloud: Optional[Any] = None,
        execute_action: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        gate: Optional[Callable[[str], Tuple[bool, float, str]]] = None,
    ) -> None:
        self._host = host
        self._fast_cloud = fast_cloud or getattr(host, "cloud_llm", None)
        self._strong_cloud = strong_cloud or getattr(host, "cloud_llm", None)
        # Cross-provider fallback tier (e.g. OpenRouter). Optional --
        # if not configured, the brain behaves exactly as before.
        # Used ONLY as a parallel fallback when both Gemini tiers fail
        # with a transient provider error, never on validation failures.
        self._fallback_cloud = fallback_cloud
        self._execute_action = execute_action
        self._gate = gate or self._default_gate
        self._cooldown_until: Dict[str, float] = {}
        self._transient_failures: Dict[str, int] = {}

    def decide(self, request: BrainRequest) -> BrainDecision:
        request.mode = self._normalize_mode(request.mode)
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

        if request.mode == "conversation":
            if request.strict_privacy:
                decision = BrainDecision(
                    request_id,
                    decision_id,
                    "privacy_blocked",
                    "privacy",
                    "",
                    gate_confidence,
                    answer="This request needs cloud reasoning, but strict privacy mode is enabled.",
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
                    answer="Cloud reasoning is required for this request, but no cloud model is configured.",
                )
                return self._finish(decision, request, {"engaged": True, "reason": gate_reason})
            decision = self._cloud_decision(
                request, request_id, decision_id, self._fast_cloud, "fast_cloud", allow_actions=False
            )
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
                    decision = self._cloud_decision(
                        request, request_id, decision_id, self._strong_cloud, "strong_cloud", allow_actions=False
                    )
                    decision.escalation = [
                        fast_attempt,
                        {
                            "tier": "strong_cloud",
                            "status": decision.status,
                            "confidence": decision.confidence,
                            "validation_errors": list(decision.validation_errors),
                        },
                    ]
                    decision.escalation[0]["escalated_to"] = "strong_cloud"
            decision = self._maybe_fallback_cloud(
                request, request_id, decision_id, decision
            )
            return self._finish(decision, request, {"engaged": True, "reason": gate_reason})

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
        decision = self._maybe_fallback_cloud(
            request, request_id, decision_id, decision
        )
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

    def _maybe_fallback_cloud(
        self,
        request: BrainRequest,
        request_id: str,
        decision_id: str,
        decision: BrainDecision,
    ) -> BrainDecision:
        """Escalate to the cross-provider fallback tier (OpenRouter).

        Called AFTER the fast/strong Gemini tiers have both run. The
        fallback fires only when:

          1. A fallback tier is configured (`_fallback_cloud` is not None)
             and reports `is_configured()` as truthy.
          2. The current decision is a *failure* (`status == "invalid"`).
          3. The failure was a **transient** provider error -- not a
             validation failure. Bad JSON / schema mismatch is a model
             shape problem, not an outage, and routing to a different
             provider would just burn OpenRouter's free-tier budget
             without changing the outcome.

        The fallback goes through the **same** `_cloud_decision` and
        `_validated_action_decision` paths, so approval gating,
        reversibility, and privacy mode all apply identically.
        """
        if self._fallback_cloud is None:
            return decision
        if not self._is_configured(self._fallback_cloud):
            return decision
        if decision.status not in ("invalid", "cloud_cooldown"):
            return decision
        # The strong tier was tried, OR fast and strong are the same
        # client (i.e. strong is a no-op in this deployment -- which
        # is the current state of the project, where both tiers are
        # pinned to the same Gemini model). We need to escalate the
        # fallback in BOTH cases: when strong was actually called and
        # failed, AND when fast == strong (so the second call is
        # redundant and the cooldown is shared).
        strong_tried = any(
            isinstance(e, dict) and e.get("tier") == "strong_cloud"
            for e in (decision.escalation or [])
        )
        same_client = self._strong_cloud is self._fast_cloud
        if not (strong_tried or same_client):
            return decision
        # The fallback must NOT fire on a pure validation failure. We
        # check this by looking at the FINAL decision's transient_failure
        # flag, OR by scanning the escalation chain for any entry
        # whose validation_errors contain a transient-flavored message.
        # The flag is the cleaner signal but it's only set on the
        # final returned decision -- which is the LAST tier that
        # produced something. If strong hit cooldown (and so returned
        # cloud_cooldown without a transient_failure flag), we still
        # need to fire the fallback as long as fast was a transient
        # failure.
        if getattr(decision, "transient_failure", False):
            primary_was_transient = True
        else:
            # Scan escalation chain for a transient-flavored validation
            # error from any prior tier.
            transient_markers = ("429", "rate", "timeout", "timed out", "5xx", "503", "502")
            primary_was_transient = any(
                isinstance(e, dict)
                and e.get("tier") in ("fast_cloud", "strong_cloud")
                and any(
                    marker in str(err).lower()
                    for err in (e.get("validation_errors") or [])
                    for marker in transient_markers
                )
                for e in (decision.escalation or [])
            )
        if not primary_was_transient:
            return decision

        prior_attempts = list(decision.escalation or [])
        fallback_decision = self._cloud_decision(
            request, request_id, decision_id, self._fallback_cloud, "fallback_cloud"
        )
        # Preserve the prior escalation chain on the fallback's decision,
        # so the final emitted brain_decision event still shows the
        # fast/strong attempts that led us to the fallback.
        if fallback_decision.escalation:
            fallback_decision.escalation = prior_attempts + fallback_decision.escalation
        else:
            fallback_decision.escalation = prior_attempts
        fallback_decision.escalation.append({
            "tier": "fallback_cloud",
            "status": fallback_decision.status,
            "confidence": fallback_decision.confidence,
            "validation_errors": list(fallback_decision.validation_errors),
            "transient_failure": getattr(fallback_decision, "transient_failure", False),
        })
        # Surface OpenRouter's per-model rotation history in the same
        # escalation channel -- the rotation logic is internal to the
        # client, but the *outcome* (which model was tried, in what
        # order, with what status) belongs in the brain's decision
        # record so a future "why did this pick model Y" question is
        # answerable from the decision record itself, not from
        # grepping logs. The OpenRouterClient populates
        # `last_rotation_attempts` on every call; we copy it here.
        rotation_attempts = getattr(
            self._fallback_cloud, "last_rotation_attempts", None
        )
        if rotation_attempts:
            fallback_decision.escalation.append({
                "tier": "openrouter_rotation",
                "models": list(rotation_attempts),
                "selected_model": getattr(self._fallback_cloud, "model", ""),
            })
        # Only adopt the fallback result if it actually produced something
        # usable. If the fallback also failed, keep the prior decision so
        # the user sees the primary failure (which is usually the more
        # informative one), with the fallback attempt recorded in the
        # escalation chain.
        if fallback_decision.status == "action":
            return fallback_decision
        if fallback_decision.status == "answer":
            return fallback_decision
        if fallback_decision.status == "clarify":
            return fallback_decision
        # Fallback also failed -- return the prior decision so the primary
        # failure context isn't lost, but copy the updated escalation
        # chain (with the fallback attempt recorded) back onto it so
        # telemetry surfaces the cross-provider attempt.
        decision.escalation = list(fallback_decision.escalation)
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
        allow_actions: bool = True,
    ) -> BrainDecision:
        prompt = self._planner_prompt(request)
        retry_count = 0
        provider_key = f"{getattr(client, 'provider', type(client).__name__)}:{getattr(client, 'model', '')}"
        if self._cooldown_until.get(provider_key, 0.0) > time.monotonic():
            return BrainDecision(
                request_id,
                decision_id,
                "cloud_cooldown",
                tier,
                str(getattr(client, "model", "")),
                0.0,
                validation_errors=["provider is in transient-failure cooldown"],
            )
        try:
            try:
                raw = self._generate_with_schema(client, prompt)
            except Exception as exc:
                if not self._is_transient_error(exc):
                    raise
                retry_count = 1
                time.sleep(0.5)
                raw = self._generate_with_schema(client, prompt)
            payload = self._parse_json(raw)
            decision = self._parse_cloud_payload(payload, request_id, decision_id, tier, client, allow_actions=allow_actions)
            decision.raw_output = str(raw or "")
            if retry_count:
                decision.escalation.append({"tier": tier, "status": "retried_transient_error", "retry_count": retry_count})
            return decision
        except Exception as exc:
            was_transient = self._is_transient_error(exc)
            if was_transient:
                failures = self._transient_failures.get(provider_key, 0) + 1
                self._transient_failures[provider_key] = failures
                self._cooldown_until[provider_key] = time.monotonic() + min(30.0, 2.0 * failures)
            decision = BrainDecision(
                request_id,
                decision_id,
                "invalid",
                tier,
                str(getattr(client, "model", "")),
                0.0,
                validation_errors=[self._safe_error(exc)],
                # Only set when the failure was a transient provider error
                # (429/5xx/timeout). Validation failures leave this False so
                # SecretaryBrain.decide() does NOT escalate to the cross-
                # provider fallback for cases where changing the model
                # would not help (bad JSON, schema mismatch).
                transient_failure=was_transient,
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
        allow_actions: bool = True,
    ) -> BrainDecision:
        model = str(getattr(client, "model", ""))
        if not isinstance(payload, dict):
            return BrainDecision(request_id, decision_id, "invalid", tier, model, validation_errors=["response must be an object"])
        kind = str(payload.get("kind", "")).strip().lower()
        confidence = self._confidence(payload.get("confidence", 0.0))
        if kind == "answer" and isinstance(payload.get("answer"), str):
            return BrainDecision(request_id, decision_id, "answer", tier, model, confidence, answer=payload["answer"])
        clarification = payload.get("clarification")
        if not isinstance(clarification, str):
            clarification = payload.get("question")
        if kind == "clarification" and isinstance(clarification, str):
            return BrainDecision(request_id, decision_id, "clarify", tier, model, confidence, answer=clarification)
        if kind == "action" and not allow_actions:
            return BrainDecision(
                request_id,
                decision_id,
                "invalid",
                tier,
                model,
                confidence,
                validation_errors=["actions are not allowed in conversation mode"],
            )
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
        # Provider envelopes use different field names for the same
        # "name of the app" concept. The internal action contract is
        # "application" for open_app/focus_app/close_app and "app" for
        # is_app_open, so we accept either synonym and normalize to
        # the canonical form. (Gemini typically uses "app_name";
        # the OpenRouter free model in our audit used the shorter
        # "app" -- see tests/fixtures/openrouter_real_response.json.)
        if normalized["action"] in {"open_app", "focus_app", "close_app"}:
            if "app_name" in normalized and "application" not in normalized:
                normalized["application"] = normalized.pop("app_name")
            if "app" in normalized and "application" not in normalized:
                normalized["application"] = normalized.pop("app")
        elif normalized["action"] == "is_app_open":
            if "app_name" in normalized and "app" not in normalized:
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

    def _generate_with_schema(self, client: Any, prompt: str) -> str:
        try:
            return str(client.generate_text(
                prompt,
                fallback_to_local=False,
                response_schema=self._DECISION_SCHEMA,
            ) or "")
        except TypeError:
            return str(client.generate_text(prompt, fallback_to_local=False) or "")

    @staticmethod
    def _is_transient_error(exc: Exception) -> bool:
        # Delegates to the shared helper so the brain and
        # OpenRouterClient's free-model rotation cannot drift on
        # "what counts as transient". If the two ever need to differ,
        # that's a future, intentional decision.
        from app.llm_errors import is_transient_error
        return is_transient_error(exc)

    @staticmethod
    def _safe_error(exc: Exception) -> str:
        from app.llm_errors import redact_api_key_in_message
        return redact_api_key_in_message(str(exc))

    @staticmethod
    def _is_configured(client: Any) -> bool:
        checker = getattr(client, "is_configured", None)
        return bool(checker()) if callable(checker) else True

    def _planner_prompt(self, request: BrainRequest) -> str:
        observation = json.dumps(request.observation or {}, ensure_ascii=True, default=str)
        history = json.dumps(request.history or [], ensure_ascii=True, default=str)
        if request.mode == "conversation":
            return (
                "Decide the next conversational response for this request. Return JSON only. Do not return an action. "
                "Use exactly one of: {kind: answer, answer: string, confidence: number} or "
                "{kind: clarification, clarification: string, confidence: number}.\n\n"
                f"MODE: {request.mode}\nREQUEST: {request.text}\nHISTORY: {history}\nOBSERVATION: {observation}\nMEMORY: {request.memory_context[:6000]}"
            )
        return (
            "Decide the single next step for this request. Return JSON only. Never return a plan or more than one action. "
            "Use exactly one of: {kind: answer, answer: string, confidence: number}, "
            "{kind: clarification, clarification: string, confidence: number}, or "
            "{kind: action, action: object, confidence: number}. The action must be one existing supported action. "
            "If the requested goal is already achieved by prior steps in HISTORY or OBSERVATION, return {kind: action, action: {action: 'done', summary: 'description'}}. "
            "For checking whether one application is running, use {action: is_app_open, app: 'Calendar'}; "
            "use assert_app only to verify that an application is frontmost. Do not invent get_running_apps.\n\n"
            # Deictic resolution rules: prior turns in the same session name the
            # entity the user is now referencing with "it" / "that" / "the other
            # one" / "now do that for X". Without this hint, LLMs default to
            # treating each request as standalone and ask "what is 'it'?".
            "DEICTIC RESOLUTION: Resolve pronouns in REQUEST against HISTORY first.\n"
            "  - 'it' / 'that' / 'this' / 'the other one' refer to the most recent concrete app/URL/file/topic named in the prior user turn (or the assistant's prior action in HISTORY).\n"
            "  - 'do that for X' / 'now do the same for Y' means: take the action from the prior user turn (or last completed action) and apply it with X substituted for the original target.\n"
            "  - 'now close it' / 'minimize it' / 'switch to it' refer to the most recent app the user asked to open or the most recent app the assistant acted on.\n"
            "If after resolving the deictic the request is still ambiguous, return a clarification rather than guessing.\n\n"
            f"MODE: {request.mode}\nREQUEST: {request.text}\nHISTORY: {history}\nOBSERVATION: {observation}\nMEMORY: {request.memory_context[:6000]}"
        )

    @staticmethod
    def _normalize_mode(mode: str) -> str:
        value = str(mode or "").strip().lower()
        return value if value in {"conversation", "automation"} else "automation"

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
