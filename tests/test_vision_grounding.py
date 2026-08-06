import json as json_mod
import time

import app.llm_client as llm_client_module
from app.automation.screen_state import ScreenState
from app.automation.task_agent import TaskAgent
from app.llm_client import AssistantLLM, OllamaClient


class _FakeStreamResponse:
    def __init__(self, lines):
        self._lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def raise_for_status(self):
        pass

    def iter_lines(self, decode_unicode=True):
        yield from self._lines


def test_ollama_generate_response_attaches_images_to_user_message(monkeypatch) -> None:
    captured_payload = {}

    def _fake_post(url, json=None, stream=None, timeout=None):
        captured_payload.update(json)
        line = json_mod.dumps({"message": {"content": "ok"}, "done": True})
        return _FakeStreamResponse([line])

    monkeypatch.setattr(llm_client_module.requests, "post", _fake_post)

    client = OllamaClient(timeout=5)
    list(client.generate_response("describe the screen", images=["deadbeef"]))

    user_messages = [m for m in captured_payload["messages"] if m["role"] == "user"]
    assert len(user_messages) == 1
    assert user_messages[0]["images"] == ["deadbeef"]


def test_ollama_generate_response_omits_images_key_when_none(monkeypatch) -> None:
    captured_payload = {}

    def _fake_post(url, json=None, stream=None, timeout=None):
        captured_payload.update(json)
        line = json_mod.dumps({"message": {"content": "ok"}, "done": True})
        return _FakeStreamResponse([line])

    monkeypatch.setattr(llm_client_module.requests, "post", _fake_post)

    client = OllamaClient(timeout=5)
    list(client.generate_response("plain text prompt"))

    user_messages = [m for m in captured_payload["messages"] if m["role"] == "user"]
    assert "images" not in user_messages[0]


def test_assistant_llm_forwards_images_to_gemini(monkeypatch) -> None:
    seen = {}

    class _FakeGeminiClient:
        model = "fake-gemini"

        def generate_text(self, prompt, system_context=None, images=None):
            seen["images"] = images
            return "described"

    llm = AssistantLLM.__new__(AssistantLLM)
    llm.provider = "gemini"
    llm.client = _FakeGeminiClient()
    llm.base_url = "gemini"
    llm.model = "fake-gemini"

    chunks = list(llm.generate_response("what's on screen", images=["b64img"]))
    assert chunks == ["described"]
    assert seen["images"] == ["b64img"]


def test_assistant_llm_forwards_images_to_openai(monkeypatch) -> None:
    seen = {}

    class _FakeOpenAIClient:
        model = "fake-gpt"

        def generate_text(self, prompt, system_context=None, history=None, images=None):
            seen["images"] = images
            return "described"

    llm = AssistantLLM.__new__(AssistantLLM)
    llm.provider = "openai"
    llm.client = _FakeOpenAIClient()
    llm.base_url = "openai"
    llm.model = "fake-gpt"

    chunks = list(llm.generate_response("what's on screen", images=["b64img"]))
    assert chunks == ["described"]
    assert seen["images"] == ["b64img"]


def _make_react_agent(*, vision_enabled: bool, screenshot_b64: str) -> TaskAgent:
    agent = TaskAgent.__new__(TaskAgent)
    agent._planned_actions = []
    agent._completed_actions = []
    agent._failed_actions = []
    agent._failed_action_keys = set()
    agent._allowed_tools = None
    agent._target_app_lock = ""
    agent._state_hashes = []
    agent._cancel_event = None
    agent._emit = None
    agent._vision_enabled = vision_enabled
    agent._consecutive_low_confidence = 0

    fake_state = ScreenState(timestamp=time.time(), app_name="TestApp", screenshot_b64=screenshot_b64)

    class _FakeCapture:
        def capture(self):
            return fake_state

    agent._screen_capture = _FakeCapture()
    return agent


def test_react_loop_attaches_screenshot_when_vision_enabled() -> None:
    agent = _make_react_agent(vision_enabled=True, screenshot_b64="fakeb64screenshotdata")
    captured = {}

    def _fake_llm(prompt, system_context=None, **kwargs):
        captured["images"] = kwargs.get("images")
        return "not a valid json action"

    agent._llm = _fake_llm
    agent._run_react_loop(goal="test goal", max_iterations=1)

    assert captured["images"] == ["fakeb64screenshotdata"]


def test_react_loop_omits_screenshot_when_vision_disabled() -> None:
    agent = _make_react_agent(vision_enabled=False, screenshot_b64="fakeb64screenshotdata")
    captured = {}

    def _fake_llm(prompt, system_context=None, **kwargs):
        captured["images"] = kwargs.get("images")
        return "not a valid json action"

    agent._llm = _fake_llm
    agent._run_react_loop(goal="test goal", max_iterations=1)

    assert captured["images"] is None


def test_assistant_llm_forwards_images_to_local_ollama(monkeypatch) -> None:
    seen = {}

    class _FakeOllamaClient:
        base_url = "http://localhost:11434"
        model = "fake-llava"

        def generate_response(self, prompt, system_context=None, history=None, cancel_event=None, images=None):
            seen["images"] = images
            yield "described"

    llm = AssistantLLM.__new__(AssistantLLM)
    llm.provider = "ollama"
    llm.client = _FakeOllamaClient()
    llm.base_url = "ollama"
    llm.model = "fake-llava"

    chunks = list(llm.generate_response("what's on screen", images=["b64img"]))
    assert chunks == ["described"]
    assert seen["images"] == ["b64img"]
