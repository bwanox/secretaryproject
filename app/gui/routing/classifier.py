from typing import Any, Dict, List, Optional
import json
import re
from app.llm_client import OllamaClient
try:
    from app.privacy.sensitivity import compute_privacy
except Exception:
    compute_privacy = None  # type: ignore

ROUTER_SYSTEM_CONTEXT = (
    "You are a routing classifier. Return a strict JSON object with keys: "
    'intent, sensitivity, complexity, tool_required, requires_long_context, confidence. '
    "Valid intents: reasoning, memory_query, automation, casual, coding, analysis. "
    "Prioritize intent over exact words (e.g., 'I need to shut down Chrome', 'please open safari', 'volume up' are all automation). "
    "If the user asks to perform an action on the computer (open, close, type, click, volume), intent is ALWAYS automation. "
    "All numbers must be between 0 and 1. Return only JSON."
)

def _run_router(ollama: OllamaClient, prompt: str) -> str:
    chunks = []
    for chunk in ollama.generate_response(prompt, system_context=ROUTER_SYSTEM_CONTEXT, history=None, cancel_event=None, format="json"):
        chunks.append(chunk)
        combined = ''.join(chunks)
        if len(combined) >= 600:
            break
        if combined.lstrip().startswith("{") and combined.rstrip().endswith("}"):
            break
    return ''.join(chunks).strip()

def _safe_parse_json(text: str) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(text)
    except Exception:
        pass

    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        return None
    snippet = match.group(0)
    try:
        return json.loads(snippet)
    except Exception:
        return None

def _fallback_classify(prompt: str) -> Dict[str, Any]:
    p = (prompt or "").lower()
    intent = "casual"
    if any(k in p for k in ("code", "generate code", "write code", "refactor", "bug")):
        intent = "coding"
    elif any(k in p for k in ("analyze", "compare", "research", "design", "architecture", "plan")):
        intent = "analysis"
    elif any(k in p for k in ("memory", "who am i", "profile", "notes", "log", "remember")):
        intent = "memory_query"
    elif any(
        k in p
        for k in (
            "open app",
            "open ",
            "search ",
            "click",
            "type",
            "hotkey",
            "screenshot",
            "automation",
            "close ",
            "exit ",
            "quit ",
            "volume",
            "mute",
            "unmute",
        )
    ):
        intent = "automation"
    sensitivity = 0.0
    if any(k in p for k in ("password", "email", "phone", "address", "ssn", "credit", "iban", "account", "medical", "salary")):
        sensitivity = 0.7
    complexity = 0.0
    if any(k in p for k in ("multi-step", "multi step", "long context", "research", "complex", "architecture")):
        complexity = 0.7
    requires_long_context = any(k in p for k in ("long context", "long-context", "big file", "project", "many files"))
    tool_required = any(
        k in p
        for k in (
            "open app",
            "open ",
            "browser",
            "click",
            "type",
            "hotkey",
            "screenshot",
            "close ",
            "exit ",
            "quit ",
            "volume",
            "mute",
            "unmute",
        )
    )
    confidence = 0.5
    return {
        "intent": intent,
        "sensitivity": float(min(max(sensitivity, 0.0), 1.0)),
        "complexity": float(min(max(complexity, 0.0), 1.0)),
        "tool_required": bool(tool_required),
        "requires_long_context": bool(requires_long_context),
        "confidence": float(min(max(confidence, 0.0), 1.0)),
    }

def classify_intent(prompt: str) -> Dict[str, Any]:
    router = OllamaClient(timeout=30)
    original_options = dict(router.generation_options)
    try:
        router.generation_options["temperature"] = 0.0
        router.generation_options["num_predict"] = 128
        router.generation_options["num_ctx"] = max(256, original_options.get("num_ctx", 2048))
        text = _run_router(router, prompt)
        parsed = _safe_parse_json(text)
        if not parsed:
            result = _fallback_classify(prompt)
        else:
            intent = str(parsed.get("intent", "casual")) or "casual"
            sensitivity = float(parsed.get("sensitivity", 0.0))
            complexity = float(parsed.get("complexity", 0.0))
            tool_required = bool(parsed.get("tool_required", False))
            requires_long_context = bool(parsed.get("requires_long_context", False))
            confidence = float(parsed.get("confidence", 0.5))
            result = {
                "intent": intent,
                "sensitivity": float(min(max(sensitivity, 0.0), 1.0)),
                "complexity": float(min(max(complexity, 0.0), 1.0)),
                "tool_required": bool(tool_required),
                "requires_long_context": bool(requires_long_context),
                "confidence": float(min(max(confidence, 0.0), 1.0)),
            }
        if compute_privacy is not None:
            priv = compute_privacy(prompt)
            try:
                s = float(priv.get("score", 0.0) or 0.0)
            except Exception:
                s = 0.0
            result["sensitivity"] = float(min(max(max(result.get("sensitivity", 0.0), s), 0.0), 1.0))
        return result
    except Exception:
        return _fallback_classify(prompt)
    finally:
        router.generation_options = original_options


def classify_high_level_intent_lightweight(prompt: str, file_refs: Optional[List[str]] = None) -> Dict[str, Any]:
    text = (prompt or "").strip()
    lower = text.lower()
    refs = file_refs or []
    has_pdf_ref = any(str(p or "").strip().lower().endswith(".pdf") for p in refs) or ".pdf" in lower
    wants_doc_summary = any(k in lower for k in ("summarize", "summarise", "summary", "tl;dr", "tldr", "extract"))
    if has_pdf_ref and wants_doc_summary:
        return {"route": "document_analysis", "confidence": 0.9}
    if wants_doc_summary and "pdf" in lower:
        return {"route": "document_analysis", "confidence": 0.75}

    if re.search(r"\b(search the web|web search|google|look up|find online)\b", lower):
        return {"route": "web_search", "confidence": 0.75}
    if re.search(r"\bsearch\s+for\b", lower) and not re.search(r"\bopen\s+\w+", lower):
        return {"route": "web_search", "confidence": 0.7}

    if re.search(
        r"\b(volume|mute|unmute|brightness|wifi|wi-fi|bluetooth|screenshot|screen shot|take a screenshot|lock screen|sleep|airplane mode)\b",
        lower,
    ):
        return {"route": "system_control", "confidence": 0.7}

    automation_signals = (
        "open ",
        "launch ",
        "start ",
        "close ",
        "quit ",
        "click",
        "type ",
        "press ",
        "scroll",
        "play ",
        "stop ",
        "upload ",
        "log in",
        "login",
        "sign in",
        "reset password",
        "fill form",
        "send email",
        "post message",
    )
    if any(sig in lower for sig in automation_signals):
        multi_step = bool(
            re.search(r"\b(and then|after that|afterwards|next|then)\b", lower)
            or re.search(r"\band\b.*\band\b", lower)
        )
        verb_hits = sum(1 for sig in automation_signals if sig in lower)
        if multi_step or verb_hits >= 2:
            return {"route": "task_agent", "confidence": 0.75}
        return {"route": "automation", "confidence": 0.7}

    return {"route": "chat", "confidence": 0.6}
