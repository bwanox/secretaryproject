import os
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, Generator, List, Optional, Union

from app.core.vision_payload import VisionPayloadBuilder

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


@dataclass
class ToolCallResponse:
    """Returned when the model responds with tool_calls instead of text."""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    content: str = ""
    model: str = ""
    done: bool = True

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)

    def tool_names(self) -> List[str]:
        names = []
        for call in self.tool_calls:
            func = call.get("function", {})
            name = func.get("name", "")
            if name:
                names.append(name)
        return names


class OllamaClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = 300,
        num_predict: Optional[int] = None,
        keep_alive: Optional[str] = None,
    ) -> None:
        # Prefer local Ollama; fallback to Docker host if configured and local is unavailable.
        self.base_url = base_url or self._resolve_base_url()
        self.model = model or os.getenv("OLLAMA_MODEL_NAME", "llama3:8b-instruct-q4_0")
        self.timeout = timeout
        self.keep_alive = keep_alive or (os.getenv("OLLAMA_KEEP_ALIVE", "30m").strip() or "30m")
        self.generation_options: Dict[str, Any] = {}
        num_ctx = self._parse_env_int("OLLAMA_NUM_CTX")
        # Explicit num_predict wins over the global env default -- lets a
        # caller give a specific model (e.g. one with "thinking" overhead
        # that needs more headroom than the global budget) its own value
        # without changing the default for every other OllamaClient user.
        resolved_num_predict = num_predict if num_predict is not None else self._parse_env_int("OLLAMA_NUM_PREDICT")
        num_thread = self._parse_env_int("OLLAMA_NUM_THREAD")
        temperature = self._parse_env_float("OLLAMA_TEMPERATURE")
        if num_ctx is not None:
            self.generation_options["num_ctx"] = num_ctx
        if resolved_num_predict is not None:
            self.generation_options["num_predict"] = resolved_num_predict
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

    def generate_with_tools(
        self,
        prompt: str,
        tools: List[Dict[str, Any]],
        system_context: Optional[str] = None,
        history: Optional[List[Dict[str, Any]]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Union[ToolCallResponse, str]:
        """
        Send a prompt with tool definitions. Returns ToolCallResponse if the
        model wants to call tools, or a plain text string otherwise.

        Tool calling with Ollama works best non-streaming (stream=false),
        so this method does a synchronous request.
        """
        url = f"{self.base_url.rstrip('/')}/api/chat"
        messages: List[Dict[str, Any]] = []
        if system_context:
            messages.append({"role": "system", "content": system_context})
        if history:
            for item in history:
                role = str(item.get("role", "")).strip()
                content = str(item.get("content", "")).strip()
                if role in ("user", "assistant", "system", "tool") and content:
                    msg: Dict[str, Any] = {"role": role, "content": content}
                    # Preserve tool_calls and tool_name for multi-turn tool use
                    if "tool_calls" in item:
                        msg["tool_calls"] = item["tool_calls"]
                    if "tool_name" in item:
                        msg["tool_name"] = item["tool_name"]
                    messages.append(msg)
        messages.append({"role": "user", "content": prompt})

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "tools": tools,
            "keep_alive": self.keep_alive,
        }
        if self.generation_options:
            payload["options"] = self.generation_options

        if cancel_event is not None and cancel_event.is_set():
            raise GenerationInterrupted("Generation was interrupted.")

        try:
            response = requests.post(
                url, json=payload, timeout=self.timeout,
            )
            response.raise_for_status()
        except requests.HTTPError as exc:
            detail = ""
            try:
                body = response.json() if response.content else {}
                if isinstance(body, dict):
                    detail = str(body.get("error", "")).strip()
            except Exception:
                detail = ""
            if detail:
                raise requests.HTTPError(
                    f"{exc}. Ollama detail: {detail[:400]}",
                ) from exc
            raise

        body = response.json()
        message = body.get("message") or {}
        tool_calls = message.get("tool_calls") or []
        content = str(message.get("content", "")).strip()

        if tool_calls:
            return ToolCallResponse(
                tool_calls=tool_calls,
                content=content,
                model=self.model,
            )
        return content

    def generate_response(
        self,
        prompt: str,
        system_context: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
        cancel_event: Optional[threading.Event] = None,
        format: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        images: Optional[List[str]] = None,
    ) -> Generator[str, None, None]:
        url = f"{self.base_url.rstrip('/')}/api/chat"
        messages: List[Dict[str, Any]] = []
        if system_context:
            messages.append({"role": "system", "content": system_context})
        if history:
            for item in history:
                role = str(item.get("role", "")).strip()
                content = str(item.get("content", "")).strip()
                if role in ("user", "assistant", "system") and content:
                    messages.append({"role": role, "content": content})
        user_message: Dict[str, Any] = {"role": "user", "content": prompt}
        effective_model = self.model
        if images:
            user_message["images"] = images
            # self.model is usually a text-only model (e.g. OLLAMA_MODEL_NAME);
            # attaching images to it is silently ignored by non-multimodal
            # models, which would make "vision" a no-op in practice. Route to
            # a vision-capable model instead whenever one is configured --
            # same env var and fallback precedent as screen_state.py's
            # _describe_screen.
            vision_model = os.getenv("OLLAMA_VISION_MODEL", "").strip()
            if vision_model:
                effective_model = vision_model
        messages.append(user_message)

        payload: Dict[str, Any] = {
            "model": effective_model,
            "messages": messages,
            "stream": True,
            "keep_alive": self.keep_alive,
        }
        if format:
            payload["format"] = format
        if tools:
            payload["tools"] = tools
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
                    # Check for tool_calls in streaming mode
                    tool_calls = message.get("tool_calls")
                    if tool_calls:
                        # Yield a special JSON sentinel so callers can detect tool calls
                        import json as _json_mod
                        yield "\n__TOOL_CALLS__" + _json_mod.dumps(tool_calls)
                        break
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

    def generate_text(
        self,
        prompt: str,
        system_context: Optional[str] = None,
        images: Optional[List[str]] = None,
    ) -> str:
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent?key={self.api_key}"
        )
        parts: List[Dict[str, Any]] = []
        if system_context:
            parts.append({"text": system_context})
        if images:
            parts.extend(VisionPayloadBuilder.from_b64(images[0], prompt, "image/jpeg"))
        else:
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


class OpenAIClient:
    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = 60,
    ) -> None:
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "").strip()
        self.model = model or os.getenv("OPENAI_MODEL", "gpt-4o").strip() or "gpt-4o"
        self.timeout = timeout

    def generate_text(
        self,
        prompt: str,
        system_context: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
        images: Optional[List[str]] = None,
    ) -> str:
        if not self.api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")
        url = "https://api.openai.com/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        messages: List[Dict[str, Any]] = []
        if system_context:
            messages.append({"role": "system", "content": system_context})
        if history:
            for item in history:
                role = str(item.get("role", "")).strip().lower()
                content = str(item.get("content", "")).strip()
                if role in ("user", "assistant", "system") and content:
                    messages.append({"role": role, "content": content})
        if images:
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{images[0]}"},
                        },
                    ],
                }
            )
        else:
            messages.append({"role": "user", "content": prompt})
        payload = {
            "model": self.model,
            "messages": messages,
        }
        try:
            response = requests.post(url, json=payload, headers=headers, timeout=self.timeout)
            response.raise_for_status()
        except Exception as exc:
            # Handle specific OpenAI errors
            if hasattr(exc, "response") and exc.response is not None:
                status_code = getattr(exc.response, "status_code", 0)
                if status_code == 429:
                    raise RuntimeError(
                        "OpenAI Rate Limit Exceeded (429). This often happens with very large requests (like a 20-page essay) "
                        "or if your account tier has low limits. Try a shorter prompt or check your OpenAI account usage/tier."
                    ) from exc
                if status_code == 401:
                    raise RuntimeError("OpenAI API Key is invalid or expired (401). Please check your key.") from exc
            raise

        body = response.json()
        choices = body.get("choices") or []
        if not choices:
            return ""
        return choices[0].get("message", {}).get("content", "").strip()


class AssistantLLM:
    def __init__(
        self,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        num_predict: Optional[int] = None,
        keep_alive: Optional[str] = None,
    ) -> None:
        resolved = (provider or os.getenv("ASSISTANT_LLM_PROVIDER", "ollama")).strip().lower()
        self.provider = resolved or "ollama"
        if self.provider == "gemini":
            self.client = GeminiClient(model=model)
            self.base_url = "gemini"
            self.model = self.client.model
        elif self.provider == "openai":
            self.client = OpenAIClient(model=model)
            self.base_url = "openai"
            self.model = self.client.model
        else:
            self.client = OllamaClient(timeout=300, model=model, num_predict=num_predict, keep_alive=keep_alive)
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
        fallback_to_local: bool = True,
        images: Optional[List[str]] = None,
    ) -> Generator[str, None, None]:
        try:
            def _run_cloud_call(fn: Any) -> str:
                if cancel_event is not None and cancel_event.is_set():
                    raise GenerationInterrupted("Generation was interrupted.")
                done = threading.Event()
                result_box: Dict[str, str] = {}
                error_box: Dict[str, Exception] = {}

                def _worker() -> None:
                    try:
                        result_box["text"] = str(fn() or "")
                    except Exception as worker_exc:
                        error_box["exc"] = worker_exc
                    finally:
                        done.set()

                thread = threading.Thread(target=_worker, daemon=True)
                thread.start()
                while not done.wait(0.1):
                    if cancel_event is not None and cancel_event.is_set():
                        raise GenerationInterrupted("Generation was interrupted.")
                if cancel_event is not None and cancel_event.is_set():
                    raise GenerationInterrupted("Generation was interrupted.")
                if "exc" in error_box:
                    raise error_box["exc"]
                return str(result_box.get("text", "") or "")

            if self.provider == "gemini":
                response_text = _run_cloud_call(
                    lambda: self.client.generate_text(
                        prompt=prompt,
                        system_context=system_context,
                        images=images,
                    )
                )
                if response_text:
                    yield response_text
                return
            if self.provider == "openai":
                response_text = _run_cloud_call(
                    lambda: self.client.generate_text(
                        prompt=prompt,
                        system_context=system_context,
                        history=history,
                        images=images,
                    )
                )
                if response_text:
                    yield response_text
                return
            yield from self.client.generate_response(
                prompt=prompt,
                system_context=system_context,
                history=history,
                cancel_event=cancel_event,
                images=images,
            )
        except Exception as exc:
            if isinstance(exc, GenerationInterrupted):
                raise
            # If cloud provider fails and fallback is enabled, try local Ollama
            if fallback_to_local and self.provider in ("openai", "gemini"):
                print(f"[AssistantLLM] Cloud provider {self.provider} failed: {exc}. Falling back to local Ollama.")
                local_client = OllamaClient(timeout=120)
                yield from local_client.generate_response(
                    prompt=prompt,
                    system_context=system_context,
                    history=history,
                    cancel_event=cancel_event,
                    images=images,
                )
            else:
                raise

    def generate_text(self, prompt: str, system_context: Optional[str] = None, history: Optional[List[Dict[str, str]]] = None, fallback_to_local: bool = True) -> str:
        """Helper to get full response text as a single string."""
        try:
            if hasattr(self.client, "generate_text"):
                if self.provider == "openai":
                    return self.client.generate_text(prompt=prompt, system_context=system_context, history=history)
                return self.client.generate_text(prompt=prompt, system_context=system_context)
            
            # Fallback for clients that only support streaming
            chunks = []
            for chunk in self.generate_response(prompt=prompt, system_context=system_context, history=history, fallback_to_local=False):
                chunks.append(chunk)
            return "".join(chunks).strip()
        except Exception as exc:
            if fallback_to_local and self.provider in ("openai", "gemini"):
                print(f"[AssistantLLM] Cloud provider {self.provider} failed: {exc}. Falling back to local Ollama.")
                local_client = OllamaClient(timeout=120)
                chunks = []
                for chunk in local_client.generate_response(
                    prompt=prompt,
                    system_context=system_context,
                    history=history,
                ):
                    chunks.append(chunk)
                return "".join(chunks).strip()
            raise

    def is_configured(self) -> bool:
        if self.provider == "gemini":
            return bool(getattr(self.client, "api_key", "").strip())
        if self.provider == "openai":
            return bool(getattr(self.client, "api_key", "").strip())
        return True
