from app.automation.task_agent import CONSECUTIVE_LOW_CONFIDENCE_WARN_AT, TaskAgent


def test_format_history_marks_unverified_low_confidence_success() -> None:
    history = [
        {
            "iteration": 1,
            "thought": "clicking login",
            "action": {"action": "click_text", "text": "Login"},
            "result": "OK",
            "success": True,
            "confidence": 0.05,
            "unverified": True,
        },
        {
            "iteration": 2,
            "thought": "clicking submit",
            "action": {"action": "click_text", "text": "Submit"},
            "result": "OK",
            "success": True,
            "confidence": 0.9,
            "unverified": False,
        },
    ]

    formatted = TaskAgent._format_history_from_dicts(history)

    lines = formatted.splitlines()
    assert "⚠unverified" in lines[0]
    assert "⚠unverified" not in lines[1]


def test_format_history_handles_missing_confidence_keys() -> None:
    # Older/other call sites append history entries without confidence data
    # (e.g. the parse-error branch) -- must not crash or false-flag them.
    history = [{"iteration": 1, "thought": "t", "result": "[parse error]", "success": False}]
    formatted = TaskAgent._format_history_from_dicts(history)
    assert "⚠unverified" not in formatted


def _make_bare_agent(*, consecutive_low_confidence: int) -> TaskAgent:
    agent = TaskAgent.__new__(TaskAgent)
    agent._completed_actions = []
    agent._failed_actions = []
    agent._consecutive_low_confidence = consecutive_low_confidence
    return agent


def test_dedup_warning_includes_nudge_at_threshold() -> None:
    agent = _make_bare_agent(consecutive_low_confidence=CONSECUTIVE_LOW_CONFIDENCE_WARN_AT)
    warning = agent._build_dedup_warning()
    assert "barely changed" in warning
    assert str(CONSECUTIVE_LOW_CONFIDENCE_WARN_AT) in warning


def test_dedup_warning_omits_nudge_below_threshold() -> None:
    agent = _make_bare_agent(consecutive_low_confidence=CONSECUTIVE_LOW_CONFIDENCE_WARN_AT - 1)
    warning = agent._build_dedup_warning()
    assert "barely changed" not in warning
