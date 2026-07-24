from unittest.mock import MagicMock

from app.automation.safety import DANGEROUS_KEYWORDS, is_dangerous_text, path_allowed
from app.automation.smart_fallback import ActionContext, SmartFallbackEngine


def test_is_dangerous_text_flags_known_patterns():
    assert is_dangerous_text("sudo rm -rf /") is True
    assert is_dangerous_text("shutdown -h now") is True
    assert is_dangerous_text("open spotify:play") is False
    assert is_dangerous_text("") is False
    assert is_dangerous_text(None) is False


def test_is_dangerous_text_covers_all_known_keywords():
    for keyword in DANGEROUS_KEYWORDS:
        assert is_dangerous_text(f"prefix {keyword} suffix") is True


def test_path_allowed_blocks_system_roots_and_missing_paths():
    assert path_allowed(None) is False
    assert path_allowed("") is False
    assert path_allowed("/etc/passwd") is False
    assert path_allowed("/System/Library/CoreServices") is False


def test_path_allowed_allows_home_relative_paths():
    assert path_allowed("~/Documents/notes.txt") is True


def test_terminal_strategy_blocks_dangerous_command_with_no_governor(monkeypatch):
    engine = SmartFallbackEngine()
    run_mock = MagicMock()
    monkeypatch.setattr("app.automation.smart_fallback.subprocess.run", run_mock)

    result = engine._execute_llm_plan_step(
        {"strategy": "terminal", "command": "sudo rm -rf /", "reason": "cleanup"},
        ActionContext(tool="desktop", action="run_shell", params={}),
    )

    assert result.success is False
    assert "dangerous" in result.message.lower() or "denied" in result.message.lower()
    run_mock.assert_not_called()


def test_terminal_strategy_blocks_when_governor_denies(monkeypatch):
    engine = SmartFallbackEngine()
    governor = MagicMock()
    governor.ask_permission_strict.return_value = False
    engine.set_governor(governor)
    run_mock = MagicMock()
    monkeypatch.setattr("app.automation.smart_fallback.subprocess.run", run_mock)

    result = engine._execute_llm_plan_step(
        {"strategy": "terminal", "command": "sudo shutdown -h now", "reason": "x"},
        ActionContext(tool="desktop", action="run_shell", params={}),
    )

    assert result.success is False
    governor.ask_permission_strict.assert_called_once()
    run_mock.assert_not_called()


def test_terminal_strategy_proceeds_when_governor_approves(monkeypatch):
    engine = SmartFallbackEngine()
    governor = MagicMock()
    governor.ask_permission_strict.return_value = True
    engine.set_governor(governor)

    completed = MagicMock(returncode=0, stdout="ok", stderr="")
    run_mock = MagicMock(return_value=completed)
    monkeypatch.setattr("app.automation.smart_fallback.subprocess.run", run_mock)

    result = engine._execute_llm_plan_step(
        {"strategy": "terminal", "command": "sudo shutdown -h now", "reason": "x"},
        ActionContext(tool="desktop", action="run_shell", params={}),
    )

    assert result.success is True
    run_mock.assert_called_once()


def test_terminal_strategy_does_not_gate_harmless_commands(monkeypatch):
    engine = SmartFallbackEngine()  # no governor set at all
    completed = MagicMock(returncode=0, stdout="ok", stderr="")
    run_mock = MagicMock(return_value=completed)
    monkeypatch.setattr("app.automation.smart_fallback.subprocess.run", run_mock)

    result = engine._execute_llm_plan_step(
        {"strategy": "terminal", "command": "echo hello", "reason": "x"},
        ActionContext(tool="desktop", action="run_shell", params={}),
    )

    assert result.success is True
    run_mock.assert_called_once()


def test_applescript_strategy_blocks_dangerous_script_with_no_governor(monkeypatch):
    engine = SmartFallbackEngine()
    engine._is_macos = True
    applescript_mock = MagicMock()
    monkeypatch.setattr(engine, "_run_applescript", applescript_mock)

    result = engine._execute_llm_plan_step(
        {"strategy": "applescript", "command": 'do shell script "sudo rm -rf /"', "reason": "x"},
        ActionContext(tool="desktop", action="applescript", params={}),
    )

    assert result.success is False
    applescript_mock.assert_not_called()


def test_url_scheme_strategy_blocks_dangerous_command_with_no_governor(monkeypatch):
    engine = SmartFallbackEngine()
    engine._is_macos = True
    run_mock = MagicMock()
    monkeypatch.setattr("app.automation.smart_fallback.subprocess.run", run_mock)

    result = engine._execute_llm_plan_step(
        {"strategy": "url_scheme", "command": "sudo rm -rf /", "reason": "x"},
        ActionContext(tool="desktop", action="open_url", params={}),
    )

    assert result.success is False
    run_mock.assert_not_called()
