import os
import queue
import threading
import time
import sys
from typing import Callable, Optional

import numpy as np
import pyaudio
from faster_whisper import WhisperModel
import pvporcupine


class DragonEar(threading.Thread):
    """
    Listens for a wake word, then records and transcribes speech using faster-whisper.
    Calls a callback or puts result in a queue.
    """
    def __init__(
        self,
        wake_word: str = "porcupine",
        callback: Optional[Callable[[str], None]] = None,
        wake_callback: Optional[Callable[[], None]] = None,
        barge_in: bool = False,
        barge_in_check: Optional[Callable[[], bool]] = None,
        barge_in_frames: int = 4,
        barge_in_cooldown: float = 1.0,
        barge_in_level: float = 2.2,
        barge_in_min_level: float = 800.0,
        wake_sensitivity: float = 0.35,
        result_queue: Optional[queue.Queue] = None,
        device_index: Optional[int] = None,
        model_size: str = "base.en",
        porcupine_key: Optional[str] = None,
        listen_mode: str = "wake_word",
        silence_threshold: int = 500,
        silence_duration: float = 1.5,
        status_callback: Optional[Callable[[str], None]] = None,
    ):
        super().__init__(daemon=True)
        self.wake_word = wake_word
        self.callback = callback
        self.wake_callback = wake_callback
        self.barge_in = bool(barge_in)
        self.barge_in_check = barge_in_check
        self.barge_in_frames = max(1, int(barge_in_frames))
        self.barge_in_cooldown = max(0.1, float(barge_in_cooldown))
        self.barge_in_level = max(1.2, float(barge_in_level))
        self.barge_in_min_level = max(100.0, float(barge_in_min_level))
        self.wake_sensitivity = min(1.0, max(0.1, float(wake_sensitivity)))
        self.result_queue = result_queue
        self.device_index = device_index
        self.model_size = model_size
        self.porcupine_key = porcupine_key or os.getenv("PORCUPINE_KEY")
        self.listen_mode = listen_mode if listen_mode in ("wake_word", "open_mic") else "wake_word"
        self.silence_threshold = max(50, int(silence_threshold))
        self.silence_duration = max(0.3, float(silence_duration))
        self.status_callback = status_callback
        self._stop_event = threading.Event()
        self.sample_rate = 16000
        self.frame_length = 512
        self._speech_frames = 0
        self._last_barge_in_at = 0.0
        self._init_engines()

    def _emit_status(self, text: str) -> None:
        if not self.status_callback:
            return
        try:
            self.status_callback(text)
        except Exception:
            pass

    def _emit_wake(self) -> None:
        if not self.wake_callback:
            return
        try:
            self.wake_callback()
        except Exception:
            pass

    def _barge_in_allowed(self) -> bool:
        if not self.barge_in:
            return False
        if not self.barge_in_check:
            return True
        try:
            return bool(self.barge_in_check())
        except Exception:
            return True

    def _maybe_barge_in(self, pcm16: np.ndarray) -> bool:
        if not self._barge_in_allowed():
            return False
        level_threshold = max(self.silence_threshold * self.barge_in_level, self.barge_in_min_level)
        if np.abs(pcm16).mean() >= level_threshold:
            self._speech_frames += 1
        else:
            self._speech_frames = 0
            return False
        if self._speech_frames < self.barge_in_frames:
            return False
        now = time.monotonic()
        if now - self._last_barge_in_at < self.barge_in_cooldown:
            return False
        self._last_barge_in_at = now
        self._speech_frames = 0
        return True

    def _init_engines(self):
        if self.listen_mode == "wake_word":
            self._emit_status("Initializing wake-word engine...")
            try:
                self.porcupine = pvporcupine.create(
                    access_key=self.porcupine_key,
                    keywords=[self.wake_word],
                    sensitivities=[self.wake_sensitivity],
                )
                self.sample_rate = self.porcupine.sample_rate
                self.frame_length = self.porcupine.frame_length
            except Exception as e:
                print(f"[DragonEar] Porcupine init failed: {e}", file=sys.stderr)
                raise
        else:
            self.porcupine = None
            self.sample_rate = 16000
            self.frame_length = 512
        self._emit_status("Loading Whisper model (first run may take a while)...")
        try:
            self.whisper = WhisperModel(self.model_size, device="cpu", compute_type="int8")
        except Exception as e:
            print(f"[DragonEar] Whisper init failed: {e}", file=sys.stderr)
            raise
        self._emit_status("Preparing audio interface...")
        self.audio = pyaudio.PyAudio()

    def stop(self):
        self._stop_event.set()

    def validate_input_device(self) -> None:
        self._emit_status("Checking microphone access...")
        try:
            stream = self.audio.open(
                rate=self.sample_rate,
                channels=1,
                format=pyaudio.paInt16,
                input=True,
                frames_per_buffer=self.frame_length,
                input_device_index=self.device_index,
            )
            stream.stop_stream()
            stream.close()
        except OSError as e:
            if self.device_index is not None:
                try:
                    stream = self.audio.open(
                        rate=self.sample_rate,
                        channels=1,
                        format=pyaudio.paInt16,
                        input=True,
                        frames_per_buffer=self.frame_length,
                        input_device_index=None,
                    )
                    stream.stop_stream()
                    stream.close()
                    self.device_index = None
                    self._emit_status("Default microphone selected.")
                    return
                except OSError:
                    pass
            self._list_devices()
            raise RuntimeError(
                f"Microphone access failed: {e}. "
                "Check macOS System Settings > Privacy & Security > Microphone and verify Device Index."
            ) from e

    def run(self):
        try:
            self._listen_loop()
        except Exception as e:
            print(f"[DragonEar] Error in run loop: {e}", file=sys.stderr)

    def _list_devices(self):
        print("[DragonEar] Available audio input devices:", file=sys.stderr)
        for i in range(self.audio.get_device_count()):
            info = self.audio.get_device_info_by_index(i)
            if info.get('maxInputChannels', 0) > 0:
                print(f"  [{i}] {info['name']}", file=sys.stderr)

    def _listen_loop(self):
        try:
            stream = self.audio.open(
                rate=self.sample_rate,
                channels=1,
                format=pyaudio.paInt16,
                input=True,
                frames_per_buffer=self.frame_length,
                input_device_index=self.device_index,
            )
        except OSError as e:
            print(f"[DragonEar] Input device error: {e}", file=sys.stderr)
            self._emit_status(f"Microphone error: {e}")
            self._list_devices()
            return
        if self.listen_mode == "open_mic":
            self._emit_status("Open mic mode: listening for speech...")
            print("[DragonEar] Open mic listening...", file=sys.stderr)
            while not self._stop_event.is_set():
                try:
                    self._active_listen(
                        stream,
                        require_speech_start=True,
                        status_text="Listening for speech...",
                    )
                except Exception as e:
                    print(f"[DragonEar] Active listen error: {e}", file=sys.stderr)
                    self._emit_status(f"Voice capture error: {e}")
            stream.stop_stream()
            stream.close()
            return

        self._emit_status(f"Listening for wake word '{self.wake_word}'...")
        print("[DragonEar] Listening for wake word...", file=sys.stderr)
        while not self._stop_event.is_set():
            pcm = stream.read(self.frame_length, exception_on_overflow=False)
            pcm16 = np.frombuffer(pcm, dtype=np.int16)
            barge_in_allowed = self._barge_in_allowed()
            barge_in_triggered = self._maybe_barge_in(pcm16) if barge_in_allowed else False
            result = self.porcupine.process(pcm16)
            if barge_in_triggered or result >= 0:
                if result >= 0 and barge_in_allowed and not barge_in_triggered:
                    continue
                print("[👂 EAR] Wake word detected!", file=sys.stderr)
                self._emit_wake()
                if result >= 0:
                    os.system('afplay /System/Library/Sounds/Pop.aiff &')
                try:
                    self._active_listen(stream, require_speech_start=not barge_in_triggered)
                except Exception as e:
                    print(f"[DragonEar] Active listen error: {e}", file=sys.stderr)
                    self._emit_status(f"Voice capture error: {e}")
        stream.stop_stream()
        stream.close()

    def _active_listen(self, stream, require_speech_start: bool = False, status_text: Optional[str] = None):
        self._emit_status(status_text or "Wake word detected. Listening to your command...")
        print("[DragonEar] Active listening...", file=sys.stderr)
        buffer = []
        silence_frames = int(self.sample_rate * self.silence_duration / self.frame_length)
        silent_count = 0
        wake_emitted = False
        while not self._stop_event.is_set():
            pcm = stream.read(self.frame_length, exception_on_overflow=False)
            pcm16 = np.frombuffer(pcm, dtype=np.int16)
            if require_speech_start and not buffer:
                if np.abs(pcm16).mean() < self.silence_threshold:
                    continue
                if not wake_emitted and self._barge_in_allowed():
                    wake_emitted = True
                    self._emit_wake()
            buffer.append(pcm16)
            if np.abs(pcm16).mean() < self.silence_threshold:
                silent_count += 1
            else:
                silent_count = 0
            if silent_count > silence_frames:
                break
        if not buffer:
            self._emit_status("No audio captured. Still listening for wake word...")
            return

        audio_data = np.concatenate(buffer).astype(np.int16)
        audio_float = audio_data.astype(np.float32) / 32768.0

        self._emit_status("Transcribing...")
        try:
            beam_size = 5 if self.listen_mode == "wake_word" else 1
            segments, _ = self.whisper.transcribe(
                audio_float,
                language="en",
                beam_size=beam_size,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 600, "speech_pad_ms": 200},
                temperature=0.0,
                initial_prompt="Transcribe the user's spoken command. Ignore background or assistant speech.",
            )
        except Exception as e:
            print(f"[DragonEar] Transcription failed: {e}", file=sys.stderr)
            self._emit_status(f"Transcription failed: {e}")
            return

        transcript = " ".join([seg.text.strip() for seg in segments]).strip()
        print(f"[📝 STT] {transcript!r}", file=sys.stderr)
        if not transcript:
            self._emit_status("No speech detected. Listening for wake word...")
            return
        if self.callback:
            self.callback(transcript)
        if self.result_queue:
            self.result_queue.put(transcript)
