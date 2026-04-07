from __future__ import annotations

from typing import Any, Dict, Iterable, Optional

from app.gui.routing.classifier import classify_high_level_intent_lightweight, classify_intent


class IntentDetector:
    """Compatibility wrapper around the active routing classifier functions."""

    def detect(self, prompt: str) -> Dict[str, Any]:
        return classify_intent(prompt or "")

    def detect_intent(self, prompt: str) -> Dict[str, Any]:
        return self.detect(prompt)

    def classify(self, prompt: str) -> Dict[str, Any]:
        return self.detect(prompt)

    def detect_high_level(
        self,
        prompt: str,
        file_refs: Optional[Iterable[str]] = None,
    ) -> Dict[str, Any]:
        return classify_high_level_intent_lightweight(prompt or "", file_refs)

    def detect_high_level_intent(
        self,
        prompt: str,
        file_refs: Optional[Iterable[str]] = None,
    ) -> Dict[str, Any]:
        return self.detect_high_level(prompt, file_refs)


def detect_intent(prompt: str) -> Dict[str, Any]:
    """Functional alias for compatibility with legacy call sites."""
    return classify_intent(prompt or "")


def detect_high_level_intent(
    prompt: str,
    file_refs: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Functional alias for compatibility with legacy call sites."""
    return classify_high_level_intent_lightweight(prompt or "", file_refs)
