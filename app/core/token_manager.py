"""
Token management utility for accurate context budgeting.
Provides token counting for OpenAI models (via tiktoken) and an approximate
fallback for local/Ollama models if a fast tokenizer isn't available.
"""
from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any

try:
    import tiktoken
    TIKTOKEN_AVAILABLE = True
except ImportError:
    TIKTOKEN_AVAILABLE = False


logger = logging.getLogger(__name__)


@lru_cache(maxsize=4)
def _get_encoding(model: str = "gpt-4o") -> Any:
    """Get the tiktoken encoding for a specific model."""
    if not TIKTOKEN_AVAILABLE:
        return None
    try:
        return tiktoken.encoding_for_model(model)
    except KeyError:
        logger.warning(f"Warning: model {model} not found by tiktoken. Using cl100k_base encoding.")
        return tiktoken.get_encoding("cl100k_base")
    except Exception as e:
        logger.error(f"Error initializing tiktoken for {model}: {e}")
        return None


def count_tokens(text: str, provider: str = "openai", model: str = "gpt-4o") -> int:
    """
    Count the number of tokens in the text for the specified provider/model.
    
    If tiktoken is available and the provider is openai/gemini (or if we want a precise
    standard fallback), it uses tiktoken.
    For local Ollama models, or if tiktoken is missing, it falls back to a fast approximation:
    (chars / 4).
    """
    if not text:
        return 0

    # For OpenAI/Cloud, use tiktoken if we have it
    if provider in ("openai", "gemini", "cloud") and TIKTOKEN_AVAILABLE:
        enc = _get_encoding(model)
        if enc:
            try:
                return len(enc.encode(text, disallowed_special=()))
            except Exception as e:
                logger.error(f"Token counting error: {e}")
    
    # Fast fallback / Ollama approx: average English word is 4-5 chars, typical token is ~4 chars
    return len(text) // 4 + 1
