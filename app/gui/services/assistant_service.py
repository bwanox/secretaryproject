from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from app.persona.modes import normalize_persona_mode


class AssistantService:
    def __init__(self, host: Any) -> None:
        self._host = host

    def get_state(self) -> Dict[str, Any]:
        h = self._host
        with h._activity_lock:
            activity_tail = h._activity[-250:]
        with h._pending_voice_lock:
            pending_count = len(h._pending_voice_prompts)
        with h._assistant_lock:
            assistant_running = h._assistant_running
        with h._assistant_history_lock:
            history_messages = len(h._assistant_history)
        ui_history = self.get_recent_assistant_history(limit=h.ASSISTANT_UI_HISTORY_WINDOW)
        onboarding_state = h.get_onboarding_profile()

        return {
            "health": h._last_health_results.copy(),
            "runtime": h.get_runtime_metrics(),
            "activity": activity_tail,
            "assistant": {
                "base_url": (
                    f"hybrid(local={h.local_llm.base_url},cloud={h.cloud_llm.base_url})"
                    if h._assistant_llm_mode == "hybrid"
                    else (h.cloud_llm.base_url if h._assistant_llm_mode == "cloud" else h.local_llm.base_url)
                ),
                "model": (
                    f"local={h.local_llm.model},cloud={h.cloud_llm.model}"
                    if h._assistant_llm_mode == "hybrid"
                    else (h.cloud_llm.model if h._assistant_llm_mode == "cloud" else h.local_llm.model)
                ),
                "provider": h._assistant_llm_mode,
                "capability_level": h._system_profile.get("capability_level"),
                "routing_debug": h._assistant_routing_debug,
                "running": assistant_running,
                "use_persona": h._assistant_use_persona,
                "persona_mode": h._assistant_persona_mode,
                "persona_modes": h._available_persona_modes(),
                "preferred_browser": h._preferred_browser,
                "preferred_browser_values": list(h.PREFERRED_BROWSER_VALUES),
                "chrome_llm_provider": h._chrome_llm_provider,
                "chrome_llm_provider_values": list(h.CHROME_LLM_PROVIDER_VALUES),
                "last_response": h._last_assistant_response,
                "history_messages": history_messages,
                "recent_history": ui_history,
                "memory_persistent": h._assistant_memory_enabled,
                "semantic_memory_enabled": h._assistant_semantic_memory_enabled,
            },
            "voice": {
                "running": h._voice_running,
                "status": h._voice_status,
                "pending_count": pending_count,
                "auto_send": h._voice_auto_send,
                "speak_reply": h._voice_speak_reply,
                "tts_backend": h._tts_backend,
                "announce_on_start": h._voice_announce_on_start,
            },
            "persona_defaults": h.default_persona_values(),
            "onboarding": onboarding_state,
        }

    def set_assistant_options(
        self,
        use_persona: Optional[bool] = None,
        routing_debug: Optional[bool] = None,
        memory_unrestricted: Optional[bool] = None,
        persona_mode: Optional[str] = None,
        preferred_browser: Optional[str] = None,
        chrome_llm_provider: Optional[str] = None,
    ) -> Dict[str, Any]:
        h = self._host
        if use_persona is not None:
            h._assistant_use_persona = bool(use_persona)
        if routing_debug is not None:
            h._assistant_routing_debug = bool(routing_debug)
            if h._assistant_settings_enabled:
                h._set_assistant_setting(
                    h.ROUTING_DEBUG_SETTING_KEY,
                    "true" if h._assistant_routing_debug else "false",
                )
        if memory_unrestricted is not None:
            h._assistant_memory_unrestricted = bool(memory_unrestricted)
            if h._assistant_settings_enabled:
                h._set_assistant_setting(
                    h.MEMORY_UNRESTRICTED_SETTING_KEY,
                    "true" if h._assistant_memory_unrestricted else "false",
                )
        if persona_mode is not None:
            h._assistant_persona_mode = normalize_persona_mode(persona_mode)
            if h._assistant_settings_enabled:
                h._set_assistant_setting(
                    h.PERSONA_MODE_SETTING_KEY,
                    h._assistant_persona_mode,
                )
        if preferred_browser is not None:
            clean_browser = str(preferred_browser or "").strip().lower()
            if clean_browser in h.PREFERRED_BROWSER_VALUES:
                h._preferred_browser = clean_browser
                if h._assistant_settings_enabled:
                    h._set_assistant_setting(
                        h.PREFERRED_BROWSER_SETTING_KEY,
                        h._preferred_browser,
                    )
        if chrome_llm_provider is not None:
            clean_provider = str(chrome_llm_provider or "").strip().lower()
            if clean_provider in h.CHROME_LLM_PROVIDER_VALUES:
                h._chrome_llm_provider = clean_provider
                if h._assistant_settings_enabled:
                    h._set_assistant_setting(
                        h.CHROME_LLM_PROVIDER_SETTING_KEY,
                        h._chrome_llm_provider,
                    )
                try:
                    from app.automation.chrome_agent_driver import set_chrome_llm_provider

                    set_chrome_llm_provider(h._chrome_llm_provider)
                except Exception:
                    pass
        return {
            "use_persona": h._assistant_use_persona,
            "routing_debug": h._assistant_routing_debug,
            "memory_unrestricted": h._assistant_memory_unrestricted,
            "persona_mode": h._assistant_persona_mode,
            "persona_modes": h._available_persona_modes(),
            "preferred_browser": h._preferred_browser,
            "chrome_llm_provider": h._chrome_llm_provider,
        }

    def get_recent_assistant_history(self, limit: int = 60) -> List[Dict[str, Any]]:
        h = self._host
        safe_limit = max(1, min(int(limit), 500))
        if not h._assistant_memory_enabled:
            return h._recent_history_from_memory(safe_limit)

        cache_rows = [
            row
            for row in h._get_memory_cache_snapshot()
            if h._history_entry_after_session_cutoff(row)
        ][-safe_limit:]
        history_rows: List[Dict[str, Any]] = []
        for row in cache_rows:
            role = str(row.get("role", "")).strip().lower()
            content = str(row.get("content", "")).strip()
            if role not in ("user", "assistant", "system") or not content:
                continue
            source = h._normalize_memory_source(row.get("source", "gui"))
            memory_kind = h._normalize_memory_kind(row.get("memory_kind", "moment"))
            if memory_kind != "moment" or source == "memory":
                continue
            created_at = row.get("created_at")
            timestamp = created_at.strftime("%H:%M:%S") if isinstance(created_at, datetime) else ""
            history_rows.append(
                {
                    "role": role,
                    "content": content,
                    "source": source,
                    "timestamp": timestamp,
                }
            )
        return history_rows

    def reset_assistant_session(self) -> Dict[str, Any]:
        h = self._host
        with h._assistant_history_lock:
            h._assistant_history = []
        h._last_assistant_response = ""
        cutoff = h._now_local()
        h._set_assistant_session_cutoff(cutoff)
        h._append_activity("Assistant session context cleared. Long-term memory preserved.")
        return {
            "cleared": True,
            "memory_preserved": True,
            "session_cutoff_at": cutoff.isoformat(),
        }

    def clear_assistant_context(self) -> Dict[str, Any]:
        session_result = self.reset_assistant_session()
        store_result = self._host.clear_assistant_memory()
        return {
            "cleared": bool(session_result.get("cleared")),
            "store_cleared": bool(store_result.get("cleared") and store_result.get("persistent")),
            "deleted_count": int(store_result.get("deleted_count", 0)),
        }

    def interrupt_assistant(self) -> Dict[str, Any]:
        h = self._host
        with h._assistant_lock:
            running = h._assistant_running
        if not running:
            return {"interrupted": False, "message": "Assistant is not running."}

        h._assistant_cancel_event.set()
        h.local_llm.cancel_active_stream()
        h.cloud_llm.cancel_active_stream()
        h._emit("assistant_interrupt_requested", {"requested": True})
        h._append_activity("Assistant interruption requested.")
        return {"interrupted": True}

    def ask_secretary(
        self,
        prompt: str,
        use_persona: Optional[bool] = None,
        persona_mode: Optional[str] = None,
        source: str = "gui",
        request_id: Optional[str] = None,
        publish_user_event: bool = True,
    ) -> Dict[str, Any]:
        h = self._host
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            raise ValueError("Prompt is required.")

        resolved_use_persona = h._assistant_use_persona if use_persona is None else bool(use_persona)
        resolved_persona_mode = h._assistant_persona_mode if persona_mode is None else normalize_persona_mode(persona_mode)
        request_source = source if source in ("gui", "voice") else "gui"

        with h._assistant_lock:
            if h._assistant_running:
                raise RuntimeError("Assistant is already generating a response.")
            h._assistant_running = True
        h._assistant_cancel_event.clear()

        h._emit(
            "assistant_status",
            {
                "running": True,
                "request_id": request_id,
                "source": request_source,
            },
        )

        try:
            orchestrator = getattr(h, "_request_orchestrator", None)
            if orchestrator is not None and hasattr(orchestrator, "process_prompt"):
                result = orchestrator.process_prompt(
                    prompt=clean_prompt,
                    use_persona=resolved_use_persona,
                    persona_mode=resolved_persona_mode,
                    source=request_source,
                    request_id=request_id,
                    publish_user_event=publish_user_event,
                )
            else:
                result = h._run_assistant_request(
                    prompt=clean_prompt,
                    use_persona=resolved_use_persona,
                    persona_mode=resolved_persona_mode,
                    source=request_source,
                    request_id=request_id,
                    publish_user_event=publish_user_event,
                )
            prompt_used = result.get("prompt_used") or clean_prompt
            h._append_assistant_history(
                prompt_used,
                result.get("response", ""),
                source=request_source,
                system_note=result.get("attachment_history_note"),
            )
            if result.get("interrupted"):
                h._append_activity("Assistant generation interrupted.")
            else:
                h._append_activity("Assistant generated a response.", level="success")
            return result
        except Exception as exc:
            h._append_activity(f"Assistant request failed: {exc}", level="error")
            h._emit(
                "assistant_error",
                {
                    "request_id": request_id,
                    "source": request_source,
                    "error": str(exc),
                },
            )
            raise
        finally:
            with h._assistant_lock:
                h._assistant_running = False
            h._assistant_cancel_event.clear()
            h._emit(
                "assistant_status",
                {
                    "running": False,
                    "request_id": request_id,
                    "source": request_source,
                },
            )
            h._drain_pending_voice_prompts()
