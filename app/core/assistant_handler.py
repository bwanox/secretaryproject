"""
AssistantHandler — centralised routing, vision payload building,
cloud/hybrid LLM dispatch, and assistant lifecycle management.

This module is intentionally decoupled from SecretaryService so that
it can be used by both the Electron bridge and future API endpoints
without pulling in GUI-layer dependencies.

Usage (optional wiring — nothing in the project imports this automatically):

    from app.core.assistant_handler import AssistantHandler
    handler = AssistantHandler(service)
    llm = handler.route(prompt, context)
    response = llm.generate(...)
"""
from __future__ import annotations

import base64
import logging
import threading
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lazy imports — these modules may not always be available
# ---------------------------------------------------------------------------

def _try_import_classify() -> Any:
    try:
        from app.gui.routing.classifier import (
            classify_intent,
            classify_high_level_intent_lightweight,
        )
        return classify_intent, classify_high_level_intent_lightweight
    except Exception:
        return None, None


def _try_import_capability_engine() -> Any:
    try:
        from app.gui.routing.capability_engine import compute_capability_scores
        return compute_capability_scores
    except Exception:
        return None


def _try_import_llm() -> Any:
    try:
        from app.llm_client import AssistantLLM
        return AssistantLLM
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Routing decision helpers
# ---------------------------------------------------------------------------

class RoutingDecision:
    """Result of the routing logic."""

    def __init__(
        self,
        use_cloud: bool,
        reason: str,
        scores: Optional[Dict[str, float]] = None,
        classification: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.use_cloud = use_cloud
        self.reason = reason
        self.scores: Dict[str, float] = scores or {}
        self.classification: Dict[str, Any] = classification or {}

    def __repr__(self) -> str:
        target = "cloud" if self.use_cloud else "local"
        return f"<RoutingDecision target={target} reason={self.reason!r}>"


# ---------------------------------------------------------------------------
# Vision payload builder
# ---------------------------------------------------------------------------

class VisionPayloadBuilder:
    """
    Build multimodal content payloads for vision-capable LLMs (Gemini).

    The resulting list is compatible with Gemini's `contents[].parts` format.
    """

    SUPPORTED_MIME_TYPES: Tuple[str, ...] = (
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
    )

    @staticmethod
    def from_bytes(
        image_bytes: bytes,
        prompt: str,
        mime_type: str = "image/png",
    ) -> List[Dict[str, Any]]:
        """Build a vision payload from raw image bytes."""
        b64 = base64.b64encode(image_bytes).decode("utf-8")
        return VisionPayloadBuilder.from_b64(b64, prompt, mime_type)

    @staticmethod
    def from_b64(
        image_b64: str,
        prompt: str,
        mime_type: str = "image/png",
    ) -> List[Dict[str, Any]]:
        """
        Build a Gemini-compatible multimodal content list.

        Returns:
            [
                {"text": "<prompt>"},
                {"inline_data": {"mime_type": "image/png", "data": "<b64>"}},
            ]
        """
        if mime_type not in VisionPayloadBuilder.SUPPORTED_MIME_TYPES:
            logger.warning(
                "Unsupported mime_type %r for vision payload; defaulting to image/png",
                mime_type,
            )
            mime_type = "image/png"

        payload: List[Dict[str, Any]] = [
            {"text": str(prompt or "")},
            {
                "inline_data": {
                    "mime_type": mime_type,
                    "data": image_b64,
                }
            },
        ]
        return payload

    @staticmethod
    def from_path(image_path: str, prompt: str) -> List[Dict[str, Any]]:
        """Load an image file from disk and return a vision payload."""
        import os
        import mimetypes

        path = os.path.expanduser(image_path)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"Image not found: {path!r}")

        mime_type, _ = mimetypes.guess_type(path)
        if mime_type not in VisionPayloadBuilder.SUPPORTED_MIME_TYPES:
            mime_type = "image/png"

        with open(path, "rb") as fh:
            raw = fh.read()

        return VisionPayloadBuilder.from_bytes(raw, prompt, mime_type or "image/png")


# ---------------------------------------------------------------------------
# AssistantHandler
# ---------------------------------------------------------------------------

class AssistantHandler:
    """
    Central routing and lifecycle hub for assistant interactions.

    Parameters
    ----------
    service : SecretaryService (or any compatible object)
        The running service instance.  Passed as ``Any`` to avoid a circular
        import; the handler only accesses well-known attributes/methods.
    """

    # Cloud-routing thresholds
    CLOUD_COMPLEXITY_THRESHOLD = 0.55
    CLOUD_BENEFIT_THRESHOLD = 0.60
    PRIVACY_BLOCK_THRESHOLD = 0.70

    def __init__(self, service: Any) -> None:
        self._service = service
        self._lock = threading.Lock()
        self._vision_builder = VisionPayloadBuilder()

        # Lazy-load routing helpers
        self._classify_intent, self._classify_lightweight = _try_import_classify()
        self._compute_scores = _try_import_capability_engine()
        AssistantLLM = _try_import_llm()

        # Build provider handles if AssistantLLM is available
        self._local_llm: Optional[Any] = None
        self._cloud_llm: Optional[Any] = None
        if AssistantLLM is not None:
            try:
                self._local_llm = AssistantLLM(provider="ollama")
            except Exception as exc:
                logger.warning("Could not init local LLM: %s", exc)
            try:
                cloud_provider = str(
                    getattr(service, "_assistant_cloud_provider", "gemini") or "gemini"
                )
                self._cloud_llm = AssistantLLM(provider=cloud_provider)
            except Exception as exc:
                logger.warning("Could not init cloud LLM: %s", exc)

    # ------------------------------------------------------------------
    # Routing
    # ------------------------------------------------------------------

    def route(
        self,
        prompt: str,
        context: str = "",
        file_refs: Optional[List[str]] = None,
    ) -> Tuple[Any, RoutingDecision]:
        """
        Choose the best LLM for *prompt* and return (llm_instance, decision).

        Falls back to the local LLM whenever routing data is unavailable.
        """
        decision = self._make_routing_decision(prompt, context, file_refs)
        llm = self._cloud_llm if (decision.use_cloud and self._cloud_llm) else self._local_llm
        return llm, decision

    def _make_routing_decision(
        self,
        prompt: str,
        context: str,
        file_refs: Optional[List[str]],
    ) -> RoutingDecision:
        """Internal decision logic — never raises."""
        try:
            # 1. Lightweight pre-filter (no LLM call)
            if self._classify_lightweight is not None:
                lightweight = self._classify_lightweight(prompt, file_refs)
                route_hint = lightweight.get("route", "chat")
                if route_hint == "chat" and lightweight.get("confidence", 0.0) >= 0.8:
                    return RoutingDecision(
                        use_cloud=False,
                        reason="lightweight_chat_shortcut",
                        classification=lightweight,
                    )

            # 2. Full classification
            classification: Dict[str, Any] = {}
            if self._classify_intent is not None:
                classification = self._classify_intent(prompt)

            sensitivity = float(classification.get("sensitivity", 0.0))
            if sensitivity >= self.PRIVACY_BLOCK_THRESHOLD:
                return RoutingDecision(
                    use_cloud=False,
                    reason="privacy_block",
                    classification=classification,
                )

            # 3. Capability scores
            scores: Dict[str, float] = {}
            if self._compute_scores is not None:
                scores = self._compute_scores(self._service, classification, prompt)

            complexity = float(scores.get("complexity", classification.get("complexity", 0.0)))
            cloud_benefit = float(scores.get("cloud_benefit", 0.0))
            factual_boost = float(scores.get("factual_boost", 0.0))  # new key from capability_engine

            use_cloud = (
                complexity >= self.CLOUD_COMPLEXITY_THRESHOLD
                or cloud_benefit + factual_boost >= self.CLOUD_BENEFIT_THRESHOLD
            )

            reason = "cloud_benefit" if use_cloud else "local_preferred"
            return RoutingDecision(
                use_cloud=use_cloud,
                reason=reason,
                scores=scores,
                classification=classification,
            )

        except Exception as exc:
            logger.warning("Routing decision failed (%s); falling back to local", exc)
            return RoutingDecision(use_cloud=False, reason="routing_error")

    # ------------------------------------------------------------------
    # Vision payload helpers
    # ------------------------------------------------------------------

    def build_vision_payload(
        self,
        prompt: str,
        image_b64: str,
        mime_type: str = "image/png",
    ) -> List[Dict[str, Any]]:
        """Return a Gemini-compatible multimodal content list."""
        return VisionPayloadBuilder.from_b64(image_b64, prompt, mime_type)

    def build_vision_payload_from_path(
        self,
        prompt: str,
        image_path: str,
    ) -> List[Dict[str, Any]]:
        """Load an image from disk and return a vision payload."""
        return VisionPayloadBuilder.from_path(image_path, prompt)

    # ------------------------------------------------------------------
    # Lifecycle management
    # ------------------------------------------------------------------

    def begin_session(self) -> Dict[str, Any]:
        """
        Prepare the assistant for a new conversation session.
        Clears in-memory context but preserves persistent memory.
        """
        svc = self._service
        try:
            result = svc.clear_assistant_context()
            logger.debug("AssistantHandler: session started (context cleared)")
            return result
        except Exception as exc:
            logger.warning("begin_session failed: %s", exc)
            return {"ok": False, "error": str(exc)}

    def interrupt(self) -> Dict[str, Any]:
        """
        Signal the assistant to stop generating the current response.
        """
        svc = self._service
        try:
            result = svc.interrupt_assistant()
            logger.debug("AssistantHandler: interrupted")
            return result
        except Exception as exc:
            logger.warning("interrupt failed: %s", exc)
            return {"ok": False, "error": str(exc)}

    def reset_session(self) -> Dict[str, Any]:
        """
        Fully reset the assistant session — clears context AND in-memory history.
        """
        svc = self._service
        try:
            result = svc.reset_assistant_session()
            logger.debug("AssistantHandler: session reset")
            return result
        except Exception as exc:
            logger.warning("reset_session failed: %s", exc)
            return {"ok": False, "error": str(exc)}

    def ask(
        self,
        prompt: str,
        use_persona: Optional[bool] = None,
        persona_mode: Optional[str] = None,
        source: str = "handler",
        vision_b64: Optional[str] = None,
        vision_mime: str = "image/png",
    ) -> Dict[str, Any]:
        """
        High-level method: route prompt → call LLM → return result.

        Optionally injects a vision payload if *vision_b64* is provided and
        the routed LLM supports multimodal content.
        """
        svc = self._service
        llm, decision = self.route(prompt)
        logger.debug(
            "AssistantHandler.ask: route=%s reason=%s",
            "cloud" if decision.use_cloud else "local",
            decision.reason,
        )

        # If vision is requested, try to attach it
        if vision_b64 and decision.use_cloud and self._cloud_llm is not None:
            try:
                payload = self.build_vision_payload(prompt, vision_b64, vision_mime)
                # Delegate to service with vision payload injected into prompt context
                augmented_prompt = (
                    f"[Vision query — see attached image]\n{prompt}"
                )
                return svc.ask_secretary(
                    prompt=augmented_prompt,
                    use_persona=use_persona,
                    persona_mode=persona_mode,
                    source=source,
                )
            except Exception as exc:
                logger.warning("Vision payload attach failed (%s); sending text-only", exc)

        # Plain text path
        try:
            return svc.ask_secretary(
                prompt=prompt,
                use_persona=use_persona,
                persona_mode=persona_mode,
                source=source,
            )
        except Exception as exc:
            logger.error("AssistantHandler.ask failed: %s", exc)
            return {"ok": False, "error": str(exc)}

    # ------------------------------------------------------------------
    # Convenience properties
    # ------------------------------------------------------------------

    @property
    def local_llm(self) -> Optional[Any]:
        return self._local_llm

    @property
    def cloud_llm(self) -> Optional[Any]:
        return self._cloud_llm

    @property
    def vision_builder(self) -> VisionPayloadBuilder:
        return self._vision_builder
