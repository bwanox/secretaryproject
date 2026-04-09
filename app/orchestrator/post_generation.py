from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.llm_client import GenerationInterrupted


@dataclass
class PostGenerationState:
    response_text: str
    interrupted: bool
    selected_llm: Any
    execution_info: Dict[str, str]
    placeholder_map: Dict[str, str]
    chunk_count: int
    speech_buffer: str
    last_speech_at: float
    spoke_any: bool


class AssistantPostGenerationFlow:
    """Handles post-generation refinement and continuation logic."""

    def __init__(self, host: Any) -> None:
        self._host = host

    def run(
        self,
        *,
        prompt_for_llm: str,
        response_text: str,
        interrupted: bool,
        selected_llm: Any,
        execution_info: Dict[str, str],
        placeholder_map: Dict[str, str],
        chunk_count: int,
        speech_buffer: str,
        last_speech_at: float,
        spoke_any: bool,
        memory_context: Optional[str],
        privacy_mode: str,
        system_context: Optional[str],
        history: Optional[List[Dict[str, str]]],
        cloud_history: Optional[List[Dict[str, str]]],
        cloud_system_context: Optional[str],
        prepared_prompt: str,
        source: str,
        request_id: Optional[str],
        stream_speech: bool,
        tts_request_id: Optional[int],
        allow_second_pass: bool = True,
        max_auto_continue: Optional[int] = None,
        emit_chunks: bool = True,
    ) -> PostGenerationState:
        h = self._host

        if not interrupted and not response_text:
            raise RuntimeError(
                "LLM returned an empty response. "
                f"Verify LLM service/model (provider={selected_llm.base_url}, model={selected_llm.model})."
            )

        if (
            not interrupted
            and memory_context
            and h._is_identity_memory_query(prompt_for_llm)
            and h._response_denies_memory(response_text)
        ):
            memory_lines = h._extract_memory_lines_from_context(memory_context)
            rewritten = h._compose_memory_recall_reply(memory_lines)
            if rewritten:
                response_text = rewritten
                h._append_activity(
                    "Assistant reply rewritten to use long-term memory for identity query.",
                    level="warning",
                )

        if (
            allow_second_pass
            and
            h._assistant_llm_mode == "hybrid"
            and h._assistant_privacy_mode == "balanced"
            and selected_llm is h.local_llm
            and h.cloud_llm.is_configured()
        ):
            confidence = h._estimate_local_confidence(prompt_for_llm, response_text)
            if confidence is not None and confidence < 0.65:
                cloud_payload = h._prepare_cloud_payload(prompt_for_llm, system_context, history)
                if cloud_payload:
                    placeholder_map = dict(cloud_payload.get("replacements") or {})
                    cloud_chunks: List[str] = []
                    for chunk in h.cloud_llm.generate_response(
                        str(cloud_payload.get("prompt") or ""),
                        system_context=cloud_payload.get("system_context"),
                        history=cloud_payload.get("history"),
                        cancel_event=h._assistant_cancel_event,
                    ):
                        cloud_chunks.append(chunk)
                    cloud_response = "".join(cloud_chunks).strip()
                    if cloud_response:
                        if placeholder_map:
                            for entity, code in placeholder_map.items():
                                cloud_response = cloud_response.replace(code, entity)
                        response_text = cloud_response
                        selected_llm = h.cloud_llm
                        execution_info = h._assistant_execution_info(selected_llm=selected_llm)
                        if privacy_mode == "balanced" and selected_llm is h.cloud_llm and bool(placeholder_map):
                            execution_info["kind"] = "collaborative"
                            execution_info["label"] = "Local + Cloud (Privacy Filter)"
                            execution_info["detail"] = "Abstracted PII before cloud processing"

        auto_continue_max = h._assistant_auto_continue_max
        if max_auto_continue is not None:
            auto_continue_max = max(0, int(max_auto_continue))

        if auto_continue_max > 0 and h._should_auto_continue_response(response_text, interrupted, selected_llm):
            attempts = 0
            while attempts < auto_continue_max:
                if not h._should_auto_continue_response(response_text, interrupted, selected_llm):
                    break
                attempts += 1
                h._append_activity(
                    "Assistant reply may be truncated; requesting continuation.",
                    level="info",
                )
                if selected_llm is h.cloud_llm:
                    continuation_history = list(cloud_history or [])
                    continuation_history.append({"role": "user", "content": prepared_prompt})
                    redacted_response = (
                        h._apply_placeholders(response_text, placeholder_map)
                        if placeholder_map
                        else response_text
                    )
                    continuation_history.append({"role": "assistant", "content": redacted_response})
                else:
                    continuation_history = list(history or [])
                    continuation_history.append({"role": "user", "content": prompt_for_llm})
                    continuation_history.append({"role": "assistant", "content": response_text})
                prev_text = response_text
                seed = prev_text[-420:] if len(prev_text) > 420 else prev_text
                continuation_prompt = (
                    "Your previous response was truncated. "
                    "Pick up exactly where you left off, starting with the next word after the text below. "
                    "Do not repeat the seed text or start over with a new greeting.\n\n"
                    f"PREVIOUS TEXT ENDED WITH: \"{seed}\""
                )
                continuation_chunks: List[str] = []
                try:
                    for chunk in selected_llm.generate_response(
                        continuation_prompt,
                        system_context=cloud_system_context if selected_llm is h.cloud_llm else system_context,
                        history=continuation_history,
                        cancel_event=h._assistant_cancel_event,
                    ):
                        chunk_count += 1
                        if selected_llm is h.cloud_llm and placeholder_map:
                            chunk = h._restore_placeholders(chunk, placeholder_map)
                        continuation_chunks.append(chunk)
                        if emit_chunks:
                            h._emit(
                                "assistant_chunk",
                                {
                                    "request_id": request_id,
                                    "chunk_index": chunk_count,
                                    "chunk": chunk,
                                    "source": source,
                                    "execution": execution_info,
                                },
                            )
                        if stream_speech and chunk:
                            speech_buffer = f"{speech_buffer}{chunk}"
                            now = time.monotonic()
                            if now - last_speech_at >= h.TTS_STREAM_MIN_SECONDS:
                                to_speak, speech_buffer = h._take_speech_chunk(speech_buffer)
                                if to_speak:
                                    spoke_any = True
                                    last_speech_at = now
                                    h._speak_text_async(to_speak, request_id=tts_request_id)
                except GenerationInterrupted:
                    interrupted = True
                    break
                continuation_text = "".join(continuation_chunks).strip()
                response_text = h._merge_continuation(prev_text, continuation_text)
                if len(response_text) <= len(prev_text):
                    break
                response_text = h._collapse_repeated_prefix(response_text)

        return PostGenerationState(
            response_text=response_text,
            interrupted=interrupted,
            selected_llm=selected_llm,
            execution_info=execution_info,
            placeholder_map=placeholder_map,
            chunk_count=chunk_count,
            speech_buffer=speech_buffer,
            last_speech_at=last_speech_at,
            spoke_any=spoke_any,
        )
