from types import SimpleNamespace

from app.gui import secretary_service as secretary_service_module
from app.gui.secretary_service import SecretaryService


class _FakeLocalLLM:
    def __init__(self, response: str) -> None:
        self._response = response

    def generate_response(self, *_args, **_kwargs):
        yield self._response


def _make_routing_service() -> SecretaryService:
    service = SecretaryService.__new__(SecretaryService)
    service._assistant_privacy_mode = "balanced"
    service._assistant_memory_user = "default"
    service.cloud_llm = SimpleNamespace(is_configured=lambda: True)
    service.local_llm = _FakeLocalLLM(
        '{"redacted_prompt":"A patient reports anxiety symptoms and a recent medication change. Respond without identifiers.","allow_cloud":true,"risk_labels":["health"]}'
    )
    return service


def test_general_health_essay_prefers_cloud() -> None:
    service = _make_routing_service()
    prompt = "i want u to do me an essay of 20 page about the effect of anxiety on human brain"

    assert service._is_sensitive_prompt(prompt) is False
    assert service._is_privacy_risk(prompt) is False
    assert service._is_cloud_preferred_prompt(prompt) is True
    assert service._should_prefer_cloud_response(prompt) is True


def test_personal_health_prompt_stays_private() -> None:
    service = _make_routing_service()
    prompt = "i have anxiety, my symptoms are getting worse, and my medication changed last week"

    assert service._is_sensitive_prompt(prompt) is True
    assert service._is_privacy_risk(prompt) is True
    assert service._should_prefer_cloud_response(prompt) is False


def test_personal_health_prompt_can_still_build_redacted_cloud_payload() -> None:
    service = _make_routing_service()
    prompt = "i have anxiety, my symptoms are getting worse, and my medication changed last week"
    service._local_privacy_translate = lambda _prompt, _store=None: (
        "A patient reports anxiety symptoms and a recent medication change. Respond without identifiers.",
        True,
        ["health"],
        {},
    )

    payload = service._prepare_cloud_payload(prompt, None, None)

    assert payload is not None
    assert payload["prompt"] == "A patient reports anxiety symptoms and a recent medication change. Respond without identifiers."
    assert payload["risk_labels"] == ["health"]
    assert "my symptoms" not in payload["prompt"]
    assert "my medication" not in payload["prompt"]


def test_follow_up_to_long_form_request_keeps_cloud_preference() -> None:
    service = _make_routing_service()
    history = [
        {
            "role": "user",
            "content": "i want u to do me an essay of 20 page about the effect of anxiety on human brain",
        },
        {"role": "assistant", "content": "Can you narrow it down?"},
    ]

    assert service._should_prefer_cloud_response("all aspects of the subject", history=history) is True


def test_local_privacy_translate_survives_placeholder_store_failure() -> None:
    service = _make_routing_service()
    original = secretary_service_module.map_placeholders

    def _boom(_text, _store):
        raise RuntimeError("placeholder store unavailable")

    secretary_service_module.map_placeholders = _boom
    try:
        redacted, allow_cloud, risk_labels, replacements = service._local_privacy_translate(
            "i want u to do me an essay of 20 page about the effect of anxiety on human brain and body",
            store=object(),
        )
    finally:
        secretary_service_module.map_placeholders = original

    assert redacted
    assert allow_cloud is True
    assert "health" in risk_labels
    assert replacements == {}
