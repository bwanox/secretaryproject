from unittest.mock import MagicMock, patch

import pytest

from app.automation.desktop import DesktopController
from app.automation.dispatcher import ActionDispatcher


@pytest.fixture
def desktop():
    return DesktopController()


def _ok_completed_process(stdout=""):
    return MagicMock(returncode=0, stdout=stdout, stderr="")


def test_applescript_escape_handles_quotes_and_backslashes():
    assert DesktopController._applescript_escape('say "hi"') == 'say \\"hi\\"'
    assert DesktopController._applescript_escape("back\\slash") == "back\\\\slash"
    assert DesktopController._applescript_escape(None) == ""


def test_create_note_is_macos_only(desktop):
    with patch("app.automation.desktop.platform.system", return_value="Linux"):
        with patch("app.automation.desktop.subprocess.run") as run_mock:
            result = desktop.create_note("Title", "Body")
    assert "only supported on macOS" in result
    run_mock.assert_not_called()


def test_create_note_builds_expected_applescript(desktop):
    with patch("app.automation.desktop.platform.system", return_value="Darwin"):
        with patch("app.automation.desktop.subprocess.run", return_value=_ok_completed_process()) as run_mock:
            result = desktop.create_note("Groceries", "Milk, eggs")

    assert result == "Note created."
    args, kwargs = run_mock.call_args
    script = args[0][2]  # ["osascript", "-e", script]
    assert 'tell application "Notes"' in script
    assert "Groceries" in script
    assert "Milk, eggs" in script


def test_create_note_requires_title(desktop):
    with patch("app.automation.desktop.platform.system", return_value="Darwin"):
        with patch("app.automation.desktop.subprocess.run") as run_mock:
            result = desktop.create_note("", "body")
    assert "required" in result.lower()
    run_mock.assert_not_called()


def test_create_email_draft_does_not_send(desktop):
    with patch("app.automation.desktop.platform.system", return_value="Darwin"):
        with patch("app.automation.desktop.subprocess.run", return_value=_ok_completed_process()) as run_mock:
            result = desktop.create_email_draft("a@b.com", "Hello", "Body text")

    assert "draft created" in result.lower()
    script = run_mock.call_args[0][0][2]
    assert 'visible:true' in script
    assert "send newMessage" not in script
    assert "a@b.com" in script


def test_send_email_sends_and_is_not_visible(desktop):
    with patch("app.automation.desktop.platform.system", return_value="Darwin"):
        with patch("app.automation.desktop.subprocess.run", return_value=_ok_completed_process()) as run_mock:
            result = desktop.send_email("a@b.com", "Hello", "Body text")

    assert "email sent" in result.lower()
    script = run_mock.call_args[0][0][2]
    assert "send newMessage" in script
    assert "visible:false" in script
    assert "a@b.com" in script


def test_send_email_requires_recipient(desktop):
    with patch("app.automation.desktop.platform.system", return_value="Darwin"):
        with patch("app.automation.desktop.subprocess.run") as run_mock:
            result = desktop.send_email("", "Hello", "Body")
    assert "required" in result.lower()
    run_mock.assert_not_called()


def test_send_imessage_builds_expected_applescript(desktop):
    with patch("app.automation.desktop.platform.system", return_value="Darwin"):
        with patch("app.automation.desktop.subprocess.run", return_value=_ok_completed_process()) as run_mock:
            result = desktop.send_imessage("+15551234567", "On my way")

    assert "message sent" in result.lower()
    script = run_mock.call_args[0][0][2]
    assert 'tell application "Messages"' in script
    assert "+15551234567" in script
    assert "On my way" in script


def test_run_applescript_reports_failure(desktop):
    failed = MagicMock(returncode=1, stdout="", stderr="not authorized")
    with patch("app.automation.desktop.platform.system", return_value="Darwin"):
        with patch("app.automation.desktop.subprocess.run", return_value=failed):
            result = desktop.send_imessage("+1555", "hi")
    assert "error" in result.lower()
    assert "not authorized" in result.lower()


# --- Dispatcher-level gating: send_email/send_imessage must go through
# governor.ask_permission_strict unconditionally, regardless of message content. ---

def test_dispatch_send_email_denied_by_governor_never_calls_desktop():
    dispatcher = ActionDispatcher()
    dispatcher.governor.ask_permission_strict = MagicMock(return_value=False)
    dispatcher.desktop.send_email = MagicMock(return_value="Email sent.")

    result = dispatcher.dispatch(
        {"tool": "desktop", "action": "send_email", "params": {"to": "a@b.com", "subject": "s", "body": "b"}}
    )

    dispatcher.governor.ask_permission_strict.assert_called_once()
    dispatcher.desktop.send_email.assert_not_called()
    assert "denied" in result.lower()


def test_dispatch_send_email_approved_by_governor_calls_desktop():
    dispatcher = ActionDispatcher()
    dispatcher.governor.ask_permission_strict = MagicMock(return_value=True)
    dispatcher.governor.ask_permission = MagicMock(return_value=True)
    dispatcher.desktop.send_email = MagicMock(return_value="Email sent.")

    result = dispatcher.dispatch(
        {"tool": "desktop", "action": "send_email", "params": {"to": "a@b.com", "subject": "s", "body": "b"}}
    )

    dispatcher.governor.ask_permission_strict.assert_called_once()
    dispatcher.desktop.send_email.assert_called_once()
    assert result == "Email sent."


def test_dispatch_send_imessage_denied_by_governor_never_calls_desktop():
    dispatcher = ActionDispatcher()
    dispatcher.governor.ask_permission_strict = MagicMock(return_value=False)
    dispatcher.desktop.send_imessage = MagicMock(return_value="Message sent.")

    result = dispatcher.dispatch(
        {"tool": "desktop", "action": "send_imessage", "params": {"to": "+1555", "message": "hi"}}
    )

    dispatcher.governor.ask_permission_strict.assert_called_once()
    dispatcher.desktop.send_imessage.assert_not_called()
    assert "denied" in result.lower()


def test_dispatch_create_note_uses_normal_approval_not_strict():
    dispatcher = ActionDispatcher()
    dispatcher.governor.ask_permission_strict = MagicMock(return_value=False)
    dispatcher.governor.ask_permission = MagicMock(return_value=True)
    dispatcher.desktop.create_note = MagicMock(return_value="Note created.")

    result = dispatcher.dispatch(
        {"tool": "desktop", "action": "create_note", "params": {"title": "Groceries"}}
    )

    dispatcher.governor.ask_permission_strict.assert_not_called()
    dispatcher.desktop.create_note.assert_called_once()
    assert result == "Note created."
