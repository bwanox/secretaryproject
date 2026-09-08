import os
import threading
import time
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
        response_schema: Optional[Dict[str, Any]] = None,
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
        payload: Dict[str, Any] = {"contents": [{"role": "user", "parts": parts}]}
        if response_schema:
            payload["generationConfig"] = {
                "responseMimeType": "application/json",
                "responseSchema": response_schema,
            }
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


class OpenRouterClient:
    """OpenAI-compatible client targeting OpenRouter's chat completions.

    OpenRouter exposes a single endpoint, takes an OpenAI-shape request
    body, and normalizes the response back to OpenAI shape. We get
    cross-provider access (NVIDIA, Google, Cohere, MiniMax, etc.) without
    a per-provider SDK. The default model is a free-tier NVIDIA MoE
    that supports OpenRouter's strict structured-outputs mode; pass a
    different id via OPENROUTER_MODEL to switch.

    The brain's _cloud_decision keys the per-provider cooldown by
    f"{getattr(client, 'provider', type_name)}:{model}", so this class
    sets `self.provider = "openrouter"` explicitly to keep the cooldown
    bucket separate from Gemini and OpenAI.
    """

    DEFAULT_BASE_URL = "https://openrouter.ai/api/v1/chat/completions"
    # Default model: MiniMax-M2.7 free variant. Picked because it
    # supports OpenRouter's response_format (json_object), has a
    # generous context (196K), and -- in the audit window -- was not
    # capped at the 50 RPD per-model limit that hits some other free
    # models (NVIDIA Nemotron, Gemma). Operators should treat this as
    # a starting point and set OPENROUTER_MODEL to a different id if
    # this one becomes unreliable. Free-tier rate limits are per-model
    # on OpenRouter, so a rotation strategy is straightforward.
    DEFAULT_MODEL = "minimax/minimax-m2.7:free"

    # Default rotation list when OPENROUTER_MODELS is unset but rotation
    # is otherwise enabled. Three candidates observed to support
    # structured outputs and at least intermittently available on free
    # tier. If one is at its per-model daily cap, the client rotates to
    # the next. Operators can set OPENROUTER_MODELS explicitly to
    # override the default list.
    DEFAULT_ROTATION_MODELS = (
        "minimax/minimax-m2.7:free",
        "minimax/minimax-m3:free",
        "nvidia/nemotron-3-super-120b-a12b:free",
    )

    # Per-model cooldown after a transient failure. Stops us from
    # hammering a model that just told us it's exhausted. Shorter than
    # the brain's per-provider cooldown because this is per-model within
    # one process; the next request to the same client should retry
    # soon. Operators can override via OPENROUTER_MODEL_COOLDOWN_SEC.
    DEFAULT_MODEL_COOLDOWN_SEC = 60.0

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        models: Optional[List[str]] = None,
        base_url: Optional[str] = None,
        timeout: int = 60,
        site_url: Optional[str] = None,
        site_name: Optional[str] = None,
        model_cooldown_sec: Optional[float] = None,
    ) -> None:
        self.api_key = (api_key or os.getenv("OPENROUTER_API_KEY", "").strip())
        self.base_url = (base_url or os.getenv("OPENROUTER_BASE_URL", "").strip() or self.DEFAULT_BASE_URL)
        self.timeout = timeout
        # Optional attribution headers (OpenRouter ranks apps in their
        # marketplace by these; safe to omit but recommended). An
        # explicit empty string from the constructor disables the
        # default; an unset env var leaves the default in place.
        if site_url is None:
            self.site_url = os.getenv("OPENROUTER_SITE_URL", "").strip()
        else:
            self.site_url = str(site_url).strip()
        if site_name is None:
            self.site_name = (
                os.getenv("OPENROUTER_SITE_NAME", "").strip() or "SecretaryProject"
            )
        else:
            self.site_name = str(site_name).strip()
        # The brain's cooldown key uses this string.
        self.provider = "openrouter"
        # Rotation list. OPENROUTER_MODELS (plural) wins; if absent we
        # fall back to OPENROUTER_MODEL (singular) -- backward-compatible:
        # a single string is treated as a one-element rotation list, no
        # rotation behavior. This keeps existing deployments that only
        # set OPENROUTER_MODEL behaving exactly as before.
        if models is not None:
            # Constructor arg wins over env.
            rotation_list = [m for m in models if m and str(m).strip()]
        else:
            rotation_env = os.getenv("OPENROUTER_MODELS", "").strip()
            if rotation_env:
                rotation_list = [m.strip() for m in rotation_env.split(",") if m.strip()]
            else:
                singular = (model or os.getenv("OPENROUTER_MODEL", "").strip() or self.DEFAULT_MODEL)
                rotation_list = [singular]
        if not rotation_list:
            rotation_list = [self.DEFAULT_MODEL]
        self._rotation_list: List[str] = rotation_list
        # The "current model" reflects either the constructor's `model`
        # arg or the first rotation entry. After a successful call,
        # this attribute is updated to the model that actually answered
        # -- so the brain's cooldown key, and any telemetry that reads
        # `client.model`, reflects reality.
        self.model: str = rotation_list[0]
        # Rotation telemetry. Reset on every generate_text call.
        # Each entry: {"model": str, "status_code": int|None,
        #               "transient": bool, "error": str|None,
        #               "duration_ms": float, "tried_at": float}
        # On success the last entry has status_code=200 and error=None.
        self.last_rotation_attempts: List[Dict[str, Any]] = []
        # Per-model cooldown, in-process. Keys are model ids. Values
        # are monotonic timestamps after which the model may be retried.
        # The brain's per-provider cooldown is keyed by client.model
        # which we update to the last successful model; THIS cooldown
        # is keyed per-model and lives on the client to keep OpenRouter
        # rotation logic self-contained.
        self._model_cooldown_until: Dict[str, float] = {}
        cooldown_env = os.getenv("OPENROUTER_MODEL_COOLDOWN_SEC", "").strip()
        if model_cooldown_sec is not None:
            self._model_cooldown_sec = float(model_cooldown_sec)
        elif cooldown_env:
            try:
                self._model_cooldown_sec = float(cooldown_env)
            except Exception:
                self._model_cooldown_sec = self.DEFAULT_MODEL_COOLDOWN_SEC
        else:
            self._model_cooldown_sec = self.DEFAULT_MODEL_COOLDOWN_SEC
        # Whether the rotation list has more than one model. When
        # False, generate_text skips the rotation loop entirely and
        # behaves exactly like the previous single-model code path --
        # this is the backward-compat guarantee.
        self._rotation_enabled: bool = len(self._rotation_list) > 1

    def _headers(self) -> Dict[str, str]:
        h: Dict[str, str] = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if self.site_url:
            h["HTTP-Referer"] = self.site_url
        if self.site_name:
            h["X-Title"] = self.site_name
        return h

    def _translate_response_schema(self, response_schema: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Translate the brain's Gemini-shape schema into OpenRouter's shape.

        The brain passes the same JSON Schema dict to every cloud client.
        Gemini takes it under `responseSchema`; OpenAI silently ignores it.
        OpenRouter takes it under `response_format.json_schema` with an
        outer wrapper. We translate here so the same planner prompt
        produces a strictly-schema-conforming response from any provider.
        """
        if not response_schema:
            return None
        # OpenRouter (and OpenAI) require a `name` for the json_schema wrapper.
        # The brain's schemas don't carry one, so we synthesize a stable one.
        return {
            "type": "json_schema",
            "json_schema": {
                "name": "brain_decision",
                "strict": True,
                "schema": response_schema,
            },
        }

    def generate_text(
        self,
        prompt: str,
        system_context: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
        images: Optional[List[str]] = None,
        fallback_to_local: bool = True,
        response_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        if not self.api_key:
            raise RuntimeError("OPENROUTER_API_KEY is not configured.")
        # Reset rotation telemetry for this call. Every entry is
        # appended as the call progresses. On success the final entry
        # has status_code=200 and error=None. On rotation the list may
        # have several failed attempts before the final success.
        self.last_rotation_attempts = []
        # If rotation is disabled (single-model deployment), the
        # generation path is byte-for-byte equivalent to the previous
        # code. This is the backward-compat guarantee.
        if not self._rotation_enabled:
            return self._generate_with_model(
                self._rotation_list[0],
                prompt=prompt,
                system_context=system_context,
                history=history,
                images=images,
                response_schema=response_schema,
            )
        # Rotation path: try each model in order. Skip models in
        # cooldown. On transient failure, mark and try the next. On
        # non-transient failure, raise immediately (config bugs don't
        # benefit from a different model).
        from app.llm_errors import is_transient_error
        last_exc: Optional[Exception] = None
        for model_id in self._rotation_list:
            now = time.monotonic()
            cooldown_until = self._model_cooldown_until.get(model_id, 0.0)
            if cooldown_until > now:
                # Skip; record as a "skipped (in cooldown)" attempt so
                # the rotation history shows the full picture.
                self.last_rotation_attempts.append({
                    "model": model_id,
                    "status_code": None,
                    "transient": True,
                    "error": f"in cooldown for {cooldown_until - now:.1f}s",
                    "skipped": True,
                    "tried_at": now,
                })
                continue
            try:
                result = self._generate_with_model(
                    model_id,
                    prompt=prompt,
                    system_context=system_context,
                    history=history,
                    images=images,
                    response_schema=response_schema,
                )
                # Success. Update self.model to the model that answered
                # so the brain's per-provider cooldown key and any
                # telemetry reads correctly. Also append a success
                # entry to last_rotation_attempts so the rotation
                # history shows the full picture, not just the failures.
                self.model = model_id
                self.last_rotation_attempts.append({
                    "model": model_id,
                    "status_code": 200,
                    "transient": False,
                    "error": None,
                    "skipped": False,
                    "tried_at": time.monotonic(),
                })
                return result
            except Exception as exc:
                last_exc = exc
                transient = is_transient_error(exc)
                status_code = self._extract_status_code(exc)
                self.last_rotation_attempts.append({
                    "model": model_id,
                    "status_code": status_code,
                    "transient": transient,
                    "error": str(exc),
                    "skipped": False,
                    "tried_at": time.monotonic(),
                })
                if transient:
                    # Mark this model in cooldown so subsequent
                    # requests skip it without trying.
                    self._model_cooldown_until[model_id] = (
                        time.monotonic() + self._model_cooldown_sec
                    )
                    # Continue to the next model in the rotation list.
                    continue
                # Non-transient: 401, 403, 400, schema rejection, etc.
                # Don't waste calls on other models; they won't help.
                raise
        # All models tried. Raise the LAST error. We don't wrap it in
        # a new exception type because the brain's _is_transient_error
        # already inspects str(exc) and matches on substrings like
        # "429" / "5\d\d" / "rate limit". A "rate limit" message
        # produced by the final attempt is what the brain wants to
        # see anyway, and a "non-transient" message (e.g. 401) is
        # already non-transient in the brain's view.
        assert last_exc is not None
        raise last_exc

    def _generate_with_model(
        self,
        model_id: str,
        *,
        prompt: str,
        system_context: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
        images: Optional[List[str]] = None,
        response_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Make one OpenRouter call against a specific model id.

        Raises whatever requests/JSON parsing raises; the rotation
        loop above catches and decides whether to continue.
        """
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

        payload: Dict[str, Any] = {
            "model": model_id,
            "messages": messages,
        }
        translated = self._translate_response_schema(response_schema)
        if translated is not None:
            payload["response_format"] = translated

        try:
            response = requests.post(
                self.base_url, json=payload, headers=self._headers(), timeout=self.timeout
            )
            response.raise_for_status()
        except Exception as exc:
            # Wrap the HTTPError with a uniform RuntimeError so the
            # error message has the status code embedded for the brain's
            # transient-error classifier. The brain's _safe_error
            # redacts any API key that may appear (it doesn't currently
            # but defense-in-depth matters).
            if hasattr(exc, "response") and exc.response is not None:
                status_code = getattr(exc.response, "status_code", 0)
                try:
                    body = exc.response.json() or {}
                except Exception:
                    body = {}
                err = body.get("error") or {}
                msg = str(err.get("message") or "").strip()
                if status_code == 429:
                    raise RuntimeError(
                        f"OpenRouter rate limit (429): {msg or 'too many requests'}"
                    ) from exc
                if status_code == 401:
                    raise RuntimeError("OpenRouter API key is invalid (401).") from exc
                if status_code == 402:
                    raise RuntimeError(
                        f"OpenRouter payment required (402): {msg or 'insufficient credits'}"
                    ) from exc
                if msg:
                    raise RuntimeError(f"OpenRouter {status_code}: {msg}") from exc
            # Not an HTTP error (e.g. connection error). Re-raise as-is
            # so the shared is_transient_error helper sees the original
            # exception text.
            raise

        body = response.json()
        choices = body.get("choices") or []
        if not choices:
            return ""
        msg = choices[0].get("message") or {}
        return str(msg.get("content", "") or "").strip()

    @staticmethod
    def _extract_status_code(exc: Exception) -> Optional[int]:
        """Best-effort status code extraction from a wrapped HTTPError."""
        # The wrapped RuntimeError doesn't carry the original; we
        # parse the message for "OpenRouter 4xx" or "OpenRouter 5xx"
        # patterns. The rotation loop doesn't depend on this being
        # accurate -- the brain reads the message, not this.
        text = str(exc)
        import re as _re
        m = _re.search(r"OpenRouter (\d{3})", text)
        if m:
            try:
                return int(m.group(1))
            except (ValueError, TypeError):
                return None
        return None

    def is_configured(self) -> bool:
        return bool(self.api_key)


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
        elif self.provider == "openrouter":
            self.client = OpenRouterClient(model=model)
            self.base_url = "openrouter"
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
            if self.provider == "openrouter":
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
            if fallback_to_local and self.provider in ("openai", "gemini", "openrouter"):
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

    def generate_text(
        self,
        prompt: str,
        system_context: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
        fallback_to_local: bool = True,
        response_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Helper to get full response text as a single string."""
        try:
            if hasattr(self.client, "generate_text"):
                if self.provider == "openai":
                    return self.client.generate_text(prompt=prompt, system_context=system_context, history=history)
                if self.provider == "gemini":
                    return self.client.generate_text(
                        prompt=prompt,
                        system_context=system_context,
                        response_schema=response_schema,
                    )
                if self.provider == "openrouter":
                    # OpenRouter takes the same response_schema the brain
                    # passes to Gemini; the client translates it to the
                    # OpenAI-style response_format envelope.
                    return self.client.generate_text(
                        prompt=prompt,
                        system_context=system_context,
                        history=history,
                        response_schema=response_schema,
                    )
                return self.client.generate_text(prompt=prompt, system_context=system_context)

            # Fallback for clients that only support streaming
            chunks = []
            for chunk in self.generate_response(prompt=prompt, system_context=system_context, history=history, fallback_to_local=False):
                chunks.append(chunk)
            return "".join(chunks).strip()
        except Exception as exc:
            if fallback_to_local and self.provider in ("openai", "gemini", "openrouter"):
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
        if self.provider == "openrouter":
            return bool(getattr(self.client, "api_key", "").strip())
        return True
