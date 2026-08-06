"""An empty LLM completion used to be an unrecoverable, user-facing crash.

A live conversation test lost a calendar question this way: 160 seconds, then
"LLM returned an empty response." Two plausible causes were ruled out by
measurement (the token budget and the context window both produce content
fine), leaving model-swap memory pressure as the likely trigger — which the
caller can't diagnose. So recovery here is deliberately cause-agnostic: try the
cloud, then one local retry, and only fail if everything comes back empty.
"""
from app.orchestrator.post_generation import AssistantPostGenerationFlow


class _LLM:
    def __init__(self, name, replies):
        self.model = name
        self.base_url = f"http://{name}"
        self._replies = list(replies)
        self.calls = 0

    def is_configured(self):
        return True

    def generate_response(self, *_args, **_kwargs):
        self.calls += 1
        yield self._replies.pop(0) if self._replies else ""


class _Host:
    _assistant_cancel_event = None

    def __init__(self, cloud_reply="", local_retry=""):
        self.local = _LLM("local", [local_retry])
        self.cloud_llm = _LLM("cloud", [cloud_reply])
        self.activity = []
        self._cloud_payload = {"prompt": "p", "system_context": None, "history": None, "replacements": {}}

    def _append_activity(self, message, level="info"):
        self.activity.append(message)

    def _prepare_cloud_payload(self, *_a, **_k):
        return self._cloud_payload

    def _assistant_execution_info(self, **_k):
        return {"kind": "cloud", "label": "CLOUD"}


def _recover(host, privacy_mode="balanced"):
    flow = AssistantPostGenerationFlow(host)
    return flow, flow._recover_empty_response(
        prompt_for_llm="what's on my plate?",
        selected_llm=host.local,
        system_context=None,
        history=None,
        privacy_mode=privacy_mode,
    )


def test_recovers_via_cloud_when_available() -> None:
    host = _Host(cloud_reply="You have a lunch reminder at 10.")
    flow, out = _recover(host)
    assert out == "You have a lunch reminder at 10."
    assert flow._recovered_via_cloud is True
    assert host.local.calls == 0  # cloud answered, no need to retry locally


def test_falls_back_to_local_retry_when_cloud_is_empty() -> None:
    host = _Host(cloud_reply="", local_retry="Nothing due in the next hour.")
    flow, out = _recover(host)
    assert out == "Nothing due in the next hour."
    assert flow._recovered_via_cloud is False
    assert host.local.calls == 1


def test_strict_privacy_skips_cloud_and_retries_locally() -> None:
    host = _Host(cloud_reply="should never be used", local_retry="local answer")
    flow, out = _recover(host, privacy_mode="strict")
    assert out == "local answer"
    assert host.cloud_llm.calls == 0  # never left the machine
    assert flow._recovered_via_cloud is False


def test_returns_empty_when_everything_is_empty() -> None:
    host = _Host(cloud_reply="", local_retry="")
    _flow, out = _recover(host)
    assert out == ""  # caller raises; recovery itself never does


def test_recovery_never_raises_when_cloud_throws() -> None:
    host = _Host(local_retry="local saved it")

    def _boom(*_a, **_k):
        raise RuntimeError("cloud exploded")

    host.cloud_llm.generate_response = _boom
    _flow, out = _recover(host)
    assert out == "local saved it"
    assert any("Cloud recovery failed" in m for m in host.activity)


def test_recovery_never_raises_when_local_retry_throws() -> None:
    host = _Host(cloud_reply="")

    def _boom(*_a, **_k):
        raise RuntimeError("local exploded")

    host.local.generate_response = _boom
    _flow, out = _recover(host)
    assert out == ""
    assert any("Local retry failed" in m for m in host.activity)
