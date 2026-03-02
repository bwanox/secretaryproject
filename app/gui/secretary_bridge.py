from __future__ import annotations

import json
import sys
import threading
import traceback
from typing import Any, Callable, Dict

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

from app.gui.secretary_service import SecretaryService


class SecretaryBridge:
    def __init__(self) -> None:
        self._write_lock = threading.Lock()
        self._stop_event = threading.Event()
        self.service = SecretaryService(event_emitter=self._emit_event)
        self.handlers: Dict[str, Callable[[Dict[str, Any]], Any]] = {
            "get_state": self._handle_get_state,
            "set_assistant_options": self._handle_set_assistant_options,
            "assistant_interrupt": self._handle_assistant_interrupt,
            "assistant_reset_session": self._handle_assistant_reset_session,
            "assistant_clear_context": self._handle_assistant_clear_context,
            "assistant_clear_memory": self._handle_assistant_clear_memory,
            "assistant_memory_list": self._handle_assistant_memory_list,
            "assistant_memory_delete": self._handle_assistant_memory_delete,
            "assistant_memory_clear": self._handle_assistant_memory_clear,
            "assistant_memory_capture": self._handle_assistant_memory_capture,
            "assistant_memory_session_start": self._handle_assistant_memory_session_start,
            "assistant_memory_session_continue": self._handle_assistant_memory_session_continue,
            "assistant_memory_session_end": self._handle_assistant_memory_session_end,
            "assistant_list_project_entries": self._handle_assistant_list_project_entries,
            "onboarding_get_profile": self._handle_onboarding_get_profile,
            "onboarding_save_profile": self._handle_onboarding_save_profile,
            "run_health_check": self._handle_health_check,
            "start_event_bus": self._handle_start_event_bus,
            "stop_event_bus": self._handle_stop_event_bus,
            "get_runtime_metrics": self._handle_runtime_metrics,
            "publish_event": self._handle_publish_event,
            "ask_secretary": self._handle_ask_secretary,
            "automation_open_app": self._handle_automation_open_app,
            "automation_open_page": self._handle_automation_open_page,
            "automation_search": self._handle_automation_search,
            "automation_generate": self._handle_automation_generate,
            "automation_run_prompt": self._handle_automation_run_prompt,
            "automation_run": self._handle_automation_run,
            "set_automation_policy": self._handle_set_automation_policy,
            "voice_start": self._handle_voice_start,
            "voice_stop": self._handle_voice_stop,
            "voice_list_devices": self._handle_voice_list_devices,
            "set_voice_options": self._handle_set_voice_options,
            "persona_load": self._handle_persona_load,
            "persona_save": self._handle_persona_save,
            "persona_preview": self._handle_persona_preview,
            "persona_defaults": self._handle_persona_defaults,
            "logs_refresh": self._handle_logs_refresh,
            "shutdown": self._handle_shutdown,
        }

    # ------------------------------------------------------------------
    # I/O helpers
    # ------------------------------------------------------------------
    def _write_json(self, payload: Dict[str, Any]) -> None:
        encoded = json.dumps(payload, ensure_ascii=True, default=str)
        with self._write_lock:
            sys.stdout.write(encoded + "\n")
            sys.stdout.flush()

    def _emit_event(self, event_name: str, data: Dict[str, Any]) -> None:
        self._write_json({"type": "event", "event": event_name, "data": data})

    def _write_response(self, request_id: str, ok: bool, result: Any = None, error: str = "") -> None:
        payload: Dict[str, Any] = {
            "type": "response",
            "id": request_id,
            "ok": ok,
        }
        if ok:
            payload["result"] = result
        else:
            payload["error"] = error
        self._write_json(payload)

    # ------------------------------------------------------------------
    # Request dispatch
    # ------------------------------------------------------------------
    def _handle_request(self, request: Dict[str, Any]) -> None:
        request_id = str(request.get("id", ""))
        method = str(request.get("method", "")).strip()
        params = request.get("params") or {}
        if not isinstance(params, dict):
            self._write_response(request_id, ok=False, error="params must be a JSON object")
            return

        handler = self.handlers.get(method)
        if handler is None:
            self._write_response(request_id, ok=False, error=f"Unknown method: {method}")
            return

        try:
            result = handler(params)
        except Exception as exc:
            print(f"[SecretaryBridge] method={method} failed: {exc}", file=sys.stderr, flush=True)
            print(traceback.format_exc(), file=sys.stderr, flush=True)
            self._write_response(request_id, ok=False, error=str(exc))
            return

        self._write_response(request_id, ok=True, result=result)

    # ------------------------------------------------------------------
    # Handlers
    # ------------------------------------------------------------------
    def _handle_get_state(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.get_state()

    def _handle_set_assistant_options(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.set_assistant_options(
            use_persona=params.get("use_persona"),
            routing_debug=params.get("routing_debug"),
            persona_mode=params.get("persona_mode"),
        )

    def _handle_assistant_interrupt(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.interrupt_assistant()

    def _handle_assistant_reset_session(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.reset_assistant_session()

    def _handle_assistant_clear_context(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.clear_assistant_context()

    def _handle_assistant_clear_memory(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.clear_assistant_memory()

    def _handle_assistant_memory_list(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.list_assistant_memory(
            limit=params.get("limit", 200),
            search=str(params.get("search", "")),
            role=params.get("role"),
            source=params.get("source"),
            memory_kind=params.get("memory_kind"),
            category=params.get("category"),
        )

    def _handle_assistant_memory_delete(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.delete_assistant_memory_entry(memory_id=params.get("memory_id"))

    def _handle_assistant_memory_clear(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.clear_assistant_memory()

    def _handle_assistant_memory_capture(self, params: Dict[str, Any]) -> Dict[str, Any]:
        prompt = str(params.get("prompt", "")).strip()
        persona_role = str(params.get("persona_role", "")).strip()
        if not prompt:
            raise ValueError("prompt is required")
        return self.service.capture_memory_from_chat(prompt=prompt, persona_role=persona_role or None)

    def _handle_assistant_memory_session_start(self, params: Dict[str, Any]) -> Dict[str, Any]:
        persona_role = str(params.get("persona_role", "")).strip()
        return self.service.start_memory_session(persona_role=persona_role or None)

    def _handle_assistant_memory_session_continue(self, params: Dict[str, Any]) -> Dict[str, Any]:
        session_id = str(params.get("session_id", "")).strip()
        answer = str(params.get("answer", "")).strip()
        current_question = int(params.get("current_question", 0))
        persona_role = str(params.get("persona_role", "")).strip()
        
        if not session_id:
            raise ValueError("session_id is required")
        if not answer:
            raise ValueError("answer is required")
        if not persona_role:
            raise ValueError("persona_role is required")
        
        return self.service.continue_memory_session(
            session_id=session_id,
            answer=answer,
            current_question=current_question,
            persona_role=persona_role
        )

    def _handle_assistant_memory_session_end(self, params: Dict[str, Any]) -> Dict[str, Any]:
        session_id = str(params.get("session_id", "")).strip()
        if not session_id:
            raise ValueError("session_id is required")
        return self.service.end_memory_session(session_id=session_id)

    def _handle_assistant_list_project_entries(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.list_project_entries(
            path=str(params.get("path", "")),
            kind=str(params.get("kind", "all")),
        )

    def _handle_onboarding_get_profile(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.get_onboarding_profile()

    def _handle_onboarding_save_profile(self, params: Dict[str, Any]) -> Dict[str, Any]:
        profile = params.get("profile", {})
        if not isinstance(profile, dict):
            raise ValueError("profile must be a JSON object")
        return self.service.save_onboarding_profile(profile=profile)

    def _handle_health_check(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.run_health_check()

    def _handle_start_event_bus(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.start_event_bus()

    def _handle_stop_event_bus(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.stop_event_bus()

    def _handle_runtime_metrics(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.get_runtime_metrics()

    def _handle_publish_event(self, params: Dict[str, Any]) -> Dict[str, Any]:
        event_type = str(params.get("event_type", "")).strip()
        payload = params.get("payload", {})
        if not isinstance(payload, dict):
            raise ValueError("payload must be a JSON object")
        return self.service.publish_event(event_type=event_type, payload=payload)

    def _handle_ask_secretary(self, params: Dict[str, Any]) -> Dict[str, Any]:
        prompt = str(params.get("prompt", ""))
        use_persona = params.get("use_persona")
        persona_mode = params.get("persona_mode")
        source = str(params.get("source", "gui"))
        request_id = params.get("request_id")
        if request_id is not None:
            request_id = str(request_id)
        return self.service.ask_secretary(
            prompt=prompt,
            use_persona=use_persona,
            persona_mode=persona_mode,
            source=source,
            request_id=request_id,
            publish_user_event=bool(params.get("publish_user_event", True)),
        )

    def _handle_automation_open_app(self, params: Dict[str, Any]) -> Dict[str, Any]:
        application = str(params.get("application", "")).strip()
        if not application:
            raise ValueError("application is required")
        command = {"tool": "open_app", "arguments": {"application": application}}
        return self.service.run_automation(action_name="Open application", command=command)

    def _handle_automation_open_page(self, params: Dict[str, Any]) -> Dict[str, Any]:
        url = str(params.get("url", "")).strip()
        if not url:
            raise ValueError("url is required")
        command = {"tool": "browser", "action": "open_page", "params": {"url": url}}
        return self.service.run_automation(action_name="Open page", command=command)

    def _handle_automation_search(self, params: Dict[str, Any]) -> Dict[str, Any]:
        query = str(params.get("query", "")).strip()
        if not query:
            raise ValueError("query is required")
        command = {"tool": "browser", "action": "search", "params": {"query": query}}
        return self.service.run_automation(action_name="Search web", command=command)

    def _handle_automation_run(self, params: Dict[str, Any]) -> Dict[str, Any]:
        action_name = str(params.get("action_name", "Automation action")).strip() or "Automation action"
        command = params.get("command")
        if not isinstance(command, dict):
            raise ValueError("command must be a JSON object")
        return self.service.run_automation(action_name=action_name, command=command)

    def _handle_set_automation_policy(self, params: Dict[str, Any]) -> Dict[str, Any]:
        approval_mode = params.get("approval_mode")
        risk_threshold = params.get("risk_threshold")
        return self.service.set_automation_policy(approval_mode=approval_mode, risk_threshold=risk_threshold)

    def _handle_automation_generate(self, params: Dict[str, Any]) -> Dict[str, Any]:
        prompt = str(params.get("prompt", "")).strip()
        if not prompt:
            raise ValueError("prompt is required")
        return self.service.generate_automation_command(prompt=prompt)

    def _handle_automation_run_prompt(self, params: Dict[str, Any]) -> Dict[str, Any]:
        prompt = str(params.get("prompt", "")).strip()
        if not prompt:
            raise ValueError("prompt is required")
        return self.service.run_automation_from_prompt(prompt=prompt)

    def _handle_set_voice_options(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.set_voice_options(
            auto_send=params.get("auto_send"),
            speak_reply=params.get("speak_reply"),
        )

    def _handle_voice_start(self, params: Dict[str, Any]) -> Dict[str, Any]:
        wake_word = str(params.get("wake_word", "porcupine"))
        model_size = str(params.get("model_size", "large-v3"))
        porcupine_key = str(params.get("porcupine_key", ""))
        open_mic = bool(params.get("open_mic", False))

        raw_device = params.get("device_index")
        device_index = None
        if raw_device not in (None, ""):
            try:
                device_index = int(raw_device)
            except Exception as exc:
                raise ValueError("device_index must be an integer") from exc

        return self.service.start_voice_interaction(
            wake_word=wake_word,
            model_size=model_size,
            device_index=device_index,
            porcupine_key=porcupine_key,
            open_mic=open_mic,
            auto_send=params.get("auto_send"),
            speak_reply=params.get("speak_reply"),
        )

    def _handle_voice_stop(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.stop_voice_interaction()

    def _handle_voice_list_devices(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return self.service.list_audio_devices()

    def _handle_persona_defaults(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        return {"values": self.service.default_persona_values()}

    def _handle_persona_preview(self, params: Dict[str, Any]) -> Dict[str, Any]:
        values = params.get("values", {})
        if not isinstance(values, dict):
            raise ValueError("values must be a JSON object")
        return self.service.preview_persona(values)

    def _handle_persona_load(self, params: Dict[str, Any]) -> Dict[str, Any]:
        username = str(params.get("username", "default")).strip() or "default"
        return self.service.load_persona(username=username)

    def _handle_persona_save(self, params: Dict[str, Any]) -> Dict[str, Any]:
        username = str(params.get("username", "default")).strip() or "default"
        values = params.get("values", {})
        if not isinstance(values, dict):
            raise ValueError("values must be a JSON object")
        return self.service.save_persona(username=username, values=values)

    def _handle_logs_refresh(self, params: Dict[str, Any]) -> Dict[str, Any]:
        limit = params.get("limit", 50)
        return self.service.refresh_logs(limit=limit)

    def _handle_shutdown(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        self._stop_event.set()
        return self.service.shutdown()

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------
    def run(self) -> int:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except Exception as exc:
                self._write_json(
                    {
                        "type": "response",
                        "id": "",
                        "ok": False,
                        "error": f"Invalid JSON request: {exc}",
                    }
                )
                continue
            if not isinstance(request, dict):
                self._write_json(
                    {
                        "type": "response",
                        "id": "",
                        "ok": False,
                        "error": "Request must be a JSON object",
                    }
                )
                continue

            method = str(request.get("method", "")).strip()
            if method == "shutdown":
                self._handle_request(request)
                break

            thread = threading.Thread(target=self._handle_request, args=(request,), daemon=True)
            thread.start()

            if self._stop_event.is_set():
                break

        try:
            self.service.shutdown()
        except Exception:
            pass
        return 0


def main() -> int:
    bridge = SecretaryBridge()
    return bridge.run()


if __name__ == "__main__":
    raise SystemExit(main())
