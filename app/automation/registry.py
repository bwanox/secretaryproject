import os
from typing import Any, Dict, List, Tuple

_TOOLS: Dict[str, Dict[str, Any]] = {
    "browser": {
        "risk": 0.55,
        "local_only": False,
        "sensitive_params": ["selector", "query", "url"],
        "actions": {
            "open_page": {"risk": 0.5},
            "search": {"risk": 0.55},
            "click_selector": {"risk": 0.5},
            "click_text": {"risk": 0.5},
            "fill_field": {"risk": 0.55},
            "press_key": {"risk": 0.5},
            "set_file_input": {"risk": 0.6},
            "extract_content": {"risk": 0.45},
            "scrape": {"risk": 0.55},
        },
    },
    "desktop": {
        "risk": 0.55,
        "local_only": True,
        "sensitive_params": ["text", "path", "application", "level"],
        "actions": {
            "type_text": {"risk": 0.6},
            "click_at": {"risk": 0.4},
            "press_hotkey": {"risk": 0.5},
            "take_screenshot": {"risk": 0.55},
            "open_file": {"risk": 0.6},
            "open_application": {"risk": 0.5},
            "close_application": {"risk": 0.55},
            "set_volume": {"risk": 0.5},
            "stop_music": {"risk": 0.45},
            "play_music": {"risk": 0.45},
            "create_reminder": {"risk": 0.45},
            "create_calendar_event": {"risk": 0.5},
            "start_timer": {"risk": 0.45},
            "get_weather": {"risk": 0.4},
            "create_note": {"risk": 0.35},
            "create_email_draft": {"risk": 0.5},
            # send_email/send_imessage are gated as unconditionally "severe" in
            # ActionDispatcher._hazard_check (always requires ask_permission_strict).
            # Risk stays below get_threshold()'s default (0.6) deliberately: the
            # separate risk+sensitive_hits policy gate auto-denies with no
            # approval path at all, which would make these actions permanently
            # unusable rather than properly gated -- the hazard-check severe path
            # is the real safety mechanism here.
            "send_email": {"risk": 0.55},
            "send_imessage": {"risk": 0.55},
        },
    },
    "open_app": {
        "risk": 0.5,
        "local_only": True,
        "sensitive_params": ["application"],
        "actions": {
            "open_application": {"risk": 0.5},
        },
    },
    "n8n": {
        "risk": 0.7,
        "local_only": False,
        "sensitive_params": ["workflow", "url"],
        "actions": {
            "run_workflow": {"risk": 0.7},
        },
    },
}

_RISK_THRESHOLD_OVERRIDE: Any = None

def get_threshold() -> float:
    try:
        if _RISK_THRESHOLD_OVERRIDE is not None:
            return float(_RISK_THRESHOLD_OVERRIDE)
        return float(os.getenv("AUTOMATION_RISK_THRESHOLD", "0.6") or "0.6")
    except Exception:
        return 0.6

def set_threshold_override(value: Any) -> None:
    global _RISK_THRESHOLD_OVERRIDE
    _RISK_THRESHOLD_OVERRIDE = value

def clear_threshold_override() -> None:
    global _RISK_THRESHOLD_OVERRIDE
    _RISK_THRESHOLD_OVERRIDE = None

def evaluate(tool: str, action: str, params: Dict[str, Any]) -> Dict[str, Any]:
    meta = _TOOLS.get(str(tool).strip(), {})
    base_risk = float(meta.get("risk", 0.4))
    local_only = bool(meta.get("local_only", False))
    actions = meta.get("actions", {})
    action_meta = actions.get(str(action).strip(), {})
    action_risk = float(action_meta.get("risk", base_risk))
    sensitive_keys: List[str] = list(meta.get("sensitive_params", []))
    hits: List[Tuple[str, Any]] = []
    for k in sensitive_keys:
        if k in params and params.get(k):
            hits.append((k, params.get(k)))
    risk = max(base_risk, action_risk)
    return {
        "risk": float(min(max(risk, 0.0), 1.0)),
        "local_only": local_only,
        "sensitive_hits": hits,
    }
