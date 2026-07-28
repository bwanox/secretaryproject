from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.llm_client import GenerationInterrupted

_CODING_REQUEST_KEYWORDS = (
    "python", "javascript", "typescript", "java ", "c++", "golang", " rust",
    "sql query", "bash script", "shell script", "regex",
    "function", "class ", "method", "algorithm", "script", "snippet",
    "write code", "generate code", "code that", "program that",
    "debug this", "fix this bug", "refactor", "implement a", "implement an",
)


def _looks_like_coding_request(prompt: str) -> bool:
    """
    Lightweight keyword heuristic (not an ML classifier, consistent with
    is_complex_task() elsewhere in this codebase) for routing plain-local
    requests to a code-specialized model instead of the general chat model.
    """
    p = (prompt or "").lower()
    if "```" in p:
        return True
    return any(k in p for k in _CODING_REQUEST_KEYWORDS)


@dataclass
class GenerationPlan:
    prepared_prompt: str
    selected_llm: Any
    cloud_system_context: Optional[str]
    cloud_history: Optional[List[Dict[str, str]]]
    placeholder_map: Dict[str, str]
    execution_info: Dict[str, str]


@dataclass
class GenerationState:
    response_text: str
    chunks: List[str]
    chunk_count: int
    interrupted: bool
    speech_buffer: str
    last_speech_at: float
    spoke_any: bool
    selected_llm: Any
    execution_info: Dict[str, str]
    prepared_prompt: str
    cloud_system_context: Optional[str]
    cloud_history: Optional[List[Dict[str, str]]]
    placeholder_map: Dict[str, str]


class AssistantGenerationFlow:
    """Handles model selection and initial streaming generation."""

    def __init__(self, host: Any) -> None:
        self._host = host

    def select_plan(
        self,
        *,
        prompt_for_llm: str,
        system_context: Optional[str],
        history: Optional[List[Dict[str, str]]],
        decision: Dict[str, Any],
        privacy_mode: str,
    ) -> GenerationPlan:
        h = self._host
        prepared_prompt = prompt_for_llm
        selected_llm = h.local_llm
        placeholder_map: Dict[str, str] = {}
        cloud_system_context = system_context
        cloud_history = history

        if decision.get("route") == "cloud" and h.cloud_llm.is_configured() and privacy_mode != "strict":
            cloud_payload = None
            try:
                cloud_payload = h._prepare_cloud_payload(prompt_for_llm, system_context, history)
            except Exception as exc:
                h._append_activity(
                    f"[routing] cloud payload preparation failed; evaluating direct cloud fallback ({exc})",
                    level="warning",
                )
            if cloud_payload:
                prepared_prompt = str(cloud_payload.get("prompt") or "").strip() or prompt_for_llm
                cloud_system_context = cloud_payload.get("system_context")
                cloud_history = cloud_payload.get("history")
                placeholder_map = dict(cloud_payload.get("replacements") or {})
                selected_llm = h.cloud_llm
            elif not h._is_sensitive_prompt(prompt_for_llm) and not h._is_privacy_risk(prompt_for_llm):
                h._append_activity(
                    "[routing] cloud payload unavailable; using direct cloud prompt for non-sensitive request",
                    level="warning",
                )
                selected_llm = h.cloud_llm
                prepared_prompt = prompt_for_llm
            else:
                selected_llm = h.local_llm
                prepared_prompt = prompt_for_llm
        else:
            selected_llm = h.local_llm
            prepared_prompt = prompt_for_llm

        if selected_llm is h.local_llm:
            selected_llm = h.coding_llm if _looks_like_coding_request(prepared_prompt) else h.chat_llm

        execution_info = h._assistant_execution_info(selected_llm=selected_llm)
        if privacy_mode == "balanced" and selected_llm is h.cloud_llm and bool(placeholder_map):
            execution_info["kind"] = "collaborative"
            execution_info["label"] = "Local + Cloud (Privacy Filter)"
            execution_info["detail"] = "Abstracted PII before cloud processing"

        return GenerationPlan(
            prepared_prompt=prepared_prompt,
            selected_llm=selected_llm,
            cloud_system_context=cloud_system_context,
            cloud_history=cloud_history,
            placeholder_map=placeholder_map,
            execution_info=execution_info,
        )

    def stream_initial(
        self,
        *,
        plan: GenerationPlan,
        prompt_for_llm: str,
        system_context: Optional[str],
        history: Optional[List[Dict[str, str]]],
        request_id: Optional[str],
        source: str,
        stream_speech: bool,
        tts_request_id: Optional[int],
        speech_buffer: str,
        last_speech_at: float,
        spoke_any: bool,
        emit_chunks: bool = True,
    ) -> GenerationState:
        h = self._host
        chunks: List[str] = []
        chunk_count = 0
        interrupted = False
        response_text = ""
        selected_llm = plan.selected_llm
        execution_info = dict(plan.execution_info)
        placeholder_map = dict(plan.placeholder_map)
        cloud_system_context = plan.cloud_system_context
        cloud_history = plan.cloud_history
        prepared_prompt = plan.prepared_prompt

        goto_post_generation = False
        if selected_llm is h.cloud_llm and h._orchestrator.is_large_task(prompt_for_llm):
            try:
                for chunk in h._orchestrator.orchestrate(
                    prompt_for_llm,
                    system_context=cloud_system_context,
                    history=cloud_history,
                    cancel_event=h._assistant_cancel_event,
                ):
                    chunk_count += 1
                    chunks.append(chunk)
                    if emit_chunks:
                        h._emit(
                            "assistant_chunk",
                            {
                                "request_id": request_id,
                                "chunk_index": chunk_count,
                                "chunk": chunk,
                                "source": "orchestrator",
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
                response_text = "".join(chunks).strip()
                goto_post_generation = True
            except GenerationInterrupted:
                interrupted = True
                goto_post_generation = True
            except Exception as exc:
                h._append_activity(f"Orchestration failed: {exc}", level="error")

        if not goto_post_generation:
            try:
                defer_streaming = (selected_llm is h.cloud_llm and bool(placeholder_map))
                for chunk in selected_llm.generate_response(
                    prepared_prompt,
                    system_context=cloud_system_context if selected_llm is h.cloud_llm else system_context,
                    history=cloud_history if selected_llm is h.cloud_llm else history,
                    cancel_event=h._assistant_cancel_event,
                ):
                    chunk_count += 1
                    if defer_streaming:
                        chunks.append(chunk)
                        if emit_chunks:
                            h._emit(
                                "cloud_reasoning_chunk",
                                {
                                    "request_id": request_id,
                                    "chunk": chunk,
                                },
                            )
                        continue
                    chunks.append(chunk)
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

        if not goto_post_generation:
            response_text = "".join(chunks).strip()
            defer_streaming = (selected_llm is h.cloud_llm and bool(placeholder_map))
            if defer_streaming and not interrupted:
                h._append_activity(
                    "[routing] cloud reasoning complete — delegating to local model for PII interpolation",
                    level="info",
                )
                interpolation_context = (
                    "You are the final step in a privacy-preserving pipeline. "
                    "The following text received from a reasoning engine contains abstract placeholders (e.g. <<NAME_1>>). "
                    "Replace them with the real data provided in the mapping and return the final text. "
                    "Do NOT alter the meaning or tone of the original text. ONLY replace the placeholders.\n\n"
                    f"MAPPING: {json.dumps(placeholder_map)}"
                )
                interpolated_chunks: List[str] = []
                for i_chunk in h.local_llm.generate_response(
                    response_text,
                    system_context=interpolation_context,
                    history=None,
                    cancel_event=h._assistant_cancel_event,
                ):
                    interpolated_chunks.append(i_chunk)
                    if emit_chunks:
                        h._emit(
                            "assistant_chunk",
                            {
                                "request_id": request_id,
                                "chunk_index": len(interpolated_chunks),
                                "chunk": i_chunk,
                                "source": "local_interpolation",
                                "execution": h._assistant_execution_info(kind="local", detail="interpolation_pass"),
                            },
                        )
                    if stream_speech and i_chunk:
                        speech_buffer = f"{speech_buffer}{i_chunk}"
                        now = time.monotonic()
                        if now - last_speech_at >= h.TTS_STREAM_MIN_SECONDS:
                            to_speak, speech_buffer = h._take_speech_chunk(speech_buffer)
                            if to_speak:
                                spoke_any = True
                                last_speech_at = now
                                h._speak_text_async(to_speak, request_id=tts_request_id)
                interpolated_text = "".join(interpolated_chunks).strip()
                if interpolated_text:
                    response_text = interpolated_text
                else:
                    response_text = h._restore_placeholders(response_text, placeholder_map)
                chunks = interpolated_chunks if interpolated_text else chunks

        return GenerationState(
            response_text=response_text,
            chunks=chunks,
            chunk_count=chunk_count,
            interrupted=interrupted,
            speech_buffer=speech_buffer,
            last_speech_at=last_speech_at,
            spoke_any=spoke_any,
            selected_llm=selected_llm,
            execution_info=execution_info,
            prepared_prompt=prepared_prompt,
            cloud_system_context=cloud_system_context,
            cloud_history=cloud_history,
            placeholder_map=placeholder_map,
        )
