from typing import Any, Dict, Optional
import json
import os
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
    "Rules:\n"
    "1. If the user asks to perform an action on the computer (open, close, type, click, volume, screenshot), intent is ALWAYS 'automation'.\n"
    "2. If the user asks to write, generate, or create content (essay, story, report, email draft), intent is 'reasoning' or 'analysis', NOT 'automation'.\n"
    "3. Only use 'automation' if a tool or app needs to be controlled.\n"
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

# ---------------------------------------------------------------------------
# Lightweight time / vision intent signals
# ---------------------------------------------------------------------------
_TIME_SIGNALS = (
    "what time",
    "what day",
    "what's the time",
    "what is the time",
    "current time",
    "current date",
    "today's date",
    "what date",
    "what month",
    "what year",
    "what hour",
    "what minute",
)

_VISION_SIGNALS = (
    "what's on my screen",
    "what is on my screen",
    "screenshot of",
    "look at my screen",
    "describe my screen",
    "what do you see",
    "read my screen",
    "analyze my screen",
)


# ---------------------------------------------------------------------------
# Automation signals, split by how ambiguous each one is in ordinary English.
# ---------------------------------------------------------------------------
# STRONG: automation vocabulary that rarely means anything else, so a single
# hit is enough to route. Entries with a trailing space keep that space
# deliberately -- it guards against matching inside a longer word ("open "
# must not fire on "opener").
_STRONG_AUTOMATION_SIGNALS = (
    "open ", "close ", "quit ", "exit ", "search ",
    "click", "hotkey", "screenshot", "browser", "volume", "mute", "unmute",
    "scroll", "select all", "move mouse", "sign in", "reset password",
    "fill form", "send email", "post message", "remind", "reminder",
    "calendar", "schedule", "timer", "alarm", "countdown", "weather",
    "forecast", "pdf", "turn into", "convert to", "save as", "export",
)

# WEAK: ordinary English words far more often than commands. These were
# previously matched as raw substrings, which routed plain sentences into
# desktop automation -- "depressed" and "pressure" contain "press", "display"
# contains "play", "copyrighted" contains "copy", "eventually" contains
# "event". Now they require a word-boundary match AND corroboration (a second
# signal, or non-question phrasing) before they count as automation intent.
_WEAK_AUTOMATION_SIGNALS = (
    "type", "press", "play", "stop", "copy", "paste", "drag", "drop", "event",
)

_QUESTION_OPENER_RE = re.compile(
    r"^\s*(?:how|what|why|when|where|which|who|should|shall|could|would|do|does|did|is|are|am|was|were)\b",
    re.IGNORECASE,
)

_POLITE_REQUEST_RE = re.compile(
    r"^\s*(?:(?:please|pls|plz|hey|hi|hello|yo)\s+)*(?:can|could|would|will)\s+(?:you|u)\b",
    re.IGNORECASE,
)


def _signal_hit(text: str, signal: str) -> bool:
    """
    Multi-word and trailing-space signals keep substring semantics (the space is
    itself the guard). Bare words match on a word boundary so they can never
    fire from inside a longer, unrelated word.
    """
    if " " in signal:
        return signal in text
    return re.search(rf"\b{re.escape(signal)}\b", text) is not None


def _is_time_query(p: str) -> bool:
    """Return True if prompt is a lightweight time/date query."""
    return any(sig in p for sig in _TIME_SIGNALS)


def _is_vision_query(p: str) -> bool:
    """Return True if prompt is asking about screen content."""
    return any(sig in p for sig in _VISION_SIGNALS)


def _fallback_classify(prompt: str) -> Dict[str, Any]:
    p = (prompt or "").lower()
    intent = "casual"

    # --- Time/vision signals (checked first — high confidence, low ambiguity)
    if _is_time_query(p):
        intent = "reasoning"
    elif _is_vision_query(p):
        intent = "reasoning"
    elif any(k in p for k in ("code", "generate code", "write code", "refactor", "bug")):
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
            "remind",
            "reminder",
            "calendar",
            "schedule",
            "event",
            "timer",
            "alarm",
            "countdown",
            "weather",
            "forecast",
            "pdf",
            "turn into",
            "convert to",
            "save as",
            "export",
        )
    ):
        intent = "automation"

    sensitivity = 0.0
    if any(k in p for k in ("password", "email", "phone", "address", "ssn", "credit", "iban", "account", "medical", "salary")):
        sensitivity = 0.7
    complexity = 0.0
    if any(k in p for k in ("multi-step", "multi step", "long context", "research", "complex", "architecture")):
        complexity = 0.7
    # Time/vision queries are medium complexity — prefer cloud reasoning
    if intent == "reasoning":
        complexity = max(complexity, 0.5)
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
            "remind",
            "reminder",
            "calendar",
            "schedule",
            "event",
            "timer",
            "alarm",
            "countdown",
            "weather",
            "forecast",
        )
    )
    confidence = 0.5
    if intent == "reasoning":
        confidence = 0.8  # High confidence for explicit time/vision patterns
    return {
        "intent": intent,
        "sensitivity": float(min(max(sensitivity, 0.0), 1.0)),
        "complexity": float(min(max(complexity, 0.0), 1.0)),
        "tool_required": bool(tool_required),
        "requires_long_context": bool(requires_long_context),
        "confidence": float(min(max(confidence, 0.0), 1.0)),
    }

def classify_intent(prompt: str) -> Dict[str, Any]:
    def _apply_privacy_overlay(result: Dict[str, Any]) -> Dict[str, Any]:
        if compute_privacy is not None:
            priv = compute_privacy(prompt)
            try:
                s = float(priv.get("score", 0.0) or 0.0)
            except Exception:
                s = 0.0
            result["sensitivity"] = float(min(max(max(result.get("sensitivity", 0.0), s), 0.0), 1.0))
        return result

    # Fast lexical classification first so routing does not hard-depend on Ollama availability.
    fallback = _fallback_classify(prompt)
    if float(fallback.get("confidence", 0.0)) >= 0.75:
        return _apply_privacy_overlay(fallback)

    timeout_raw = str(os.getenv("ROUTER_LLM_TIMEOUT_SEC", "3") or "3").strip()
    try:
        timeout = int(timeout_raw)
    except Exception:
        timeout = 3
    timeout = max(1, min(timeout, 10))

    router = OllamaClient(timeout=timeout)
    original_options = dict(router.generation_options)
    try:
        router.generation_options["temperature"] = 0.0
        router.generation_options["num_predict"] = 128
        router.generation_options["num_ctx"] = max(256, original_options.get("num_ctx", 2048))
        text = _run_router(router, prompt)
        parsed = _safe_parse_json(text)
        if not parsed:
            result = fallback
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
        return _apply_privacy_overlay(result)
    except Exception:
        return _apply_privacy_overlay(fallback)
    finally:
        router.generation_options = original_options

def classify_high_level_intent_lightweight(prompt: str, _file_refs: Optional[Any] = None) -> Dict[str, Any]:
    lower = (prompt or "").lower()

    # --- Fast-path: time or vision queries → reasoning route (prefer cloud)
    if _is_time_query(lower):
        return {"route": "reasoning", "confidence": 0.85, "intent": "reasoning"}
    if _is_vision_query(lower):
        return {"route": "reasoning", "confidence": 0.85, "intent": "reasoning", "vision": True}

    # --- Document analysis, system control, and web search each have a
    # real handler (_run_document_analysis/_run_system_control/
    # _run_web_search in secretary_service.py) but none of their trigger
    # phrases were ever checked here, so they were unreachable. Checked
    # before automation_signals below (which already contains overlapping
    # words like "pdf"/"volume"/"mute"/"search ") deliberately, so these
    # more specific intents take priority over the generic automation
    # fallback for prompts that actually mean this. Kept narrow (verb
    # phrases, not bare keywords like "pdf" or "volume" alone) to avoid
    # hijacking existing working automation routing for e.g. "export as
    # pdf" or "open Google Chrome".
    document_analysis_signals = (
        "@file(", "summarize this document", "summarize the document",
        "summarize this pdf", "summarize the pdf",
    )
    if any(sig in lower for sig in document_analysis_signals) or (
        ".pdf" in lower and any(v in lower for v in ("summarize", "analyze", "what does", "read this"))
    ):
        return {"route": "document_analysis", "confidence": 0.75}

    system_control_signals = (
        "mute my", "unmute my", "volume up", "volume down", "raise the volume",
        "lower the volume", "brightness", "turn on wifi", "turn off wifi",
        "turn on bluetooth", "turn off bluetooth", "airplane mode",
        "do not disturb", "lock my screen", "lock the screen",
        "restart the computer", "shut down the computer", "put my mac to sleep",
        "sleep the computer",
    )
    if any(sig in lower for sig in system_control_signals):
        return {"route": "system_control", "confidence": 0.75}

    web_search_signals = ("search for", "search the web for", "look up", "find online")
    if any(sig in lower for sig in web_search_signals):
        return {"route": "web_search", "confidence": 0.72}

    strong_hits = [sig for sig in _STRONG_AUTOMATION_SIGNALS if _signal_hit(lower, sig)]
    weak_hits = [sig for sig in _WEAK_AUTOMATION_SIGNALS if _signal_hit(lower, sig)]

    # "can you copy this?" is an instruction wearing a question mark, so polite
    # request forms are deliberately NOT treated as inquiry.
    is_polite_request = bool(_POLITE_REQUEST_RE.match(lower))
    looks_like_question = not is_polite_request and (
        bool(_QUESTION_OPENER_RE.match(lower)) or "?" in lower
    )

    # A single ambiguous word inside a genuine question is nearly always
    # conversation, not a command: "how should I decide what to drop?" is asking
    # for advice, not a drag-and-drop. Strong signals are exempt -- "can you
    # take a screenshot?" really is automation.
    if weak_hits and not strong_hits and looks_like_question and len(weak_hits) < 2:
        return {"route": "chat", "confidence": 0.6}

    if strong_hits or weak_hits:
        multi_step = bool(
            re.search(r"\b(and then|after that|afterwards|next|then)\b", lower)
            or re.search(r"\band\b.*\band\b", lower)
        )
        verb_hits = len(strong_hits) + len(weak_hits)
        if multi_step or verb_hits >= 2:
            return {"route": "task_agent", "confidence": 0.75}
        return {"route": "automation", "confidence": 0.7}
    return {"route": "chat", "confidence": 0.6}
