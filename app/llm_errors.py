"""Shared helpers for LLM-client error classification.

Centralized so the brain's cloud tier and the OpenRouterClient's
free-model rotation can't drift apart on "what counts as transient".
A future intentional divergence is fine; an accidental one is not.
"""
from __future__ import annotations

import re


# Substrings (lowercased) that mean "this is a transient provider error
# -- try again or try a different model". We deliberately do NOT include
# "5\d\d" as a literal substring because that would also match e.g. a
# request-id containing "5290" in some upstream errors; we use a regex
# for the 5xx status codes specifically.
_TRANSIENT_SUBSTRINGS = (
    "429",
    "rate limit",
    "timeout",
    "timed out",
    "service unavailable",
    "too many requests",
    "connection reset",
    "connection aborted",
)
_TRANSIENT_5XX_RE = re.compile(r"\b5\d\d\b")
_TRANSIENT_4XX_RATE_LIMIT_RE = re.compile(r"\b429\b")


def is_transient_error(exc: BaseException) -> bool:
    """Return True if the exception looks like a transient provider error.

    Used by both SecretaryBrain (to decide whether to escalate to the
    fallback tier) and OpenRouterClient (to decide whether to rotate
    to the next model in OPENROUTER_MODELS). Keeping one
    implementation prevents the two callers from drifting on what
    counts as transient.
    """
    text = str(exc).lower()
    if any(marker in text for marker in _TRANSIENT_SUBSTRINGS):
        return True
    if _TRANSIENT_5XX_RE.search(text):
        return True
    if _TRANSIENT_4XX_RATE_LIMIT_RE.search(text):
        return True
    return False


def redact_api_key_in_message(message: str) -> str:
    """Redact known API key env-var values from an error message.

    Used by both the brain's _safe_error and the OpenRouterClient's
    error-wrapping so that an error message containing a key never
    reaches user-facing output or telemetry.
    """
    import os
    out = str(message or "")
    for key_name in ("GEMINI_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY"):
        secret = (os.getenv(key_name) or "").strip()
        if secret and secret in out:
            out = out.replace(secret, "[REDACTED]")
    # Belt-and-braces: any ?key=... or api_key=... URL param gets
    # redacted regardless of whether we recognize the env var.
    out = re.sub(r"([?&](?:key|api_key)=)[^&\s]+", r"\1[REDACTED]", out, flags=re.IGNORECASE)
    return out
