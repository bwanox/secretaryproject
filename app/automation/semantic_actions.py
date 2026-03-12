from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.automation.screen_state import ScreenState

SEMANTIC_ACTIONS = {
    "login_to_website",
    "download_file",
    "send_email",
    "post_message",
    "upload_file",
    "fill_form",
    "reset_password",
}


def is_semantic_action(action_name: str) -> bool:
    return str(action_name or "").strip().lower() in SEMANTIC_ACTIONS


def expand_semantic_action(
    action: Dict[str, Any],
    goal: str = "",
    screen_state: Optional[ScreenState] = None,
) -> List[Dict[str, Any]]:
    name = str(action.get("action", "")).strip().lower()
    if name == "login_to_website":
        return _expand_login(action, goal, screen_state)
    if name == "download_file":
        return _expand_download(action, goal, screen_state)
    if name == "send_email":
        return _expand_send_email(action, goal, screen_state)
    if name == "post_message":
        return _expand_post_message(action, goal, screen_state)
    if name == "upload_file":
        return _expand_upload_file(action, goal, screen_state)
    if name == "fill_form":
        return _expand_fill_form(action, goal, screen_state)
    if name == "reset_password":
        return _expand_reset_password(action, goal, screen_state)
    return [action]


def _get_first(action: Dict[str, Any], keys: List[str]) -> str:
    for k in keys:
        v = action.get(k)
        if v is None:
            continue
        text = str(v).strip()
        if text:
            return text
    return ""


def _expand_login(action: Dict[str, Any], goal: str, screen_state: Optional[ScreenState]) -> List[Dict[str, Any]]:
    steps: List[Dict[str, Any]] = []
    url = _get_first(action, ["url", "website", "site", "domain"]) 
    if not url:
        return [{"action": "stuck", "reason": "login_to_website requires a url"}]

    user_val = _get_first(action, ["username", "email", "user", "login", "account"]) 
    pass_val = _get_first(action, ["password", "pass", "secret"]) 

    user_field = _get_first(action, ["username_field", "user_field", "email_field"]) 
    pass_field = _get_first(action, ["password_field", "pass_field"]) 

    if not user_field and user_val:
        user_field = "Email" if "@" in user_val else "Username"
    if not pass_field and pass_val:
        pass_field = "Password"

    submit_text = _get_first(action, ["submit_text", "button", "submit", "cta", "signin_text", "login_text"]) 

    steps.append({"action": "open_url", "url": url})
    # Give the page a moment to load before interacting
    steps.append({"action": "wait_for_change", "timeout": 6})

    if user_val and user_field:
        steps.append({"action": "browser.fill_field", "field": user_field, "value": user_val})
    if pass_val and pass_field:
        steps.append({"action": "browser.fill_field", "field": pass_field, "value": pass_val})

    if submit_text:
        steps.append({"action": "browser.click_text", "text": submit_text})
    else:
        steps.append({"action": "browser.press_key", "key": "Enter"})

    steps.append({"action": "wait_for_change", "timeout": 6})
    return steps


def _expand_download(action: Dict[str, Any], goal: str, screen_state: Optional[ScreenState]) -> List[Dict[str, Any]]:
    steps: List[Dict[str, Any]] = []
    url = _get_first(action, ["url", "link"]) 
    link_text = _get_first(action, ["link_text", "text", "label"]) 
    selector = _get_first(action, ["selector", "css"]) 

    if not url and not link_text and not selector:
        return [{"action": "stuck", "reason": "download_file needs url or link_text or selector"}]

    if url:
        steps.append({"action": "open_url", "url": url})
        steps.append({"action": "wait_for_change", "timeout": 6})

    if selector:
        steps.append({"action": "browser.click_selector", "selector": selector})
    elif link_text:
        steps.append({"action": "browser.click_text", "text": link_text})

    steps.append({"action": "wait_for_change", "timeout": 8})
    return steps


def _expand_send_email(action: Dict[str, Any], goal: str, screen_state: Optional[ScreenState]) -> List[Dict[str, Any]]:
    to = _get_first(action, ["to", "recipient", "email"]) 
    subject = _get_first(action, ["subject", "title"]) 
    body = _get_first(action, ["body", "text", "message"]) 
    send_now = action.get("send")
    if send_now is None:
        send_now = action.get("send_now")

    if not to:
        return [{"action": "stuck", "reason": "send_email requires a recipient"}]

    return [
        {
            "action": "mail.compose",
            "to": to,
            "subject": subject,
            "body": body,
            "send": bool(send_now),
        }
    ]


def _expand_post_message(action: Dict[str, Any], goal: str, screen_state: Optional[ScreenState]) -> List[Dict[str, Any]]:
    text = _get_first(action, ["text", "message", "body"]) 
    target = _get_first(action, ["channel", "to", "recipient", "user"]) 
    app = _get_first(action, ["app", "client", "service", "platform"]).lower()

    if not text:
        return [{"action": "stuck", "reason": "post_message requires message text"}]

    if not app:
        if target.startswith("#"):
            app = "slack"
        elif "teams" in (goal or "").lower():
            app = "teams"
        elif "slack" in (goal or "").lower():
            app = "slack"

    if app in ("slack", "slackapp"):
        return [{"action": "slack.message", "channel": target, "text": text}]
    if app in ("teams", "microsoft teams"):
        return [{"action": "teams.message", "to": target, "text": text}]

    return [{"action": "messages.send", "to": target, "text": text}]


def _expand_upload_file(action: Dict[str, Any], goal: str, screen_state: Optional[ScreenState]) -> List[Dict[str, Any]]:
    steps: List[Dict[str, Any]] = []
    url = _get_first(action, ["url", "site", "website"])
    path = _get_first(action, ["path", "file", "filepath", "file_path"])
    selector = _get_first(action, ["selector", "css"])
    field = _get_first(action, ["field", "label", "input"])
    submit_text = _get_first(action, ["submit_text", "button", "submit", "cta", "upload_text"])

    if not path:
        return [{"action": "stuck", "reason": "upload_file requires a file path"}]

    if url:
        steps.append({"action": "open_url", "url": url})
        steps.append({"action": "wait_for_change", "timeout": 6})

    steps.append(
        {
            "action": "browser.set_file_input",
            "path": path,
            "field": field,
            "selector": selector,
        }
    )

    if submit_text:
        steps.append({"action": "browser.click_text", "text": submit_text})
    return steps


def _expand_fill_form(action: Dict[str, Any], goal: str, screen_state: Optional[ScreenState]) -> List[Dict[str, Any]]:
    steps: List[Dict[str, Any]] = []
    url = _get_first(action, ["url", "site", "website"])
    fields = action.get("fields")
    submit_text = _get_first(action, ["submit_text", "submit", "button", "cta"])
    submit = bool(action.get("submit")) if action.get("submit") is not None else False

    if url:
        steps.append({"action": "open_url", "url": url})
        steps.append({"action": "wait_for_change", "timeout": 6})

    if isinstance(fields, dict):
        for key, value in fields.items():
            label = str(key or "").strip()
            if not label:
                continue
            steps.append({"action": "browser.fill_field", "field": label, "value": str(value or "")})
    if not steps:
        return [{"action": "stuck", "reason": "fill_form requires fields to fill"}]

    if submit_text:
        steps.append({"action": "browser.click_text", "text": submit_text})
    elif submit:
        steps.append({"action": "browser.press_key", "key": "Enter"})
    return steps


def _expand_reset_password(action: Dict[str, Any], goal: str, screen_state: Optional[ScreenState]) -> List[Dict[str, Any]]:
    steps: List[Dict[str, Any]] = []
    url = _get_first(action, ["url", "site", "website"])
    email = _get_first(action, ["email", "username", "user"])
    link_text = _get_first(action, ["link_text", "reset_text", "forgot_text", "text"])
    submit_text = _get_first(action, ["submit_text", "submit", "button", "cta"])

    if url:
        steps.append({"action": "open_url", "url": url})
        steps.append({"action": "wait_for_change", "timeout": 6})

    if not link_text:
        link_text = "Forgot password"
    steps.append({"action": "browser.click_text", "text": link_text})
    steps.append({"action": "wait_for_change", "timeout": 6})

    if email:
        steps.append({"action": "browser.fill_field", "field": "Email", "value": email})

    if submit_text:
        steps.append({"action": "browser.click_text", "text": submit_text})
    else:
        steps.append({"action": "browser.press_key", "key": "Enter"})
    return steps
