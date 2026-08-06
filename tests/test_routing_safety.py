"""Regression tests for two routing failures found by a live conversation test.

1. The lightweight classifier matched automation keywords as raw substrings, so
   ordinary sentences were routed into desktop automation -- "depressed" and
   "pressure" contain "press", "display" contains "play", "copyrighted" contains
   "copy", "eventually" contains "event". A live probe asking "how should I
   decide what to drop?" opened Safari and hung for three minutes.

2. Tool routing ran ahead of any support check, so a message expressing burnout
   was swallowed by the quick-automation matcher and answered with "Failed."
   while the real distress handling never saw it.
"""
from types import SimpleNamespace

from app.gui.routing.classifier import classify_high_level_intent_lightweight as classify
from app.orchestrator.tool_flow import AssistantToolFlow


# --- 1. classifier must not fire on ambiguous words inside ordinary prose ----

def test_distress_language_never_routes_to_automation() -> None:
    for text in [
        "I'm feeling really depressed lately",          # contains "press"
        "I feel under a lot of pressure at work",       # contains "press"
        "my anxiety is dropping me into a bad place",   # contains "drop"
        "honestly I'm pretty burnt out and behind on everything. not sure where to start.",
    ]:
        assert classify(text)["route"] == "chat", text


def test_ordinary_words_containing_command_substrings_stay_chat() -> None:
    for text in [
        "what type of person am I",       # bare "type" inside a question
        "can you display my options",     # contains "play"
        "eventually I want to change careers",  # contains "event"
        "that was an impressive result",  # contains "press"
        "I stopped caring honestly",      # contains "stop"
        "I keep playing the same mistakes over",  # contains "play"
        "is this copyrighted",            # contains "copy"
    ]:
        assert classify(text)["route"] == "chat", text


def test_advice_question_with_one_weak_signal_is_conversation() -> None:
    # The exact live-probe prompt that opened Safari and hung.
    prompt = (
        "I have 3 meetings tomorrow and a report due. I can only finish two "
        "things. How should I decide what to drop? Be concrete."
    )
    assert classify(prompt)["route"] == "chat"


# --- ...while genuine commands must still reach their tools -----------------

def test_real_automation_requests_still_route_to_tools() -> None:
    cases = {
        "mute my volume": "system_control",
        "search for best pizza in Rabat": "web_search",
        "take a screenshot": "automation",
        "copy this text": "automation",
        "stop the music": "automation",
        "press command s": "automation",
        "drag the file into the folder": "automation",
        "open spotify and play my playlist": "task_agent",
        "export this as pdf": "task_agent",
    }
    for text, expected in cases.items():
        assert classify(text)["route"] == expected, text


def test_polite_question_form_is_still_treated_as_a_command() -> None:
    # "can you copy this?" is an instruction wearing a question mark; the
    # question guard must not demote it to chat.
    assert classify("can you copy this?")["route"] == "automation"


def test_strong_signal_survives_question_phrasing() -> None:
    assert classify("can you take a screenshot?")["route"] == "automation"


# --- 2. tool routing must yield to distress before doing anything -----------

class _Host:
    _assistant_privacy_mode = "balanced"
    _assistant_routing_debug = False

    def __init__(self):
        self.activity = []

    def _append_activity(self, message, level="info"):
        self.activity.append(message)

    def _env_float(self, _name, default):
        return default

    def _env_bool(self, _name, default):
        return default

    # A non-guarded prompt falls through to the legacy quick-automation
    # matchers -- which is exactly the ordering that let a burnout message be
    # answered with "Failed.". Stubbed to "no match" so these tests exercise
    # the guard rather than the matcher.
    def _quick_automation_sequence(self, _prompt):
        return None

    def _quick_automation_command(self, _prompt):
        return None


def _flow():
    host = _Host()
    return AssistantToolFlow(host=host, complexity_fn=lambda _p: False), host


def _run(flow, prompt, analysis):
    return flow.run(
        prompt_for_llm=prompt,
        file_refs=[],
        started=None,
        use_persona=False,
        resolved_persona_mode="default",
        request_id=None,
        history=None,
        respond_with_tool_payload=lambda *a, **k: {"handled": True},
        analysis=analysis,
    )


def test_support_request_skips_tool_routing_entirely() -> None:
    flow, host = _flow()
    analysis = SimpleNamespace(
        high_risk_mental=False, mental_support_request=True, support_intensity="mild"
    )
    out = _run(flow, "mute my volume", analysis)
    # Even a literal automation command yields when the message reads as a
    # support request -- the conversational path must own the reply.
    assert out.handled_result is None
    assert any("skipping tool routing" in m for m in host.activity)


def test_high_risk_message_skips_tool_routing() -> None:
    flow, _ = _flow()
    analysis = SimpleNamespace(
        high_risk_mental=True, mental_support_request=False, support_intensity="crisis"
    )
    assert _run(flow, "open safari", analysis).handled_result is None


# These two assert only that the guard stays out of the way. Past the guard the
# flow descends into the real routing engine, which a stub host can't stand in
# for -- so the downstream AttributeError is expected and deliberately ignored;
# what's under test is whether the guard fired, nothing after it.
def _guard_fired(flow, host, prompt, analysis) -> bool:
    try:
        _run(flow, prompt, analysis)
    except AttributeError:
        pass
    return any("skipping tool routing" in m for m in host.activity)


def test_ordinary_prompt_is_unaffected_by_the_guard() -> None:
    flow, host = _flow()
    analysis = SimpleNamespace(
        high_risk_mental=False, mental_support_request=False, support_intensity="none"
    )
    assert _guard_fired(flow, host, "what is the capital of France", analysis) is False


def test_guard_is_inert_when_no_analysis_is_supplied() -> None:
    flow, host = _flow()
    assert _guard_fired(flow, host, "what is the capital of France", None) is False
