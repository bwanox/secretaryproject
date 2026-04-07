import threading

import pytest

import app.llm_client as llm_client_module
from app.llm_client import AssistantLLM, GenerationInterrupted


def test_cloud_cancel_does_not_fallback_to_local(monkeypatch) -> None:
    class _FakeCloudClient:
        def generate_text(self, *args, **kwargs):
            return "unused"

    class _FallbackMustNotRun:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def generate_response(self, *args, **kwargs):
            raise AssertionError("Local fallback should not run when cancellation is requested")

    monkeypatch.setattr(llm_client_module, "OllamaClient", _FallbackMustNotRun)

    llm = AssistantLLM.__new__(AssistantLLM)
    llm.provider = "openai"
    llm.client = _FakeCloudClient()
    llm.base_url = "openai"
    llm.model = "fake-model"

    cancel_event = threading.Event()
    cancel_event.set()

    with pytest.raises(GenerationInterrupted):
        gen = llm.generate_response("hello", cancel_event=cancel_event, fallback_to_local=True)
        next(gen)
