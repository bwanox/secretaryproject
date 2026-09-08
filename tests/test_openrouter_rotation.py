"""
Tests for OpenRouter free-tier model rotation.

Covers:
  - Single-model config behaves exactly as before (no rotation, no
    telemetry side effects)
  - OPENROUTER_MODELS (plural) triggers rotation; OPENROUTER_MODEL
    (singular) does not -- backward compat
  - Transient error (429) on model A causes rotation to model B
  - Non-transient error (401) does NOT rotate -- raises immediately
  - All-models-exhausted raises the last error, with all attempts
    recorded in last_rotation_attempts
  - Per-model cooldown: a model that 429'd recently is skipped on
    the next call
  - Rotation telemetry appears in the brain's escalation chain
  - The shared is_transient_error helper is the same code the brain
    uses (single source of truth)
  - The redact_api_key_in_message helper covers OpenRouter key
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List
from unittest import mock

import pytest


# ---------------------------------------------------------------------------
# Shared helper: single source of truth
# ---------------------------------------------------------------------------

class TestIsTransientError:
    """The brain and the client must use the same classifier."""

    def test_429_is_transient(self) -> None:
        from app.llm_errors import is_transient_error
        assert is_transient_error(RuntimeError("HTTP 429 Too Many Requests")) is True

    def test_rate_limit_text_is_transient(self) -> None:
        from app.llm_errors import is_transient_error
        assert is_transient_error(RuntimeError("rate limit exceeded")) is True

    def test_5xx_is_transient(self) -> None:
        from app.llm_errors import is_transient_error
        assert is_transient_error(RuntimeError("HTTP 503 Service Unavailable")) is True
        assert is_transient_error(RuntimeError("502 Bad Gateway")) is True

    def test_401_is_not_transient(self) -> None:
        from app.llm_errors import is_transient_error
        assert is_transient_error(RuntimeError("OpenRouter API key is invalid (401).")) is False

    def test_400_is_not_transient(self) -> None:
        from app.llm_errors import is_transient_error
        assert is_transient_error(RuntimeError("HTTP 400 Bad Request: invalid schema")) is False

    def test_brain_uses_same_classifier(self) -> None:
        """The brain's _is_transient_error must produce the same answer
        for the same input as the shared helper. This is the
        single-source-of-truth invariant."""
        from app.llm_errors import is_transient_error
        from app.brain import SecretaryBrain
        # Direct call to the static method
        for text in (
            "HTTP 429 Too Many Requests",
            "rate limit",
            "HTTP 503 Service Unavailable",
            "OpenRouter API key is invalid (401).",
            "HTTP 400 Bad Request",
        ):
            exc = RuntimeError(text)
            shared = is_transient_error(exc)
            brain = SecretaryBrain._is_transient_error(exc)
            assert shared == brain, f"diverged on {text!r}: shared={shared} brain={brain}"


class TestRedactApiKey:
    """The redaction helper must cover all three known provider keys."""

    def test_openai_key_redacted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-test-key-12345")
        from app.llm_errors import redact_api_key_in_message
        out = redact_api_key_in_message("error with key sk-proj-test-key-12345 inside")
        assert "sk-proj-test-key-12345" not in out
        assert "[REDACTED]" in out

    def test_gemini_key_redacted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GEMINI_API_KEY", "AIza-test-gemini-key-12345")
        from app.llm_errors import redact_api_key_in_message
        out = redact_api_key_in_message("error with AIza-test-gemini-key-12345 inside")
        assert "AIza-test-gemini-key-12345" not in out
        assert "[REDACTED]" in out

    def test_openrouter_key_redacted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The brain's existing _safe_error does NOT redact this key;
        the shared helper does. This is the gap we close by lifting
        the helper."""
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-test-openrouter-key-12345")
        from app.llm_errors import redact_api_key_in_message
        out = redact_api_key_in_message("error with sk-or-v1-test-openrouter-key-12345 inside")
        assert "sk-or-v1-test-openrouter-key-12345" not in out
        assert "[REDACTED]" in out

    def test_url_key_param_redacted(self) -> None:
        from app.llm_errors import redact_api_key_in_message
        out = redact_api_key_in_message("POST ?key=AIzaXYZ&model=foo")
        assert "AIzaXYZ" not in out
        assert "[REDACTED]" in out


# ---------------------------------------------------------------------------
# Backward compat: OPENROUTER_MODEL (singular) is unchanged
# ---------------------------------------------------------------------------

class TestSingleModelBackwardCompat:
    """When only OPENROUTER_MODEL is set (or constructor `model=`),
    behavior is byte-for-byte the previous single-model code path."""

    def test_singular_env_var_no_rotation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OPENROUTER_MODELS", raising=False)
        monkeypatch.setenv("OPENROUTER_MODEL", "minimax/minimax-m2.7:free")
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(api_key="sk-or-v1-test")
        assert c._rotation_enabled is False
        assert c._rotation_list == ["minimax/minimax-m2.7:free"]
        assert c.model == "minimax/minimax-m2.7:free"

    def test_constructor_model_no_rotation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OPENROUTER_MODELS", raising=False)
        monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(api_key="sk-or-v1-test", model="some/other-model:free")
        assert c._rotation_enabled is False
        assert c._rotation_list == ["some/other-model:free"]
        assert c.model == "some/other-model:free"

    def test_default_model_when_nothing_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OPENROUTER_MODELS", raising=False)
        monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(api_key="sk-or-v1-test")
        # Single default; no rotation
        assert c._rotation_enabled is False
        assert len(c._rotation_list) == 1


# ---------------------------------------------------------------------------
# Rotation: OPENROUTER_MODELS (plural) triggers rotation
# ---------------------------------------------------------------------------

class TestPluralEnvVarTriggersRotation:
    """OPENROUTER_MODELS=... (plural) opts in to rotation."""

    def test_plural_env_var_enables_rotation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
        monkeypatch.setenv(
            "OPENROUTER_MODELS",
            "minimax/minimax-m2.7:free,minimax/minimax-m3:free"
        )
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(api_key="sk-or-v1-test")
        assert c._rotation_enabled is True
        assert c._rotation_list == [
            "minimax/minimax-m2.7:free",
            "minimax/minimax-m3:free",
        ]

    def test_constructor_models_arg_overrides_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            "OPENROUTER_MODELS", "from-env-a,from-env-b"
        )
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(
            api_key="sk-or-v1-test",
            models=["from-arg-a", "from-arg-b", "from-arg-c"],
        )
        assert c._rotation_list == ["from-arg-a", "from-arg-b", "from-arg-c"]

    def test_plural_wins_over_singular(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """If both env vars are set, plural wins (rotation is intentional)."""
        monkeypatch.setenv("OPENROUTER_MODEL", "single-model:free")
        monkeypatch.setenv("OPENROUTER_MODELS", "multi-a,multi-b")
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(api_key="sk-or-v1-test")
        assert c._rotation_list == ["multi-a", "multi-b"]
        assert "single-model:free" not in c._rotation_list


# ---------------------------------------------------------------------------
# Rotation behavior on success / transient / non-transient
# ---------------------------------------------------------------------------

class _FakeResponse:
    def __init__(self, status_code: int, body: Dict[str, Any]):
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body)

    def json(self) -> Dict[str, Any]:
        return self._body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _success_body(content: str) -> Dict[str, Any]:
    return {
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ]
    }


def _error_body(code: int, message: str) -> Dict[str, Any]:
    return {"error": {"code": code, "message": message}}


class TestRotationOnTransientError:
    """Transient error on model A causes rotation to model B."""

    def test_rotates_to_next_model_on_429(self) -> None:
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(
            api_key="sk-or-v1-test",
            models=["model-a:free", "model-b:free"],
        )
        # First call returns 429, second returns 200
        responses = [
            _FakeResponse(429, _error_body(429, "rate limit")),
            _FakeResponse(200, _success_body("hello from model B")),
        ]
        with mock.patch("app.llm_client.requests.post", side_effect=responses):
            text = c.generate_text("hi")
        assert text == "hello from model B"
        # self.model updated to the successful one
        assert c.model == "model-b:free"
        # Telemetry: 2 attempts, first transient, second success
        assert len(c.last_rotation_attempts) == 2
        assert c.last_rotation_attempts[0]["model"] == "model-a:free"
        assert c.last_rotation_attempts[0]["transient"] is True
        assert c.last_rotation_attempts[1]["model"] == "model-b:free"
        assert c.last_rotation_attempts[1]["error"] is None

    def test_rotates_through_three_models(self) -> None:
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(
            api_key="sk-or-v1-test",
            models=["a:free", "b:free", "c:free"],
        )
        responses = [
            _FakeResponse(429, _error_body(429, "rate limit")),
            _FakeResponse(503, _error_body(503, "unavailable")),
            _FakeResponse(200, _success_body("from c")),
        ]
        with mock.patch("app.llm_client.requests.post", side_effect=responses):
            text = c.generate_text("hi")
        assert text == "from c"
        assert c.model == "c:free"
        assert len(c.last_rotation_attempts) == 3
        assert c.last_rotation_attempts[0]["transient"] is True
        assert c.last_rotation_attempts[1]["transient"] is True
        assert c.last_rotation_attempts[2]["error"] is None


class TestNonTransientDoesNotRotate:
    """401 / 400 / 403 are config bugs -- rotating won't help."""

    def test_401_raises_immediately_no_rotation(self) -> None:
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(
            api_key="sk-or-v1-test",
            models=["a:free", "b:free"],
        )
        # 401 on the first model -- should NOT try the second
        with mock.patch("app.llm_client.requests.post", return_value=_FakeResponse(401, _error_body(401, "unauthorized"))):
            with pytest.raises(RuntimeError, match="401"):
                c.generate_text("hi")
        # Only 1 attempt -- no rotation
        assert len(c.last_rotation_attempts) == 1
        assert c.last_rotation_attempts[0]["transient"] is False


class TestAllModelsExhausted:
    """If all models fail transiently, raise the LAST error and record
    every attempt in telemetry."""

    def test_all_three_429_raises_last(self) -> None:
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(
            api_key="sk-or-v1-test",
            models=["a:free", "b:free", "c:free"],
        )
        responses = [
            _FakeResponse(429, _error_body(429, "first 429")),
            _FakeResponse(429, _error_body(429, "second 429")),
            _FakeResponse(429, _error_body(429, "third 429")),
        ]
        with mock.patch("app.llm_client.requests.post", side_effect=responses):
            with pytest.raises(RuntimeError, match="HTTP 429"):
                c.generate_text("hi")
        # All 3 attempts recorded
        assert len(c.last_rotation_attempts) == 3
        # Last error is the one raised -- the third 429 is in the telemetry
        # error field (which preserves the body); the raised exception
        # only carries the status line, mirroring real requests.HTTPError.
        assert c.last_rotation_attempts[-1]["error"] is not None
        assert c.last_rotation_attempts[-1]["transient"] is True
        assert c.last_rotation_attempts[-1]["status_code"] is None  # _extract_status_code only parses "OpenRouter Nxx" prefix


class TestPerModelCooldown:
    """A model that 429'd recently is skipped on the next call."""

    def test_skips_recently_failed_model(self) -> None:
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(
            api_key="sk-or-v1-test",
            models=["a:free", "b:free"],
            model_cooldown_sec=60.0,
        )
        # First call: a 429s, b succeeds
        responses = [
            _FakeResponse(429, _error_body(429, "rate")),
            _FakeResponse(200, _success_body("from b")),
        ]
        with mock.patch("app.llm_client.requests.post", side_effect=responses):
            c.generate_text("hi")
        assert c.model == "b:free"
        # Second call: a is in cooldown, skipped; b succeeds
        with mock.patch("app.llm_client.requests.post", return_value=_FakeResponse(200, _success_body("from b again"))):
            text = c.generate_text("hi again")
        assert text == "from b again"
        # Telemetry from second call: 1 skipped (a), 1 success (b)
        assert len(c.last_rotation_attempts) == 2
        assert c.last_rotation_attempts[0]["model"] == "a:free"
        assert c.last_rotation_attempts[0]["skipped"] is True
        assert c.last_rotation_attempts[1]["model"] == "b:free"


class TestSingleModelNoRotation:
    """Single-model config does NOT loop on failure."""

    def test_single_model_raises_immediately(self) -> None:
        from app.llm_client import OpenRouterClient
        c = OpenRouterClient(api_key="sk-or-v1-test", model="only:free")
        # _rotation_enabled is False, so the rotation loop is skipped.
        # We patch the underlying call to return 429 and verify that the
        # single call raises -- no second attempt.
        with mock.patch("app.llm_client.requests.post", return_value=_FakeResponse(429, _error_body(429, "rate"))) as mock_post:
            with pytest.raises(RuntimeError, match="429"):
                c.generate_text("hi")
        assert mock_post.call_count == 1


# ---------------------------------------------------------------------------
# Telemetry: rotation history shows up in brain's escalation chain
# ---------------------------------------------------------------------------

class _FakeFailingGemini:
    provider = "gemini"
    model = "fake-gemini-429"
    def generate_text(self, *args, **kwargs):
        raise RuntimeError("HTTP 429 Too Many Requests for fake Gemini")
    def is_configured(self) -> bool:
        return True


class TestRotationTelemetryInBrainEscalation:
    """The brain must surface which models were tried in its
    escalation chain, so a future "why did this pick model Y"
    question is answerable from the decision record."""

    def test_brain_escalation_records_rotation_attempts(self) -> None:
        from app.gui.secretary_service import SecretaryService
        from app.brain import SecretaryBrain, BrainRequest
        from app.llm_client import OpenRouterClient
        # SecretaryService.__init__ spawns a daemon thread that runs
        # run_health_check, which makes HTTP requests (OllamaClient). When
        # the test patches requests.post for the OpenRouter rotation mock,
        # the health-check thread races with the rotation and steals one
        # of the mock responses. Neutralise it here so the rotation mock
        # is only consumed by the OpenRouter calls under test.
        with mock.patch.object(SecretaryService, "run_health_check", return_value={}):
            service = SecretaryService()
        # Failing Gemini + rotation-enabled OpenRouter
        failing = _FakeFailingGemini()
        service.cloud_llm = failing
        service.cloud_strong_llm = failing
        # Build a rotation-enabled OpenRouter with mocked network
        openrouter = OpenRouterClient(
            api_key="sk-or-v1-test",
            models=["a:free", "b:free"],
        )
        service.cloud_fallback_llm = openrouter
        # Mock the openrouter call to simulate 429 on a, 200 on b
        responses = [
            _FakeResponse(429, _error_body(429, "a is rate limited")),
            _FakeResponse(200, _success_body('{"kind":"action","action":{"action":"set_volume","volume":50},"confidence":0.9}')),
        ]
        with mock.patch("app.llm_client.requests.post", side_effect=responses):
            service.brain = SecretaryBrain(
                service,
                fast_cloud=service.cloud_llm,
                strong_cloud=service.cloud_strong_llm,
                fallback_cloud=service.cloud_fallback_llm,
                execute_action=service._execute_brain_action,
            )
            service.brain._cooldown_until.clear()
            service.brain._transient_failures.clear()
            req = BrainRequest(text="turn volume to 50", source="task_agent", mode="automation")
            d = service.brain.decide(req)
        # The decision should reflect the rotation: tier=fallback_cloud,
        # action from model b.
        assert d.status == "action"
        assert d.tier == "fallback_cloud"
        # And the escalation chain must include an "openrouter_rotation"
        # entry that records both attempts.
        rotation_entries = [
            e for e in d.escalation
            if isinstance(e, dict) and e.get("tier") == "openrouter_rotation"
        ]
        assert len(rotation_entries) == 1
        rotation = rotation_entries[0]
        assert "models" in rotation
        assert len(rotation["models"]) == 2
        assert rotation["models"][0]["model"] == "a:free"
        assert rotation["models"][0]["transient"] is True
        assert rotation["models"][1]["model"] == "b:free"
        assert rotation["models"][1]["error"] is None
        assert rotation["selected_model"] == "b:free"
