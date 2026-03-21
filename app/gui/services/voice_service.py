from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

try:
    from app.perception.audio import DragonEar

    DRAGONEAR_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:  # pragma: no cover - runtime environment dependent
    DragonEar = None  # type: ignore[assignment]
    DRAGONEAR_IMPORT_ERROR = exc


class VoiceService:
    def __init__(self, host: Any) -> None:
        self._host = host

    def _get_coqui_engine(self) -> Optional[Any]:
        h = self._host
        if h._tts_backend not in ("auto", "coqui"):
            return None

        with h._tts_engine_lock:
            if h._coqui_engine is not None:
                return h._coqui_engine
            if h._coqui_init_attempted:
                return None
            h._coqui_init_attempted = True

            try:
                from TTS.api import TTS as CoquiTTS  # type: ignore
            except Exception as exc:
                h._append_activity(f"Coqui TTS unavailable: {exc}", level="warning")
                return None

            try:
                h._coqui_engine = CoquiTTS(model_name=h._tts_coqui_model, progress_bar=False, gpu=False)
            except Exception as exc:
                h._append_activity(f"Coqui TTS init failed ({h._tts_coqui_model}): {exc}", level="warning")
                h._coqui_engine = None
                return None

            h._append_activity(f"Coqui TTS ready ({h._tts_coqui_model}).", level="success")
            return h._coqui_engine

    def _run_tts_process(self, cmd: List[str]) -> bool:
        h = self._host
        try:
            process = subprocess.Popen(cmd)
        except Exception:
            return False
        with h._tts_process_lock:
            h._tts_process = process
        try:
            process.wait()
        finally:
            with h._tts_process_lock:
                if h._tts_process is process:
                    h._tts_process = None
        return True

    def _play_audio_file(self, path: str) -> bool:
        if not path:
            return False

        candidates: List[List[str]] = []
        if shutil.which("afplay"):
            candidates.append(["afplay", path])
        if shutil.which("aplay"):
            candidates.append(["aplay", path])
        if shutil.which("paplay"):
            candidates.append(["paplay", path])
        if shutil.which("ffplay"):
            candidates.append(["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path])

        for cmd in candidates:
            try:
                if self._run_tts_process(cmd):
                    return True
            except Exception:
                continue
        return False

    def _speak_with_system_tts(self, payload: str) -> bool:
        if shutil.which("say"):
            try:
                return self._run_tts_process(["say", payload])
            except Exception:
                return False
        if shutil.which("espeak"):
            try:
                return self._run_tts_process(["espeak", payload])
            except Exception:
                return False
        return False

    def _speak_with_coqui_tts(self, payload: str) -> bool:
        h = self._host
        output_path = ""
        try:
            with tempfile.NamedTemporaryFile(prefix="secretary_tts_", suffix=".wav", delete=False) as handle:
                output_path = handle.name

            engine = self._get_coqui_engine()
            if engine is None:
                if not self._speak_with_coqui_cli(payload=payload, output_path=output_path):
                    return False
            else:
                kwargs: Dict[str, Any] = {}
                if h._tts_coqui_speaker:
                    kwargs["speaker"] = h._tts_coqui_speaker
                if h._tts_coqui_language:
                    kwargs["language"] = h._tts_coqui_language

                engine.tts_to_file(text=payload, file_path=output_path, **kwargs)

            if self._play_audio_file(output_path):
                return True

            h._append_activity(
                "Coqui generated audio but no compatible player was found; trying system TTS fallback.",
                level="warning",
            )
            return False
        except Exception as exc:
            h._append_activity(f"Coqui speech generation failed: {exc}", level="warning")
            return False
        finally:
            if output_path:
                try:
                    os.remove(output_path)
                except Exception:
                    pass

    def _speak_with_coqui_cli(self, payload: str, output_path: str) -> bool:
        h = self._host
        cli_path = h._tts_coqui_cli
        if not cli_path:
            return False
        if not os.path.isfile(cli_path):
            h._append_activity(f"Configured Coqui CLI not found: {cli_path}", level="warning")
            return False

        cmd = [
            cli_path,
            "--text",
            payload,
            "--model_name",
            h._tts_coqui_model,
            "--out_path",
            output_path,
        ]
        if h._tts_coqui_speaker:
            cmd.extend(["--speaker_idx", h._tts_coqui_speaker])
        if h._tts_coqui_language:
            cmd.extend(["--language_idx", h._tts_coqui_language])

        try:
            result = subprocess.run(cmd, check=False, capture_output=True, text=True)
        except Exception as exc:
            h._append_activity(f"Coqui CLI failed to run: {exc}", level="warning")
            return False

        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            h._append_activity(
                f"Coqui CLI synthesis failed (code={result.returncode}): {stderr or 'unknown error'}",
                level="warning",
            )
            return False
        return True

    def _ensure_tts_worker(self) -> None:
        h = self._host
        if h._tts_worker_started:
            return
        h._tts_worker_started = True

        def worker() -> None:
            while True:
                item = h._tts_queue.get()
                if item is None:
                    break
                request_id, payload = item
                if request_id != h._tts_request_id:
                    continue
                try:
                    spoken = False
                    if h._tts_backend in ("auto", "coqui"):
                        spoken = self._speak_with_coqui_tts(payload)
                    if not spoken and h._tts_backend in ("auto", "coqui", "system"):
                        spoken = self._speak_with_system_tts(payload)
                    if not spoken and h._tts_backend != "none":
                        h._append_activity("No working TTS backend found for speech output.", level="warning")
                except Exception as exc:
                    h._append_activity(f"TTS failed: {exc}", level="error")

        threading.Thread(target=worker, daemon=True).start()

    def _drain_tts_queue_locked(self) -> None:
        h = self._host
        while not h._tts_queue.empty():
            try:
                h._tts_queue.get_nowait()
            except queue.Empty:
                break

    def _stop_tts_playback(self) -> None:
        h = self._host
        with h._tts_queue_lock:
            h._tts_request_id += 1
            self._drain_tts_queue_locked()
        process = None
        with h._tts_process_lock:
            process = h._tts_process
        if process and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=1.0)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass

    def _is_tts_active(self) -> bool:
        h = self._host
        with h._tts_process_lock:
            process = h._tts_process
        if process and process.poll() is None:
            return True
        with h._tts_queue_lock:
            return not h._tts_queue.empty()

    def _handle_wake_detected(self) -> None:
        h = self._host
        self._stop_tts_playback()
        h.interrupt_assistant()

    def _speak_text_async(self, text: str, request_id: Optional[int] = None) -> None:
        h = self._host
        payload = (text or "").strip()
        if not payload:
            return
        payload = payload[: h.TTS_MAX_CHARS]
        self._ensure_tts_worker()
        active_request_id = h._tts_request_id if request_id is None else int(request_id)
        h._tts_queue.put((active_request_id, payload))

    def _take_speech_chunk(self, buffer: str) -> Tuple[str, str]:
        h = self._host
        if not buffer:
            return "", ""
        if len(buffer) >= h.TTS_STREAM_MAX_CHARS:
            chunk = buffer[: h.TTS_STREAM_MAX_CHARS]
            return chunk.strip(), buffer[len(chunk) :].lstrip()
        match = re.search(r"[.!?]\\s", buffer)
        if match and match.end() >= h.TTS_STREAM_MIN_CHARS:
            end = match.end()
            chunk = buffer[:end]
            return chunk.strip(), buffer[end:].lstrip()
        return "", buffer

    def set_voice_options(
        self,
        auto_send: Optional[bool] = None,
        speak_reply: Optional[bool] = None,
    ) -> Dict[str, Any]:
        h = self._host
        if auto_send is not None:
            h._voice_auto_send = bool(auto_send)
        if speak_reply is not None:
            h._voice_speak_reply = bool(speak_reply)
        with h._pending_voice_lock:
            pending_count = len(h._pending_voice_prompts)
        return {
            "auto_send": h._voice_auto_send,
            "speak_reply": h._voice_speak_reply,
            "pending_count": pending_count,
        }

    def start_voice_interaction(
        self,
        wake_word: str = "porcupine",
        model_size: str = "large-v3",
        device_index: Optional[int] = None,
        porcupine_key: str = "",
        open_mic: Optional[bool] = None,
        auto_send: Optional[bool] = None,
        speak_reply: Optional[bool] = None,
    ) -> Dict[str, Any]:
        h = self._host
        if h._voice_running:
            return {"started": False, "message": "Voice engine already running."}
        if DragonEar is None:
            err = DRAGONEAR_IMPORT_ERROR or "DragonEar dependencies are unavailable."
            raise RuntimeError(str(err))

        resolved_open_mic = bool(open_mic) if open_mic is not None else False
        if resolved_open_mic and auto_send is None:
            auto_send = True
        if resolved_open_mic and speak_reply is None:
            speak_reply = True
        self.set_voice_options(auto_send=auto_send, speak_reply=speak_reply)

        clean_wake_word = (wake_word or "porcupine").strip() or "porcupine"
        clean_model_size = (model_size or "small.en").strip() or "small.en"
        raw_key = porcupine_key or os.getenv("PORCUPINE_KEY", "")
        clean_key = "".join(raw_key.split())

        if not resolved_open_mic:
            if not clean_key:
                raise RuntimeError("Picovoice access key is required.")
            if not re.fullmatch(r"[A-Za-z0-9_\\-+=/.]{20,}", clean_key):
                raise RuntimeError(
                    "Invalid Picovoice key format. Paste only the raw key string from Picovoice Console."
                )

        h._voice_status = "Starting DragonEar..."
        h._emit("voice_status", {"status": h._voice_status})

        def _status_callback(text: str) -> None:
            h._voice_status = text
            h._emit("voice_status", {"status": text})

        ear = DragonEar(
            wake_word=clean_wake_word,
            callback=h._on_voice_transcript_from_thread,
            wake_callback=h._handle_wake_detected,
            barge_in=not resolved_open_mic,
            barge_in_check=h._is_tts_active,
            barge_in_frames=8,
            barge_in_cooldown=2.5,
            barge_in_level=1.8,
            barge_in_min_level=900.0,
            wake_sensitivity=h._voice_wake_sensitivity,
            device_index=device_index,
            model_size=clean_model_size,
            porcupine_key=clean_key if not resolved_open_mic else None,
            listen_mode="open_mic" if resolved_open_mic else "wake_word",
            silence_threshold=300 if resolved_open_mic else 500,
            silence_duration=0.8 if resolved_open_mic else 1.5,
            status_callback=_status_callback,
        )
        ear.validate_input_device()
        ear.start()

        h.voice_agent = ear
        h._voice_running = True
        if resolved_open_mic:
            h._voice_status = f"Open mic listening [{clean_model_size}]"
        else:
            h._voice_status = f"Listening for '{clean_wake_word}' [{clean_model_size}]"
        h._emit("voice_started", {"wake_word": clean_wake_word, "model_size": clean_model_size})
        h._emit("voice_status", {"status": h._voice_status})
        h._append_activity("Voice engine started.", level="success")
        if h._voice_announce_on_start:
            h._speak_text_async(h._voice_activation_message)

        return {
            "started": True,
            "wake_word": clean_wake_word,
            "model_size": clean_model_size,
            "device_index": device_index,
            "status": h._voice_status,
        }

    def stop_voice_interaction(self) -> Dict[str, Any]:
        h = self._host
        if not h._voice_running or h.voice_agent is None:
            h._voice_status = "Voice idle"
            h._emit("voice_status", {"status": h._voice_status})
            return {"stopped": False, "message": "Voice engine is not running."}

        agent = h.voice_agent
        h.voice_agent = None
        h._voice_running = False
        h._voice_status = "Stopping voice engine..."
        h._emit("voice_status", {"status": h._voice_status})

        try:
            agent.stop()
            agent.join(timeout=2.0)
        except Exception as exc:
            h._voice_status = "Voice stop failed"
            h._append_activity(f"Voice stop failed: {exc}", level="error")
            h._emit("voice_error", {"error": str(exc)})
            h._emit("voice_status", {"status": h._voice_status})
            raise

        h._voice_status = "Voice idle"
        h._emit("voice_status", {"status": h._voice_status})
        h._emit("voice_stopped", {"stopped": True})
        h._append_activity("Voice engine stopped.", level="success")
        return {"stopped": True}

    def list_audio_devices(self) -> Dict[str, Any]:
        h = self._host
        try:
            import pyaudio
        except Exception as exc:
            raise RuntimeError("PyAudio is not installed.") from exc

        pa = pyaudio.PyAudio()
        try:
            devices: List[str] = []
            for idx in range(pa.get_device_count()):
                info = pa.get_device_info_by_index(idx)
                if info.get("maxInputChannels", 0) > 0:
                    devices.append(f"[{idx}] {info.get('name', 'Unknown')}")
        finally:
            pa.terminate()

        h._emit("audio_devices", {"devices": devices})
        if devices:
            h._append_activity("Audio devices loaded.", level="success")
        else:
            h._append_activity("No audio input devices found.", level="error")
        return {"devices": devices}

    def _on_voice_transcript_from_thread(self, transcript: str) -> None:
        self._handle_voice_transcript(transcript)

    def _handle_voice_transcript(self, transcript: str) -> None:
        h = self._host
        text = (transcript or "").strip()
        if not text:
            return

        h._voice_status = "Transcript received"
        h._emit("voice_status", {"status": h._voice_status})
        h._emit(
            "voice_transcript",
            {
                "timestamp": datetime.now().strftime("%H:%M:%S"),
                "text": text,
            },
        )
        h._append_activity("Voice transcript captured.", level="success")

        if h.event_bus is not None:
            h.event_bus.publish("USER_SPOKE", {"text": text, "source": "voice"})

        if h._voice_auto_send:
            self._enqueue_voice_prompt(text)

    def _enqueue_voice_prompt(self, prompt: str) -> None:
        h = self._host
        with h._assistant_lock:
            assistant_busy = h._assistant_running

        if assistant_busy:
            with h._pending_voice_lock:
                h._pending_voice_prompts.append(prompt)
                pending_count = len(h._pending_voice_prompts)
            h._emit("voice_pending", {"pending_count": pending_count})
            h._voice_status = "Assistant busy. Transcript queued."
            h._emit("voice_status", {"status": h._voice_status})
            return

        self._run_voice_prompt_async(prompt)

    def _drain_pending_voice_prompts(self) -> None:
        h = self._host
        with h._assistant_lock:
            if h._assistant_running:
                return

        next_prompt: Optional[str] = None
        with h._pending_voice_lock:
            if h._pending_voice_prompts:
                next_prompt = h._pending_voice_prompts.pop(0)
            pending_count = len(h._pending_voice_prompts)
        h._emit("voice_pending", {"pending_count": pending_count})

        if next_prompt:
            self._run_voice_prompt_async(next_prompt)

    def _run_voice_prompt_async(self, prompt: str) -> None:
        h = self._host

        def worker() -> None:
            try:
                h.ask_secretary(
                    prompt=prompt,
                    use_persona=None,
                    source="voice",
                    request_id=None,
                    publish_user_event=False,
                )
                h._voice_status = "Voice prompt handled"
                h._emit("voice_status", {"status": h._voice_status})
            except Exception as exc:
                h._voice_status = "Voice prompt failed"
                h._emit("voice_status", {"status": h._voice_status})
                h._emit("voice_error", {"error": str(exc)})

        threading.Thread(target=worker, daemon=True).start()

