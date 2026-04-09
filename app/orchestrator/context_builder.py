from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.persona.modes import normalize_persona_mode


@dataclass
class AssistantRequestContext:
    prompt_for_llm: str
    file_refs: List[str] = field(default_factory=list)
    resolved_persona_mode: str = "default"
    context_parts: List[str] = field(default_factory=list)
    history: List[Dict[str, str]] = field(default_factory=list)
    has_attachment_context: bool = False
    attachment_history_note: Optional[str] = None
    base_system_context: Optional[str] = None
    time_context: Optional[str] = None
    mode_overlay: Optional[str] = None
    onboarding_context: Optional[str] = None
    attachment_instruction: Optional[str] = None
    attachment_followup_instruction: Optional[str] = None
    file_context: Optional[str] = None


class AssistantContextBuilder:
    """Builds initial request context for assistant generation."""

    def __init__(self, host: Any) -> None:
        self._host = host

    def build(
        self,
        *,
        prompt: str,
        use_persona: bool,
        persona_mode: str,
    ) -> AssistantRequestContext:
        h = self._host
        cleaned_prompt, file_refs = h._extract_file_references(prompt)
        prompt_for_llm = cleaned_prompt or (prompt or "")
        resolved_persona_mode = normalize_persona_mode(persona_mode)

        base_system_context: Optional[str] = None
        if use_persona:
            manager = h._get_persona_manager()
            base_system_context = h._compose_mode_aware_persona_instruction(
                manager=manager,
                mode_id=resolved_persona_mode,
            )

        context_parts: List[str] = []
        time_context = h._current_time_context()
        attachment_followup_instruction: Optional[str] = None
        if base_system_context:
            context_parts.append(base_system_context)
        if time_context:
            context_parts.append(time_context)

        mode_overlay = h._compose_persona_mode_overlay(resolved_persona_mode)
        if mode_overlay:
            context_parts.append(mode_overlay)

        onboarding_context = h._build_onboarding_profile_context()
        if onboarding_context:
            context_parts.append(onboarding_context)

        history = h._get_assistant_history_snapshot()
        has_attachment_history = h._history_has_attachment_context(history)
        file_context = h._build_file_context(file_refs)
        attachment_history_note = h._build_attachment_history_note(file_refs, file_context)
        has_attachment_context = bool(file_context) or has_attachment_history
        attachment_instruction = h._build_attachment_instruction(file_refs, file_context)
        if attachment_instruction:
            context_parts.append(attachment_instruction)
        elif has_attachment_history:
            attachment_followup_instruction = (
                "[Attached File Follow-up]\n"
                "The conversation already includes attached file context from an earlier turn. "
                "When the user refers to the file or 'the situation they gave you', use that attached-file context "
                "in the conversation history as the primary reference. "
                "Do not drift to unrelated memory."
            )
            context_parts.append(attachment_followup_instruction)
        if file_context:
            context_parts.append(file_context)

        return AssistantRequestContext(
            prompt_for_llm=prompt_for_llm,
            file_refs=file_refs,
            resolved_persona_mode=resolved_persona_mode,
            context_parts=context_parts,
            history=history,
            has_attachment_context=has_attachment_context,
            attachment_history_note=attachment_history_note,
            base_system_context=base_system_context,
            time_context=time_context,
            mode_overlay=mode_overlay or None,
            onboarding_context=onboarding_context or None,
            attachment_instruction=attachment_instruction,
            attachment_followup_instruction=attachment_followup_instruction,
            file_context=file_context,
        )
