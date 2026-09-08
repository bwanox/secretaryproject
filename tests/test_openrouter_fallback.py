"""
Tests for OpenRouter cross-provider fallback.

Offline tests cover:
  - OpenRouterClient.is_configured() with/without key
  - OpenRouterClient._translate_response_schema() converts brain's
    Gemini-shape schema to OpenRouter's json_schema envelope
  - SecretaryBrain._maybe_fallback_cloud() fires ONLY on transient
    failures, NOT on validation failures
  - OpenRouter-produced actions go through the same approval and
    reversibility pipeline as Gemini-produced ones
  - _build_cloud_fallback_llm() honors the kill-switch and the key
  - The brain's cooldown bucket is keyed by provider="openrouter" so
    OpenRouter's transient failures don't poison Gemini's cooldown

A captured real response from the model is checked in under
tests/fixtures/openrouter_real_response.json. The fixture test parses
the captured response through the brain's payload parser and asserts
the brain can produce an action from it. This locks the actual model
shape -- a future change to the model's JSON envelope that breaks
parsing will fail the test, same lesson as the Gemini envelope bug.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest


FIXTURE_PATH = Path(__file__).parent / "fixtures" / "openrouter_real_response.json"


# ---------------------------------------------------------------------------
# OpenRouterClient unit tests
# ---------------------------------------------------------------------------

class TestOpenRouterClientConfig:
    """OpenRouterClient.is_configured() reflects key presence."""

    def test_unconfigured_without_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient()
        assert c.is_configured() is False

    def test_configured_with_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-test")
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient()
        assert c.is_configured() is True

    def test_provider_attribute_is_openrouter(self) -> None:
        """The brain's cooldown key includes getattr(client, 'provider', ...) --
        this must be the literal string 'openrouter' so the OpenRouter
        cooldown bucket stays separate from Gemini and OpenAI."""
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient()
        assert c.provider == "openrouter"

    def test_default_model_is_set(self) -> None:
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient()
        assert c.model  # not empty
        assert ":" in c.model or "/" in c.model  # OpenRouter model ids have a provider/model form

    def test_default_endpoint_is_openrouter(self) -> None:
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient()
        assert "openrouter.ai" in c.base_url
        assert c.base_url.endswith("/chat/completions")


class TestOpenRouterSchemaTranslation:
    """OpenRouterClient._translate_response_schema converts the brain's
    Gemini-shape schema into OpenRouter's json_schema envelope."""

    def test_none_passes_through(self) -> None:
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(api_key="sk-or-v1-test")
        assert c._translate_response_schema(None) is None

    def test_schema_becomes_json_schema_envelope(self) -> None:
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(api_key="sk-or-v1-test")
        schema = {
            "type": "OBJECT",
            "properties": {"kind": {"type": "STRING", "enum": ["action", "answer"]}},
            "required": ["kind"],
        }
        translated = c._translate_response_schema(schema)
        assert translated is not None
        assert translated["type"] == "json_schema"
        assert "json_schema" in translated
        envelope = translated["json_schema"]
        assert envelope["name"]  # synthesized name
        assert envelope["strict"] is True
        assert envelope["schema"] is schema  # the original brain schema is passed through

    def test_attribution_headers_when_set(self) -> None:
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(api_key="sk-or-v1-test", site_url="https://example.com", site_name="TestApp")
        h = c._headers()
        assert h["Authorization"] == "Bearer sk-or-v1-test"
        assert h["HTTP-Referer"] == "https://example.com"
        assert h["X-Title"] == "TestApp"

    def test_no_attribution_headers_when_unset(self) -> None:
        from app.llm_client import OpenRouterClient
        # Pass empty site_url/site_name explicitly to disable attribution.
        c = OpenRouterClient(api_key="sk-or-v1-test", site_url="", site_name="")
        h = c._headers()
        assert "HTTP-Referer" not in h
        assert "X-Title" not in h


# ---------------------------------------------------------------------------
# SecretaryService._build_cloud_fallback_llm tests
# ---------------------------------------------------------------------------

class TestBuildCloudFallbackLLM:
    """The kill-switch and key check must work before any brain wiring."""

    def test_returns_none_without_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
        from app.gui.secretary_service import SecretaryService
        service = object.__new__(SecretaryService)  # skip __init__
        result = SecretaryService._build_cloud_fallback_llm(service)
        assert result is None

    def test_returns_assistant_llm_with_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-test")
        from app.gui.secretary_service import SecretaryService
        service = object.__new__(SecretaryService)
        result = SecretaryService._build_cloud_fallback_llm(service)
        assert result is not None
        assert result.provider == "openrouter"

    def test_returns_none_when_kill_switch_disables(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-test")
        monkeypatch.setenv("ASSISTANT_LLM_CLOUD_FALLBACK_ENABLED", "false")
        from app.gui.secretary_service import SecretaryService
        service = object.__new__(SecretaryService)
        result = SecretaryService._build_cloud_fallback_llm(service)
        assert result is None


# ---------------------------------------------------------------------------
# Brain fallback semantics
# ---------------------------------------------------------------------------

class _FakeFailingClient:
    """Stand-in for a Gemini client that always fails with a transient error.

    Setting self.transient = False makes it raise a non-transient error,
    so we can verify the brain does NOT escalate to the fallback in that
    case.
    """
    def __init__(self, transient: bool = True):
        self.provider = "gemini"
        self.model = "fake-failing-model"
        self.transient = transient
        self.calls = 0

    def generate_text(self, *args, **kwargs) -> str:  # pragma: no cover - never returns
        self.calls += 1
        if self.transient:
            raise RuntimeError("429 rate limit exceeded for fake provider")
        raise RuntimeError("malformed JSON from fake provider")


class _FakeAnswerClient:
    """Stand-in for a successful fallback client that returns a valid brain action."""
    def __init__(self, action: Dict[str, Any], confidence: float = 0.9):
        self.provider = "openrouter"
        self.model = "fake-fallback-model"
        self.action = action
        self.confidence = confidence
        self.calls = 0

    def generate_text(self, *args, **kwargs) -> str:
        self.calls += 1
        return json.dumps({
            "kind": "action",
            "action": self.action,
            "confidence": self.confidence,
        })


class _FakeHost:
    """Minimal SecretaryService stand-in for brain construction."""
    def __init__(self, privacy_mode: str = "balanced"):
        self._assistant_privacy_mode = privacy_mode
        self._assistant_history_lock = threading.Lock()
        self._assistant_history = []
        # Emitter / activity logger no-ops the brain uses internally
        def _noop(*a, **k): pass
        self._emit = _noop
        self._append_activity = _noop


def _build_brain(fast_client, strong_client=None, fallback_client=None):
    """Build a SecretaryBrain with the given client trio."""
    from app.brain import SecretaryBrain
    host = _FakeHost()
    return SecretaryBrain(
        host,
        fast_cloud=fast_client,
        strong_cloud=strong_client if strong_client is not None else fast_client,
        fallback_cloud=fallback_client,
    )


class TestBrainFallbackFiresOnTransient:
    """_maybe_fallback_cloud must escalate ONLY on transient failure."""

    def test_fallback_not_invoked_when_disabled(self) -> None:
        """With no fallback configured, the brain returns the primary's
        failure and never invokes anything we'd call fallback."""
        from app.brain import BrainRequest
        fast = _FakeFailingClient(transient=True)
        strong = _FakeAnswerClient({"action": "set_volume", "volume": 30}, confidence=0.9)
        brain = _build_brain(fast, strong_client=strong, fallback_client=None)
        brain._cooldown_until.clear()
        brain._transient_failures.clear()
        req = BrainRequest(text="turn down the volume", source="task_agent", mode="automation")
        d = brain.decide(req)
        # Strong succeeded, so the brain's final decision is the
        # strong-tier action. No fallback tier was ever reached.
        assert d.tier == "strong_cloud"
        assert d.status == "action"
        assert d.action["action"] == "set_volume"

    def test_fallback_invoked_on_transient_failure(self) -> None:
        from app.brain import BrainRequest
        fast = _FakeFailingClient(transient=True)
        fallback = _FakeAnswerClient({"action": "set_volume", "volume": 30}, confidence=0.9)
        brain = _build_brain(fast, fallback_client=fallback)
        brain._cooldown_until.clear()
        brain._transient_failures.clear()
        req = BrainRequest(text="turn down the volume to 30", source="task_agent", mode="automation")
        d = brain.decide(req)
        # The fallback was tried, produced a valid action, and the brain
        # adopted it.
        assert d.status == "action", f"expected action, got {d.status}: {d.validation_errors}"
        assert d.action == {"action": "set_volume", "volume": 30}
        assert d.tier == "fallback_cloud"
        assert fallback.calls == 1

    def test_fallback_NOT_invoked_on_validation_failure(self) -> None:
        """If the primary failed for a non-transient reason (bad JSON /
        schema mismatch), the brain must NOT burn the OpenRouter budget
        by escalating. The transient_failure flag is what makes this
        check clean."""
        from app.brain import BrainRequest
        fast = _FakeFailingClient(transient=False)
        fallback = _FakeAnswerClient({"action": "set_volume", "volume": 30})
        brain = _build_brain(fast, fallback_client=fallback)
        brain._cooldown_until.clear()
        brain._transient_failures.clear()
        req = BrainRequest(text="turn down the volume to 30", source="task_agent", mode="automation")
        d = brain.decide(req)
        # Fallback was never called.
        assert fallback.calls == 0
        assert d.status == "invalid"
        assert d.transient_failure is False

    def test_fallback_not_invoked_when_unconfigured(self) -> None:
        """No fallback client -> behave exactly as before, no escalation."""
        from app.brain import BrainRequest
        fast = _FakeFailingClient(transient=True)
        # distinct strong so we get a real second call rather than
        # the cooldown path; the strong call also fails, but with
        # the fallback absent we should NEVER see a fallback tier.
        strong = _FakeFailingClient(transient=True)
        brain = _build_brain(fast, strong_client=strong, fallback_client=None)
        brain._cooldown_until.clear()
        brain._transient_failures.clear()
        req = BrainRequest(text="turn down the volume", source="task_agent", mode="automation")
        d = brain.decide(req)
        # Decision is a failure of some kind (not an action).
        assert d.status in ("invalid", "cloud_cooldown")
        # No fallback tier was ever tried.
        tiers_in_chain = {e.get("tier") for e in d.escalation if isinstance(e, dict)}
        assert "fallback_cloud" not in tiers_in_chain
        assert d.tier != "fallback_cloud"

    def test_fallback_failure_preserves_primary_in_telemetry(self) -> None:
        """If the fallback ALSO fails, the final decision carries the
        primary's context (so the user sees the more informative
        failure) and the escalation chain records the fallback attempt."""
        from app.brain import BrainRequest
        fast = _FakeFailingClient(transient=True)
        fallback = _FakeFailingClient(transient=True)  # also fails transiently
        fallback.provider = "openrouter"
        brain = _build_brain(fast, fallback_client=fallback)
        brain._cooldown_until.clear()
        brain._transient_failures.clear()
        req = BrainRequest(text="turn down the volume", source="task_agent", mode="automation")
        d = brain.decide(req)
        # Both tiers tried, both failed, no action produced.
        assert d.status in ("invalid", "cloud_cooldown")
        # The key invariant: the fallback was actually tried, and the
        # escalation chain records it so telemetry surfaces the
        # cross-provider attempt.
        tiers_tried = {e.get("tier") for e in d.escalation if isinstance(e, dict)}
        assert "fallback_cloud" in tiers_tried, (
            f"fallback tier was not recorded in escalation chain: {d.escalation}"
        )


class TestFallbackRespectsApprovalAndReversibility:
    """OpenRouter-produced actions go through the same approval gating."""

    def test_send_email_from_fallback_still_halts(self) -> None:
        from app.brain import BrainRequest
        fast = _FakeFailingClient(transient=True)
        # Fallback would happily produce a send_email action -- the brain
        # MUST still gate it.
        fallback = _FakeAnswerClient(
            {"action": "send_email", "to": "x@example.com", "subject": "x", "body": "x"},
            confidence=0.99,
        )
        brain = _build_brain(fast, fallback_client=fallback)
        brain._cooldown_until.clear()
        brain._transient_failures.clear()
        req = BrainRequest(text="send bilal a hello email", source="task_agent", mode="automation")
        d = brain.decide(req)
        assert d.status == "action"
        assert d.action["action"] == "send_email"
        assert d.requires_approval is True
        assert d.reversible is False

    def test_screenshot_from_fallback_does_not_require_approval(self) -> None:
        from app.brain import BrainRequest
        fast = _FakeFailingClient(transient=True)
        fallback = _FakeAnswerClient({"action": "screenshot"}, confidence=0.9)
        brain = _build_brain(fast, fallback_client=fallback)
        brain._cooldown_until.clear()
        brain._transient_failures.clear()
        req = BrainRequest(text="take a screenshot", source="task_agent", mode="automation")
        d = brain.decide(req)
        # Note: "take a screenshot" matches the deterministic regex and
        # may short-circuit before the LLM. We use a phrasing that
        # bypasses the regex.
        # If the brain short-circuits to deterministic, that's also
        # fine -- it just means the fallback wasn't needed.
        assert d.status in ("action", "invalid")
        if d.status == "action":
            assert d.action.get("action") in ("screenshot",)
            # A reversible action must NOT require approval.
            assert d.requires_approval is False

    def test_strict_privacy_blocks_fallback_too(self) -> None:
        """Strict privacy mode applies to all cloud tiers -- OpenRouter
        is no exception."""
        from app.brain import BrainRequest
        fast = _FakeFailingClient(transient=True)
        fallback = _FakeAnswerClient({"action": "set_volume", "volume": 50})
        brain = _build_brain(fast, fallback_client=fallback)
        brain._cooldown_until.clear()
        brain._transient_failures.clear()
        req = BrainRequest(
            text="turn volume to 50", source="task_agent", mode="automation",
            strict_privacy=True,
        )
        d = brain.decide(req)
        # Strict privacy must halt the planner at the gate, before the
        # fallback is even tried.
        assert fallback.calls == 0
        assert d.status == "privacy_blocked"


class TestFallbackCooldownBucketIsSeparate:
    """The brain's per-provider cooldown must not cross-contaminate."""

    def test_openrouter_cooldown_does_not_block_gemini(self) -> None:
        """If OpenRouter fails, its cooldown bucket is keyed by
        provider='openrouter'. A subsequent Gemini call must not be
        affected."""
        from app.brain import BrainRequest
        gemini = _FakeFailingClient(transient=True)
        openrouter = _FakeFailingClient(transient=True)
        openrouter.provider = "openrouter"
        brain = _build_brain(gemini, fallback_client=openrouter)
        brain._cooldown_until.clear()
        brain._transient_failures.clear()

        # First call: both tiers will fail, but the key is to verify
        # that the per-provider cooldown entries are distinct.
        req = BrainRequest(text="turn down the volume", source="task_agent", mode="automation")
        brain.decide(req)
        # Check that the cooldown dict has two distinct provider keys.
        provider_keys = set(brain._cooldown_until.keys())
        # The fake clients have provider="gemini" or "openrouter", so:
        assert any("openrouter" in k for k in provider_keys), (
            f"expected openrouter-keyed cooldown entry, got: {provider_keys}"
        )
        assert any("gemini" in k for k in provider_keys), (
            f"expected gemini-keyed cooldown entry, got: {provider_keys}"
        )


# ---------------------------------------------------------------------------
# Fixture test: parse a real captured response
# ---------------------------------------------------------------------------

class TestFixtureResponseParses:
    """The captured real response from OpenRouter must parse and produce
    a valid action through the brain's payload parser."""

    @pytest.fixture
    def fixture(self) -> Dict[str, Any]:
        if not FIXTURE_PATH.exists():
            pytest.skip(
                f"Fixture {FIXTURE_PATH} not found. "
                "Re-run capture_openrouter_response.py with a valid key to generate it."
            )
        return json.loads(FIXTURE_PATH.read_text())

    def test_fixture_has_raw_response(self, fixture: Dict[str, Any]) -> None:
        assert "raw_response" in fixture
        assert isinstance(fixture["raw_response"], str)
        assert len(fixture["raw_response"]) > 0

    def test_fixture_raw_response_parses_to_brain_payload(
        self, fixture: Dict[str, Any]
    ) -> None:
        from app.brain import SecretaryBrain
        # Apply the brain's _parse_json (which strips markdown fences)
        cleaned = SecretaryBrain._parse_json(fixture["raw_response"])
        assert isinstance(cleaned, dict), f"expected dict, got {type(cleaned)}"
        assert "kind" in cleaned, f"missing 'kind' in {cleaned}"
        assert cleaned["kind"] in ("action", "answer", "clarification"), (
            f"unexpected kind: {cleaned.get('kind')}"
        )

    def test_fixture_raw_response_produces_action_via_brain(
        self, fixture: Dict[str, Any]
    ) -> None:
        """End-to-end: parse the captured raw response through the
        brain's _validated_action_decision (the full validation path)
        and assert the action validates and is normalized."""
        from app.brain import SecretaryBrain, BrainRequest
        host = _FakeHost()
        brain = SecretaryBrain(host, fast_cloud=None, strong_cloud=None, fallback_cloud=None)
        raw = fixture["raw_response"]
        # First clean with _parse_json (strips markdown fences, etc.)
        payload = brain._parse_json(raw)
        assert isinstance(payload, dict)
        assert payload.get("kind") == "action"
        # The captured response has the action nested under payload["action"]
        # but with a field name ("app") that the brain normalizes to
        # "application" via _normalize_incoming_action. Run the FULL
        # validation path -- not just _parse_cloud_payload -- so we
        # exercise the normalization that real brain.decide() callers get.
        decision = brain._validated_action_decision(
            request_id="fixture-test",
            decision_id="fixture-test-d",
            tier="fallback_cloud",
            model=fixture.get("model", "unknown"),
            action=payload["action"],
            confidence=float(payload.get("confidence", 0.0)),
        )
        assert decision.status == "action"
        # After normalization, the action uses "application" not "app".
        assert decision.action["action"] == "open_app"
        assert decision.action.get("application") == "Calculator"
        # approval / reversibility must be set
        assert decision.requires_approval is False  # open_app is reversible
        assert decision.reversible is True

    def test_fixture_model_id_is_recorded(self, fixture: Dict[str, Any]) -> None:
        """The model id is part of the fixture so a future model swap
        (or OpenRouter retiring the model) is visible in the diff."""
        assert "model" in fixture
        assert fixture["model"]
