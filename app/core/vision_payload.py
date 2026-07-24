"""
Vision payload builder for multimodal (image + text) LLM requests.
"""
from __future__ import annotations

import base64
import logging
from typing import Any, Dict, List, Tuple

logger = logging.getLogger(__name__)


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
