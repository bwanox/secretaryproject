import os
import threading
from typing import Any, Dict, Generator, List, Optional

try:
    import requests  # type: ignore
except Exception:
    import json as _json
    import ssl as _ssl
    import urllib.request as _urlreq
    import urllib.error as _urlerr
    from typing import Iterator as _Iterator

    class _HTTPError(Exception):
        def __init__(self, message: str, response: Optional["Response"] = None, request: Any = None) -> None:
            super().__init__(message)
            self.response = response
            self.request = request

    class _RequestException(Exception):
        pass

    class Response:
        def __init__(self, resp: Any) -> None:
            self._resp = resp
            status = getattr(resp, "status", None)
            if status is None:
                try:
                    status = resp.getcode()
                except Exception:
                    status = 0
            self.status_code = int(status or 0)
            self._content: Optional[bytes] = None
            self._text: Optional[str] = None

        def __enter__(self) -> "Response":
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            try:
                self.close()
            except Exception:
                pass

        def close(self) -> None:
            try:
                self._resp.close()
            except Exception:
                pass

        @property
        def content(self) -> bytes:
            if self._content is None:
                try:
                    self._content = self._resp.read()
                except Exception:
                    self._content = b""
            return self._content

        @property
        def text(self) -> str:
            if self._text is None:
                try:
                    self._text = (self.content or b"").decode("utf-8", errors="replace")
                except Exception:
                    self._text = ""
            return self._text

        def json(self) -> Any:
            try:
                return _json.loads(self.text or "{}")
            except Exception:
                return {}

        def iter_lines(self, decode_unicode: bool = True) -> _Iterator[str]:
            while True:
                try:
                    line = self._resp.readline()
                except Exception:
                    break
                if not line:
                    break
                if decode_unicode:
                    try:
                        yield line.decode("utf-8", errors="replace").strip()
                    except Exception:
                        yield ""
                else:
                    yield line

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise _HTTPError(f"HTTP {self.status_code}", response=self)

    class _Models:
        class complexjson:
            loads = staticmethod(_json.loads)

    class _Requests:
        HTTPError = _HTTPError
        RequestException = _RequestException
        models = _Models

        @staticmethod
        def get(url: str, timeout: Optional[float] = None) -> Response:
            try:
                req = _urlreq.Request(url, method="GET")
                ctx = _ssl.create_default_context()
                return Response(_urlreq.urlopen(req, context=ctx, timeout=timeout or 10))
            except _urlerr.HTTPError as e:
                try:
                    resp = Response(e)
                except Exception:
                    resp = None
                raise _HTTPError(str(e), response=resp)
            except Exception as e:
                raise _RequestException(str(e))

        @staticmethod
        def post(url: str, json: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None, stream: bool = False, timeout: Optional[float] = None) -> Response:
            try:
                data = None
                if json is not None:
                    data = _json.dumps(json).encode("utf-8")
                hdrs = headers or {"Content-Type": "application/json"}
                req = _urlreq.Request(url, data=data, headers=hdrs, method="POST")
                ctx = _ssl.create_default_context()
                return Response(_urlreq.urlopen(req, context=ctx, timeout=timeout or 60))
            except _urlerr.HTTPError as e:
                try:
                    resp = Response(e)
                except Exception:
                    resp = None
                raise _HTTPError(str(e), response=resp)
            except Exception as e:
                raise _RequestException(str(e))

    requests = _Requests


class GenerationInterrupted(Exception):
    """Raised when generation is cancelled by the caller."""


class OllamaClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = 300,
    ) -> None:
        # Prefer local Ollama; fallback to Docker host if configured and local is unavailable.
        self.base_url = base_url or self._resolve_base_url()
        self.model = model or os.getenv("OLLAMA_MODEL_NAME", "llama3:8b-instruct-q4_0")
        self.timeout = timeout
        self.keep_alive = os.getenv("OLLAMA_KEEP_ALIVE", "30m").strip() or "30m"
        self.generation_options: Dict[str, Any] = {}
        num_ctx = self._parse_env_int("OLLAMA_NUM_CTX")
        num_predict = self._parse_env_int("OLLAMA_NUM_PREDICT")
        num_thread = self._parse_env_int("OLLAMA_NUM_THREAD")
        temperature = self._parse_env_float("OLLAMA_TEMPERATURE")
        if num_ctx is not None:
            self.generation_options["num_ctx"] = num_ctx
        if num_predict is not None:
            self.generation_options["num_predict"] = num_predict
        if num_thread is not None:
            self.generation_options["num_thread"] = num_thread
        if temperature is not None:
            self.generation_options["temperature"] = temperature
        self._active_response: Optional[requests.Response] = None
        self._active_response_lock = threading.Lock()

    @staticmethod
    def _resolve_base_url() -> str:
        preferred = os.getenv("OLLAMA_BASE_URL", "").strip()
        fallback = os.getenv("OLLAMA_FALLBACK_BASE_URL", "").strip()
        if preferred:
            if OllamaClient._is_ollama_available(preferred):
                return preferred
            if fallback and OllamaClient._is_ollama_available(fallback):
                return fallback
            return preferred
        if OllamaClient._is_ollama_available("http://localhost:11434"):
            return "http://localhost:11434"
        if fallback and OllamaClient._is_ollama_available(fallback):
            return fallback
        return "http://localhost:11434"

    @staticmethod
    def _is_ollama_available(base_url: str) -> bool:
        url = f"{base_url.rstrip('/')}/api/tags"
        try:
            response = requests.get(url, timeout=0.6)
            return response.status_code == 200
        except Exception:
            return False

    @staticmethod
    def _parse_env_int(name: str) -> Optional[int]:
        raw = os.getenv(name, "")
        if raw is None or not str(raw).strip():
            return None
        try:
            value = int(str(raw).strip())
        except Exception:
            return None
        if value <= 0:
            return None
        return value

    @staticmethod
    def _parse_env_float(name: str) -> Optional[float]:
        raw = os.getenv(name, "")
        if raw is None or not str(raw).strip():
            return None
        try:
            return float(str(raw).strip())
        except Exception:
            return None

    @staticmethod
    def _looks_like_stream_close_race(exc: Exception) -> bool:
        """
        urllib3/requests may raise non-requests exceptions when a live stream is
        force-closed during interruption. Treat these as cancellation side-effects.
        """
        text = str(exc).lower()
        if isinstance(exc, AttributeError) and "nonetype" in text and "read" in text:
            return True
        if "i/o operation on closed file" in text:
            return True
        if "connection broken" in text and "read error" in text:
            return True
        return False

    def cancel_active_stream(self) -> None:
        with self._active_response_lock:
            active_response = self._active_response
        if active_response is not None:
            try:
                raw = getattr(active_response, "raw", None)
                if raw is not None:
                    try:
                        raw.close()
                    except Exception:
                        pass
                active_response.close()
            except Exception:
                pass

    def generate_response(
        self,
        prompt: str,
        system_context: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
        cancel_event: Optional[threading.Event] = None,
        format: Optional[str] = None,
    ) -> Generator[str, None, None]:
        url = f"{self.base_url.rstrip('/')}/api/chat"
        messages: List[Dict[str, str]] = []
        if system_context:
            messages.append({"role": "system", "content": system_context})
        if history:
            for item in history:
                role = str(item.get("role", "")).strip()
                content = str(item.get("content", "")).strip()
                if role in ("user", "assistant", "system") and content:
                    messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": prompt})

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "keep_alive": self.keep_alive,
        }
        if format:
            payload["format"] = format
        if self.generation_options:
            payload["options"] = self.generation_options

        if cancel_event is not None and cancel_event.is_set():
            raise GenerationInterrupted("Generation was interrupted.")

        with requests.post(
            url,
            json=payload,
            stream=True,
            timeout=self.timeout,
        ) as response:
            with self._active_response_lock:
                self._active_response = response
            try:
                response.raise_for_status()
            except requests.HTTPError as exc:
                detail = ""
                try:
                    payload = response.json() if response.content else {}
                    if isinstance(payload, dict):
                        detail = str(payload.get("error", "")).strip()
                except Exception:
                    detail = ""
                if not detail:
                    try:
                        detail = (response.text or "").strip()
                    except Exception:
                        detail = ""
                if detail:
                    raise requests.HTTPError(
                        f"{exc}. Ollama detail: {detail[:400]}",
                        response=response,
                        request=getattr(exc, "request", None),
                    ) from exc
                raise

            try:
                for line in response.iter_lines(decode_unicode=True):
                    if cancel_event is not None and cancel_event.is_set():
                        raise GenerationInterrupted("Generation was interrupted.")
                    if not line:
                        continue
                    data = requests.models.complexjson.loads(line)
                    message = data.get("message") or {}
                    content = message.get("content")
                    if content:
                        yield content
                    if data.get("done"):
                        break
            except requests.RequestException as exc:
                if cancel_event is not None and cancel_event.is_set():
                    raise GenerationInterrupted("Generation was interrupted.") from exc
                raise
            except Exception as exc:
                if cancel_event is not None and cancel_event.is_set():
                    raise GenerationInterrupted("Generation was interrupted.") from exc
                if self._looks_like_stream_close_race(exc):
                    raise GenerationInterrupted("Generation was interrupted.") from exc
                raise
            finally:
                with self._active_response_lock:
                    if self._active_response is response:
                        self._active_response = None


class GeminiClient:
    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = 60,
    ) -> None:
        self.api_key = api_key or os.getenv("GEMINI_API_KEY", "").strip()
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-1.5-flash").strip() or "gemini-1.5-flash"
        self.timeout = timeout

    def generate_text(self, prompt: str, system_context: Optional[str] = None) -> str:
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent?key={self.api_key}"
        )
        parts: List[Dict[str, str]] = []
        if system_context:
            parts.append({"text": system_context})
        parts.append({"text": prompt})
        payload = {"contents": [{"role": "user", "parts": parts}]}
        response = requests.post(url, json=payload, timeout=self.timeout)
        response.raise_for_status()
        body = response.json()
        candidates = body.get("candidates") or []
        if not candidates:
            return ""
        content = candidates[0].get("content") or {}
        parts = content.get("parts") or []
        text_parts = [str(part.get("text", "")) for part in parts]
        return "".join(text_parts).strip()


class AssistantLLM:
    def __init__(self, provider: Optional[str] = None) -> None:
        resolved = (provider or os.getenv("ASSISTANT_LLM_PROVIDER", "ollama")).strip().lower()
        self.provider = resolved or "ollama"
        if self.provider == "gemini":
            self.client = GeminiClient()
            self.base_url = "gemini"
            self.model = self.client.model
        else:
            self.client = OllamaClient(timeout=120)
            self.base_url = self.client.base_url
            self.model = self.client.model

    def cancel_active_stream(self) -> None:
        if self.provider == "ollama":
            self.client.cancel_active_stream()

    def generate_response(
        self,
        prompt: str,
        system_context: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Generator[str, None, None]:
        if self.provider == "gemini":
            response_text = self.client.generate_text(prompt=prompt, system_context=system_context)
            if response_text:
                yield response_text
            return
        yield from self.client.generate_response(
            prompt=prompt,
            system_context=system_context,
            history=history,
            cancel_event=cancel_event,
        )

    def is_configured(self) -> bool:
        if self.provider != "gemini":
            return True
        return bool(getattr(self.client, "api_key", "").strip())
