from __future__ import annotations

import json
import queue
import os
import random
import re
import shutil
import subprocess
import threading
import time
import calendar
import uuid
import zipfile
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

from app.automation.dispatcher import ActionDispatcher
from app.automation.registry import set_threshold_override, clear_threshold_override
from app.automation.safety import is_dangerous_text
from app.check_bedrock import check_database, check_llm, check_vector_store
from app.core.event_bus import EventBus
from app.core.notifications import Notifier
from app.database import AssistantMemory, AssistantSetting, AssistantBelief, TemporalPattern, Log, get_sync_session, log_event
from app.llm_client import AssistantLLM, GenerationInterrupted, OllamaClient, ToolCallResponse
from app.brain import SecretaryBrain
from app.memory_config import (
    CATEGORY_KEYWORDS,
    MEMORY_CATEGORY_ORDER,
    get_categories_for_text,
    should_skip_fact_extraction,
)
try:
    from app.automation.app_catalog import extract_explicit_apps, resolve_app_name
except Exception:
    extract_explicit_apps = None
    resolve_app_name = None
try:
    from app.memory_manager import MemoryManager

    MEMORY_MANAGER_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:  # pragma: no cover - runtime environment dependent
    MemoryManager = None  # type: ignore[assignment]
    MEMORY_MANAGER_IMPORT_ERROR = exc

try:
    from app.persona.engine import PersonaManager
    PERSONA_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:  # pragma: no cover - runtime environment dependent
    PersonaManager = None  # type: ignore[assignment]
    PERSONA_IMPORT_ERROR = exc

try:
    from app.persona.behavior_loop import BehaviorAnalyzer
    BEHAVIOR_ANALYZER_IMPORT_ERROR: Optional[Exception] = None
except Exception:  # pragma: no cover - runtime environment dependent
    BehaviorAnalyzer = None  # type: ignore[assignment]
from app.gui.services.assistant_service import AssistantService
from app.gui.services.automation_service import AutomationService
from app.gui.services.memory_service import MemoryService
from app.gui.services.voice_service import VoiceService
from app.llm_orchestrator import TextGenerationOrchestrator
from app.orchestrator.orchestrator import AssistantOrchestrator
from app.orchestrator.context_builder import AssistantContextBuilder
from app.orchestrator.analysis import AssistantPromptAnalyzer
from app.orchestrator.routing import AssistantRoutingEngine
from app.orchestrator.tool_flow import AssistantToolFlow
from app.orchestrator.generation import AssistantGenerationFlow
from app.orchestrator.post_generation import AssistantPostGenerationFlow
from app.orchestrator.prompt_composer import AssistantPromptComposer
from app.orchestrator.planning import AssistantExecutionPlanner
from app.orchestrator.reflection import AssistantReflectionEngine, ReflectionResult

try:
    from app.tools.definitions import *  # noqa: F401,F403 — registers tools at import
    from app.tools.registry import tool_registry
    from app.tools.executor import ToolExecutor, ToolCallResult
    NATIVE_TOOL_CALLING_AVAILABLE = True
except Exception:
    tool_registry = None  # type: ignore[assignment]
    ToolExecutor = None  # type: ignore[assignment,misc]
    ToolCallResult = None  # type: ignore[assignment,misc]
    NATIVE_TOOL_CALLING_AVAILABLE = False

try:
    from app.automation.screen_state import ScreenStateCapture, ScreenState
    SCREEN_STATE_AVAILABLE = True
except Exception:
    ScreenStateCapture = None  # type: ignore[assignment,misc]
    ScreenState = None  # type: ignore[assignment,misc]
    SCREEN_STATE_AVAILABLE = False

try:
    from app.automation.task_agent import TaskAgent, AgentResult, is_complex_task
    TASK_AGENT_AVAILABLE = True
except Exception:
    TaskAgent = None  # type: ignore[assignment,misc]
    AgentResult = None  # type: ignore[assignment,misc]
    is_complex_task = None  # type: ignore[assignment]
    TASK_AGENT_AVAILABLE = False

try:
    WAIT_CONDITIONS_AVAILABLE = True
except Exception:
    WAIT_CONDITIONS_AVAILABLE = False

try:
    from app.automation.procedure_memory import ProcedureMemory, ReplayResult
    PROCEDURE_MEMORY_AVAILABLE = True
except Exception:
    ProcedureMemory = None  # type: ignore[assignment,misc]
    ReplayResult = None  # type: ignore[assignment,misc]
    PROCEDURE_MEMORY_AVAILABLE = False

try:
    from app.documents.document_analysis import analyze_pdfs
    DOCUMENT_ANALYSIS_AVAILABLE = True
except Exception:
    analyze_pdfs = None  # type: ignore[assignment]
    DOCUMENT_ANALYSIS_AVAILABLE = False

from app.episodic.manager import create_episode, summarize_entries, list_episodes
from app.privacy.identity_store import IdentityStore
from app.privacy.placeholder import map_placeholders
from app.privacy.sensitivity import compute_privacy
from app.persona.modes import (
    PERSONA_MODE_DEFAULT,
    get_persona_mode,
    list_persona_modes as list_persona_mode_rows,
    normalize_persona_mode,
)
from app.context.manager import ContextManager
try:
    from app.context.models import ContextType
except Exception:
    ContextType = None  # type: ignore[assignment]
from dataclasses import dataclass, field

EventEmitter = Callable[[str, Dict[str, Any]], None]


def _tokenise(text: str) -> "set[str]":
    """Lowercase word-split tokeniser (used for a simple similarity check below)."""
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _jaccard_similarity(a: "set[str]", b: "set[str]") -> float:
    """Return Jaccard similarity between two token sets."""
    if not a or not b:
        return 0.0
    intersection = len(a & b)
    union = len(a | b)
    return float(intersection / union) if union else 0.0


class SecretaryService:
    DEFAULT_EVENT_TYPES = ("USER_SPOKE", "LLM_REPLIED", "ACTION_EXECUTED", "USER_NOTIFICATION")
    ASSISTANT_HISTORY_LIMIT = 200
    ASSISTANT_CONTEXT_WINDOW = 32
    ASSISTANT_UI_HISTORY_WINDOW = 60
    ASSISTANT_MEMORY_SNIPPET_LIMIT = 6
    ASSISTANT_MEMORY_CONTEXT_CHAR_LIMIT = 1400
    ASSISTANT_FILE_CONTEXT_MAX_FILES = 4
    ASSISTANT_FILE_CONTEXT_MAX_CHARS = 6000
    ASSISTANT_FILE_CONTEXT_FILE_MAX_CHARS = 2500
    ASSISTANT_FILE_HISTORY_NOTE_MAX_CHARS = 1400
    ASSISTANT_FILE_HISTORY_MARKER = "[Attached File Context]"
    ASSISTANT_FILE_PICKER_IGNORES: Tuple[str, ...] = (
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "dist",
        "build",
        "__pycache__",
        ".cache",
        ".mypy_cache",
        ".pytest_cache",
        "coverage",
    )
    ASSISTANT_MEMORY_CACHE_LIMIT = 1200
    ASSISTANT_MEMORY_SUMMARY_INTERVAL = 8
    ASSISTANT_MEMORY_SUMMARY_FACTS_PER_CATEGORY = 3
    ASSISTANT_MEMORY_SUMMARY_MAX_CATEGORIES = 6
    ASSISTANT_MEMORY_SUMMARY_MAX_CHARS = 900
    ASSISTANT_MEMORY_MEANING_INTERVAL = 50
    ASSISTANT_SEMANTIC_MEMORY_ENABLED = True
    ASSISTANT_SEMANTIC_TOP_K = 6
    ASSISTANT_SEMANTIC_MIN_SCORE = 0.35
    ASSISTANT_SEMANTIC_BOOTSTRAP_LIMIT = 300
    ASSISTANT_SEMANTIC_MEMORY_KINDS: Tuple[str, ...] = ("trait", "pattern", "moment", "belief")
    EVENT_BUS_AUTO_START_DEFAULT = True
    ONBOARDING_REQUIRED_FIELDS: Tuple[str, ...] = ("name", "goals", "routine", "focus", "tone")
    ONBOARDING_PROFILE_DEFAULT_TONE = "friendly"
    ONBOARDING_PROFILE_MAX_CHARS = 1400
    ONBOARDING_TONE_MAX_CHARS = 80
    VOICE_ACCESS_KEY_SETTING_KEY = "voice_picovoice_key"
    ROUTING_DEBUG_SETTING_KEY = "assistant_routing_debug"
    AUTOMATION_TEMPLATES_SETTING_KEY = "automation_templates"
    PERSONA_MODE_SETTING_KEY = "assistant_persona_mode"
    ASSISTANT_SESSION_CUTOFF_SETTING_KEY = "assistant_session_cutoff_at"
    PREFERRED_BROWSER_SETTING_KEY = "preferred_browser"
    PREFERRED_BROWSER_VALUES: Tuple[str, ...] = ("auto", "safari", "chrome")
    CHROME_LLM_PROVIDER_SETTING_KEY = "chrome_llm_provider"
    CHROME_LLM_PROVIDER_VALUES: Tuple[str, ...] = ("gemini", "openai", "ollama")
    TTS_BACKEND_VALUES: Tuple[str, ...] = ("auto", "coqui", "system", "none")
    TTS_BACKEND_DEFAULT = "auto"
    TTS_COQUI_MODEL_DEFAULT = "tts_models/en/vctk/vits"
    TTS_ACTIVATION_MESSAGE_DEFAULT = "Voice assistant activated and listening."
    TTS_MAX_CHARS = 800
    TTS_STREAM_MIN_CHARS = 60
    TTS_STREAM_MAX_CHARS = 220
    TTS_STREAM_MIN_SECONDS = 1.2
    MEMORY_KIND_VALUES = ("moment", "trait", "pattern", "belief", "state")
    MEMORY_SOURCE_VALUES = ("gui", "voice", "memory")
    MEMORY_UNRESTRICTED_SETTING_KEY = "assistant_memory_unrestricted"
    MEMORY_CATEGORY_ORDER = MEMORY_CATEGORY_ORDER
    MEMORY_CATEGORY_KEYWORDS = CATEGORY_KEYWORDS
    TRAIT_GROUPS: Dict[str, List[str]] = {
        "Personality": [
            "openness",
            "conscientiousness",
            "extraversion",
            "agreeableness",
            "neuroticism",
        ],
        "Behavioral Modifiers": ["verbosity", "tone", "risk_tolerance"],
    }

    def __init__(self, event_emitter: Optional[EventEmitter] = None) -> None:
        self._emit_event = event_emitter
        self._emit_lock = threading.Lock()
        self._activity_lock = threading.Lock()
        self._assistant_lock = threading.Lock()
        self._assistant_history_lock = threading.Lock()
        self._pending_voice_lock = threading.Lock()
        self._task_agent_dedup_lock = threading.Lock()
        self._closing = False

        # The automation/general local model is the biggest thing this app
        # loads (OLLAMA_MODEL_NAME -- gpt-oss:20b is ~13GB), and it defaulted to
        # OLLAMA_KEEP_ALIVE's 30m. chat_llm and coding_llm below were already
        # shortened to 5m for exactly this reason, but the largest model was
        # left squatting: on a 24GB machine 13GB held for half an hour after a
        # single automation task leaves little room for anything else.
        # Measured effect of the contention it causes: a chat turn goes 13.1s ->
        # 18.1s (1.4x) when this model is resident, because Ollama has to evict
        # and reload. Overridable via BIG_MODEL_KEEP_ALIVE.
        _big_model_keep_alive = os.getenv("BIG_MODEL_KEEP_ALIVE", "5m").strip() or "5m"
        self.ollama = OllamaClient(timeout=120, keep_alive=_big_model_keep_alive)
        self.llm = AssistantLLM()
        self._assistant_llm_mode = str(os.getenv("ASSISTANT_LLM_PROVIDER", "ollama")).strip().lower() or "ollama"
        self._assistant_cloud_provider = (
            str(os.getenv("ASSISTANT_LLM_CLOUD", "gemini")).strip().lower() or "gemini"
        )
        self._assistant_routing_debug = self._env_bool("ASSISTANT_ROUTING_DEBUG", False)
        # Same model as self.ollama above, so it needs the same short lease --
        # otherwise whichever of the two is used last pins 13GB for 30 minutes.
        self.local_llm = AssistantLLM(provider="ollama", keep_alive=_big_model_keep_alive)
        default_fast_cloud_model = "gpt-4o-mini" if self._assistant_cloud_provider == "openai" else "gemini-1.5-flash"
        default_strong_cloud_model = "gpt-4o" if self._assistant_cloud_provider == "openai" else "gemini-1.5-pro"
        self.cloud_llm = AssistantLLM(
            provider=self._assistant_cloud_provider,
            model=os.getenv("ASSISTANT_LLM_CLOUD_FAST_MODEL", default_fast_cloud_model),
        )
        self.cloud_strong_llm = AssistantLLM(
            provider=self._assistant_cloud_provider,
            model=os.getenv("ASSISTANT_LLM_CLOUD_STRONG_MODEL", default_strong_cloud_model),
        )
        # Cross-provider fallback tier (OpenRouter). Optional -- only
        # constructed if OPENROUTER_API_KEY is set AND the kill-switch
        # ASSISTANT_LLM_CLOUD_FALLBACK_ENABLED is not explicitly "false".
        # The brain uses this ONLY as a parallel fallback after both
        # Gemini tiers fail with a transient provider error, never on
        # validation failures.
        self.cloud_fallback_llm = self._build_cloud_fallback_llm()
        # Dedicated local models for plain conversation and codegen requests
        # specifically -- benchmarked this session against the single
        # default local_llm model and found real wins (faster chat, no
        # more hangs on codegen). Selected between in
        # AssistantGenerationFlow.select_plan(); every other existing
        # local_llm caller (memory extraction, Smart Builder, voice, etc.)
        # is untouched and keeps using local_llm as before.
        #
        # num_predict is raised above the global OLLAMA_NUM_PREDICT default
        # (512) -- qwen3:4b's "thinking" mode alone needs ~600+ tokens for
        # even a simple prompt, so the global budget silently truncated it
        # to an empty response. keep_alive is shortened from the global 30m
        # default so these two evict from RAM soon after idling, since a
        # session that touches automation (local_llm) + chat + coding in
        # quick succession would otherwise keep all three models resident
        # simultaneously (~19-20GB, confirmed live) with little headroom
        # left on a 24GB machine.
        self.chat_llm = AssistantLLM(
            provider="ollama",
            model=os.getenv("CHAT_MODEL", "qwen3:4b"),
            num_predict=int(os.getenv("CHAT_MODEL_NUM_PREDICT", "2048")),
            keep_alive=os.getenv("CHAT_MODEL_KEEP_ALIVE", "5m"),
        )
        self.coding_llm = AssistantLLM(
            provider="ollama",
            model=os.getenv("CODING_MODEL", "qwen2.5-coder:7b"),
            num_predict=int(os.getenv("CODING_MODEL_NUM_PREDICT", "2048")),
            keep_alive=os.getenv("CODING_MODEL_KEEP_ALIVE", "5m"),
        )
        try:
            self._system_profile = self._build_system_profile()
        except Exception as exc:
            self._system_profile = {
                "ram_gb": 0,
                "gpu_vram_gb": 0,
                "model_size_b": 0,
                "tokens_per_sec": None,
                "capability_level": 0,
                "error": str(exc),
            }
            try:
                self._append_activity(f"System profile detection failed: {exc}", level="warning")
            except Exception:
                pass
        self.dispatcher: Optional[ActionDispatcher] = None
        self.event_bus: Optional[EventBus] = None
        self.event_callbacks: Dict[str, Callable[[dict], None]] = {}
        self.persona_manager: Optional[Any] = None
        self._persona_username: str = "default"
        self._behavior_analyzer: Optional[Any] = None

        self.voice_agent: Optional[Any] = None
        self._voice_running = False
        self._voice_status = "Voice idle"
        self._pending_voice_prompts: List[str] = []
        self._voice_auto_send = True
        self._voice_speak_reply = False
        self._voice_wake_sensitivity = self._env_float("VOICE_WAKE_SENSITIVITY", 0.35, min_value=0.1, max_value=1.0)
        self._tts_backend = str(os.getenv("SECRETARY_TTS_BACKEND", self.TTS_BACKEND_DEFAULT)).strip().lower()
        if self._tts_backend not in self.TTS_BACKEND_VALUES:
            self._tts_backend = self.TTS_BACKEND_DEFAULT
        self._tts_coqui_model = (
            str(os.getenv("SECRETARY_TTS_COQUI_MODEL", self.TTS_COQUI_MODEL_DEFAULT)).strip()
            or self.TTS_COQUI_MODEL_DEFAULT
        )
        self._tts_coqui_cli = str(os.getenv("SECRETARY_TTS_COQUI_CLI", "")).strip()
        self._tts_coqui_speaker = str(os.getenv("SECRETARY_TTS_COQUI_SPEAKER", "")).strip()
        self._tts_coqui_language = str(os.getenv("SECRETARY_TTS_COQUI_LANGUAGE", "")).strip()
        self._voice_announce_on_start = self._env_bool("VOICE_ANNOUNCE_ON_START", True)
        self._voice_activation_message = (
            str(os.getenv("VOICE_ACTIVATION_MESSAGE", self.TTS_ACTIVATION_MESSAGE_DEFAULT)).strip()
            or self.TTS_ACTIVATION_MESSAGE_DEFAULT
        )
        self._tts_engine_lock = threading.Lock()
        self._coqui_engine: Optional[Any] = None
        self._coqui_init_attempted = False
        self._tts_queue: queue.Queue = queue.Queue()
        self._tts_queue_lock = threading.Lock()
        self._tts_worker_started = False
        self._tts_request_id = 0
        self._tts_process: Optional[subprocess.Popen] = None
        self._tts_process_lock = threading.Lock()
        self._voice_service = VoiceService(self)
        self._memory_service = MemoryService(self)
        self._automation_service = AutomationService(self)
        self._assistant_service = AssistantService(self)
        self._orchestrator = TextGenerationOrchestrator(self)
        self._request_orchestrator = AssistantOrchestrator(self)
        self._assistant_context_builder = AssistantContextBuilder(self)
        self._assistant_prompt_analyzer = AssistantPromptAnalyzer(
            self,
            complexity_fn=(
                is_complex_task
                if TASK_AGENT_AVAILABLE and is_complex_task is not None
                else None
            ),
        )
        self._assistant_routing_engine = AssistantRoutingEngine(self)
        self._assistant_tool_flow = AssistantToolFlow(
            self,
            complexity_fn=(
                is_complex_task
                if TASK_AGENT_AVAILABLE and is_complex_task is not None
                else None
            ),
            task_agent_available=bool(TASK_AGENT_AVAILABLE),
        )
        self.brain = SecretaryBrain(
            self,
            fast_cloud=self.cloud_llm,
            strong_cloud=self.cloud_strong_llm,
            fallback_cloud=self.cloud_fallback_llm,
            execute_action=self._execute_brain_action,
        )
        self._assistant_generation_flow = AssistantGenerationFlow(self)
        self._assistant_post_generation_flow = AssistantPostGenerationFlow(self)
        self._assistant_prompt_composer = AssistantPromptComposer(self)
        self._assistant_execution_planner = AssistantExecutionPlanner(self)
        self._assistant_reflection_engine = AssistantReflectionEngine(self)

        self._assistant_running = False
        self._assistant_use_persona = True
        self._assistant_persona_mode = normalize_persona_mode(
            os.getenv("ASSISTANT_PERSONA_MODE", PERSONA_MODE_DEFAULT)
        )
        self._preferred_browser = "auto"
        self._chrome_llm_provider = "gemini"
        self._last_assistant_response = ""
        self._assistant_cancel_event = threading.Event()
        self._assistant_history: List[Dict[str, Any]] = []
        self._assistant_plan_telemetry_lock = threading.Lock()
        self._assistant_plan_telemetry: List[Dict[str, Any]] = []
        self._task_agent_active_goals: Dict[str, float] = {}
        self._task_agent_last_goal_key: str = ""
        self._task_agent_last_completed_at: float = 0.0
        self._task_agent_last_result: Optional[Dict[str, Any]] = None
        self._task_agent_dedup_window_sec = self._env_float(
            "TASK_AGENT_DEDUP_WINDOW_SEC",
            90.0,
            min_value=5.0,
            max_value=600.0,
        )
        self._task_agent_active_ttl_sec = self._env_float(
            "TASK_AGENT_ACTIVE_TTL_SEC",
            180.0,
            min_value=10.0,
            max_value=1800.0,
        )
        self._assistant_session_cutoff_at: Optional[datetime] = None
        self._project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        self._assistant_memory_enabled = False
        self._assistant_memory_cache_lock = threading.Lock()
        self._assistant_memory_cache: List[Dict[str, Any]] = []
        self._assistant_memory_user = os.getenv("ASSISTANT_MEMORY_USER", "default").strip() or "default"
        self._assistant_settings_enabled = False
        self._assistant_memory_unrestricted = True
        self._saved_voice_access_key = ""
        self._assistant_privacy_mode = str(os.getenv("ASSISTANT_PRIVACY_MODE", "balanced")).strip().lower()
        if self._assistant_privacy_mode not in ("strict", "balanced", "cloud"):
            self._assistant_privacy_mode = "balanced"
        self._assistant_context_window = self._env_int(
            "ASSISTANT_CONTEXT_WINDOW",
            self.ASSISTANT_CONTEXT_WINDOW,
            min_value=4,
            max_value=200,
        )
        self._assistant_memory_snippet_limit = self._env_int(
            "ASSISTANT_MEMORY_SNIPPET_LIMIT",
            self.ASSISTANT_MEMORY_SNIPPET_LIMIT,
            min_value=2,
            max_value=40,
        )
        self._assistant_memory_context_char_limit = self._env_int(
            "ASSISTANT_MEMORY_CONTEXT_CHAR_LIMIT",
            self.ASSISTANT_MEMORY_CONTEXT_CHAR_LIMIT,
            min_value=400,
            max_value=8000,
        )
        self._assistant_file_context_max_files = self._env_int(
            "ASSISTANT_FILE_CONTEXT_MAX_FILES",
            self.ASSISTANT_FILE_CONTEXT_MAX_FILES,
            min_value=0,
            max_value=40,
        )
        self._assistant_file_context_max_chars = self._env_int(
            "ASSISTANT_FILE_CONTEXT_MAX_CHARS",
            self.ASSISTANT_FILE_CONTEXT_MAX_CHARS,
            min_value=200,
            max_value=20000,
        )
        self._assistant_file_context_file_max_chars = self._env_int(
            "ASSISTANT_FILE_CONTEXT_FILE_MAX_CHARS",
            self.ASSISTANT_FILE_CONTEXT_FILE_MAX_CHARS,
            min_value=200,
            max_value=20000,
        )
        self._assistant_auto_continue = self._env_bool("ASSISTANT_AUTO_CONTINUE", True)
        self._assistant_auto_continue_max = self._env_int(
            "ASSISTANT_AUTO_CONTINUE_MAX",
            1,
            min_value=0,
            max_value=4,
        )
        self._assistant_memory_cache_limit = self._env_int(
            "ASSISTANT_MEMORY_CACHE_LIMIT",
            self.ASSISTANT_MEMORY_CACHE_LIMIT,
            min_value=100,
            max_value=5000,
        )
        self._assistant_memory_summary_interval = self._env_int(
            "ASSISTANT_MEMORY_SUMMARY_INTERVAL",
            self.ASSISTANT_MEMORY_SUMMARY_INTERVAL,
            min_value=2,
            max_value=100,
        )
        self._assistant_memory_summary_facts_per_category = self._env_int(
            "ASSISTANT_MEMORY_SUMMARY_FACTS_PER_CATEGORY",
            self.ASSISTANT_MEMORY_SUMMARY_FACTS_PER_CATEGORY,
            min_value=1,
            max_value=8,
        )
        self._assistant_memory_summary_max_categories = self._env_int(
            "ASSISTANT_MEMORY_SUMMARY_MAX_CATEGORIES",
            self.ASSISTANT_MEMORY_SUMMARY_MAX_CATEGORIES,
            min_value=2,
            max_value=12,
        )
        self._assistant_memory_summary_max_chars = self._env_int(
            "ASSISTANT_MEMORY_SUMMARY_MAX_CHARS",
            self.ASSISTANT_MEMORY_SUMMARY_MAX_CHARS,
            min_value=300,
            max_value=2400,
        )
        self._assistant_semantic_memory_enabled = self._env_bool(
            "ASSISTANT_SEMANTIC_MEMORY_ENABLED",
            self.ASSISTANT_SEMANTIC_MEMORY_ENABLED,
        )
        self._assistant_semantic_top_k = self._env_int(
            "ASSISTANT_SEMANTIC_TOP_K",
            self.ASSISTANT_SEMANTIC_TOP_K,
            min_value=1,
            max_value=30,
        )
        self._assistant_semantic_min_score = self._env_float(
            "ASSISTANT_SEMANTIC_MIN_SCORE",
            self.ASSISTANT_SEMANTIC_MIN_SCORE,
            min_value=0.0,
            max_value=1.0,
        )
        self._assistant_semantic_bootstrap_limit = self._env_int(
            "ASSISTANT_SEMANTIC_BOOTSTRAP_LIMIT",
            self.ASSISTANT_SEMANTIC_BOOTSTRAP_LIMIT,
            min_value=20,
            max_value=3000,
        )
        self._assistant_semantic_memory_lock = threading.Lock()
        self._assistant_semantic_memory: Optional[Any] = None
        self._assistant_semantic_init_attempted = False
        self._assistant_semantic_index_kinds = list(self.ASSISTANT_SEMANTIC_MEMORY_KINDS)
        self._assistant_last_summary_user_count = 0
        self._event_bus_auto_start = self._env_bool("EVENT_BUS_AUTO_START", self.EVENT_BUS_AUTO_START_DEFAULT)
        self._onboarding_profile_lock = threading.Lock()
        self._onboarding_profile: Dict[str, str] = self._empty_onboarding_profile()
        self._onboarding_completed = False

        self._last_health_results: Dict[str, bool] = {
            "LLM": False,
            "PostgreSQL": False,
            "Qdrant": False,
        }
        self._last_event: str = "-"
        self._new_event_counter = 0
        self._activity: List[Dict[str, Any]] = []
        try:
            self._ensure_assistant_settings_table()
            self._assistant_settings_enabled = True
            self._load_saved_voice_access_key()
            self._load_assistant_routing_debug()
            self._load_assistant_memory_unrestricted()
            self._load_assistant_persona_mode()
            self._load_assistant_session_cutoff()
            self._load_preferred_browser()
            self._load_chrome_llm_provider()
        except Exception as exc:
            self._assistant_settings_enabled = False
            self._saved_voice_access_key = ""
            self._append_activity(
                "Assistant settings storage unavailable. Some preferences are session-only.",
                level="warning",
            )
            self._append_activity(f"Settings store error: {exc}", level="warning")
        try:
            self._ensure_assistant_memory_table()
            self._assistant_memory_enabled = True
            self._load_assistant_history_from_store()
        except Exception as exc:
            self._assistant_memory_enabled = False
            self._append_activity(
                "Assistant persistent memory unavailable. Falling back to session-only context.",
                level="error",
            )
            self._append_activity(f"Memory store error: {exc}", level="error")
            self._refresh_onboarding_profile_from_cache()
        if self._assistant_semantic_memory_enabled and MEMORY_MANAGER_IMPORT_ERROR is not None:
            self._assistant_semantic_memory_enabled = False
            self._append_activity(
                f"Semantic memory module unavailable ({MEMORY_MANAGER_IMPORT_ERROR}). "
                "Set ASSISTANT_SEMANTIC_MEMORY_ENABLED=false to hide this message.",
                level="info",
            )
        if self._assistant_memory_enabled and self._assistant_semantic_memory_enabled:
            self._bootstrap_semantic_index_async()
        if self._event_bus_auto_start:
            try:
                self.start_event_bus()
            except Exception as exc:
                self._append_activity(f"Event bus auto-start failed: {exc}", level="error")
        threading.Thread(target=self.run_health_check, daemon=True).start()
        self._notifier: Optional[Notifier] = None
        self._notifier_bus_ref: Any = None
        self._start_proactive_notifications()
        self._append_activity("Electron bridge service initialized.")
        self._avg_local_latency = 0.0
        self._avg_cloud_latency = 0.0
        self._avg_local_tps = 0.0
        self._avg_cloud_tps = 0.0
        self._local_tokens_today = 0.0
        self._cloud_tokens_today = 0.0
        self._automation_templates_lock = threading.Lock()
        self._automation_templates: List[Dict[str, Any]] = []
        try:
            self._load_automation_templates()
        except Exception:
            self._automation_templates = []
        self._agent_manager = AgentManager(service=self)
        self._last_challenge_index = -20 # Initialize to allow first challenge
        try:
            self._agent_manager.load()
            self._agent_manager.start_schedulers()
        except Exception:
            pass
        try:
            self._context_manager = ContextManager(agent_manager=self._agent_manager)
        except Exception:
            self._context_manager = None

    # ------------------------------------------------------------------
    # Core helpers/state
    # ------------------------------------------------------------------
    def _emit(self, event_name: str, payload: Dict[str, Any]) -> None:
        if self._emit_event is None:
            return
        with self._emit_lock:
            self._emit_event(event_name, payload)

    def _append_activity(self, message: str, level: str = "info") -> None:
        item = {
            "timestamp": datetime.now().strftime("%H:%M:%S"),
            "message": message,
            "level": level,
        }
        with self._activity_lock:
            self._activity.append(item)
            if len(self._activity) > 1000:
                self._activity = self._activity[-1000:]
        self._emit("activity", item)
        try:
            if not hasattr(self, "_plan_cache"):
                self._plan_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        except Exception:
            pass

    def _record_assistant_plan_telemetry(self, payload: Dict[str, Any]) -> None:
        data = dict(payload or {})
        with self._assistant_plan_telemetry_lock:
            self._assistant_plan_telemetry.append(data)
            if len(self._assistant_plan_telemetry) > 1000:
                self._assistant_plan_telemetry = self._assistant_plan_telemetry[-1000:]
        try:
            log_event("info", "assistant_plan_telemetry", data)
        except Exception:
            pass

    @classmethod
    def default_persona_values(cls) -> Dict[str, float]:
        values: Dict[str, float] = {}
        for traits in cls.TRAIT_GROUPS.values():
            for trait in traits:
                values[trait] = 0.5
        return values

    @staticmethod
    def _env_int(name: str, default: int, min_value: int = 1, max_value: int = 10000) -> int:
        raw = os.getenv(name, "")
        if raw is None or not str(raw).strip():
            return int(default)
        try:
            parsed = int(str(raw).strip())
        except Exception:
            return int(default)
        return max(min_value, min(parsed, max_value))

    @staticmethod
    def _env_float(name: str, default: float, min_value: float = 0.0, max_value: float = 1.0) -> float:
        raw = os.getenv(name, "")
        if raw is None or not str(raw).strip():
            return float(default)
        try:
            parsed = float(str(raw).strip())
        except Exception:
            return float(default)
        return max(min_value, min(parsed, max_value))

    @staticmethod
    def _env_bool(name: str, default: bool) -> bool:
        raw = os.getenv(name, "")
        if raw is None or not str(raw).strip():
            return bool(default)
        lowered = str(raw).strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off"):
            return False
        return bool(default)

    @staticmethod
    def _env_int_optional(name: str) -> Optional[int]:
        raw = os.getenv(name, "")
        if raw is None or not str(raw).strip():
            return None
        try:
            parsed = int(str(raw).strip())
        except Exception:
            return None
        return parsed if parsed > 0 else None

    def _build_cloud_fallback_llm(self) -> Optional[AssistantLLM]:
        """Construct the cross-provider fallback tier (OpenRouter) or return None.

        Conditions for the fallback to be active:
          - OPENROUTER_API_KEY is set in the environment
          - ASSISTANT_LLM_CLOUD_FALLBACK_ENABLED is not explicitly "false"
            (defaults to enabled when the key is set)

        If either condition fails, returns None. The brain treats None
        as "no fallback configured" and behaves exactly as before.
        """
        try:
            kill_switch = self._env_bool("ASSISTANT_LLM_CLOUD_FALLBACK_ENABLED", True)
        except Exception:
            kill_switch = True
        if not kill_switch:
            return None
        if not (os.getenv("OPENROUTER_API_KEY", "").strip()):
            return None
        return AssistantLLM(provider="openrouter")

    @staticmethod
    def _now_local() -> datetime:
        return datetime.now().astimezone()

    def _current_time_context(self) -> str:
        now = self._now_local()
        tz_name = now.tzname() or "local"
        offset = now.strftime("%z")
        offset_fmt = offset[:3] + ":" + offset[3:] if offset else ""
        return f"Current time: {now.strftime('%Y-%m-%d %H:%M')} ({tz_name} {offset_fmt})"

    @staticmethod
    def _parse_datetime(value: Any) -> Optional[datetime]:
        if isinstance(value, datetime):
            return value
        if isinstance(value, str) and value:
            raw = value.strip()
            if raw.endswith("Z"):
                raw = raw[:-1] + "+00:00"
            try:
                return datetime.fromisoformat(raw)
            except Exception:
                return None
        return None

    @staticmethod
    def _format_datetime(value: Optional[datetime]) -> str:
        if not value:
            return ""
        try:
            return value.astimezone().strftime("%Y-%m-%d %H:%M")
        except Exception:
            return value.strftime("%Y-%m-%d %H:%M")

    @staticmethod
    def _shift_months(base_date: datetime, delta: int) -> datetime:
        month = base_date.month - 1 + delta
        year = base_date.year + month // 12
        month = month % 12 + 1
        day = min(base_date.day, calendar.monthrange(year, month)[1])
        return base_date.replace(year=year, month=month, day=day)

    def _extract_mentioned_dates(self, text: str) -> List[str]:
        if not text:
            return []
        now = self._now_local()
        lowered = text.lower()
        dates: List[datetime] = []

        def _add(d: datetime) -> None:
            dates.append(d)

        if re.search(r"\btoday\b", lowered):
            _add(now)
        if re.search(r"\byesterday\b", lowered):
            _add(now - timedelta(days=1))
        if re.search(r"\btomorrow\b", lowered):
            _add(now + timedelta(days=1))
        if re.search(r"\blast night\b", lowered):
            _add(now - timedelta(days=1))
        if re.search(r"\bthis (morning|afternoon|evening)\b", lowered):
            _add(now)
        if re.search(r"\btonight\b", lowered):
            _add(now)
        if re.search(r"\blast week\b", lowered):
            _add(now - timedelta(days=7))
        if re.search(r"\bnext week\b", lowered):
            _add(now + timedelta(days=7))
        if re.search(r"\bthis week\b", lowered):
            _add(now)
        if re.search(r"\blast month\b", lowered):
            _add(self._shift_months(now, -1))
        if re.search(r"\bnext month\b", lowered):
            _add(self._shift_months(now, 1))
        if re.search(r"\bthis month\b", lowered):
            _add(now)
        if re.search(r"\blast year\b", lowered):
            try:
                _add(now.replace(year=now.year - 1))
            except Exception:
                _add(now - timedelta(days=365))
        if re.search(r"\bnext year\b", lowered):
            try:
                _add(now.replace(year=now.year + 1))
            except Exception:
                _add(now + timedelta(days=365))

        for match in re.finditer(r"\b(20\d{2})-(\d{2})-(\d{2})\b", text):
            try:
                y, m, d = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
                _add(datetime(y, m, d, tzinfo=now.tzinfo))
            except Exception:
                pass

        for match in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", text):
            try:
                m, d, y = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
                if y < 100:
                    y += 2000
                _add(datetime(y, m, d, tzinfo=now.tzinfo))
            except Exception:
                pass

        month_map = {
            "jan": 1, "january": 1,
            "feb": 2, "february": 2,
            "mar": 3, "march": 3,
            "apr": 4, "april": 4,
            "may": 5,
            "jun": 6, "june": 6,
            "jul": 7, "july": 7,
            "aug": 8, "august": 8,
            "sep": 9, "sept": 9, "september": 9,
            "oct": 10, "october": 10,
            "nov": 11, "november": 11,
            "dec": 12, "december": 12,
        }
        month_pattern = r"\b(" + "|".join(month_map.keys()) + r")\s+(\d{1,2})(?:,?\s*(\d{4}))?\b"
        for match in re.finditer(month_pattern, lowered):
            try:
                month_name = match.group(1)
                day = int(match.group(2))
                year = int(match.group(3)) if match.group(3) else now.year
                month = month_map.get(month_name[:3], month_map.get(month_name, now.month))
                _add(datetime(year, month, day, tzinfo=now.tzinfo))
            except Exception:
                pass

        if not dates:
            return []
        seen: set[str] = set()
        results: List[str] = []
        for dt in sorted(dates, key=lambda x: x.date()):
            key = dt.date().isoformat()
            if key in seen:
                continue
            seen.add(key)
            results.append(key)
        return results

    @classmethod
    def _normalize_memory_kind(cls, value: Any) -> str:
        kind = str(value or "moment").strip().lower() or "moment"
        # Backward compatibility for enums or old data
        if kind == "chat": return "moment"
        if kind == "fact": return "trait"
        if kind == "summary": return "pattern"
        
        if kind not in cls.MEMORY_KIND_VALUES:
            return "moment"
        return kind

    @classmethod
    def _normalize_memory_source(cls, value: Any) -> str:
        source = str(value or "gui").strip().lower() or "gui"
        if source not in cls.MEMORY_SOURCE_VALUES:
            return "gui"
        return source

    @classmethod
    def _normalize_memory_categories(cls, raw_categories: Any) -> List[str]:
        if not isinstance(raw_categories, (list, tuple)):
            return []
        categories: List[str] = []
        for item in raw_categories:
            token = re.sub(r"[^a-z0-9_]+", "_", str(item or "").strip().lower()).strip("_")
            if not token:
                continue
            if token in categories:
                continue
            categories.append(token)
            if len(categories) >= 6:
                break
        return categories

    @staticmethod
    def _collapse_text(value: str) -> str:
        return re.sub(r"\s+", " ", (value or "").strip())

    def _extract_file_references(self, prompt: str) -> Tuple[str, List[str]]:
        text = str(prompt or "")
        if not text or self._assistant_file_context_max_files <= 0:
            return text, []
        file_matches = re.findall(r"@file\(([^)]+)\)", text)
        files_matches = re.findall(r"@files\(([^)]+)\)", text)
        paths: List[str] = []
        for item in file_matches:
            cleaned = str(item or "").strip()
            if cleaned:
                paths.append(cleaned)
        for item in files_matches:
            chunk = str(item or "")
            for token in chunk.split(","):
                cleaned = token.strip()
                if cleaned:
                    paths.append(cleaned)
        cleaned_text = re.sub(r"\s*@files\([^)]+\)\s*", " ", text)
        cleaned_text = re.sub(r"\s*@file\([^)]+\)\s*", " ", cleaned_text)
        cleaned_text = re.sub(r"\s+", " ", cleaned_text).strip()
        return cleaned_text, paths

    def _resolve_context_path(self, raw_path: str) -> Optional[Tuple[str, bool]]:
        cleaned = str(raw_path or "").strip().strip('"').strip("'")
        if not cleaned:
            return None
        expanded = os.path.expanduser(cleaned)
        if not os.path.isabs(expanded):
            expanded = os.path.abspath(os.path.join(self._project_root, expanded))
        normalized = os.path.abspath(expanded)
        if os.path.isdir(normalized):
            return normalized, True
        if os.path.isfile(normalized):
            return normalized, False
        self._append_activity(f"Skipped missing path: {cleaned}", level="warning")
        return None

    def _read_file_context(self, path: str, max_chars: int) -> str:
        suffix = os.path.splitext(path)[1].lower()
        specialized_readers = {
            ".docx": self._read_docx_context,
            ".pdf": self._read_pdf_context,
            ".rtf": self._read_rtf_context,
        }
        reader = specialized_readers.get(suffix)
        if reader is not None:
            return reader(path, max_chars).strip()
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                payload = handle.read(max_chars + 1)
        except Exception as exc:
            self._append_activity(f"Failed to read file {path}: {exc}", level="warning")
            return ""
        return self._truncate_file_context(payload, max_chars)

    @staticmethod
    def _truncate_file_context(payload: str, max_chars: int) -> str:
        if len(payload) > max_chars:
            payload = payload[:max_chars].rstrip()
            payload = f"{payload}\n[truncated]"
        return payload.strip()

    @staticmethod
    def _xml_local_name(tag: str) -> str:
        if "}" in tag:
            return tag.rsplit("}", 1)[-1]
        return tag

    def _read_docx_context(self, path: str, max_chars: int) -> str:
        try:
            with zipfile.ZipFile(path) as archive:
                xml_payload = archive.read("word/document.xml")
        except Exception as exc:
            self._append_activity(f"Failed to read Word document {path}: {exc}", level="warning")
            return ""

        try:
            root = ET.fromstring(xml_payload)
        except ET.ParseError as exc:
            self._append_activity(f"Failed to parse Word document {path}: {exc}", level="warning")
            return ""

        paragraphs: List[str] = []
        current_parts: List[str] = []
        for node in root.iter():
            local_name = self._xml_local_name(node.tag)
            if local_name == "p":
                if current_parts:
                    paragraph = "".join(current_parts).strip()
                    if paragraph:
                        paragraphs.append(paragraph)
                    current_parts = []
                continue
            if local_name == "t":
                if node.text:
                    current_parts.append(node.text)
                continue
            if local_name == "tab":
                current_parts.append("\t")
                continue
            if local_name in {"br", "cr"}:
                current_parts.append("\n")
        if current_parts:
            paragraph = "".join(current_parts).strip()
            if paragraph:
                paragraphs.append(paragraph)

        payload = "\n".join(paragraphs)
        payload = re.sub(r"\n{3,}", "\n\n", payload)
        return self._truncate_file_context(payload, max_chars)

    def _read_pdf_context(self, path: str, max_chars: int) -> str:
        try:
            from pypdf import PdfReader  # type: ignore
        except Exception:
            return ""

        try:
            reader = PdfReader(path)
        except Exception as exc:
            self._append_activity(f"Failed to open PDF {path}: {exc}", level="warning")
            return ""

        parts: List[str] = []
        total_chars = 0
        for page in reader.pages:
            try:
                text = str(page.extract_text() or "").strip()
            except Exception:
                continue
            if not text:
                continue
            parts.append(text)
            total_chars += len(text) + 1
            if total_chars >= max_chars:
                break
        payload = "\n".join(parts)
        return self._truncate_file_context(payload, max_chars)

    def _read_rtf_context(self, path: str, max_chars: int) -> str:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                payload = handle.read((max_chars * 4) + 1)
        except Exception as exc:
            self._append_activity(f"Failed to read RTF file {path}: {exc}", level="warning")
            return ""

        payload = payload.replace("\\par", "\n")
        payload = re.sub(r"\\'[0-9a-fA-F]{2}", " ", payload)
        payload = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", payload)
        payload = payload.replace("{", "").replace("}", "")
        payload = re.sub(r"\n{3,}", "\n\n", payload)
        payload = re.sub(r"[ \t]+\n", "\n", payload)
        payload = re.sub(r"[ \t]{2,}", " ", payload)
        return self._truncate_file_context(payload, max_chars)

    def _iter_directory_files(self, directory: str) -> List[str]:
        files: List[str] = []
        for root, dirnames, filenames in os.walk(directory):
            dirnames[:] = [
                name
                for name in dirnames
                if not name.startswith(".") and name not in self.ASSISTANT_FILE_PICKER_IGNORES
            ]
            for filename in filenames:
                if filename.startswith("."):
                    continue
                full_path = os.path.join(root, filename)
                files.append(full_path)
                if len(files) >= self._assistant_file_context_max_files:
                    return files
        return files

    def _build_file_context(self, raw_paths: List[str]) -> Optional[str]:
        if not raw_paths or self._assistant_file_context_max_files <= 0:
            return None
        blocks: List[str] = []
        total_chars = 0
        seen: set = set()
        for raw in raw_paths:
            if len(blocks) >= self._assistant_file_context_max_files:
                break
            resolved_entry = self._resolve_context_path(raw)
            if not resolved_entry:
                continue
            resolved, is_dir = resolved_entry
            targets = [resolved]
            if is_dir:
                targets = self._iter_directory_files(resolved)
            for target in targets:
                if len(blocks) >= self._assistant_file_context_max_files:
                    break
                if target in seen:
                    continue
                seen.add(target)
                content = self._read_file_context(target, self._assistant_file_context_file_max_chars)
                if not content:
                    continue
                rel_path = (
                    os.path.relpath(target, self._project_root)
                    if target.startswith(self._project_root)
                    else target
                )
                block = f"File context: {rel_path}\n{content}"
                remaining = self._assistant_file_context_max_chars - total_chars
                if remaining <= 0:
                    break
                if len(block) > remaining:
                    block = block[:remaining].rstrip()
                    block = f"{block}\n[truncated]"
                blocks.append(block)
                total_chars += len(block)
        if not blocks:
            return None
        return "\n\n".join(blocks)

    def _format_context_display_path(self, path: str) -> str:
        normalized = os.path.abspath(str(path or "").strip())
        if normalized.startswith(self._project_root):
            return os.path.relpath(normalized, self._project_root)
        return normalized

    def _build_attachment_instruction(self, raw_paths: List[str], file_context: Optional[str]) -> Optional[str]:
        if not file_context:
            return None
        labels: List[str] = []
        seen: set = set()
        for raw in raw_paths or []:
            resolved_entry = self._resolve_context_path(str(raw))
            if not resolved_entry:
                continue
            label = self._format_context_display_path(resolved_entry[0])
            if label in seen:
                continue
            labels.append(label)
            seen.add(label)
            if len(labels) >= self._assistant_file_context_max_files:
                break
        label_text = ", ".join(labels) if labels else "the attached file content"
        return (
            "[Attached File Guidance]\n"
            f"The user attached file context for this turn ({label_text}). "
            "Base your answer primarily on that attached content. "
            "Do not ignore it in favor of unrelated memory or prior conversation. "
            "If the user's prompt is brief or vague, treat it as a request to read and react to the attached file. "
            "If the attachment is unreadable or insufficient, say that directly."
        )

    def _build_attachment_history_note(self, raw_paths: List[str], file_context: Optional[str]) -> Optional[str]:
        if not file_context:
            return None
        excerpt = self._truncate_file_context(file_context, self.ASSISTANT_FILE_HISTORY_NOTE_MAX_CHARS)
        if not excerpt:
            return None
        labels: List[str] = []
        seen: set = set()
        for raw in raw_paths or []:
            resolved_entry = self._resolve_context_path(str(raw))
            if not resolved_entry:
                continue
            label = self._format_context_display_path(resolved_entry[0])
            if label in seen:
                continue
            labels.append(label)
            seen.add(label)
            if len(labels) >= self._assistant_file_context_max_files:
                break
        lines = [
            self.ASSISTANT_FILE_HISTORY_MARKER,
            "Use this attached-file context for follow-up questions in the current session.",
        ]
        if labels:
            lines.append(f"Attached paths: {', '.join(labels)}")
        lines.append(excerpt)
        return "\n".join(lines)

    @classmethod
    def _history_has_attachment_context(cls, history: Optional[List[Dict[str, str]]]) -> bool:
        for item in history or []:
            role = str(item.get("role", "")).strip().lower()
            content = str(item.get("content", "")).strip()
            if role == "system" and cls.ASSISTANT_FILE_HISTORY_MARKER in content:
                return True
        return False

    @staticmethod
    def _prompt_requests_memory_blend(prompt: str) -> bool:
        lowered = str(prompt or "").strip().lower()
        if not lowered:
            return False
        memory_terms = (
            "based on what you know",
            "from what you know",
            "from memory",
            "what do you remember",
            "remember about me",
            "compare to earlier",
            "compared to earlier",
            "previous chats",
            "previous conversation",
            "our chats",
            "along with what you know",
        )
        return any(term in lowered for term in memory_terms)

    def list_project_entries(self, path: str = "", kind: str = "all") -> Dict[str, Any]:
        raw_path = str(path or "").strip()
        root = os.path.abspath(os.path.expanduser("~"))
        if not raw_path:
            resolved = root
        else:
            expanded = os.path.expanduser(raw_path)
            if not os.path.isabs(expanded):
                expanded = os.path.abspath(os.path.join(root, expanded))
            resolved = os.path.abspath(expanded)
        if not os.path.isdir(resolved):
            raise ValueError("path must be a directory")
        cleaned_kind = str(kind or "all").strip().lower() or "all"
        if cleaned_kind not in ("all", "file", "dir"):
            cleaned_kind = "all"
        entries: List[Dict[str, Any]] = []
        for name in sorted(os.listdir(resolved)):
            if name.startswith(".") or name in self.ASSISTANT_FILE_PICKER_IGNORES:
                continue
            full_path = os.path.join(resolved, name)
            is_dir = os.path.isdir(full_path)
            if cleaned_kind == "file" and is_dir:
                continue
            if cleaned_kind == "dir" and not is_dir:
                continue
            entries.append({"name": name, "path": full_path, "is_dir": is_dir})
        entries.sort(key=lambda item: (not item.get("is_dir", False), str(item.get("name", "")).lower()))
        return {"root": root, "path": resolved, "entries": entries}

    @classmethod
    def _empty_onboarding_profile(cls) -> Dict[str, str]:
        return {
            "name": "",
            "goals": "",
            "routine": "",
            "focus": "",
            "tone": cls.ONBOARDING_PROFILE_DEFAULT_TONE,
        }

    @classmethod
    def _normalize_onboarding_text(cls, value: Any, max_chars: int = ONBOARDING_PROFILE_MAX_CHARS) -> str:
        text = cls._collapse_text(str(value or ""))
        if not text:
            return ""
        return text[:max_chars].strip()

    @classmethod
    def _normalize_onboarding_tone(cls, value: Any) -> str:
        tone = cls._collapse_text(str(value or "")).lower()
        if not tone:
            return cls.ONBOARDING_PROFILE_DEFAULT_TONE
        return tone[: cls.ONBOARDING_TONE_MAX_CHARS].strip()

    @classmethod
    def _normalize_onboarding_goals(cls, value: Any) -> str:
        if isinstance(value, (list, tuple)):
            tokens: List[str] = []
            seen_tokens: set[str] = set()
            for raw_item in value:
                clean = cls._normalize_onboarding_text(raw_item, max_chars=220)
                if not clean:
                    continue
                lowered = clean.lower()
                if lowered in seen_tokens:
                    continue
                tokens.append(clean)
                seen_tokens.add(lowered)
                if len(tokens) >= 8:
                    break
            if not tokens:
                return ""
            return cls._normalize_onboarding_text("; ".join(tokens))
        return cls._normalize_onboarding_text(value)

    @classmethod
    def _onboarding_completed_from_profile(cls, profile: Dict[str, Any]) -> bool:
        for field in cls.ONBOARDING_REQUIRED_FIELDS:
            value = cls._collapse_text(str(profile.get(field, "")))
            if not value:
                return False
        return True

    @staticmethod
    def _onboarding_summary_key(field: str) -> str:
        clean_field = re.sub(r"[^a-z0-9_]+", "_", str(field or "").strip().lower()).strip("_")
        return f"onboarding:{clean_field}" if clean_field else ""

    @staticmethod
    def _onboarding_field_from_summary_key(summary_key: str) -> str:
        clean_key = str(summary_key or "").strip().lower()
        if not clean_key.startswith("onboarding:"):
            return ""
        return clean_key.split(":", 1)[1].strip()

    @classmethod
    def _categorize_text(cls, value: str) -> List[str]:
        return get_categories_for_text(cls._collapse_text(value))

    def _extract_structured_facts(self, prompt: str) -> List[Tuple[str, List[str]]]:
        """
        Uses LLM to extract clean, canonical user traits/facts from user text.
        Returns: [(fact_text, categories_list), ...]
        """
        if should_skip_fact_extraction(prompt):
            return []

        extract_prompt = (
            "Extract clean, canonical user traits or facts from the following text. "
            "Convert raw statements into stable 'observed' characteristics. \n"
            "Example: 'i need therapy' -> ('User is seeking mental health support', ['health', 'wellbeing']) \n"
            "Example: 'Remind me to study on June 17' -> ('User has a study session on June 17', ['studies', 'goals']) \n\n"
            f"Text: \"{prompt}\" \n\n"
            "Return a JSON list of objects: [{\"fact\": \"...\", \"categories\": [...]}]"
        )

        try:
            response = ""
            for chunk in self.local_llm.generate_response(extract_prompt, system_context="You are a trait extraction engine. Be concise and canonical.", format="json"):
                response += chunk
                if len(response) > 1500:
                    break

            json_match = re.search(r"\[.*\]", response, re.DOTALL)
            if json_match:
                data = json.loads(json_match.group(0))
                if isinstance(data, list):
                    return [(item.get("fact", ""), item.get("categories", [])) for item in data if item.get("fact")]
        except:
            pass
        
        return []

    @classmethod
    def _memory_cache_entry_from_row(cls, row: AssistantMemory) -> Optional[Dict[str, Any]]:
        role = (row.role or "").strip().lower()
        content = (row.content or "").strip()
        if role not in ("user", "assistant", "system") or not content:
            return None
        metadata = row.extra_metadata if isinstance(row.extra_metadata, dict) else {}
        source = cls._normalize_memory_source(metadata.get("source", "gui"))
        memory_kind = cls._normalize_memory_kind(metadata.get("memory_kind", "chat"))
        categories = cls._normalize_memory_categories(metadata.get("categories", []))
        summary_key = str(metadata.get("summary_key", "")).strip().lower()
        try:
            importance = int(row.importance if row.importance is not None else metadata.get("importance", 0))
        except Exception:
            importance = 0
        
        confidence = float(row.confidence if row.confidence is not None else metadata.get("confidence", 0.5))
        is_outdated = bool(row.is_outdated if row.is_outdated is not None else metadata.get("is_outdated", False))

        return {
            "id": row.id,
            "role": role,
            "content": content,
            "source": source,
            "memory_kind": memory_kind,
            "categories": categories,
            "summary_key": summary_key,
            "importance": max(0, importance),
            "confidence": confidence,
            "is_outdated": is_outdated,
            "metadata": metadata,
            "created_at": row.created_at,
            "timestamp": str(metadata.get("timestamp") or ""),
            "date_key": str(metadata.get("date_key") or ""),
            "mentioned_dates": metadata.get("mentioned_dates") if isinstance(metadata.get("mentioned_dates"), list) else [],
        }

    def _get_memory_cache_snapshot(self) -> List[Dict[str, Any]]:
        with self._assistant_memory_cache_lock:
            return list(self._assistant_memory_cache)

    def _set_memory_cache(self, rows: List[Dict[str, Any]]) -> None:
        with self._assistant_memory_cache_lock:
            self._assistant_memory_cache = rows[-self._assistant_memory_cache_limit :]

    def _append_memory_cache_entry(self, entry: Dict[str, Any]) -> None:
        if not entry:
            return
        with self._assistant_memory_cache_lock:
            self._assistant_memory_cache.append(entry)
            if len(self._assistant_memory_cache) > self._assistant_memory_cache_limit:
                self._assistant_memory_cache = self._assistant_memory_cache[-self._assistant_memory_cache_limit :]

    def _replace_memory_cache_entry(self, entry: Dict[str, Any]) -> None:
        if not entry:
            return
        entry_id = int(entry.get("id") or 0)
        if entry_id <= 0:
            self._append_memory_cache_entry(entry)
            return

        with self._assistant_memory_cache_lock:
            replaced = False
            for idx, row in enumerate(self._assistant_memory_cache):
                if int(row.get("id") or 0) == entry_id:
                    self._assistant_memory_cache[idx] = entry
                    replaced = True
                    break
            if not replaced:
                self._assistant_memory_cache.append(entry)
            if len(self._assistant_memory_cache) > self._assistant_memory_cache_limit:
                self._assistant_memory_cache = self._assistant_memory_cache[-self._assistant_memory_cache_limit :]

    def _get_semantic_memory_manager(self) -> Optional[Any]:
        if not self._assistant_semantic_memory_enabled or MemoryManager is None:
            return None

        with self._assistant_semantic_memory_lock:
            if self._assistant_semantic_memory is not None:
                return self._assistant_semantic_memory
            if self._assistant_semantic_init_attempted:
                return None
            self._assistant_semantic_init_attempted = True

            try:
                manager = MemoryManager()
            except Exception as exc:
                self._assistant_semantic_memory_enabled = False
                self._append_activity(
                    f"Semantic memory initialization failed: {exc}",
                    level="warning",
                )
                return None

            self._assistant_semantic_memory = manager
            self._append_activity("Semantic memory retrieval is enabled.", level="success")
            return manager

    def _should_index_semantic_entry(self, entry: Dict[str, Any]) -> bool:
        role = str(entry.get("role", "")).strip().lower()
        memory_kind = self._normalize_memory_kind(entry.get("memory_kind", "chat"))
        content = str(entry.get("content", "")).strip()
        if not content:
            return False
        if memory_kind not in self._assistant_semantic_index_kinds:
            return False
        if memory_kind == "chat":
            return role == "user"
        return role in ("user", "system")

    def _semantic_metadata_from_entry(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        role = str(entry.get("role", "")).strip().lower()
        source = self._normalize_memory_source(entry.get("source", "gui"))
        memory_kind = self._normalize_memory_kind(entry.get("memory_kind", "chat"))
        categories = self._normalize_memory_categories(entry.get("categories", []))
        summary_key = str(entry.get("summary_key", "")).strip().lower()
        try:
            importance = int(entry.get("importance", 0) or 0)
        except Exception:
            importance = 0
        try:
            memory_id = int(entry.get("id") or 0)
        except Exception:
            memory_id = 0
        metadata: Dict[str, Any] = {
            "user_key": self._assistant_memory_user,
            "memory_id": memory_id,
            "role": role,
            "source": source,
            "memory_kind": memory_kind,
            "categories": categories,
            "importance": max(0, importance),
        }
        entry_meta = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
        if entry_meta.get("timestamp"):
            metadata["timestamp"] = entry_meta.get("timestamp")
        if entry_meta.get("date_key"):
            metadata["date_key"] = entry_meta.get("date_key")
        if entry_meta.get("timezone"):
            metadata["timezone"] = entry_meta.get("timezone")
        if isinstance(entry_meta.get("mentioned_dates"), list):
            metadata["mentioned_dates"] = entry_meta.get("mentioned_dates")
        if summary_key:
            metadata["summary_key"] = summary_key
        return metadata

    def _index_semantic_memory_entry(self, entry: Dict[str, Any]) -> bool:
        if not self._assistant_semantic_memory_enabled:
            return False
        if not self._should_index_semantic_entry(entry):
            return False
        try:
            memory_id = int(entry.get("id") or 0)
        except Exception:
            memory_id = 0
        if memory_id <= 0:
            return False

        manager = self._get_semantic_memory_manager()
        if manager is None:
            return False

        try:
            manager.upsert_memory_point(
                memory_id=memory_id,
                user_key=self._assistant_memory_user,
                text=self._collapse_text(str(entry.get("content", ""))),
                metadata=self._semantic_metadata_from_entry(entry),
            )
            return True
        except Exception as exc:
            self._append_activity(f"Semantic memory upsert failed for #{memory_id}: {exc}", level="warning")
            return False

    def _index_semantic_memory_entry_async(self, entry: Dict[str, Any]) -> None:
        if not self._assistant_semantic_memory_enabled:
            return
        if not entry:
            return

        def worker() -> None:
            self._index_semantic_memory_entry(entry)

        threading.Thread(target=worker, daemon=True).start()

    def _delete_semantic_memory_entry(self, memory_id: int) -> None:
        if not self._assistant_semantic_memory_enabled:
            return
        manager = self._get_semantic_memory_manager()
        if manager is None:
            return
        try:
            manager.delete_memory_point(memory_id=memory_id, user_key=self._assistant_memory_user)
        except Exception as exc:
            self._append_activity(f"Semantic memory delete failed for #{memory_id}: {exc}", level="warning")

    def _delete_semantic_memory_entry_async(self, memory_id: int) -> None:
        if not self._assistant_semantic_memory_enabled:
            return

        def worker() -> None:
            self._delete_semantic_memory_entry(memory_id)

        threading.Thread(target=worker, daemon=True).start()

    def _clear_semantic_memory(self) -> None:
        if not self._assistant_semantic_memory_enabled:
            return
        manager = self._get_semantic_memory_manager()
        if manager is None:
            return
        try:
            manager.clear_user_points(
                user_key=self._assistant_memory_user,
                memory_kinds=self._assistant_semantic_index_kinds,
            )
        except Exception as exc:
            self._append_activity(f"Semantic memory clear failed: {exc}", level="warning")

    def _clear_semantic_memory_async(self) -> None:
        if not self._assistant_semantic_memory_enabled:
            return

        def worker() -> None:
            self._clear_semantic_memory()

        threading.Thread(target=worker, daemon=True).start()

    def _get_semantic_memory_candidates(self, prompt: str, limit: int) -> List[Dict[str, Any]]:
        if not self._assistant_semantic_memory_enabled:
            return []
        clean_prompt = self._collapse_text(prompt)
        if not clean_prompt:
            return []

        manager = self._get_semantic_memory_manager()
        if manager is None:
            return []

        safe_limit = max(1, min(int(limit), 30))
        try:
            hits = manager.search_memory_points(
                query=clean_prompt,
                user_key=self._assistant_memory_user,
                limit=safe_limit,
                memory_kinds=self._assistant_semantic_index_kinds,
            )
        except Exception as exc:
            self._append_activity(f"Semantic memory search failed: {exc}", level="warning")
            return []

        cache_snapshot = self._get_memory_cache_snapshot()
        cache_by_id: Dict[int, Dict[str, Any]] = {}
        for row in cache_snapshot:
            try:
                row_id = int(row.get("id") or 0)
            except Exception:
                row_id = 0
            if row_id > 0:
                cache_by_id[row_id] = row

        resolved: List[Dict[str, Any]] = []
        for hit in hits:
            score = float(hit.get("score", 0.0) or 0.0)
            if score < self._assistant_semantic_min_score:
                continue

            metadata = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
            try:
                memory_id = int(metadata.get("memory_id", 0) or 0)
            except Exception:
                memory_id = 0

            row = cache_by_id.get(memory_id)
            if row is not None:
                resolved_row = dict(row)
                resolved_row["_semantic_score"] = score
                resolved.append(resolved_row)
                continue

            fallback_text = self._collapse_text(str(hit.get("text", "") or ""))
            if not fallback_text:
                continue
            try:
                fallback_importance = int(metadata.get("importance", 0) or 0)
            except Exception:
                fallback_importance = 0
            fallback_row = {
                "id": memory_id if memory_id > 0 else None,
                "role": str(metadata.get("role", "system")).strip().lower() or "system",
                "content": fallback_text,
                "source": self._normalize_memory_source(metadata.get("source", "memory")),
                "memory_kind": self._normalize_memory_kind(metadata.get("memory_kind", "fact")),
                "categories": self._normalize_memory_categories(metadata.get("categories", [])),
                "summary_key": str(metadata.get("summary_key", "")).strip().lower(),
                "importance": max(0, fallback_importance),
                "metadata": metadata,
                "_semantic_score": score,
                "created_at": None,
            }
            resolved.append(fallback_row)
        return resolved

    def _bootstrap_semantic_index_async(self) -> None:
        if not self._assistant_semantic_memory_enabled or not self._assistant_memory_enabled:
            return

        def worker() -> None:
            try:
                snapshot = self._get_memory_cache_snapshot()
                if not snapshot:
                    return
                candidates = snapshot[-self._assistant_semantic_bootstrap_limit :]
                indexed_count = 0
                for entry in candidates:
                    if not self._should_index_semantic_entry(entry):
                        continue
                    if self._index_semantic_memory_entry(entry):
                        indexed_count += 1
                if indexed_count > 0:
                    self._append_activity(
                        f"Semantic memory bootstrap indexed {indexed_count} entries.",
                        level="info",
                    )
            except Exception as exc:
                self._append_activity(f"Semantic memory bootstrap failed: {exc}", level="warning")

        threading.Thread(target=worker, daemon=True).start()

    def _refresh_last_assistant_response_from_cache(self) -> None:
        cache_rows = self._get_memory_cache_snapshot()
        for item in reversed(cache_rows):
            role = str(item.get("role", "")).strip().lower()
            content = str(item.get("content", "")).strip()
            if role == "assistant" and content:
                self._last_assistant_response = content
                return
        self._last_assistant_response = ""

    def _ensure_assistant_memory_table(self) -> None:
        session = get_sync_session()
        try:
            bind = session.get_bind()
            AssistantMemory.__table__.create(bind=bind, checkfirst=True)
        finally:
            session.close()

    def _ensure_assistant_settings_table(self) -> None:
        session = get_sync_session()
        try:
            bind = session.get_bind()
            AssistantSetting.__table__.create(bind=bind, checkfirst=True)
        finally:
            session.close()

    def _load_automation_templates(self) -> None:
        raw = self._get_assistant_setting(self.AUTOMATION_TEMPLATES_SETTING_KEY) or ""
        templates: List[Dict[str, Any]] = []
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    templates = [t for t in parsed if isinstance(t, dict)]
            except Exception:
                templates = []
        with self._automation_templates_lock:
            self._automation_templates = templates[:100]

    def _save_automation_templates(self) -> None:
        with self._automation_templates_lock:
            payload = json.dumps(self._automation_templates[:100])
        self._set_assistant_setting(self.AUTOMATION_TEMPLATES_SETTING_KEY, payload)

    def add_automation_template(self, template: Dict[str, Any]) -> bool:
        pattern = str(template.get("pattern", "")).strip()
        tool = str(template.get("tool", "")).strip()
        action = str(template.get("action", "")).strip()
        if not pattern or not tool:
            return False
        record = {
            "pattern": pattern,
            "tool": tool,
            "action": action,
            "application": str(template.get("application", "")).strip(),
            "app_group": str(template.get("app_group", "app")).strip(),
        }
        with self._automation_templates_lock:
            for t in self._automation_templates:
                if t.get("pattern") == record["pattern"] and t.get("tool") == record["tool"] and t.get("action") == record["action"]:
                    return False
            self._automation_templates.append(record)
        try:
            self._save_automation_templates()
        except Exception:
            pass
        return True

    def _match_template(self, text: str) -> Optional[Dict[str, Any]]:
        payload = (text or "").strip()
        if not payload:
            return None
        with self._automation_templates_lock:
            templates = list(self._automation_templates)
        for t in templates:
            try:
                m = re.search(t.get("pattern", ""), payload, flags=re.IGNORECASE)
            except Exception:
                continue
            if not m:
                continue
            app_group = str(t.get("app_group", "app")).strip() or "app"
            app = str(m.group(app_group)) if app_group in m.groupdict() else str(t.get("application", ""))
            tool = str(t.get("tool", "")).strip()
            action = str(t.get("action", "")).strip()
            params: Dict[str, Any] = {}
            if tool == "open_app":
                params = {"application": app}
                return {"tool": "open_app", "arguments": params}
            if tool == "desktop":
                params = {"application": app} if action in ("close_application",) else {}
                return {"tool": "desktop", "action": action, "params": params}
        return None

    def _get_assistant_setting(self, key: str) -> Optional[str]:
        if not self._assistant_settings_enabled:
            return None
        clean_key = str(key or "").strip()
        if not clean_key:
            return None
        session = get_sync_session()
        try:
            row = (
                session.query(AssistantSetting)
                .filter(
                    AssistantSetting.user_key == self._assistant_memory_user,
                    AssistantSetting.key == clean_key,
                )
                .first()
            )
            return str(row.value) if row is not None else None
        finally:
            session.close()

    def _set_assistant_setting(self, key: str, value: str) -> bool:
        if not self._assistant_settings_enabled:
            return False
        clean_key = str(key or "").strip()
        if not clean_key:
            return False
        clean_value = str(value or "")
        session = get_sync_session()
        try:
            row = (
                session.query(AssistantSetting)
                .filter(
                    AssistantSetting.user_key == self._assistant_memory_user,
                    AssistantSetting.key == clean_key,
                )
                .first()
            )
            if row is None:
                row = AssistantSetting(user_key=self._assistant_memory_user, key=clean_key, value=clean_value)
                session.add(row)
            else:
                row.value = clean_value
            session.commit()
            return True
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _load_saved_voice_access_key(self) -> None:
        value = self._get_assistant_setting(self.VOICE_ACCESS_KEY_SETTING_KEY)
        self._saved_voice_access_key = value or ""

    def _load_assistant_routing_debug(self) -> None:
        value = self._get_assistant_setting(self.ROUTING_DEBUG_SETTING_KEY)
        if value is None:
            return
        parsed = self._parse_bool_value(value)
        if parsed is None:
            return
        self._assistant_routing_debug = parsed

    def _load_assistant_memory_unrestricted(self) -> None:
        value = self._get_assistant_setting(self.MEMORY_UNRESTRICTED_SETTING_KEY)
        if value is None:
            return
        parsed = self._parse_bool_value(value)
        if parsed is None:
            return
        self._assistant_memory_unrestricted = parsed

    def _load_assistant_persona_mode(self) -> None:
        value = self._get_assistant_setting(self.PERSONA_MODE_SETTING_KEY)
        if value is None:
            return
        self._assistant_persona_mode = normalize_persona_mode(value)

    def _load_preferred_browser(self) -> None:
        value = self._get_assistant_setting(self.PREFERRED_BROWSER_SETTING_KEY)
        if value is None:
            return
        clean = str(value or "").strip().lower()
        if clean in self.PREFERRED_BROWSER_VALUES:
            self._preferred_browser = clean

    def _load_chrome_llm_provider(self) -> None:
        value = self._get_assistant_setting(self.CHROME_LLM_PROVIDER_SETTING_KEY)
        clean = str(value or "").strip().lower() if value is not None else self._chrome_llm_provider
        if clean in self.CHROME_LLM_PROVIDER_VALUES:
            self._chrome_llm_provider = clean
        try:
            from app.automation.chrome_agent_driver import set_chrome_llm_provider

            set_chrome_llm_provider(self._chrome_llm_provider)
        except Exception:
            pass

    def _load_assistant_session_cutoff(self) -> None:
        value = self._get_assistant_setting(self.ASSISTANT_SESSION_CUTOFF_SETTING_KEY)
        if value is None:
            return
        self._assistant_session_cutoff_at = self._parse_datetime(value)

    def _set_assistant_session_cutoff(self, cutoff: Optional[datetime]) -> None:
        self._assistant_session_cutoff_at = cutoff
        if not self._assistant_settings_enabled:
            return
        serialized = cutoff.isoformat() if isinstance(cutoff, datetime) else ""
        self._set_assistant_setting(self.ASSISTANT_SESSION_CUTOFF_SETTING_KEY, serialized)

    def _history_entry_after_session_cutoff(self, row: Dict[str, Any]) -> bool:
        cutoff = self._assistant_session_cutoff_at
        if cutoff is None:
            return True

        timestamp = self._parse_datetime(row.get("timestamp"))
        if timestamp is None:
            metadata = row.get("metadata")
            if isinstance(metadata, dict):
                timestamp = self._parse_datetime(metadata.get("timestamp"))
        if timestamp is None:
            timestamp = self._parse_datetime(row.get("created_at"))
        if timestamp is None:
            return True

        compare_cutoff = cutoff
        if timestamp.tzinfo is None and compare_cutoff.tzinfo is not None:
            compare_cutoff = compare_cutoff.replace(tzinfo=None)
        elif timestamp.tzinfo is not None and compare_cutoff.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=None)
        return timestamp >= compare_cutoff

    @staticmethod
    def _clamp_unit(value: Any) -> float:
        try:
            cast = float(value)
        except Exception:
            cast = 0.5
        return max(0.0, min(1.0, cast))

    @staticmethod
    def _available_persona_modes() -> List[Dict[str, str]]:
        return list_persona_mode_rows()

    def _compose_mode_aware_persona_instruction(
        self,
        manager: Any,
        mode_id: str,
    ) -> str:
        mode_spec = get_persona_mode(mode_id)
        nudges = mode_spec.get("trait_nudges", {})
        if not isinstance(nudges, dict) or not nudges:
            return manager.get_system_instruction()
        values: Dict[str, float] = {}
        for traits in self.TRAIT_GROUPS.values():
            for trait in traits:
                base = self._clamp_unit(getattr(manager.profile, trait))
                try:
                    delta = float(nudges.get(trait, 0.0) or 0.0)
                except Exception:
                    delta = 0.0
                values[trait] = self._clamp_unit(base + delta)
        return manager.compose_instruction_from_values(values)

    @staticmethod
    def _compose_persona_mode_overlay(mode_id: str) -> str:
        mode_spec = get_persona_mode(mode_id)
        normalized_mode = str(mode_spec.get("id", PERSONA_MODE_DEFAULT)).strip().lower() or PERSONA_MODE_DEFAULT
        if normalized_mode == PERSONA_MODE_DEFAULT:
            return ""
        label = str(mode_spec.get("label", normalized_mode.title())).strip() or normalized_mode.title()
        instruction = str(mode_spec.get("overlay_instruction", "")).strip()
        if not instruction:
            return ""
        return f"Active conversation mode: {label}.\n{instruction}"

    @staticmethod
    def _parse_bool_value(value: Any) -> Optional[bool]:
        if value is None:
            return None
        lowered = str(value).strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off"):
            return False
        return None

    def _load_assistant_history_from_store(self) -> None:
        session = get_sync_session()
        try:
            rows = (
                session.query(AssistantMemory)
                .filter(AssistantMemory.user_key == self._assistant_memory_user)
                .order_by(AssistantMemory.id.desc())
                .limit(self._assistant_memory_cache_limit)
                .all()
            )
        finally:
            session.close()

        rows = list(reversed(rows))
        cache_rows: List[Dict[str, Any]] = []
        for row in rows:
            rendered = self._memory_cache_entry_from_row(row)
            if rendered is not None:
                cache_rows.append(rendered)

        self._set_memory_cache(cache_rows)

        loaded: List[Dict[str, Any]] = []
        for item in cache_rows:
            if not self._history_entry_after_session_cutoff(item):
                continue
            role = str(item.get("role", "")).strip().lower()
            source = str(item.get("source", "gui")).strip().lower() or "gui"
            memory_kind = self._normalize_memory_kind(item.get("memory_kind", "moment"))
            content = str(item.get("content", "")).strip()
            if role not in ("user", "assistant", "system") or not content:
                continue
            if memory_kind != "moment" or source == "memory":
                continue
            loaded.append(
                {
                    "role": role,
                    "content": content,
                    "source": source,
                }
            )

        loaded = loaded[-self.ASSISTANT_HISTORY_LIMIT :]
        with self._assistant_history_lock:
            self._assistant_history = loaded
        self._last_assistant_response = ""
        for item in reversed(self._assistant_history):
            if item.get("role") == "assistant":
                self._last_assistant_response = item.get("content", "")
                break
        self._assistant_last_summary_user_count = sum(
            1
            for item in cache_rows
            if str(item.get("role", "")).strip().lower() == "user"
            and self._normalize_memory_kind(item.get("memory_kind", "moment")) == "moment"
        )
        self._refresh_onboarding_profile_from_cache()

    def _refresh_onboarding_profile_from_cache(self) -> None:
        if not self._assistant_memory_enabled:
            with self._onboarding_profile_lock:
                current = dict(self._onboarding_profile)
                self._onboarding_profile = current
                self._onboarding_completed = self._onboarding_completed_from_profile(current)
            return

        profile = self._empty_onboarding_profile()
        cache_rows = list(reversed(self._get_memory_cache_snapshot()))  # newest first
        seen_fields: set[str] = set()
        for row in cache_rows:
            if self._normalize_memory_kind(row.get("memory_kind", "chat")) != "summary":
                continue
            summary_key = str(row.get("summary_key", "")).strip().lower()
            field = self._onboarding_field_from_summary_key(summary_key)
            if field not in profile:
                continue
            if field in seen_fields:
                continue
            raw_content = str(row.get("content", "")).strip()
            if not raw_content:
                continue
            if field == "tone":
                profile[field] = self._normalize_onboarding_tone(raw_content)
            elif field == "goals":
                profile[field] = self._normalize_onboarding_goals(raw_content)
            else:
                profile[field] = self._normalize_onboarding_text(raw_content)
            if profile[field]:
                seen_fields.add(field)
            if len(seen_fields) >= len(self.ONBOARDING_REQUIRED_FIELDS):
                break

        completed = self._onboarding_completed_from_profile(profile)
        with self._onboarding_profile_lock:
            self._onboarding_profile = profile
            self._onboarding_completed = completed

    def _upsert_onboarding_summary_field(
        self,
        field: str,
        content: str,
        categories: List[str],
        importance: int = 3,
    ) -> None:
        if not self._assistant_memory_enabled:
            return

        summary_key = self._onboarding_summary_key(field)
        clean_content = self._collapse_text(content)
        clean_categories = self._normalize_memory_categories(categories)
        clean_importance = max(0, int(importance or 0))
        if not summary_key or not clean_content:
            return

        metadata = {
            "source": "memory",
            "memory_kind": "summary",
            "categories": clean_categories,
            "summary_key": summary_key,
            "importance": clean_importance,
        }

        existing_entry: Optional[Dict[str, Any]] = None
        for row in reversed(self._get_memory_cache_snapshot()):
            if self._normalize_memory_kind(row.get("memory_kind", "chat")) != "summary":
                continue
            if str(row.get("summary_key", "")).strip().lower() != summary_key:
                continue
            existing_entry = row
            break

        if existing_entry is not None:
            existing_content = self._collapse_text(str(existing_entry.get("content", "")))
            if existing_content == clean_content:
                return
            existing_id = int(existing_entry.get("id") or 0)
            if existing_id > 0:
                self._update_assistant_memory_entry(existing_id, clean_content, metadata)
                return

        self._persist_assistant_memory(
            role="system",
            content=clean_content,
            source="memory",
            memory_kind="summary",
            categories=clean_categories,
            importance=clean_importance,
            summary_key=summary_key,
        )

    def get_onboarding_profile(self) -> Dict[str, Any]:
        if self._assistant_memory_enabled:
            self._refresh_onboarding_profile_from_cache()
        with self._onboarding_profile_lock:
            profile = dict(self._onboarding_profile)
            completed = bool(self._onboarding_completed)
        return {
            "completed": completed,
            "profile": profile,
            "persistent": self._assistant_memory_enabled,
        }

    def save_onboarding_profile(self, profile: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(profile, dict):
            raise ValueError("profile must be a JSON object")

        with self._onboarding_profile_lock:
            merged_profile = dict(self._onboarding_profile)

        if "name" in profile:
            merged_profile["name"] = self._normalize_onboarding_text(profile.get("name"), max_chars=180)
        if "goals" in profile:
            merged_profile["goals"] = self._normalize_onboarding_goals(profile.get("goals"))
        if "routine" in profile:
            merged_profile["routine"] = self._normalize_onboarding_text(profile.get("routine"), max_chars=600)
        if "focus" in profile:
            merged_profile["focus"] = self._normalize_onboarding_text(profile.get("focus"), max_chars=300)
        if "tone" in profile:
            merged_profile["tone"] = self._normalize_onboarding_tone(profile.get("tone"))

        if not merged_profile.get("tone"):
            merged_profile["tone"] = self.ONBOARDING_PROFILE_DEFAULT_TONE

        completed = self._onboarding_completed_from_profile(merged_profile)

        with self._onboarding_profile_lock:
            self._onboarding_profile = merged_profile
            self._onboarding_completed = completed

        if self._assistant_memory_enabled:
            self._upsert_onboarding_summary_field(
                field="name",
                content=merged_profile.get("name", ""),
                categories=["identity", "profile"],
                importance=3,
            )
            self._upsert_onboarding_summary_field(
                field="goals",
                content=merged_profile.get("goals", ""),
                categories=["goals", "profile"],
                importance=3,
            )
            self._upsert_onboarding_summary_field(
                field="routine",
                content=merged_profile.get("routine", ""),
                categories=["habits", "schedule", "profile"],
                importance=2,
            )
            self._upsert_onboarding_summary_field(
                field="focus",
                content=merged_profile.get("focus", ""),
                categories=["work", "projects", "profile"],
                importance=3,
            )
            self._upsert_onboarding_summary_field(
                field="tone",
                content=merged_profile.get("tone", ""),
                categories=["preferences", "profile"],
                importance=2,
            )

            summary_bits: List[str] = []
            if merged_profile.get("name"):
                summary_bits.append(f"Name: {merged_profile['name']}")
            if merged_profile.get("goals"):
                summary_bits.append(f"Goals: {merged_profile['goals']}")
            if merged_profile.get("routine"):
                summary_bits.append(f"Routine: {merged_profile['routine']}")
            if merged_profile.get("focus"):
                summary_bits.append(f"Work/study focus: {merged_profile['focus']}")
            if merged_profile.get("tone"):
                summary_bits.append(f"Preferred tone: {merged_profile['tone']}")
            if summary_bits:
                self._upsert_onboarding_summary_field(
                    field="profile",
                    content=" | ".join(summary_bits),
                    categories=["profile", "identity", "goals", "work", "preferences"],
                    importance=4,
                )
            self._refresh_onboarding_profile_from_cache()

        if self._assistant_memory_enabled:
            if completed:
                self._append_activity("Onboarding profile saved.", level="success")
            else:
                self._append_activity("Onboarding profile saved (incomplete).", level="info")
        else:
            self._append_activity(
                "Onboarding profile saved for this session only. PostgreSQL is unavailable.",
                level="warning",
            )

        return {
            "completed": completed,
            "profile": dict(merged_profile),
            "persistent": self._assistant_memory_enabled,
        }

    def _build_onboarding_profile_context(self) -> str:
        with self._onboarding_profile_lock:
            profile = dict(self._onboarding_profile)
            completed = bool(self._onboarding_completed)

        if not any(self._collapse_text(profile.get(field, "")) for field in self.ONBOARDING_REQUIRED_FIELDS):
            return ""

        lines: List[str] = []
        if profile.get("name"):
            lines.append(f"- Name: {profile['name']}")
        if profile.get("goals"):
            lines.append(f"- Goals: {profile['goals']}")
        if profile.get("routine"):
            lines.append(f"- Daily routine: {profile['routine']}")
        if profile.get("focus"):
            lines.append(f"- Work/study focus: {profile['focus']}")
        if profile.get("tone"):
            lines.append(f"- Preferred response tone: {profile['tone']}")

        if not lines:
            return ""
        completion_label = "complete" if completed else "partial"
        return (
            "You are given a structured onboarding profile for this user.\n"
            f"Treat it as persistent context ({completion_label}).\n"
            "When helpful, adapt phrasing and prioritization to match it.\n"
            "Onboarding profile:\n"
            + "\n".join(lines)
        )

    def get_runtime_metrics(self) -> Dict[str, Any]:
        queue_depth = self.event_bus.event_queue.qsize() if self.event_bus is not None else 0
        return {
            "event_bus_running": self.event_bus is not None,
            "queue_depth": queue_depth,
            "last_event": self._last_event,
            "event_count": self._new_event_counter,
        }

    def get_state(self) -> Dict[str, Any]:
        return self._assistant_service.get_state()

    def set_assistant_options(
        self,
        use_persona: Optional[bool] = None,
        routing_debug: Optional[bool] = None,
        memory_unrestricted: Optional[bool] = None,
        persona_mode: Optional[str] = None,
        preferred_browser: Optional[str] = None,
        chrome_llm_provider: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._assistant_service.set_assistant_options(
            use_persona=use_persona,
            routing_debug=routing_debug,
            memory_unrestricted=memory_unrestricted,
            persona_mode=persona_mode,
            preferred_browser=preferred_browser,
            chrome_llm_provider=chrome_llm_provider,
        )

    def get_recent_assistant_history(self, limit: int = 60) -> List[Dict[str, Any]]:
        return self._assistant_service.get_recent_assistant_history(limit=limit)

    def list_assistant_memory(
        self,
        limit: int = 200,
        search: str = "",
        role: Optional[str] = None,
        source: Optional[str] = None,
        memory_kind: Optional[str] = None,
        category: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._memory_service.list_assistant_memory(
            limit=limit,
            search=search,
            role=role,
            source=source,
            memory_kind=memory_kind,
            category=category,
        )

    def delete_assistant_memory_entry(self, memory_id: int) -> Dict[str, Any]:
        return self._memory_service.delete_assistant_memory_entry(memory_id)

    def clear_assistant_memory(self) -> Dict[str, Any]:
        return self._memory_service.clear_assistant_memory()

    def list_learned_procedures(self) -> Dict[str, Any]:
        """Learned desktop-automation procedures, mirroring list_assistant_memory's shape."""
        if not PROCEDURE_MEMORY_AVAILABLE:
            return {"procedures": [], "available": False}
        try:
            return {"procedures": ProcedureMemory().list_procedures(), "available": True}
        except Exception as exc:
            return {"procedures": [], "available": False, "error": str(exc)}

    def delete_learned_procedure(self, procedure_id: str) -> Dict[str, Any]:
        if not PROCEDURE_MEMORY_AVAILABLE:
            return {"deleted": False, "available": False}
        try:
            deleted = ProcedureMemory().delete_procedure(str(procedure_id or ""))
            return {"deleted": bool(deleted)}
        except Exception as exc:
            return {"deleted": False, "error": str(exc)}

    def get_procedure_performance_trend(self) -> Dict[str, Any]:
        """
        Rolling success-rate/reward trend across recent TaskAgent runs
        (procedure replays, deterministic shortcuts, and freshly-learned
        runs alike) -- surfaces record_episode()'s previously write-only
        log so it's actually queryable.
        """
        if not PROCEDURE_MEMORY_AVAILABLE:
            return {"available": False}
        try:
            trend = ProcedureMemory().get_performance_trend()
            trend["available"] = True
            return trend
        except Exception as exc:
            return {"available": False, "error": str(exc)}

    def get_calendar_summary(self) -> Dict[str, Any]:
        """
        On-demand snapshot of today's calendar events + pending reminders,
        for the frontend's Overview "Next Up" section -- reuses the
        already-real, live-verified CalendarContextFetcher rather than
        building a separate on-demand path.
        """
        try:
            from app.context.fetchers import CalendarContextFetcher

            ctx = CalendarContextFetcher.fetch()
            next_item = None
            if ctx.today_events:
                next_item = ctx.today_events[0]
            elif ctx.upcoming_meetings:
                next_item = ctx.upcoming_meetings[0]
            return {
                "available": True,
                "next": next_item,
                "today_event_count": len(ctx.today_events),
                "reminder_count": len(ctx.upcoming_meetings),
                "free_busy_status": ctx.free_busy_status,
            }
        except Exception as exc:
            return {"available": False, "error": str(exc)}

    def list_chrome_procedures(self) -> Dict[str, Any]:
        """Learned Chrome browsing procedures (a separate store from desktop automation's)."""
        try:
            from app.automation import chrome_procedure_memory
            return {"procedures": chrome_procedure_memory.list_procedures(), "available": True}
        except Exception as exc:
            return {"procedures": [], "available": False, "error": str(exc)}

    def delete_chrome_procedure(self, procedure_id: str) -> Dict[str, Any]:
        try:
            from app.automation import chrome_procedure_memory
            deleted = chrome_procedure_memory.delete_procedure(str(procedure_id or ""))
            return {"deleted": bool(deleted)}
        except Exception as exc:
            return {"deleted": False, "error": str(exc)}

    def reset_assistant_session(self) -> Dict[str, Any]:
        return self._assistant_service.reset_assistant_session()

    def clear_assistant_context(self) -> Dict[str, Any]:
        return self._assistant_service.clear_assistant_context()

    def capture_memory_from_chat(self, prompt: str, persona_role: Optional[str] = None) -> Dict[str, Any]:
        return self._memory_service.capture_memory_from_chat(prompt, persona_role=persona_role)

    def start_memory_session(self, persona_role: Optional[str] = None) -> Dict[str, Any]:
        return self._memory_service.start_memory_session(persona_role=persona_role)

    def continue_memory_session(self, session_id: str, answer: str, current_question: int, persona_role: str) -> Dict[str, Any]:
        return self._memory_service.continue_memory_session(
            session_id=session_id,
            answer=answer,
            current_question=current_question,
            persona_role=persona_role,
        )

    def end_memory_session(self, session_id: str) -> Dict[str, Any]:
        return self._memory_service.end_memory_session(session_id)

    def interrupt_assistant(self) -> Dict[str, Any]:
        return self._assistant_service.interrupt_assistant()

    def _get_assistant_history_snapshot(self) -> List[Dict[str, str]]:
        with self._assistant_history_lock:
            return list(self._assistant_history[-self._assistant_context_window :])

    @staticmethod
    def _extract_memory_keywords(prompt: str) -> List[str]:
        stop_words = {
            "the",
            "and",
            "you",
            "your",
            "yours",
            "with",
            "this",
            "that",
            "from",
            "have",
            "about",
            "would",
            "should",
            "could",
            "what",
            "when",
            "where",
            "which",
            "who",
            "whom",
            "why",
            "how",
            "does",
            "know",
            "into",
            "just",
            "like",
            "please",
            "tell",
            "give",
            "help",
            "need",
            "want",
        }
        keywords: List[str] = []
        for token in re.findall(r"[a-zA-Z0-9']+", (prompt or "").lower()):
            if len(token) < 3 or token in stop_words:
                continue
            if token in keywords:
                continue
            keywords.append(token)
            if len(keywords) >= 8:
                break
        return keywords

    @staticmethod
    def _is_identity_memory_query(prompt: str) -> bool:
        prompt_lower = (prompt or "").lower()
        return any(
            phrase in prompt_lower
            for phrase in (
                "know me",
                "remember me",
                "who am i",
                "what do you know about me",
                "my name",
                "who i am",
            )
        )

    @staticmethod
    def _response_denies_memory(response: str) -> bool:
        lowered = (response or "").lower()
        deny_patterns = (
            "don't have personal memories",
            "do not have personal memories",
            "can't remember",
            "cannot remember",
            "brand new conversation",
            "new conversation",
            "no memory of previous",
            "unable to remember past",
        )
        return any(pattern in lowered for pattern in deny_patterns)

    def _should_auto_continue_response(
        self,
        response_text: str,
        interrupted: bool,
        selected_llm: AssistantLLM,
    ) -> bool:
        if interrupted or not response_text:
            return False
        if not self._assistant_auto_continue or self._assistant_auto_continue_max <= 0:
            return False
        if getattr(selected_llm, "provider", "ollama") != "ollama":
            return False
        num_predict = self._env_int_optional("OLLAMA_NUM_PREDICT")
        approx_tokens = float(len(response_text)) / 4.0
        if num_predict and approx_tokens >= (float(num_predict) * 0.9):
            return not re.search(r"[.!?][\"'\]\)]?\s*$", response_text)
        if len(response_text) >= 500 and not re.search(r"[.!?][\"'\]\)]?\s*$", response_text):
            return True
        return False

    @staticmethod
    def _collapse_repeated_prefix(text: str) -> str:
        """
        Deduplicates the assistant response by looking for repeated blocks.
        """
        raw = (text or "").strip()
        if len(raw) < 200:
            return raw

        # 1. Verbatim Prefix Repeat (e.g. "A B A B C" -> "A B C")
        max_k = min(4000, len(raw) // 2)
        for k in range(max_k, 100, -1):
            if raw[:k] == raw[k : 2 * k]:
                return raw[:k] + raw[2 * k :].lstrip()

        # 2. Block Duplication anywhere (e.g. "Hello. [Block]. [Block] Bye.")
        # We split by sentence and check if a sequence of sentences repeats
        sentences = re.split(r'(?<=[.!?])\s+', raw)
        if len(sentences) < 4:
            return raw

        # Find the longest repeating sequence of sentences (verbatim or fuzzy)
        for size in range(len(sentences) // 2, 1, -1):
            for i in range(len(sentences) - 2 * size + 1):
                block1 = " ".join(sentences[i : i + size]).lower().strip()
                words1 = set(re.findall(r"\w+", block1))
                if len(words1) < 5:
                    continue
                for j in range(i + size, len(sentences) - size + 1):
                    block2 = " ".join(sentences[j : j + size]).lower().strip()
                    words2 = set(re.findall(r"\w+", block2))
                    
                    # Fuzzy match: high keyword overlap
                    overlap = len(words1.intersection(words2))
                    max_w = max(len(words1), len(words2))
                    if overlap / float(max_w) > 0.75: # 75% keyword overlap
                        # Remove the second (fuzzy) occurrence
                        new_sentences = sentences[:j] + sentences[j + size :]
                        return " ".join(new_sentences).strip()

        return raw

    @staticmethod
    def _merge_continuation(prev_text: str, continuation_text: str) -> str:
        """
        Merges a continuation from the LLM, deduplicating any overlap or repeated greeting.
        """
        prev = (prev_text or "").rstrip()
        cont = (continuation_text or "").lstrip()
        if not cont:
            return prev

        # 1. Semantic Check: If the continuation starts with a fresh greeting or repeats the goal
        # and it's already in prev, we should find the transition point.
        if cont in prev and len(cont) >= 100:
            return prev

        # 2. Perfect Overlap (suffix of prev == prefix of cont)
        max_overlap = min(len(prev), len(cont), 4000)
        for k in range(max_overlap, 20, -1):
            if prev.endswith(cont[:k]):
                tail = cont[k:]
                if not tail:
                    return prev
                sep = " " if not prev.endswith((" ", "\n")) and not tail.startswith((" ", "\n")) else ""
                return f"{prev}{sep}{tail}"

        # 3. Handle cases where the LLM starts a new response ("Sure thing!", "Absolutely!")
        # if the previous response already feels complete.
        # We check if the continuation starts with a greeting/confirmation
        common_starts = ("sure thing", "absolutely", "no problem", "of course", "i can help", "hello", "hi")
        if any(cont.lower().startswith(s) for s in common_starts):
            # If the previous text already has content and ends with a complete sentence
            if len(prev) > 100 and re.search(r"[.!?][\"'\]\)]?$", prev):
                # Check if they are semantically similar by looking for keyword overlap
                prev_words = set(re.findall(r"\w+", prev.lower()))
                cont_words = set(re.findall(r"\w+", cont.lower()))
                overlap = len(prev_words.intersection(cont_words))
                if overlap > 10: # Significant semantic overlap
                    # If the continuation is just a different phrasing of the same thing, 
                    # we might want to discard it or pick the longer one.
                    # For safety, let's just return prev if it's already long enough.
                    return prev

        sep = "\n" if not prev.endswith(("\n", " ")) and not cont.startswith(("\n", " ")) else ""
        return f"{prev}{sep}{cont}"

    @staticmethod
    def _extract_memory_lines_from_context(memory_context: str) -> List[str]:
        lines: List[str] = []
        for raw in (memory_context or "").splitlines():
            clean = raw.strip()
            if clean.startswith("- "):
                lines.append(clean[2:].strip())
        return lines

    @staticmethod
    def _compose_memory_recall_reply(memory_lines: List[str]) -> str:
        if not memory_lines:
            return ""
        bullets: List[str] = []
        for item in memory_lines[:4]:
            value = item.strip()
            if not value:
                continue
            bullets.append(f"- {value}")
        if not bullets:
            return ""
        return (
            "Yes, I do know some details you've shared before:\n"
            + "\n".join(bullets)
            + "\nIf any of this is outdated, tell me and I'll update it."
        )

    def _memory_row_matches_query(
        self,
        row: Dict[str, Any],
        prompt_categories: List[str],
        keywords: List[str],
    ) -> bool:
        semantic_score = float(row.get("_semantic_score", 0.0) or 0.0)
        if semantic_score >= self._assistant_semantic_min_score:
            return True
        row_categories = set(self._normalize_memory_categories(row.get("categories", [])))
        if prompt_categories and row_categories.intersection(prompt_categories):
            return True
        if keywords:
            content_lower = str(row.get("content", "")).lower()
            if any(word in content_lower for word in keywords):
                return True
        return False

    def _memory_row_relevance(
        self,
        row: Dict[str, Any],
        prompt_categories: List[str],
        keywords: List[str],
        identity_prompt: bool,
        recency_rank: int,
        intent: str = "general",
        emotion: str = "neutral",
    ) -> int:
        def _wf(name: str, default: float, min_v: float = 0.0, max_v: float = 2.0) -> float:
            raw = os.getenv(name)
            if raw is None or not str(raw).strip():
                return default
            try:
                v = float(str(raw).strip())
            except Exception:
                return default
            return float(min(max(v, min_v), max_v))
        w_kind = _wf("MEMORY_WEIGHT_KIND", 1.0)
        w_category = _wf("MEMORY_WEIGHT_CATEGORY", 1.0)
        w_keywords = _wf("MEMORY_WEIGHT_KEYWORDS", 1.0)
        w_importance = _wf("MEMORY_WEIGHT_IMPORTANCE", 1.0)
        w_identity = _wf("MEMORY_WEIGHT_IDENTITY", 1.0)
        w_semantic = _wf("MEMORY_WEIGHT_SEMANTIC", 1.0)
        w_recency = _wf("MEMORY_WEIGHT_RECENCY", 1.0)
        w_intent = _wf("MEMORY_WEIGHT_INTENT", 1.0)
        w_emotion = _wf("MEMORY_WEIGHT_EMOTION", 1.0)

        role = str(row.get("role", "")).strip().lower()
        memory_kind = self._normalize_memory_kind(row.get("memory_kind", "moment"))
        categories = set(self._normalize_memory_categories(row.get("categories", [])))
        content_lower = str(row.get("content", "")).lower()
        try:
            importance = int(row.get("importance", 0) or 0)
        except Exception:
            importance = 0

        score = 0
        if memory_kind == "belief":
            score += int(85 * w_kind) # Beliefs are very high value
        elif memory_kind == "meaning":
            score += int(75 * w_kind) 
        elif memory_kind == "trait":
            score += int(60 * w_kind)
        elif memory_kind == "pattern":
            score += int(52 * w_kind)
        elif memory_kind == "moment" and role == "user":
            score += int(30 * w_kind)
        elif role == "system":
            score += int(22 * w_kind)

        overlap = len(categories.intersection(prompt_categories))
        score += int(overlap * (18 * w_category))

        keyword_hits = 0
        for word in keywords:
            if word in content_lower:
                keyword_hits += 1
        score += int(min(20, keyword_hits * int(5 * w_keywords)))

        score += int(min(12, max(0, importance) * int(3 * w_importance)))

        if identity_prompt and (
            "identity" in categories
            or "profile" in categories
            or "my name is" in content_lower
            or "call me" in content_lower
        ):
            score += int(28 * w_identity)

        # Emotional weighting
        if emotion != "neutral":
            # If user is in distress, boost 'meaning' and 'personal' categories
            is_personal = any(cat in categories for cat in ("identity", "profile", "preferences", "relationships", "health"))
            if emotion in ("distress", "sad", "angry"):
                if memory_kind == "meaning":
                    score += int(40 * w_emotion)
                if is_personal:
                    score += int(30 * w_emotion)
                if "technical" in categories or "work" in categories:
                    score -= int(20 * w_emotion)
            elif emotion in ("happy", "excited"):
                if is_personal:
                    score += int(15 * w_emotion)

        # Intent weighting
        if intent == "task":
            # Boost technical/automation traits, reduce emotional/personal
            if "technical" in categories or "work" in categories or "projects" in categories:
                score += int(35 * w_intent)
            if memory_kind == "belief":
                score -= int(15 * w_intent)
        elif intent == "emotional":
             if memory_kind == "belief":
                score += int(50 * w_intent)
             if "identity" in categories or "profile" in categories:
                score += int(30 * w_intent)

        if memory_kind == "moment" and role == "assistant":
            score -= 30

        semantic_score = float(row.get("_semantic_score", 0.0) or 0.0)
        semantic_score = max(0.0, min(1.0, semantic_score))
        score += int(round(semantic_score * int(38 * w_semantic)))

        # Light recency bonus: rank 0 means newest.
        score += int(w_recency * max(0, 10 - min(10, recency_rank // 5)))
        return score

    def _get_memory_candidates(
        self,
        prompt: str,
        limit: int,
        intent: str = "general",
        emotion: str = "neutral",
        is_short: bool = False,
    ) -> List[Dict[str, Any]]:
        if not self._assistant_memory_enabled:
            return []

        safe_limit = max(1, min(int(limit), 40))
        identity_prompt = self._is_identity_memory_query(prompt)
        keywords = self._extract_memory_keywords(prompt)
        prompt_categories = self._categorize_text(prompt)
        has_query_terms = bool(prompt_categories or keywords or identity_prompt)
        all_rows = list(reversed(self._get_memory_cache_snapshot()))  # newest first
        if not all_rows:
            return []

        indexed_rows: List[Dict[str, Any]] = []
        for rank, raw in enumerate(all_rows):
            role = str(raw.get("role", "")).strip().lower()
            content = self._collapse_text(str(raw.get("content", "")))
            if role not in ("user", "assistant", "system") or not content:
                continue
            summary_key = str(raw.get("summary_key", "")).strip().lower()
            if summary_key.startswith("onboarding:"):
                continue

            memory_kind = self._normalize_memory_kind(raw.get("memory_kind", "moment"))
            source = self._normalize_memory_source(raw.get("source", "gui"))
            if memory_kind == "moment" and role == "assistant":
                continue

            categories = self._normalize_memory_categories(raw.get("categories", []))
            if memory_kind == "moment" and role in ("user", "system") and not categories:
                categories = self._categorize_text(content)

            row = dict(raw)
            row["memory_kind"] = memory_kind
            row["source"] = source
            row["categories"] = categories
            row["content"] = content
            row["_recency_rank"] = rank
            indexed_rows.append(row)

        semantic_rows = self._get_semantic_memory_candidates(
            prompt=prompt,
            limit=max(self._assistant_semantic_top_k, safe_limit),
        )
        semantic_by_id: Dict[int, float] = {}
        semantic_by_content: Dict[str, float] = {}
        for item in semantic_rows:
            score = float(item.get("_semantic_score", 0.0) or 0.0)
            score = max(0.0, min(1.0, score))
            try:
                item_id = int(item.get("id") or 0)
            except Exception:
                item_id = 0
            content_key = re.sub(r"\s+", " ", str(item.get("content", "")).strip().lower())
            if item_id > 0:
                semantic_by_id[item_id] = max(score, semantic_by_id.get(item_id, 0.0))
            if content_key:
                semantic_by_content[content_key] = max(score, semantic_by_content.get(content_key, 0.0))

        indexed_by_id: Dict[int, Dict[str, Any]] = {}
        indexed_by_content: Dict[str, Dict[str, Any]] = {}
        for row in indexed_rows:
            try:
                row_id = int(row.get("id") or 0)
            except Exception:
                row_id = 0
            content_key = re.sub(r"\s+", " ", str(row.get("content", "")).strip().lower())
            if row_id > 0:
                indexed_by_id[row_id] = row
            if content_key:
                indexed_by_content[content_key] = row

            boost_score = 0.0
            if row_id > 0:
                boost_score = max(boost_score, semantic_by_id.get(row_id, 0.0))
            if content_key:
                boost_score = max(boost_score, semantic_by_content.get(content_key, 0.0))
            if boost_score > 0:
                row["_semantic_score"] = boost_score

        # Pull in semantic hits that are not in the current SQL cache window.
        for extra in semantic_rows:
            content_key = re.sub(r"\s+", " ", str(extra.get("content", "")).strip().lower())
            try:
                extra_id = int(extra.get("id") or 0)
            except Exception:
                extra_id = 0
            if extra_id > 0 and extra_id in indexed_by_id:
                continue
            if content_key and content_key in indexed_by_content:
                continue
            extra_row = dict(extra)
            extra_row["_recency_rank"] = len(indexed_rows) + len(indexed_by_content) + 1
            indexed_rows.append(extra_row)

        if not indexed_rows:
            return []

        summary_rows = [row for row in indexed_rows if row.get("memory_kind") == "pattern"]
        meaning_rows = [row for row in indexed_rows if row.get("memory_kind") in ("belief", "meaning")]
        fact_rows = [row for row in indexed_rows if row.get("memory_kind") == "trait"]
        chat_rows = [
            row
            for row in indexed_rows
            if row.get("memory_kind") == "moment" and str(row.get("role", "")).lower() in ("user", "system")
        ]

        def _sorted(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            return sorted(
                rows,
                key=lambda row: self._memory_row_relevance(
                    row,
                    prompt_categories=prompt_categories,
                    keywords=keywords,
                    identity_prompt=identity_prompt,
                    recency_rank=int(row.get("_recency_rank", 0) or 0),
                    intent=intent,
                    emotion=emotion,
                ),
                reverse=True,
            )

        selected: List[Dict[str, Any]] = []
        seen_ids: set[int] = set()
        seen_content: set[str] = set()

        def _push(
            rows: List[Dict[str, Any]],
            require_match: bool = False,
            max_items: Optional[int] = None,
        ) -> None:
            added = 0
            for row in rows:
                if len(selected) >= safe_limit:
                    return
                if require_match and not self._memory_row_matches_query(row, prompt_categories, keywords):
                    continue

                content_key = re.sub(r"\s+", " ", str(row.get("content", "")).strip().lower())
                row_id = int(row.get("id") or 0)
                if row_id > 0 and row_id in seen_ids:
                    continue
                if content_key and content_key in seen_content:
                    continue

                if row_id > 0:
                    seen_ids.add(row_id)
                if content_key:
                    seen_content.add(content_key)
                selected.append(row)
                added += 1
                if max_items is not None and added >= max_items:
                    return

        if identity_prompt:
            identity_structured = [
                row
                for row in (fact_rows + summary_rows + meaning_rows)
                if any(cat in set(row.get("categories", [])) for cat in ("identity", "profile"))
            ]
            _push(_sorted(identity_structured), max_items=max(2, safe_limit // 2))
            if len(selected) < safe_limit:
                # Limit meaning/beliefs for short inputs
                max_meaning = 1 if is_short else 3
                _push(_sorted(meaning_rows), max_items=max_meaning)
            if len(selected) < safe_limit and has_query_terms:
                _push(_sorted(fact_rows), require_match=True)
            if len(selected) < safe_limit and has_query_terms:
                _push(_sorted(summary_rows), require_match=True)
        else:
            if has_query_terms:
                # Limit meaning/beliefs for short inputs
                max_meaning = 1 if is_short else 3
                _push(_sorted(meaning_rows), max_items=max_meaning)
                _push(_sorted(summary_rows), require_match=True)
                if len(selected) < safe_limit:
                    _push(_sorted(fact_rows), require_match=True)
                if len(selected) < safe_limit:
                    _push(_sorted(chat_rows), require_match=True)
            else:
                default_meaning = [
                    row
                    for row in meaning_rows
                    if any(cat in set(row.get("categories", [])) for cat in ("profile", "identity", "preferences"))
                ]
                default_summary = [
                    row
                    for row in summary_rows
                    if any(cat in set(row.get("categories", [])) for cat in ("profile", "identity", "preferences"))
                ]
                default_facts = [
                    row
                    for row in fact_rows
                    if any(cat in set(row.get("categories", [])) for cat in ("identity", "preferences", "goals", "work"))
                ]
                # Limit meaning/beliefs for short inputs
                max_meaning = 1 if is_short else 2
                _push(_sorted(default_meaning if is_short else meaning_rows), max_items=max_meaning)
                _push(_sorted(default_summary), max_items=2)
                if len(selected) < safe_limit:
                    _push(_sorted(default_facts), max_items=2)

        if len(selected) < safe_limit:
            # Final fallback limit
            max_meaning = 1 if is_short else 5
            _push(_sorted(meaning_rows), max_items=max_meaning)
        if len(selected) < safe_limit:
            _push(_sorted(fact_rows))
        if len(selected) < safe_limit:
            _push(_sorted(summary_rows))
        if len(selected) < safe_limit:
            _push(chat_rows)

        for row in selected:
            if "_recency_rank" in row:
                del row["_recency_rank"]
        return selected

    def _build_long_term_memory_context(
        self,
        prompt: str,
        intent: str = "general",
        emotion: str = "neutral",
        beliefs: Optional[List[Dict[str, Any]]] = None,
        temporal_patterns: Optional[List[Dict[str, Any]]] = None,
        is_short: bool = False,
    ) -> str:
        rows = self._get_memory_candidates(
            prompt,
            limit=self._assistant_memory_snippet_limit,
            intent=intent,
            emotion=emotion,
            is_short=is_short,
        )
        if not rows:
            return ""

        meaning_lines: List[str] = []
        memory_lines: List[str] = []
        total_chars = 0
        for row in rows:
            role = str(row.get("role", "")).strip().lower()
            content = self._collapse_text(str(row.get("content", "")))
            if role not in ("user", "assistant", "system") or not content:
                continue
            summary_key = str(row.get("summary_key", "")).strip().lower()
            if summary_key.startswith("onboarding:"):
                continue
            source = self._normalize_memory_source(row.get("source", "gui"))
            memory_kind = self._normalize_memory_kind(row.get("memory_kind", "moment"))
            categories = self._normalize_memory_categories(row.get("categories", []))
            
            if memory_kind == "belief":
                meaning_lines.append(f"- {content}")
                continue

            prefix_parts = [memory_kind, role, source]
            if categories:
                prefix_parts.append(",".join(categories[:2]))
            date_key = str(row.get("date_key") or "").strip()
            if not date_key:
                created_at = row.get("created_at")
                if isinstance(created_at, datetime):
                    date_key = created_at.date().isoformat()
                elif created_at:
                    date_key = str(created_at)[:10]
            suffix = f" @ {date_key}" if date_key else ""
            prefix = f"[{'/'.join(prefix_parts)}{suffix}]"
            clipped = content[:260]
            line = f"- {prefix} {clipped}"
            if total_chars + len(line) > self._assistant_memory_context_char_limit:
                break
            memory_lines.append(line)
            total_chars += len(line)

        # Retrieve scored Beliefs and Temporal Patterns if not provided
        if beliefs is None:
            beliefs = self._get_active_beliefs(prompt=prompt, limit=2)
        if temporal_patterns is None:
            temporal_patterns = self._get_temporal_patterns(limit=2)

        episodes_lines: List[str] = []
        # ... (episode logic)
        try:
            recent_eps = list_episodes(
                user_key=self._assistant_memory_user,
                limit=3,
            )
            for ep in recent_eps:
                summary = str(ep.get("summary", "") or "")[:220]
                ts = str(ep.get("created_at", "") or "")
                cat = str(ep.get("category", "") or "")
                et = str(ep.get("event_type", "") or "")
                episodes_lines.append(f"- [episode {cat or 'life'}/{et or 'event'} @ {ts}] {summary}")
        except Exception:
            pass

        if not memory_lines and not episodes_lines and not meaning_lines and not beliefs and not temporal_patterns:
            return ""
        context_parts: List[str] = []
        context_parts.append("You are given persisted long-term memory snippets and behavioral patterns about this user.")
        context_parts.append("Prioritize [System Beliefs] for core strategy, [User Patterns] for insight, then facts/summaries.")
        
        if beliefs:
            context_parts.append("[System Beliefs]")
            for b in beliefs:
                context_parts.append(f"- {b['statement']} ({b['confidence']:.2f} confidence)")
            context_parts.append("")

        if temporal_patterns:
            context_parts.append("[Temporal Behavioral Loops]")
            for tp in temporal_patterns:
                context_parts.append(f"- {tp['pattern_name']} (Frequency: {tp['frequency']})")
            context_parts.append("")

        if meaning_lines:
            context_parts.append("[User Patterns]")
            context_parts.extend(meaning_lines)
            context_parts.append("")

        context_parts.append("Long-term memory about the user:")
        context_parts.extend(memory_lines)
        
        if episodes_lines:
            context_parts.append("\nRecent episodes:")
            context_parts.extend(episodes_lines)
            
        return "\n".join(context_parts)

    def _recent_history_from_memory(self, limit: int) -> List[Dict[str, Any]]:
        with self._assistant_history_lock:
            rows = list(self._assistant_history[-limit:])
        return [
            {
                "role": str(item.get("role", "")),
                "content": str(item.get("content", "")),
                "source": self._normalize_memory_source(item.get("source", "gui")),
                "timestamp": "",
            }
            for item in rows
            if str(item.get("role", "")).strip() in ("user", "assistant", "system")
            and str(item.get("content", "")).strip()
        ]

    def _update_assistant_memory_entry(
        self,
        memory_id: int,
        content: str,
        metadata: Dict[str, Any],
    ) -> bool:
        if not self._assistant_memory_enabled:
            return False

        clean_content = (content or "").strip()
        if not clean_content:
            return False
        try:
            clean_id = int(memory_id)
        except Exception:
            return False
        if clean_id <= 0:
            return False

        session = get_sync_session()
        try:
            row = (
                session.query(AssistantMemory)
                .filter(
                    AssistantMemory.user_key == self._assistant_memory_user,
                    AssistantMemory.id == clean_id,
                )
                .first()
            )
            if row is None:
                return False
            row.content = clean_content
            row.extra_metadata = metadata
            session.commit()
            try:
                session.refresh(row)
            except Exception:
                pass
            rendered = self._memory_cache_entry_from_row(row)
            if rendered is not None:
                self._replace_memory_cache_entry(rendered)
                self._index_semantic_memory_entry_async(rendered)
            return True
        except Exception as exc:
            session.rollback()
            self._assistant_memory_enabled = False
            self._append_activity(
                f"Assistant memory update disabled after DB error: {exc}",
                level="error",
            )
            return False
        finally:
            session.close()

    def _persist_assistant_memory(
        self,
        role: str,
        content: str,
        source: str,
        memory_kind: str = "chat",
        categories: Optional[List[str]] = None,
        importance: int = 0,
        summary_key: str = "",
        extra_metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        if not self._assistant_memory_enabled:
            return

        clean_role = (role or "").strip().lower()
        clean_content = (content or "").strip()
        clean_source = self._normalize_memory_source(source)
        clean_kind = self._normalize_memory_kind(memory_kind)
        clean_categories = self._normalize_memory_categories(categories or [])
        clean_summary_key = re.sub(r"[^a-z0-9_:-]+", "_", (summary_key or "").strip().lower()).strip("_")
        try:
            parsed_importance = int(importance or 0)
        except Exception:
            parsed_importance = 0
        clean_importance = max(0, parsed_importance)

        if clean_role not in ("user", "assistant", "system") or not clean_content:
            return

        metadata: Dict[str, Any] = {
            "source": clean_source,
            "memory_kind": clean_kind,
        }
        now = self._now_local()
        metadata["timestamp"] = now.isoformat()
        metadata["date_key"] = now.date().isoformat()
        metadata["time_key"] = now.strftime("%H:%M")
        metadata["timezone"] = now.tzname() or "local"
        if clean_categories:
            metadata["categories"] = clean_categories
        if clean_importance > 0:
            metadata["importance"] = clean_importance
        if clean_kind == "summary" and clean_summary_key:
            metadata["summary_key"] = clean_summary_key

        if extra_metadata:
            for key, value in extra_metadata.items():
                if key == "mentioned_dates":
                    existing = metadata.get("mentioned_dates", [])
                    merged = []
                    if isinstance(existing, list):
                        merged.extend([str(v) for v in existing if str(v).strip()])
                    if isinstance(value, list):
                        merged.extend([str(v) for v in value if str(v).strip()])
                    if merged:
                        metadata["mentioned_dates"] = sorted(set(merged))
                    continue
                if key not in metadata:
                    metadata[key] = value

        if "mentioned_dates" not in metadata:
            extracted_dates = self._extract_mentioned_dates(clean_content)
            if extracted_dates:
                metadata["mentioned_dates"] = extracted_dates

        session = get_sync_session()
        try:
            # Add usage_count to metadata for promotion logic
            if "usage_count" not in metadata:
                metadata["usage_count"] = 1
            if "confidence" not in metadata:
                metadata["confidence"] = 0.5

            row = AssistantMemory(
                user_key=self._assistant_memory_user,
                role=clean_role,
                content=clean_content,
                confidence=metadata["confidence"],
                importance=clean_importance,
                extra_metadata=metadata,
            )
            session.add(row)
            session.flush()
            session.commit()
            try:
                session.refresh(row)
            except Exception:
                pass
            rendered = self._memory_cache_entry_from_row(row)
            if rendered is not None:
                self._append_memory_cache_entry(rendered)
                self._index_semantic_memory_entry_async(rendered)
        except Exception as exc:
            session.rollback()
            self._assistant_memory_enabled = False
            self._append_activity(
                f"Assistant memory persistence disabled after DB error: {exc}",
                level="error",
            )
        finally:
            session.close()

    def _build_summary_payloads(self) -> List[Dict[str, Any]]:
        cache_rows = list(reversed(self._get_memory_cache_snapshot()))  # newest first
        fact_rows = [
            row
            for row in cache_rows
            if self._normalize_memory_kind(row.get("memory_kind", "moment")) == "trait"
            and str(row.get("role", "")).strip().lower() in ("user", "system")
            and str(row.get("content", "")).strip()
        ]
        if not fact_rows:
            return []

        facts_by_category: Dict[str, List[str]] = {}
        seen_by_category: Dict[str, set[str]] = {}
        for row in fact_rows:
            content = self._collapse_text(str(row.get("content", "")))
            if not content:
                continue
            categories = self._normalize_memory_categories(row.get("categories", []))
            if not categories:
                categories = self._categorize_text(content)
            if not categories:
                continue
            normalized = re.sub(r"\s+", " ", content.lower())
            for category in categories:
                if category not in facts_by_category:
                    facts_by_category[category] = []
                    seen_by_category[category] = set()
                if len(facts_by_category[category]) >= self._assistant_memory_summary_facts_per_category:
                    continue
                if normalized in seen_by_category[category]:
                    continue
                seen_by_category[category].add(normalized)
                facts_by_category[category].append(content[:220])

        if not facts_by_category:
            return []

        ordered_categories: List[str] = []
        for category in self.MEMORY_CATEGORY_ORDER:
            if category in facts_by_category:
                ordered_categories.append(category)
        for category in facts_by_category.keys():
            if category not in ordered_categories:
                ordered_categories.append(category)
        ordered_categories = ordered_categories[: self._assistant_memory_summary_max_categories]

        payloads: List[Dict[str, Any]] = []
        for category in ordered_categories:
            facts = facts_by_category.get(category) or []
            if not facts:
                continue
            summary_text = "; ".join(facts[: self._assistant_memory_summary_facts_per_category])
            summary_text = summary_text[: self._assistant_memory_summary_max_chars]
            payloads.append(
                {
                    "summary_key": f"category:{category}",
                    "categories": [category, "profile"],
                    "importance": 2,
                    "content": f"{category.replace('_', ' ').title()} summary: {summary_text}",
                }
            )

        profile_chunks: List[str] = []
        for category in ordered_categories:
            facts = facts_by_category.get(category) or []
            if not facts:
                continue
            profile_chunks.append(f"{category}: {facts[0]}")
        if profile_chunks:
            profile_text = " | ".join(profile_chunks)
            profile_text = profile_text[: self._assistant_memory_summary_max_chars]
            payloads.append(
                {
                    "summary_key": "profile",
                    "categories": ["profile", "identity", "preferences"],
                    "importance": 3,
                    "content": f"Profile summary: {profile_text}",
                }
            )
        return payloads

    def _refresh_memory_summaries(self, force: bool = False) -> None:
        if not self._assistant_memory_enabled:
            return

        snapshot = self._get_memory_cache_snapshot()
        user_chat_count = sum(
            1
            for row in snapshot
            if str(row.get("role", "")).strip().lower() == "user"
            and self._normalize_memory_kind(row.get("memory_kind", "moment")) == "moment"
        )
        if user_chat_count <= 0:
            return

        if not force:
            delta = user_chat_count - self._assistant_last_summary_user_count
            if delta < self._assistant_memory_summary_interval:
                return

        payloads = self._build_summary_payloads()
        if not payloads:
            self._assistant_last_summary_user_count = user_chat_count
            return

        summary_map: Dict[str, Dict[str, Any]] = {}
        for row in reversed(snapshot):
            if self._normalize_memory_kind(row.get("memory_kind", "moment")) != "pattern":
                continue
            key = str(row.get("summary_key", "")).strip().lower()
            if not key:
                continue
            if key not in summary_map:
                summary_map[key] = row

        for payload in payloads:
            summary_key = str(payload.get("summary_key", "")).strip().lower()
            content = self._collapse_text(str(payload.get("content", "")))
            categories = self._normalize_memory_categories(payload.get("categories", []))
            importance = int(payload.get("importance", 0) or 0)
            if not summary_key or not content:
                continue

            metadata = {
                "source": "memory",
                "memory_kind": "pattern",
                "categories": categories,
                "summary_key": summary_key,
                "importance": max(0, importance),
            }

            existing = summary_map.get(summary_key)
            if existing is not None:
                existing_content = self._collapse_text(str(existing.get("content", "")))
                if existing_content == content:
                    continue
                existing_id = int(existing.get("id") or 0)
                updated = self._update_assistant_memory_entry(existing_id, content, metadata)
                if updated:
                    existing["content"] = content
                    existing["categories"] = categories
                    existing["importance"] = max(0, importance)
                    existing["memory_kind"] = "pattern"
                    existing["summary_key"] = summary_key
                    existing["source"] = "memory"
                    existing["metadata"] = metadata
            else:
                self._persist_assistant_memory(
                    role="system",
                    content=content,
                    source="memory",
                    memory_kind="pattern",
                    categories=categories,
                    importance=max(0, importance),
                    summary_key=summary_key,
                )

        self._assistant_last_summary_user_count = user_chat_count

        # Periodic background Meaning Layer analysis
        if user_chat_count % self.ASSISTANT_MEMORY_MEANING_INTERVAL == 0 or force:
            threading.Thread(target=self._refresh_meaning_memories, daemon=True).start()

    def _refresh_meaning_memories(self) -> None:
        """
        Background job to extract 'meaning', 'beliefs', and 'temporal patterns' from recent interactions.
        """
        if not self._assistant_memory_enabled:
            return

        self._append_activity("Starting periodic cognitive layer analysis (Meanings, Beliefs, Temporal Patterns)...")
        
        # 1. Fetch last 50 relevant chat interactions
        snapshot = self._get_memory_cache_snapshot()
        recent_chat = [
            row for row in reversed(snapshot)
            if self._normalize_memory_kind(row.get("memory_kind", "moment")) == "moment"
        ][:50]
        
        if not recent_chat:
            return

        conversation_text = ""
        recent_ids = []
        for msg in reversed(recent_chat):
            role = str(msg.get("role", "user")).upper()
            content = str(msg.get("content", ""))
            conversation_text += f"{role}: {content}\n"
            if msg.get("id"):
                recent_ids.append(msg["id"])

        # 2. Feed to a model to extract meanings, beliefs, and temporal patterns
        system_prompt = (
            "You are an expert cognitive and psychological analyst. Analyze the following conversation fragments. "
            "Identify: \n"
            "1. Patterns: Behavioral loops and recurring themes (e.g. 'Struggles with mental exhaustion when working long hours'). \n"
            "2. Beliefs: Core assumptions or drivers (Interpreted) (e.g. 'Values autonomy but seeks external validation'). \n"
            "3. TemporalPatterns: Behavioral loops tied to time (e.g. 'late-night overthinking'). \n\n"
            "Return a JSON object with three keys: 'meanings', 'beliefs', and 'temporal_patterns'. \n"
            "Meanings: [{topic, interpretation, evolution, confidence}] \n"
            "Beliefs: [{statement, confidence, volatility}] \n"
            "TemporalPatterns: [{pattern_name}] \n"
        )
        
        try:
            analysis_json = ""
            for chunk in self.local_llm.generate_response(
                prompt=f"Analyze this conversation:\n\n{conversation_text}",
                system_context=system_prompt,
            ):
                analysis_json += chunk
                if len(analysis_json) > 1500:
                    break

            # 3. Parse and store
            json_match = re.search(r"\{.*\}", analysis_json, re.DOTALL)
            if json_match:
                data = json.loads(json_match.group(0))
                
                # Store Meanings (Patterns)
                for m in data.get("meanings", []):
                    topic = m.get("topic", "general")
                    interpretation = m.get("interpretation", "")
                    evolution = m.get("evolution", "")
                    confidence = float(m.get("confidence", 0.5))
                    if interpretation:
                        self._persist_assistant_memory(
                            role="system",
                            content=f"Pattern: {interpretation} (Evolution: {evolution})",
                            source="memory",
                            memory_kind="belief",
                            extra_metadata={"topic": topic, "confidence": confidence}
                        )
                
                # Store Beliefs
                updated_belief_ids = []
                for b in data.get("beliefs", []):
                    statement = b.get("statement", "")
                    confidence = float(b.get("confidence", 0.5))
                    volatility = float(b.get("volatility", 0.3))
                    if statement:
                        belief_id = self._upsert_belief(statement, confidence, volatility, recent_ids)
                        if belief_id:
                            updated_belief_ids.append(belief_id)

                # Confidence Decay for unused/un-updated beliefs
                self._decay_beliefs(exclude_ids=updated_belief_ids)

                # Store Temporal Patterns
                for tp in data.get("temporal_patterns", []):
                    name = tp.get("pattern_name", "")
                    if name:
                        self._increment_temporal_pattern(name)

                self._append_activity("Cognitive layers (Meaning, Beliefs, Temporal) updated with new insights.", level="success")
        except Exception as exc:
            self._append_activity(f"Cognitive layer refresh failed: {exc}", level="warning")

    def _upsert_belief(self, statement: str, confidence: float, volatility: float, evidence_ids: List[int]) -> Optional[int]:
        session = get_sync_session()
        try:
            # Check if a similar belief exists (very basic semantic check - starts with same words)
            existing = session.query(AssistantBelief).filter(
                AssistantBelief.user_key == self._assistant_memory_user,
                AssistantBelief.statement.ilike(f"{statement[:20]}%")
            ).first()

            belief_id = None
            if existing:
                # Update logic: strengthen if same, or adjust based on volatility
                # For now, let's just average confidence for simplicity in this version
                existing.confidence = (existing.confidence + confidence) / 2.0
                existing.evidence_ids = list(set((existing.evidence_ids or []) + evidence_ids))
                belief_id = existing.id
            else:
                belief = AssistantBelief(
                    user_key=self._assistant_memory_user,
                    statement=statement,
                    confidence=confidence,
                    volatility=volatility,
                    evidence_ids=evidence_ids
                )
                session.add(belief)
                session.flush()
                belief_id = belief.id
            session.commit()
            return belief_id
        except Exception:
            session.rollback()
            return None
        finally:
            session.close()

    def _decay_beliefs(self, exclude_ids: List[int]) -> None:
        """
        Confidence decay for unused beliefs. confidence *= 0.98.
        """
        session = get_sync_session()
        try:
            # Decay beliefs not updated in the current cycle
            query = session.query(AssistantBelief).filter(
                AssistantBelief.user_key == self._assistant_memory_user
            )
            if exclude_ids:
                query = query.filter(AssistantBelief.id.notin_(exclude_ids))
            
            for belief in query.all():
                # Apply decay
                belief.confidence = float(belief.confidence) * 0.98
                # If confidence drops too low, it will eventually be ignored or removed
                if belief.confidence < 0.1:
                    session.delete(belief)
            
            session.commit()
        except Exception:
            session.rollback()
        finally:
            session.close()

    def _increment_temporal_pattern(self, name: str) -> None:
        session = get_sync_session()
        try:
            existing = session.query(TemporalPattern).filter(
                TemporalPattern.user_key == self._assistant_memory_user,
                TemporalPattern.pattern_name == name
            ).first()

            if existing:
                existing.frequency += 1
                existing.last_seen = datetime.now()
            else:
                pattern = TemporalPattern(
                    user_key=self._assistant_memory_user,
                    pattern_name=name,
                    frequency=1,
                    last_seen=datetime.now()
                )
                session.add(pattern)
            session.commit()
        except Exception:
            session.rollback()
        finally:
            session.close()

    def _get_active_beliefs(self, prompt: str = "", limit: int = 2) -> List[Dict[str, Any]]:
        if not self._assistant_memory_enabled:
            return []
        session = get_sync_session()
        try:
            # Fetch all potentially relevant beliefs
            rows = session.query(AssistantBelief).filter(
                AssistantBelief.user_key == self._assistant_memory_user,
                AssistantBelief.confidence >= 0.35
            ).all()
            
            scored_beliefs = []
            now = datetime.now().astimezone()
            
            for r in rows:
                # 1. Confidence (0-1)
                conf = float(r.confidence or 0.5)
                
                # 2. Recency (Decay score based on days since last update)
                last_upd = r.updated_at.astimezone() if r.updated_at else now
                days_old = (now - last_upd).days
                recency_score = max(0.5, 1.0 - (days_old / 30.0)) # decays over 30 days
                
                # 3. Relevance (Dynamic keyword/category match)
                relevance_score = 0.5
                if prompt:
                    prompt_lower = prompt.lower()
                    statement_lower = r.statement.lower()
                    # Simple keyword overlap
                    words = set(prompt_lower.split())
                    belief_words = set(statement_lower.split())
                    overlap = len(words.intersection(belief_words))
                    if overlap > 0:
                        relevance_score = min(1.0, 0.5 + (overlap * 0.1))
                
                # Final Score = conf * recency * relevance
                final_score = conf * recency_score * relevance_score
                
                scored_beliefs.append({
                    "statement": r.statement,
                    "confidence": conf,
                    "score": final_score,
                    "volatility": r.volatility,
                    "last_updated": r.updated_at.isoformat() if r.updated_at else ""
                })
            
            # Sort by final score and limit to top N (usually 1-2)
            scored_beliefs.sort(key=lambda x: x["score"], reverse=True)
            return scored_beliefs[:limit]
        except Exception:
            return []
        finally:
            session.close()

    def _get_temporal_patterns(self, limit: int = 3, min_frequency: int = 3) -> List[Dict[str, Any]]:
        if not self._assistant_memory_enabled:
            return []
        session = get_sync_session()
        try:
            rows = session.query(TemporalPattern).filter(
                TemporalPattern.user_key == self._assistant_memory_user,
                TemporalPattern.frequency >= min_frequency
            ).order_by(TemporalPattern.frequency.desc()).limit(limit).all()
            return [
                {
                    "pattern_name": r.pattern_name,
                    "frequency": r.frequency,
                    "last_seen": r.last_seen.isoformat() if r.last_seen else ""
                }
                for r in rows
            ]
        except Exception:
            return []
        finally:
            session.close()

    def _ingest_structured_user_memory(
        self,
        prompt: str,
        prompt_categories: List[str],
        mentioned_dates: Optional[List[str]] = None,
    ) -> None:
        if not self._assistant_memory_enabled:
            return

        facts = self._extract_structured_facts(prompt)
        snapshot = self._get_memory_cache_snapshot()
        existing_fact_keys: set[str] = set()
        for row in snapshot:
            if self._normalize_memory_kind(row.get("memory_kind", "moment")) != "trait":
                continue
            normalized = re.sub(r"\s+", " ", str(row.get("content", "")).strip().lower())
            if normalized:
                existing_fact_keys.add(normalized)

        inserted = 0
        for fact_text, fact_categories in facts:
            normalized_fact = re.sub(r"\s+", " ", fact_text.strip().lower())
            if not normalized_fact:
                continue

            # Check if it exists to reinforce it
            existing_id = None
            for row in snapshot:
                if self._normalize_memory_kind(row.get("memory_kind", "moment")) != "trait":
                    continue
                if normalized_fact in re.sub(r"\s+", " ", str(row.get("content", "")).strip().lower()):
                    existing_id = row.get("id")
                    break
            
            if existing_id:
                # REINFORCE instead of skip
                self._memory_service.reinforce_memory(str(existing_id))
                continue

            merged_categories = self._normalize_memory_categories(prompt_categories + fact_categories)
            if not merged_categories:
                merged_categories = self._categorize_text(fact_text)
            if not merged_categories:
                merged_categories = ["profile"]

            importance = 1
            if "identity" in merged_categories:
                importance = 3
            elif any(cat in merged_categories for cat in ("preferences", "goals", "work", "projects")):
                importance = 2

            self._persist_assistant_memory(
                role="system",
                content=fact_text,
                source="memory",
                memory_kind="trait",
                categories=merged_categories,
                importance=importance,
                extra_metadata={"mentioned_dates": mentioned_dates} if mentioned_dates else None,
            )
            existing_fact_keys.add(normalized_fact)
            inserted += 1

        self._refresh_memory_summaries(force=inserted > 0)

    def _append_assistant_history(
        self,
        prompt: str,
        response: str,
        source: str = "gui",
        system_note: Optional[str] = None,
    ) -> None:
        clean_prompt = (prompt or "").strip()
        clean_response = (response or "").strip()
        clean_system_note = (system_note or "").strip()
        clean_source = self._normalize_memory_source(source)
        if not clean_prompt and not clean_response and not clean_system_note:
            return

        prompt_categories: List[str] = self._categorize_text(clean_prompt) if clean_prompt else []

        with self._assistant_history_lock:
            if clean_system_note:
                self._assistant_history.append({"role": "system", "content": clean_system_note, "source": clean_source})
            if clean_prompt:
                self._assistant_history.append({"role": "user", "content": clean_prompt, "source": clean_source})
            if clean_response:
                self._assistant_history.append({"role": "assistant", "content": clean_response, "source": clean_source})
            if len(self._assistant_history) > self.ASSISTANT_HISTORY_LIMIT:
                self._assistant_history = self._assistant_history[-self.ASSISTANT_HISTORY_LIMIT :]

        if clean_prompt:
            mentioned_dates = self._extract_mentioned_dates(clean_prompt)
            self._persist_assistant_memory(
                role="user",
                content=clean_prompt,
                source=clean_source,
                memory_kind="moment",
                categories=prompt_categories,
                extra_metadata={"mentioned_dates": mentioned_dates} if mentioned_dates else None,
            )
            self._ingest_structured_user_memory(
                clean_prompt,
                prompt_categories=prompt_categories,
                mentioned_dates=mentioned_dates,
            )
        if clean_response:
                self._persist_assistant_memory(
                    role="assistant",
                    content=clean_response,
                    source=clean_source,
                    memory_kind="moment",
            )

    # ------------------------------------------------------------------
    # Health/event bus
    # ------------------------------------------------------------------
    def run_health_check(self) -> Dict[str, Any]:
        checks = {
            "LLM": check_llm,
            "PostgreSQL": check_database,
            "Qdrant": check_vector_store,
        }
        results: Dict[str, Dict[str, Any]] = {}
        all_ok = True
        for service_name, fn in checks.items():
            try:
                ok = bool(fn())
                results[service_name] = {"ok": ok, "error": ""}
            except Exception as exc:
                ok = False
                results[service_name] = {"ok": False, "error": str(exc)}
            self._last_health_results[service_name] = ok
            all_ok = all_ok and ok

        if all_ok:
            self._append_activity("System health check completed.", level="success")
        else:
            self._append_activity("System health check found failures.", level="error")
            for service_name, result in results.items():
                if result["error"]:
                    self._append_activity(
                        f"{service_name} error: {result['error']}",
                        level="error",
                    )

        payload = {"results": results, "all_ok": all_ok}
        self._emit("health_check_complete", payload)
        return payload

    def start_event_bus(self) -> Dict[str, Any]:
        if self.event_bus is not None:
            self._append_activity("Event bus already running.")
            return {"started": False, "message": "Event bus already running."}

        self.event_bus = EventBus()
        self.event_callbacks = {}
        for event_type in self.DEFAULT_EVENT_TYPES:
            self._ensure_event_subscription(event_type)
        self._register_event_handlers()
        self._ensure_behavior_analyzer()

        self._append_activity("Event bus started.", level="success")
        payload = {"started": True, "runtime": self.get_runtime_metrics()}
        self._emit("runtime_metrics", payload["runtime"])
        return payload

    def stop_event_bus(self) -> Dict[str, Any]:
        if self.event_bus is None:
            self._append_activity("Event bus is not running.")
            return {"stopped": False, "message": "Event bus is not running."}

        try:
            self.event_bus.stop()
        except Exception as exc:
            self._append_activity(f"Event bus stop error: {exc}", level="error")
        self.event_bus = None
        self._stop_behavior_analyzer()
        self.event_callbacks = {}
        self._last_event = "-"

        self._append_activity("Event bus stopped.")
        payload = {"stopped": True, "runtime": self.get_runtime_metrics()}
        self._emit("runtime_metrics", payload["runtime"])
        return payload

    def _ensure_event_subscription(self, event_type: str) -> None:
        if self.event_bus is None or event_type in self.event_callbacks:
            return

        def _callback(data: dict, event_type: str = event_type) -> None:
            self._on_event_received(event_type, data)

        self.event_bus.subscribe(event_type, _callback)
        self.event_callbacks[event_type] = _callback

    def _register_event_handlers(self) -> None:
        if self.event_bus is None:
            return
        self.event_bus.subscribe_background("USER_SPOKE", self._handle_user_spoke_event)
        self.event_bus.subscribe_background("LLM_REPLIED", self._handle_llm_replied_event)
        self.event_bus.subscribe_background("ACTION_EXECUTED", self._handle_action_executed_event)

    def _on_event_received(self, event_type: str, payload: dict) -> None:
        self._last_event = event_type
        self._new_event_counter += 1
        event_payload = {
            "timestamp": datetime.now().strftime("%H:%M:%S"),
            "event_type": event_type,
            "payload": payload,
            "count": self._new_event_counter,
            "runtime": self.get_runtime_metrics(),
        }
        self._emit("event_received", event_payload)
        self._append_activity(f"Event observed: {event_type}")

    def publish_event(self, event_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not event_type.strip():
            raise ValueError("Event type is required.")
        if not isinstance(payload, dict):
            raise ValueError("Payload must be a JSON object.")

        if self.event_bus is None:
            self.start_event_bus()
        if self.event_bus is None:
            raise RuntimeError("Event bus failed to start.")

        clean_type = event_type.strip()
        self._ensure_event_subscription(clean_type)
        self.event_bus.publish(clean_type, payload)
        self._append_activity(f"Published event: {clean_type}", level="success")
        return {"published": True, "event_type": clean_type}

    # ------------------------------------------------------------------
    # Assistant
    # ------------------------------------------------------------------
    def _get_persona_manager(self, username: Optional[str] = None) -> Any:
        target_username = (username or self._persona_username or "default").strip() or "default"
        username_changed = target_username != self._persona_username
        if self.persona_manager is None or username_changed:
            self.persona_manager = PersonaManager(username=target_username)
            self._persona_username = target_username
            if username_changed:
                self._stop_behavior_analyzer()
                if self.event_bus is not None:
                    self._ensure_behavior_analyzer(manager=self.persona_manager)
        return self.persona_manager

    def _ensure_behavior_analyzer(self, manager: Optional[Any] = None) -> None:
        if BehaviorAnalyzer is None:
            return
        if self._behavior_analyzer is not None and self._behavior_analyzer.is_alive():
            return
        persona_manager = manager or self._get_persona_manager()
        try:
            analyzer = BehaviorAnalyzer(persona_manager=persona_manager)
            analyzer.start()
            self._behavior_analyzer = analyzer
        except Exception:
            self._behavior_analyzer = None

    def _stop_behavior_analyzer(self) -> None:
        analyzer = self._behavior_analyzer
        self._behavior_analyzer = None
        if analyzer is None:
            return
        try:
            analyzer.stop()
            analyzer.join(timeout=1.2)
        except Exception:
            return

    def _apply_persona_signal(self, trait_name: str, delta: float, confidence: float = 1.0) -> bool:
        manager = self._get_persona_manager(username=self._persona_username)
        try:
            if hasattr(manager, "apply_trait_signal"):
                return bool(manager.apply_trait_signal(trait_name, delta, confidence=confidence))
            manager.update_trait(trait_name, delta)
            return True
        except Exception:
            return False

    @staticmethod
    def _infer_sentiment_from_text(text: str) -> str:
        lowered = str(text or "").strip().lower()
        if not lowered:
            return "neutral"
        negative_terms = (
            "bad",
            "terrible",
            "hate",
            "annoying",
            "frustrated",
            "angry",
            "not working",
            "broken",
            "failed",
            "worse",
            "anxious",
            "anxiety",
            "depressed",
            "depression",
            "overwhelmed",
            "burned out",
            "burnt out",
            "panic",
            "therapy",
            "therapist",
        )
        positive_terms = (
            "great",
            "awesome",
            "good",
            "love",
            "nice",
            "perfect",
            "thanks",
            "thank you",
            "works",
            "better",
        )
        if any(term in lowered for term in negative_terms):
            return "negative"
        if any(term in lowered for term in positive_terms):
            return "positive"
        return "neutral"

    @staticmethod
    def _is_mental_health_support_request(text: str) -> bool:
        lowered = str(text or "").strip().lower()
        if not lowered:
            return False
        terms = (
            "therapist",
            "therapy",
            "counselor",
            "counsellor",
            "counseling",
            "counselling",
            "mental health",
            "anxiety",
            "depression",
            "panic",
            "burned out",
            "burnt out",
            "overwhelmed",
            "can't cope",
            "cant cope",
            "can't handle",
            "cant handle",
            "i need help emotionally",
            "i need mental help",
        )
        if any(term in lowered for term in terms):
            return True
        return bool(re.search(r"\bneed\b.{0,30}\b(therap(?:y|ist)|counsel(?:or|ling))\b", lowered))

    @staticmethod
    def _is_self_harm_risk(text: str) -> bool:
        lowered = str(text or "").strip().lower()
        if not lowered:
            return False
        patterns = (
            r"\bsuicid(?:e|al)\b",
            r"\bkill myself\b",
            r"\bend my life\b",
            r"\bself[- ]?harm\b",
            r"\bhurt myself\b",
            r"\bi (?:want|wanna) to die\b",
            r"\bdon'?t want to live\b",
            r"\bi wish i was dead\b",
        )
        return any(re.search(pattern, lowered) for pattern in patterns)

    def _handle_user_spoke_event(self, data: Dict[str, Any]) -> None:
        self._apply_persona_signal("verbosity", 0.01, confidence=0.7)
        analyzer = self._behavior_analyzer
        if analyzer is not None:
            sentiment = self._infer_sentiment_from_text(str(data.get("text", "") or ""))
            if sentiment in ("positive", "negative"):
                analyzer.add_feedback_event({"sentiment": sentiment})

    def _handle_llm_replied_event(self, data: Dict[str, Any]) -> None:
        analyzer = self._behavior_analyzer
        if analyzer is None:
            return
        text = str(data.get("text", "") or "")
        if not text:
            return
        sentiment = self._infer_sentiment_from_text(text)
        if sentiment in ("positive", "negative"):
            analyzer.add_feedback_event({"sentiment": sentiment})

    def _handle_action_executed_event(self, data: Dict[str, Any]) -> None:
        log_event("info", "action_executed", data)
        analyzer = self._behavior_analyzer
        if analyzer is None:
            return
        command = data.get("command", {}) if isinstance(data.get("command"), dict) else {}
        tool = str(command.get("tool", "")).strip().lower()
        action = str(command.get("action", "")).strip().lower()
        params = command.get("params")
        if params is None:
            params = command.get("arguments", {})
        params = params if isinstance(params, dict) else {}
        app_name = ""
        if tool == "open_app":
            app_name = str(params.get("application", "")).strip()
        elif tool == "desktop" and action in ("open_application", "close_application"):
            app_name = str(params.get("application", "")).strip()
        elif tool == "browser":
            url = str(params.get("url", "")).strip().lower()
            query = str(params.get("query", "")).strip().lower()
            if "youtube" in url or "youtube" in query:
                app_name = "YouTube"
            elif "spotify" in url or "spotify" in query:
                app_name = "Spotify"
        if app_name:
            analyzer.add_window_event({"app_name": app_name, "timestamp": datetime.now().isoformat()})

    def _drain_tts_queue_locked(self) -> None:
        self._voice_service._drain_tts_queue_locked()

    def _is_tts_active(self) -> bool:
        return self._voice_service._is_tts_active()

    def _handle_wake_detected(self) -> None:
        self._voice_service._handle_wake_detected()

    def _speak_text_async(self, text: str, request_id: Optional[int] = None) -> None:
        self._voice_service._speak_text_async(text, request_id=request_id)

    def _take_speech_chunk(self, buffer: str) -> Tuple[str, str]:
        return self._voice_service._take_speech_chunk(buffer)

    def _generate_decision_frame(self, prompt: str, memory_context: str, emotion: str = "neutral") -> str:
        """
        Determines the 'Thinking Layer' before generation.
        Decides on depth, challenge vs support, and pattern awareness with confidence gating.
        """
        if not memory_context:
            return ""

        # 1. State-Based Overrides (Immediate Safety)
        if emotion in ("distress", "sad", "angry", "overwhelmed"):
            return (
                "[Decision Frame]\n"
                "- Depth: low\n"
                "- Approach: support\n"
                "- Shape: short_acknowledgment\n"
                "- Reasoning: User is in a sensitive emotional state. Disable all analysis/challenge modes.\n"
            )

        # 1.1 Micro-Response Bypass for Low-Effort / High-Emotion
        is_short = len(prompt.split()) < 10 or len(prompt) < 60
        if is_short and emotion != "neutral":
            return (
                "[Decision Frame]\n"
                "- Depth: low\n"
                "- Approach: support\n"
                "- Shape: short_acknowledgment\n"
                "- Reasoning: Low-effort/high-emotion input detected (< 10 words or < 60 chars). Forcing micro-response bypass.\n"
            )

        # 2. Cooldown Logic
        with self._assistant_history_lock:
            current_index = len(self._assistant_history)
        cooldown_period = 10 # messages
        can_challenge = (current_index - self._last_challenge_index) >= cooldown_period

        # 3. Imperfect Timing: Occasionally delay a high-confidence insight by 1-2 messages
        # We can simulate this by randomly forcing 'support' even if can_challenge is true
        force_delay = random.random() < 0.15 # 15% chance to delay insight

        system_prompt = (
            "You are the internal 'Decision Framing' layer of an advanced AI thinking partner. "
            "Analyze the prompt and the provided context (Beliefs, Patterns, Memories).\n\n"
            "## RULES FOR RESTRAINT & VARIABILITY\n"
            "1. RESPONSE SHAPE: Select one shape to break the 'AI rhythm': \n"
            "   - 'direct_answer': Simple and factual.\n"
            "   - 'observation_only': Just state what you see, no advice.\n"
            "   - 'question_only': Respond with a single deep question.\n"
            "   - 'short_acknowledgment': e.g. 'Yeah, that makes sense'.\n"
            "   - 'reframe_then_stop': Reframe the user's situation and stop there.\n"
            "2. PARTIAL INSIGHT: If insight_depth is 'high', only surface 60-70% of the pattern. Invite the user to bridge the gap. Do not over-explain.\n"
            "3. EFFORT ILLUSION: Occasionally use 'effort' phrases like 'I'm trying to piece this together...' or 'Let me think about that for a second'.\n"
            "4. CONFIDENCE GATING: \n"
            "   - < 0.5 confidence: DO NOT challenge or interrupt. Only observe.\n"
            "   - 0.5-0.7 confidence: Suggest gently using 'hedging' language.\n"
            "   - > 0.85 confidence: You may challenge or interrupt.\n"
            "5. ARBITRATION: Select TOP 1-2 beliefs/patterns only. \n"
            "6. SILENCE INTELLIGENCE: If user is short or emotional, keep depth 'medium' and verbosity 'low'.\n\n"
            f"COOLDOWN STATUS: {'Ready' if (can_challenge and not force_delay) else 'Delayed/Cooldown'}.\n\n"
            "Return a JSON object with: \n"
            "1. applicable_beliefs: [string] (max 2) \n"
            "2. depth_level: 'low' | 'medium' | 'high' \n"
            "3. approach: 'support' | 'suggest' | 'guide' | 'challenge' | 'pattern_interrupt' \n"
            "4. response_shape: string (from list above) \n"
            "5. effort_illusion: boolean \n"
            "6. reasoning: string \n"
        )

        try:
            frame_json = ""
            for chunk in self.local_llm.generate_response(
                prompt=f"Context:\n{memory_context}\n\nUser Prompt: {prompt}",
                system_context=system_prompt,
            ):
                frame_json += chunk
                if len(frame_json) > 1500:
                    break

            json_match = re.search(r"\{.*\}", frame_json, re.DOTALL)
            if json_match:
                frame = json.loads(json_match.group(0))
                
                approach = frame.get("approach", "support")
                depth = frame.get("depth_level", "medium")
                beliefs = frame.get("applicable_beliefs", [])
                shape = frame.get("response_shape", "direct_answer")
                effort = frame.get("effort_illusion", False)
                
                # Enforce cooldown or random delay
                if approach in ("challenge", "pattern_interrupt") and (not can_challenge or force_delay):
                    approach = "guide" if can_challenge else "support"
                
                # Track last challenge
                if approach in ("challenge", "pattern_interrupt"):
                    self._last_challenge_index = current_index

                frame_text = (
                    f"[Decision Frame]\n"
                    f"- Depth: {depth}\n"
                    f"- Approach: {approach}\n"
                    f"- Shape: {shape}\n"
                )
                if effort:
                    frame_text += "- Effort Illusion: Enabled\n"
                if beliefs:
                    frame_text += f"- Active Beliefs: {', '.join(beliefs)}\n"
                
                # Pre-generation instructions
                frame_text += f"- Note: Use the {shape} response shape.\n"
                if effort:
                    frame_text += "- Note: Use an 'effort' phrase like 'I'm trying to piece this together...'.\n"
                if depth == "high":
                    frame_text += "- Note: Deliver only 60-70% of the insight. Let the user bridge the gap.\n"
                frame_text += "- Note: Use hedging language (It seems like...) for suggests/guides.\n"
                frame_text += "- Note: Reinforce user autonomy (e.g. 'Tell me if I'm off here').\n"
                
                return frame_text
        except Exception:
            pass
        return ""

    def _run_assistant_request(
        self,
        prompt: str,
        use_persona: bool,
        persona_mode: str,
        source: str,
        request_id: Optional[str],
        publish_user_event: bool,
    ) -> Dict[str, Any]:
        started = datetime.now()
        stage_started_at = time.perf_counter()
        stage_latencies_ms: Dict[str, int] = {}

        request_context = self._assistant_context_builder.build(
            prompt=prompt,
            use_persona=use_persona,
            persona_mode=persona_mode,
        )
        file_refs = request_context.file_refs
        prompt_for_llm = request_context.prompt_for_llm
        resolved_persona_mode = request_context.resolved_persona_mode
        history = request_context.history
        has_attachment_context = request_context.has_attachment_context
        attachment_history_note = request_context.attachment_history_note
        stage_latencies_ms["context_ms"] = int((time.perf_counter() - stage_started_at) * 1000)

        stage_started_at = time.perf_counter()
        prompt_analysis = self._assistant_prompt_analyzer.analyze(prompt_for_llm)
        intent = prompt_analysis.intent
        emotion = prompt_analysis.emotion
        is_short = prompt_analysis.is_short
        mental_support_request = prompt_analysis.mental_support_request
        high_risk_mental = prompt_analysis.high_risk_mental
        stage_latencies_ms["analysis_ms"] = int((time.perf_counter() - stage_started_at) * 1000)

        execution_profile = self._assistant_execution_planner.select_profile(
            prompt_for_llm=prompt_for_llm,
            analysis=prompt_analysis,
            has_attachment_context=has_attachment_context,
        )

        prompt_profile = self._assistant_prompt_composer.select_profile(
            prompt_for_llm=prompt_for_llm,
            analysis=prompt_analysis,
            has_attachment_context=has_attachment_context,
        )
        memory_blend_requested = (
            self._prompt_requests_memory_blend(prompt_for_llm)
            or self._is_identity_memory_query(prompt_for_llm)
        )
        safety_guidance: List[str] = []
        task_guidance: List[str] = []
        style_guidance: List[str] = []
        forced_direct_response: Optional[str] = None
        forced_direct_source = source
        forced_direct_detail = ""
        forced_direct_reason: Optional[str] = None

        if high_risk_mental and not has_attachment_context:
            forced_direct_response = (
                "I'm really glad you said this. If you might act on these thoughts, call emergency services now. "
                "If you can, reach out to someone you trust and stay with them while we keep talking."
            )
            forced_direct_source = "mental_health_safety"
            forced_direct_detail = "safety_heuristic"
            forced_direct_reason = "safety_first_response"

        if forced_direct_response is None and is_short and mental_support_request and not has_attachment_context:
            supportive_responses = [
                "Thanks for saying that. Wanting therapist support is a strong step. If you want, tell me what feels heaviest right now.",
                "I hear you. Reaching out for therapy help is a solid move. We can keep this simple, what feels most urgent today?",
                "That makes sense, and you don't have to carry it alone. If you want, share what's been hardest lately and we'll take it one step at a time.",
            ]
            forced_direct_response = random.choice(supportive_responses)
            forced_direct_source = "mental_health_support"
            forced_direct_detail = "support_heuristic"
            forced_direct_reason = "direct_support"

        belief_limit = 1 if is_short else 2
        beliefs: List[Dict[str, Any]] = []
        temporal_patterns: List[Dict[str, Any]] = []
        if forced_direct_response is None:
            beliefs = self._get_active_beliefs(prompt=prompt_for_llm, limit=belief_limit)
            if not is_short:
                temporal_patterns = self._get_temporal_patterns(limit=2)

        # Silence Intelligence: Detect short, high-emotion or low-intent messages
        has_belief_match = len(beliefs) > 0 and beliefs[0]["score"] > 0.6
        
        # Substantive request detection for short messages
        substantive_terms = (
            "make", "write", "essay", "summarize", "explain", "tell", "create", "generate",
            "show", "find", "search", "who", "what", "how", "when", "where", "why",
            "calculate", "open", "launch", "start", "stop", "close", "read", "check",
            "list", "describe", "define", "analyze", "compare", "draft", "report",
            "about", "meaning", "info", "fact"
        )
        is_substantive = is_short and any(term in prompt_for_llm.lower() for term in substantive_terms)

        # 1. IMMEDIATE MICRO-RESPONSE BYPASS
        if is_short and emotion != "neutral" and not has_attachment_context:
            # Check for progressive expansion request (e.g. "help me focus", "what next")
            help_request_terms = ("help", "focus", "do next", "advice", "what should i")
            is_progressive_request = any(term in prompt_for_llm.lower() for term in help_request_terms)
            
            # Check for social queries about the assistant (e.g. "u good?", "how are you")
            social_terms = ("u good", "how are you", "how r u", "how you doing", "u ok", "you good", "are you")
            is_social_query = any(term in prompt_for_llm.lower() for term in social_terms)

            if not is_progressive_request and not is_social_query and not is_substantive:
                self._append_activity("[Silence Intelligence] Low-effort/High-emotion input. Bypassing deep analysis.")
                if emotion == "positive":
                    micro_responses = [
                        "I'm glad to hear that.",
                        "That's great!",
                        "Happy to hear things are going well.",
                        "That's the spirit!"
                    ]
                else: # negative / distress
                    micro_responses = [
                        "I hear you. That sounds exhausting.",
                        "I get it. Sounds like a long day.",
                        "That sounds tiring. Maybe a short break would help?",
                        "I hear you. Do you want to rest a bit or chat?",
                        "I'm here. Sounds like a lot to carry right now."
                    ]
                if forced_direct_response is None:
                    forced_direct_response = random.choice(micro_responses)
                    forced_direct_source = "micro_response"
                    forced_direct_detail = "heuristic"
                    forced_direct_reason = "direct_micro_response"
            else:
                self._append_activity(f"[Silence Intelligence] {'Social' if is_social_query else 'Progressive'} query detected. Using full flow.")
                # Continue to normal flow for detailed or social response
        
        if is_short:
            if has_attachment_context:
                task_guidance.append(
                    "[Constraint] The user's short message comes with attached-file context. "
                    "Read that attachment context and respond specifically to what it says."
                )
            elif mental_support_request:
                style_guidance.append(
                    "[Constraint] The user is asking for emotional/therapy support. "
                    "Write like a real human: warm, concise, and grounded. "
                    "Ask at most ONE gentle question. Avoid stacked questions and scripted therapy phrasing."
                )
            elif emotion != "neutral" and emotion != "distress" and not is_substantive:
                # Mild emotion, short message -> simple acknowledgment
                style_guidance.append("[Constraint] Mild signal. Provide a simple, human-like acknowledgment (e.g. 'Yeah, that makes sense' or 'Fair point'). No redirection needed.")
            elif emotion == "distress":
                safety_guidance.append(
                    "[Constraint] User is in distress. Keep response concise, supportive, and avoid over-analysis. "
                    "Use natural language and ask at most ONE question."
                )
            elif not self._is_complex_task(prompt_for_llm) and not has_belief_match and not is_substantive:
                # No help asked, no belief relevance, short message -> "Do Nothing" style
                style_guidance.append("[Constraint] No specific request or belief match. Provide a minimal, grounded presence (e.g. 'Got it' or 'I see').")
        elif mental_support_request:
            style_guidance.append(
                "[Constraint] Emotional support tone: keep to 2-5 sentences, one gentle question max, no bullet list, no repetitive check-ins."
            )

        # Cognitive Pacing Hint
        if self._is_complex_task(prompt_for_llm) or emotion in ("distress", "overwhelmed"):
            style_guidance.append("[Pacing] Slower, more considered response. Acknowledge depth before proceeding.")
        else:
            style_guidance.append("[Pacing] Direct and efficient.")

        # execution_plan itself (with the real use_memory) isn't built until
        # after this point, so this is a memory-blind preview of its
        # constraints -- good enough for attachment_grounding, which is
        # known now. Supplementary only: the is_short+has_attachment_context
        # combination above already has its own specific guidance; this
        # covers the gap that combination doesn't -- a longer message with
        # attachment context, which nothing above currently addresses at all.
        try:
            preview_constraints = self._assistant_execution_planner._constraints_from_analysis(
                analysis=prompt_analysis,
                profile=execution_profile,
                has_attachment_context=has_attachment_context,
                use_memory=False,
            )
        except Exception:
            preview_constraints = []
        if "attachment_grounding" in preview_constraints and not is_short:
            task_guidance.append(
                "[Constraint] Attached-file context is available. Read it and ground your response in "
                "what it actually says rather than answering generically."
            )

        stage_started_at = time.perf_counter()
        memory_context = None
        if (
            execution_profile.memory_line_limit > 0
            and self._assistant_prompt_composer.should_build_memory_context(
            profile=prompt_profile,
            prompt_for_llm=prompt_for_llm,
            analysis=prompt_analysis,
            has_attachment_context=has_attachment_context,
            memory_blend_requested=memory_blend_requested,
            )
        ):
            memory_context = self._build_long_term_memory_context(
                prompt_for_llm,
                intent=intent,
                emotion=emotion,
                beliefs=beliefs,
                temporal_patterns=temporal_patterns,
                is_short=is_short,
            )
            if memory_context:
                memory_context = self._assistant_execution_planner.trim_memory_context(
                    memory_context,
                    line_limit=execution_profile.memory_line_limit,
                )

        # Decision Framing Layer
        decision_frame = ""
        if execution_profile.allow_decision_frame and self._assistant_prompt_composer.should_build_decision_frame(
            profile=prompt_profile,
            analysis=prompt_analysis,
            memory_context=memory_context,
        ):
            decision_frame = self._generate_decision_frame(prompt_for_llm, memory_context or "", emotion=emotion)

        composer_result = self._assistant_prompt_composer.compose(
            prompt_for_llm=prompt_for_llm,
            request_context=request_context,
            analysis=prompt_analysis,
            profile=prompt_profile,
            safety_lines=safety_guidance,
            task_lines=task_guidance,
            style_lines=style_guidance,
            memory_context=memory_context,
            decision_frame=decision_frame,
            memory_blend_requested=memory_blend_requested,
            attachment_top_k_override=execution_profile.rag_top_k,
            memory_top_k_override=execution_profile.memory_top_k,
        )
        system_context = composer_result.system_context
        stage_latencies_ms["compose_ms"] = int((time.perf_counter() - stage_started_at) * 1000)

        stage_started_at = time.perf_counter()
        execution_plan = self._assistant_execution_planner.build_plan(
            prompt_for_llm=prompt_for_llm,
            analysis=prompt_analysis,
            composer_result=composer_result,
            profile=execution_profile,
            has_attachment_context=has_attachment_context,
            file_refs=file_refs,
            memory_context_available=bool(memory_context),
            force_direct_reply=bool(forced_direct_response),
            direct_reason=forced_direct_reason,
        )
        stage_latencies_ms["planning_ms"] = int((time.perf_counter() - stage_started_at) * 1000)

        if publish_user_event and self.event_bus is not None:
            self.event_bus.publish("USER_SPOKE", {"text": prompt, "source": source})

        def _respond_with_tool_payload(
            tool_payload: Dict[str, Any],
            source_override: Optional[str] = None,
            routing_info: Optional[Dict[str, Any]] = None,
        ) -> Dict[str, Any]:
            response_text = ""
            if tool_payload.get("success"):
                header = f"{tool_payload.get('action_name','Action')}: {tool_payload.get('result','')}"
                steps = tool_payload.get("steps") or []
                if steps:
                    lines = []
                    for s in steps:
                        t = s.get("time", "")
                        status = "✓" if s.get("success") else "✗"
                        action = s.get("action", s.get("command", "?"))
                        result_text = (s.get("result", "") or "")[:120]
                        dur = int(s.get("duration_ms", 0))
                        if t:
                            lines.append(f"- [{t}] [{status}] {action} → {result_text} ({dur}ms)")
                        else:
                            lines.append(f"- [{status}] {action} → {result_text} ({dur}ms)")
                    response_text = header + "\nSteps:\n" + "\n".join(lines)
                else:
                    response_text = header
            else:
                clar = tool_payload.get("clarifications") or []
                if clar:
                    response_text = "Clarifications needed: " + "; ".join(clar)
                else:
                    error_msg = tool_payload.get("error") or tool_payload.get("result") or ""
                    steps = tool_payload.get("steps") or []
                    if steps:
                        step_descriptions = []
                        for s in steps:
                            action = s.get("action", s.get("command", "?"))
                            status = "✓" if s.get("success") else "✗"
                            result_text = (s.get("result", "") or "")[:120]
                            step_descriptions.append(f"  [{status}] {action}: {result_text}")
                        response_text = str(error_msg or "Automation failed.") + "\nSteps:\n" + "\n".join(step_descriptions)
                    else:
                        response_text = str(error_msg or "Unable to execute automation.")
            elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
            result = {
                "request_id": request_id,
                "response": response_text,
                "elapsed_ms": elapsed_ms,
                "chars": len(response_text),
                "source": source_override or source,
                "use_persona": use_persona,
                "persona_mode": resolved_persona_mode,
                "interrupted": False,
                "prompt_used": prompt_for_llm,
                "execution": self._assistant_execution_info(
                    kind="tool",
                    detail=source_override or source,
                ),
            }
            if attachment_history_note:
                result["attachment_history_note"] = attachment_history_note
            if self._assistant_routing_debug and routing_info:
                result["routing"] = routing_info
            self._emit("assistant_complete", result)
            return result

        def _respond_with_direct_text(
            *,
            response_text: str,
            source_override: str,
            detail: str,
            plan_route: str,
            reflection: Optional[ReflectionResult] = None,
            plan_telemetry: Optional[Dict[str, Any]] = None,
        ) -> Dict[str, Any]:
            elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
            result = {
                "request_id": request_id,
                "response": response_text,
                "elapsed_ms": elapsed_ms,
                "chars": len(response_text),
                "source": source_override,
                "use_persona": use_persona,
                "persona_mode": resolved_persona_mode,
                "interrupted": False,
                "prompt_used": prompt_for_llm,
                "execution": self._assistant_execution_info(kind="local", detail=detail),
                "plan": {
                    "plan_id": execution_plan.plan_id,
                    "route": plan_route,
                    "profile": execution_plan.profile.name,
                    "objective": execution_plan.primary_objective,
                },
            }
            if reflection is not None:
                result["reflection"] = {
                    "answered_user_goal": reflection.answered_user_goal,
                    "safety_ok": reflection.safety_ok,
                    "needs_tool": reflection.needs_tool,
                    "needs_followup": reflection.needs_followup,
                    "empathy_ok": reflection.empathy_ok,
                    "tone_consistency_ok": reflection.tone_consistency_ok,
                    "overquestioning_ok": reflection.overquestioning_ok,
                    "success": reflection.success,
                    "reason": reflection.reason,
                }
            if plan_telemetry is not None:
                result["plan_telemetry"] = dict(plan_telemetry)
            if attachment_history_note:
                result["attachment_history_note"] = attachment_history_note
            self._emit("assistant_complete", result)
            return result

        def _record_plan_telemetry(
            *,
            selected_route: str,
            retries: int,
            reflection: Optional[ReflectionResult],
        ) -> Dict[str, Any]:
            payload: Dict[str, Any] = {
                "plan_id": execution_plan.plan_id,
                "selected_route": selected_route,
                "profile": execution_plan.profile.name,
                "objective": execution_plan.primary_objective,
                "stage_latencies_ms": dict(stage_latencies_ms),
                "retries": int(max(0, retries)),
            }
            if reflection is not None:
                payload["reflection"] = {
                    "answered_user_goal": reflection.answered_user_goal,
                    "safety_ok": reflection.safety_ok,
                    "needs_tool": reflection.needs_tool,
                    "needs_followup": reflection.needs_followup,
                    "empathy_ok": reflection.empathy_ok,
                    "tone_consistency_ok": reflection.tone_consistency_ok,
                    "overquestioning_ok": reflection.overquestioning_ok,
                    "success": reflection.success,
                    "reason": reflection.reason,
                    "suggested_repair_step": reflection.suggested_repair_step,
                }
            self._record_assistant_plan_telemetry(payload)
            return payload

        selected_route = execution_plan.primary_step
        router_result: Dict[str, Any] = {}
        scores: Dict[str, float] = {}
        decision: Dict[str, Any] = {}
        privacy_mode = self._assistant_privacy_mode
        retries_used = 0
        reflection_result: Optional[ReflectionResult] = None

        if selected_route == "direct_reply" and forced_direct_response:
            stage_started_at = time.perf_counter()
            reflection_result = self._assistant_reflection_engine.evaluate(
                prompt_for_llm=prompt_for_llm,
                response_text=forced_direct_response,
                analysis=prompt_analysis,
                plan=execution_plan,
            )
            stage_latencies_ms["reflection_ms"] = int((time.perf_counter() - stage_started_at) * 1000)
            plan_telemetry = _record_plan_telemetry(
                selected_route=selected_route,
                retries=retries_used,
                reflection=reflection_result,
            )
            result = _respond_with_direct_text(
                response_text=forced_direct_response,
                source_override=forced_direct_source,
                detail=forced_direct_detail or "heuristic",
                plan_route=selected_route,
                reflection=reflection_result,
                plan_telemetry=plan_telemetry,
            )
            return result

        def _resolve_step_decision(step: str) -> Tuple[Dict[str, Any], Dict[str, float], Dict[str, Any], str]:
            local_router: Dict[str, Any] = {}
            local_scores: Dict[str, float] = {}
            local_decision: Dict[str, Any]
            local_privacy = self._assistant_privacy_mode
            normalized = str(step or "").strip().lower()
            if normalized == "cloud_reply":
                if local_privacy == "strict" or not self.cloud_llm.is_configured():
                    local_decision = {"route": "local", "reason": "plan_cloud_fallback"}
                else:
                    local_decision = {"route": "cloud", "reason": "execution_plan"}
            elif normalized == "rag_reply":
                local_decision = {"route": "local", "reason": "execution_plan_rag"}
            elif normalized == "hybrid_reply":
                # Reuse the RoutingPlan build_plan() already computed (to
                # derive execution_plan.use_cloud accurately) instead of
                # calling decide() a second time -- classify_intent() can
                # itself fall back to a real LLM call on low lexical
                # confidence, so recomputing would double that cost for
                # every hybrid_reply request.
                cached_plan = getattr(execution_plan, "cached_routing_plan", None)
                routing_plan = cached_plan if cached_plan is not None else self._assistant_routing_engine.decide(
                    prompt_for_llm,
                    user_fast_mode=False,
                )
                local_router = routing_plan.router_result
                local_scores = routing_plan.scores
                local_decision = routing_plan.decision
                local_privacy = self._assistant_routing_engine.apply_runtime_overrides(
                    prompt_for_llm=prompt_for_llm,
                    history=history,
                    decision=local_decision,
                )
                if local_decision.get("route") == "tool":
                    local_decision["route"] = "local"
            else:
                local_decision = {"route": "local", "reason": "execution_plan_direct"}
            return local_router, local_scores, local_decision, local_privacy

        def _build_repair_contract(
            *,
            previous_response: str,
            reflection: ReflectionResult,
            analysis: Any,
        ) -> str:
            word_count = max(1, len(str(previous_response or "").split()))
            min_words = max(6, int(word_count * 0.7))
            max_words = max(min_words + 4, int(word_count * 1.3))
            max_questions = 1 if analysis.support_intensity in ("high", "crisis") or analysis.mental_support_request else 2
            fixes: List[str] = []
            if not reflection.empathy_ok:
                fixes.append("increase warmth and emotional validation")
            if not reflection.tone_consistency_ok:
                fixes.append("keep tone consistent with the previous answer")
            if not reflection.overquestioning_ok:
                fixes.append(f"reduce questions to at most {max_questions}")
            if not fixes:
                fixes.append("improve clarity without changing intent")
            return (
                "[REPAIR CONTRACT]\n"
                "- Keep the same intent and core meaning as the previous response.\n"
                "- Preserve tone and avoid robotic/formal style shifts.\n"
                f"- Keep length between {min_words} and {max_words} words.\n"
                f"- Ask at most {max_questions} question.\n"
                "- Do not introduce new advice tracks or unrelated details.\n"
                f"- Fix only: {', '.join(fixes)}."
            )

        def _merge_system_context_with_repair(repair_contract: str) -> str:
            base = str(system_context or "").strip()
            if not base:
                return repair_contract
            return f"{base}\n\n{repair_contract}"

        # ------------------------------------------------------------------
        # Plan-driven routing
        # ------------------------------------------------------------------
        _native_tools_enabled = (
            NATIVE_TOOL_CALLING_AVAILABLE
            and self._env_bool("NATIVE_TOOL_CALLING_ENABLED", False)
            and tool_registry is not None
        )

        stage_started_at = time.perf_counter()
        if selected_route == "tool_call":
            if _native_tools_enabled:
                self._append_activity(
                    "[routing] plan=tool_call with native tool support enabled",
                    level="info",
                )
                try:
                    system_context_for_tools = system_context
                    tools_list = tool_registry.get_tools_for_provider(
                        provider=self._assistant_llm_mode,
                        privacy_mode=self._assistant_privacy_mode,
                    )
                    tool_response = self.local_llm.client.generate_with_tools(
                        prompt=prompt_for_llm,
                        tools=tools_list,
                        system_context=system_context_for_tools,
                        history=[{"role": h.get("role", ""), "content": h.get("content", "")} for h in history]
                        if history
                        else None,
                        cancel_event=self._assistant_cancel_event,
                    )

                    if isinstance(tool_response, ToolCallResponse) and tool_response.has_tool_calls:
                        executor = ToolExecutor(self)
                        call_results = executor.execute_tool_calls(tool_response.tool_calls)
                        response_parts: List[str] = [cr.result for cr in call_results]
                        response_text = "\n".join(response_parts).strip()
                        if self.cloud_llm.is_configured() and self._assistant_privacy_mode != "strict":
                            try:
                                summary_payload_text = (
                                    f"The user asked: {prompt_for_llm}\n\n"
                                    f"Tool results:\n{response_text}\n\n"
                                    "Provide a brief, natural-language summary of the result for the user."
                                )
                                summary_prompt = summary_payload_text
                                summary_system = system_context_for_tools
                                summary_replacements: Dict[str, str] = {}
                                if self._assistant_privacy_mode == "balanced":
                                    summary_payload = self._prepare_cloud_payload(
                                        summary_payload_text,
                                        system_context_for_tools,
                                        None,
                                    )
                                    if summary_payload:
                                        summary_prompt = str(summary_payload.get("prompt") or "").strip()
                                        summary_system = summary_payload.get("system_context")
                                        summary_replacements = dict(summary_payload.get("replacements") or {})
                                summary = (
                                    self.cloud_llm.generate_text(
                                        prompt=summary_prompt,
                                        system_context=summary_system,
                                    )
                                    if summary_prompt
                                    else ""
                                )
                                if summary:
                                    if summary_replacements:
                                        summary = self._restore_placeholders(summary, summary_replacements)
                                    response_text = summary
                            except Exception:
                                pass

                        stage_latencies_ms["routing_ms"] = int((time.perf_counter() - stage_started_at) * 1000)
                        plan_telemetry = _record_plan_telemetry(
                            selected_route=selected_route,
                            retries=retries_used,
                            reflection=None,
                        )
                        elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
                        result = {
                            "request_id": request_id,
                            "response": response_text,
                            "elapsed_ms": elapsed_ms,
                            "chars": len(response_text),
                            "source": "native_tool_call",
                            "use_persona": use_persona,
                            "persona_mode": resolved_persona_mode,
                            "interrupted": False,
                            "prompt_used": prompt_for_llm,
                            "execution": self._assistant_execution_info(kind="tool", detail="native_tool_call"),
                            "plan": {
                                "plan_id": execution_plan.plan_id,
                                "route": selected_route,
                                "profile": execution_plan.profile.name,
                                "objective": execution_plan.primary_objective,
                            },
                            "plan_telemetry": plan_telemetry,
                        }
                        if attachment_history_note:
                            result["attachment_history_note"] = attachment_history_note
                        self._emit("assistant_complete", result)
                        return result

                    plain_text = ""
                    if isinstance(tool_response, ToolCallResponse):
                        plain_text = tool_response.content
                    elif isinstance(tool_response, str):
                        plain_text = tool_response
                    if plain_text.strip():
                        stage_latencies_ms["routing_ms"] = int((time.perf_counter() - stage_started_at) * 1000)
                        stage_started_at = time.perf_counter()
                        reflection_result = self._assistant_reflection_engine.evaluate(
                            prompt_for_llm=prompt_for_llm,
                            response_text=plain_text.strip(),
                            analysis=prompt_analysis,
                            plan=execution_plan,
                        )
                        stage_latencies_ms["reflection_ms"] = int((time.perf_counter() - stage_started_at) * 1000)
                        plan_telemetry = _record_plan_telemetry(
                            selected_route="direct_reply",
                            retries=retries_used,
                            reflection=reflection_result,
                        )
                        elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
                        result = {
                            "request_id": request_id,
                            "response": plain_text.strip(),
                            "elapsed_ms": elapsed_ms,
                            "chars": len(plain_text.strip()),
                            "source": source,
                            "use_persona": use_persona,
                            "persona_mode": resolved_persona_mode,
                            "interrupted": False,
                            "prompt_used": prompt_for_llm,
                            "execution": self._assistant_execution_info(kind="local", detail="native_tool_text"),
                            "plan": {
                                "plan_id": execution_plan.plan_id,
                                "route": "direct_reply",
                                "profile": execution_plan.profile.name,
                                "objective": execution_plan.primary_objective,
                            },
                            "plan_telemetry": plan_telemetry,
                        }
                        if attachment_history_note:
                            result["attachment_history_note"] = attachment_history_note
                        if reflection_result:
                            result["reflection"] = {
                                "answered_user_goal": reflection_result.answered_user_goal,
                                "safety_ok": reflection_result.safety_ok,
                                "needs_tool": reflection_result.needs_tool,
                                "needs_followup": reflection_result.needs_followup,
                                "empathy_ok": reflection_result.empathy_ok,
                                "tone_consistency_ok": reflection_result.tone_consistency_ok,
                                "overquestioning_ok": reflection_result.overquestioning_ok,
                                "success": reflection_result.success,
                                "reason": reflection_result.reason,
                            }
                        self._emit("assistant_complete", result)
                        return result
                except GenerationInterrupted:
                    raise
                except Exception as exc:
                    self._append_activity(
                        f"[routing] native tool call failed ({exc}); using tool flow fallback",
                        level="warning",
                    )

            tool_outcome = self._assistant_tool_flow.run(
                prompt_for_llm=prompt_for_llm,
                file_refs=file_refs,
                started=started,
                use_persona=use_persona,
                resolved_persona_mode=resolved_persona_mode,
                request_id=request_id,
                history=history,
                respond_with_tool_payload=_respond_with_tool_payload,
                analysis=prompt_analysis,
            )
            stage_latencies_ms["routing_ms"] = int((time.perf_counter() - stage_started_at) * 1000)
            if tool_outcome.handled_result is not None:
                plan_telemetry = _record_plan_telemetry(
                    selected_route=selected_route,
                    retries=retries_used,
                    reflection=None,
                )
                tool_outcome.handled_result.setdefault(
                    "plan",
                    {
                        "plan_id": execution_plan.plan_id,
                        "route": selected_route,
                        "profile": execution_plan.profile.name,
                        "objective": execution_plan.primary_objective,
                    },
                )
                tool_outcome.handled_result["plan_telemetry"] = plan_telemetry
                return tool_outcome.handled_result
            router_result = tool_outcome.router_result
            scores = tool_outcome.scores
            decision = tool_outcome.decision
            privacy_mode = tool_outcome.privacy_mode
        else:
            router_result, scores, decision, privacy_mode = _resolve_step_decision(selected_route)
            stage_latencies_ms["routing_ms"] = int((time.perf_counter() - stage_started_at) * 1000)

        stream_speech = bool(self._voice_speak_reply)
        speech_buffer = ""
        last_speech_at = 0.0
        spoke_any = False
        tts_request_id = None
        if self._voice_speak_reply:
            with self._tts_queue_lock:
                self._tts_request_id += 1
                tts_request_id = self._tts_request_id
                self._drain_tts_queue_locked()

        def _run_generation_pass(
            *,
            decision_payload: Dict[str, Any],
            emit_chunks: bool,
            allow_second_pass: bool,
            max_auto_continue: int,
            pass_stream_speech: bool,
            pass_speech_buffer: str,
            pass_last_speech_at: float,
            pass_spoke_any: bool,
            system_context_override: Optional[str] = None,
        ) -> Dict[str, Any]:
            effective_system_context = system_context_override if system_context_override is not None else system_context
            stage_gen_started = time.perf_counter()
            generation_plan = self._assistant_generation_flow.select_plan(
                prompt_for_llm=prompt_for_llm,
                system_context=effective_system_context,
                history=history,
                decision=decision_payload,
                privacy_mode=privacy_mode,
            )
            generation_state = self._assistant_generation_flow.stream_initial(
                plan=generation_plan,
                prompt_for_llm=prompt_for_llm,
                system_context=effective_system_context,
                history=history,
                request_id=request_id,
                source=source,
                stream_speech=pass_stream_speech,
                tts_request_id=tts_request_id,
                speech_buffer=pass_speech_buffer,
                last_speech_at=pass_last_speech_at,
                spoke_any=pass_spoke_any,
                emit_chunks=emit_chunks,
            )
            stage_latencies_ms["generation_ms"] = stage_latencies_ms.get("generation_ms", 0) + int(
                (time.perf_counter() - stage_gen_started) * 1000
            )

            stage_post_started = time.perf_counter()
            post_state = self._assistant_post_generation_flow.run(
                prompt_for_llm=prompt_for_llm,
                response_text=generation_state.response_text,
                interrupted=generation_state.interrupted,
                selected_llm=generation_state.selected_llm,
                execution_info=generation_state.execution_info,
                placeholder_map=generation_state.placeholder_map,
                chunk_count=generation_state.chunk_count,
                speech_buffer=generation_state.speech_buffer,
                last_speech_at=generation_state.last_speech_at,
                spoke_any=generation_state.spoke_any,
                memory_context=memory_context,
                privacy_mode=privacy_mode,
                system_context=effective_system_context,
                history=history,
                cloud_history=generation_state.cloud_history,
                cloud_system_context=generation_state.cloud_system_context,
                prepared_prompt=generation_state.prepared_prompt,
                source=source,
                request_id=request_id,
                stream_speech=pass_stream_speech,
                tts_request_id=tts_request_id,
                allow_second_pass=allow_second_pass,
                max_auto_continue=max_auto_continue,
                emit_chunks=emit_chunks,
            )
            stage_latencies_ms["post_generation_ms"] = stage_latencies_ms.get("post_generation_ms", 0) + int(
                (time.perf_counter() - stage_post_started) * 1000
            )
            return {
                "response_text": post_state.response_text,
                "interrupted": post_state.interrupted,
                "selected_llm": post_state.selected_llm,
                "execution_info": post_state.execution_info,
                "placeholder_map": post_state.placeholder_map,
                "chunk_count": post_state.chunk_count,
                "speech_buffer": post_state.speech_buffer,
                "last_speech_at": post_state.last_speech_at,
                "spoke_any": post_state.spoke_any,
            }

        pass_state = _run_generation_pass(
            decision_payload=decision,
            emit_chunks=True,
            allow_second_pass=execution_plan.profile.allow_second_pass,
            max_auto_continue=execution_plan.profile.max_auto_continue,
            pass_stream_speech=stream_speech,
            pass_speech_buffer=speech_buffer,
            pass_last_speech_at=last_speech_at,
            pass_spoke_any=spoke_any,
        )
        response_text = str(pass_state["response_text"] or "")
        initial_response_text = response_text
        interrupted = bool(pass_state["interrupted"])
        selected_llm = pass_state["selected_llm"]
        execution_info = pass_state["execution_info"]
        speech_buffer = str(pass_state["speech_buffer"] or "")
        last_speech_at = float(pass_state["last_speech_at"])
        spoke_any = bool(pass_state["spoke_any"])

        stage_started_at = time.perf_counter()
        reflection_result = self._assistant_reflection_engine.evaluate(
            prompt_for_llm=prompt_for_llm,
            response_text=response_text,
            analysis=prompt_analysis,
            plan=execution_plan,
        )
        stage_latencies_ms["reflection_ms"] = int((time.perf_counter() - stage_started_at) * 1000)

        if (
            not interrupted
            and not reflection_result.success
            and execution_plan.profile.max_retries > 0
            and reflection_result.suggested_repair_step
        ):
            retries_used += 1
            repair_step = str(reflection_result.suggested_repair_step or "").strip().lower()
            self._append_activity(
                f"[reflection] repair step selected: {repair_step}",
                level="info",
            )
            stage_started_at = time.perf_counter()
            if repair_step == "tool_call":
                tool_payload = self.run_automation_from_prompt(prompt_for_llm)
                tool_result = _respond_with_tool_payload(
                    tool_payload,
                    source_override="tool_repair",
                )
                stage_latencies_ms["repair_ms"] = int((time.perf_counter() - stage_started_at) * 1000)
                plan_telemetry = _record_plan_telemetry(
                    selected_route=repair_step,
                    retries=retries_used,
                    reflection=reflection_result,
                )
                tool_result.setdefault(
                    "plan",
                    {
                        "plan_id": execution_plan.plan_id,
                        "route": repair_step,
                        "profile": execution_plan.profile.name,
                        "objective": execution_plan.primary_objective,
                    },
                )
                tool_result["plan_telemetry"] = plan_telemetry
                tool_result["reflection"] = {
                    "answered_user_goal": reflection_result.answered_user_goal,
                    "safety_ok": reflection_result.safety_ok,
                    "needs_tool": reflection_result.needs_tool,
                    "needs_followup": reflection_result.needs_followup,
                    "empathy_ok": reflection_result.empathy_ok,
                    "tone_consistency_ok": reflection_result.tone_consistency_ok,
                    "overquestioning_ok": reflection_result.overquestioning_ok,
                    "success": reflection_result.success,
                    "reason": reflection_result.reason,
                }
                return tool_result

            if repair_step == "direct_reply" and high_risk_mental:
                response_text = (
                    "I'm really glad you said this. If you might act on these thoughts, call emergency services now. "
                    "If you can, reach out to someone you trust and stay with them while we keep talking."
                )
                selected_route = "direct_reply"
            else:
                selected_route = repair_step if repair_step in ("direct_reply", "rag_reply", "cloud_reply", "hybrid_reply") else "direct_reply"
                _r_router, _r_scores, repair_decision, repair_privacy = _resolve_step_decision(selected_route)
                router_result = _r_router or router_result
                scores = _r_scores or scores
                decision = repair_decision
                privacy_mode = repair_privacy
                repair_contract = _build_repair_contract(
                    previous_response=initial_response_text,
                    reflection=reflection_result,
                    analysis=prompt_analysis,
                )
                repair_state = _run_generation_pass(
                    decision_payload=decision,
                    emit_chunks=False,
                    allow_second_pass=False,
                    max_auto_continue=0,
                    pass_stream_speech=False,
                    pass_speech_buffer="",
                    pass_last_speech_at=0.0,
                    pass_spoke_any=False,
                    system_context_override=_merge_system_context_with_repair(repair_contract),
                )
                response_text = str(repair_state["response_text"] or response_text)
                interrupted = bool(repair_state["interrupted"])
                selected_llm = repair_state["selected_llm"]
                execution_info = repair_state["execution_info"]
                speech_buffer = str(repair_state["speech_buffer"] or speech_buffer)
                last_speech_at = float(repair_state["last_speech_at"])
                spoke_any = bool(repair_state["spoke_any"])
            stage_latencies_ms["repair_ms"] = int((time.perf_counter() - stage_started_at) * 1000)

            stage_started_at = time.perf_counter()
            reflection_result = self._assistant_reflection_engine.evaluate(
                prompt_for_llm=prompt_for_llm,
                response_text=response_text,
                analysis=prompt_analysis,
                plan=execution_plan,
                original_response_text=initial_response_text,
            )
            stage_latencies_ms["reflection_ms"] = stage_latencies_ms.get("reflection_ms", 0) + int(
                (time.perf_counter() - stage_started_at) * 1000
            )

        if self.event_bus is not None and response_text:
            try:
                payload = {
                    "text": response_text[:2000],
                    "source": source,
                    "provider": getattr(selected_llm, "provider", "ollama"),
                    "model": getattr(selected_llm, "model", ""),
                }
            except Exception:
                payload = {"text": response_text[:2000], "source": source}
            self.event_bus.publish("LLM_REPLIED", payload)
        try:
            self._adapt_persona_from_prompt(prompt_for_llm, response_text, source)
        except Exception:
            pass

        elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
        response_text = self._collapse_repeated_prefix(response_text)
        self._last_assistant_response = response_text
        produced_tokens = float(max(1.0, len(response_text) / 4.0))
        elapsed_s = float(max(0.001, elapsed_ms / 1000.0))
        tps = float(produced_tokens / elapsed_s)
        if getattr(selected_llm, "provider", "ollama") == "gemini":
            self._avg_cloud_latency = (self._avg_cloud_latency * 0.7) + (elapsed_s * 0.3)
            self._avg_cloud_tps = (self._avg_cloud_tps * 0.7) + (tps * 0.3)
            self._cloud_tokens_today += produced_tokens
        else:
            self._avg_local_latency = (self._avg_local_latency * 0.7) + (elapsed_s * 0.3)
            self._avg_local_tps = (self._avg_local_tps * 0.7) + (tps * 0.3)
            self._local_tokens_today += produced_tokens

        if stream_speech and response_text and not interrupted:
            if speech_buffer:
                self._speak_text_async(speech_buffer, request_id=tts_request_id)
            if not spoke_any:
                self._speak_text_async(response_text, request_id=tts_request_id)
        elif source == "voice" and self._voice_speak_reply and response_text and not interrupted:
            self._speak_text_async(response_text, request_id=tts_request_id)

        routing_info = None
        if self._assistant_routing_debug:
            routing_info = {
                "provider": selected_llm.base_url,
                "model": selected_llm.model,
                "mode": self._assistant_llm_mode,
                "capability": self._system_profile.get("capability_level"),
                "router": router_result,
                "scores": scores,
                "decision": decision,
            }
            self._append_activity(
                f"Routing decision: provider={selected_llm.base_url} model={selected_llm.model} capability={self._system_profile.get('capability_level')}",
                level="info",
            )

        if decision.get("route") == "cloud":
            selected_route = "cloud_reply"
        elif selected_route == "tool_call":
            selected_route = "direct_reply"

        stage_latencies_ms["total_ms"] = int((datetime.now() - started).total_seconds() * 1000)
        plan_telemetry = _record_plan_telemetry(
            selected_route=selected_route,
            retries=retries_used,
            reflection=reflection_result,
        )

        result = {
            "request_id": request_id,
            "response": response_text,
            "elapsed_ms": elapsed_ms,
            "chars": len(response_text),
            "source": source,
            "use_persona": use_persona,
            "persona_mode": resolved_persona_mode,
            "interrupted": interrupted,
            "prompt_used": prompt_for_llm,
            "execution": execution_info,
            "plan": {
                "plan_id": execution_plan.plan_id,
                "route": selected_route,
                "profile": execution_plan.profile.name,
                "objective": execution_plan.primary_objective,
            },
            "plan_telemetry": plan_telemetry,
        }
        if reflection_result is not None:
            result["reflection"] = {
                "answered_user_goal": reflection_result.answered_user_goal,
                "safety_ok": reflection_result.safety_ok,
                "needs_tool": reflection_result.needs_tool,
                "needs_followup": reflection_result.needs_followup,
                "empathy_ok": reflection_result.empathy_ok,
                "tone_consistency_ok": reflection_result.tone_consistency_ok,
                "overquestioning_ok": reflection_result.overquestioning_ok,
                "success": reflection_result.success,
                "reason": reflection_result.reason,
            }
        if attachment_history_note:
            result["attachment_history_note"] = attachment_history_note
        if routing_info:
            result["routing"] = routing_info
        if interrupted:
            self._emit("assistant_interrupted", result)
        else:
            self._emit("assistant_complete", result)
        try:
            episode_entries: List[Dict[str, Any]] = []
            episode_entries.append(
                {
                    "timestamp": datetime.now().isoformat(),
                    "type": "prompt",
                    "text": prompt_for_llm,
                    "source": source,
                }
            )
            episode_entries.append(
                {
                    "timestamp": datetime.now().isoformat(),
                    "type": "response",
                    "text": response_text,
                    "source": "assistant",
                }
            )
            if routing_info:
                episode_entries.append(
                    {
                        "timestamp": datetime.now().isoformat(),
                        "type": "routing",
                        "data": routing_info,
                    }
                )
            episode_entries.append(
                {
                    "timestamp": datetime.now().isoformat(),
                    "type": "plan",
                    "data": {
                        "plan_id": execution_plan.plan_id,
                        "route": selected_route,
                        "profile": execution_plan.profile.name,
                        "objective": execution_plan.primary_objective,
                        "telemetry": plan_telemetry,
                    },
                }
            )
            summary_text = summarize_entries(episode_entries)
            create_episode(
                user_key=self._assistant_memory_user,
                entries=episode_entries,
                summary=summary_text,
                category="assistant_session",
                event_type="chat" if source == "gui" else "voice",
            )
        except Exception:
            pass
        return result

    def ask_secretary(
        self,
        prompt: str,
        use_persona: Optional[bool] = None,
        persona_mode: Optional[str] = None,
        source: str = "gui",
        request_id: Optional[str] = None,
        publish_user_event: bool = True,
    ) -> Dict[str, Any]:
        return self._assistant_service.ask_secretary(
            prompt=prompt,
            use_persona=use_persona,
            persona_mode=persona_mode,
            source=source,
            request_id=request_id,
            publish_user_event=publish_user_event,
        )

    # ------------------------------------------------------------------
    # Voice
    # ------------------------------------------------------------------
    def set_voice_options(
        self,
        auto_send: Optional[bool] = None,
        speak_reply: Optional[bool] = None,
    ) -> Dict[str, Any]:
        return self._voice_service.set_voice_options(auto_send=auto_send, speak_reply=speak_reply)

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
        return self._voice_service.start_voice_interaction(
            wake_word=wake_word,
            model_size=model_size,
            device_index=device_index,
            porcupine_key=porcupine_key,
            open_mic=open_mic,
            auto_send=auto_send,
            speak_reply=speak_reply,
        )

    def stop_voice_interaction(self) -> Dict[str, Any]:
        return self._voice_service.stop_voice_interaction()

    def list_audio_devices(self) -> Dict[str, Any]:
        return self._voice_service.list_audio_devices()

    def _on_voice_transcript_from_thread(self, transcript: str) -> None:
        self._voice_service._on_voice_transcript_from_thread(transcript)

    def _handle_voice_transcript(self, transcript: str) -> None:
        self._voice_service._handle_voice_transcript(transcript)

    def _enqueue_voice_prompt(self, prompt: str) -> None:
        self._voice_service._enqueue_voice_prompt(prompt)

    def _drain_pending_voice_prompts(self) -> None:
        self._voice_service._drain_pending_voice_prompts()

    def _run_voice_prompt_async(self, prompt: str) -> None:
        self._voice_service._run_voice_prompt_async(prompt)

    # ------------------------------------------------------------------
    # Automation
    # ------------------------------------------------------------------
    def _get_dispatcher(self) -> ActionDispatcher:
        return self._automation_service._get_dispatcher()

    @property
    def _svc(self) -> "SecretaryService":
        # Mirrors AgentManager._svc so methods shared between the two classes
        # via _SECRETARY_AGENTMANAGER_COMPAT_METHODS resolve SecretaryService
        # state correctly no matter which class's instance calls them.
        return self

    def run_automation(self, action_name: str, command: Dict[str, Any], agent: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return self._automation_service.run_automation(action_name=action_name, command=command, agent=agent)

    @staticmethod
    def _command_label(command: Dict[str, Any]) -> str:
        tool = str(command.get("tool", "") or "").strip()
        action = str(command.get("action", "") or "").strip()
        if tool == "desktop" and action:
            return action
        if tool and action:
            return f"{tool}.{action}"
        if tool:
            return tool
        return action or "unknown"

    @staticmethod
    def _normalize_tool_name(tool: Any) -> str:
        return str(tool or "").strip().lower()

    @staticmethod
    def _task_agent_goal_key(prompt: str) -> str:
        text = str(prompt or "").strip().lower()
        if not text:
            return ""
        marker = re.search(r"(?is)\bcontext\s*:", text)
        if marker:
            text = text[: marker.start()].strip()
        for tag in ("### temporal", "### conversation", "### file"):
            idx = text.find(tag)
            if idx > 0:
                text = text[:idx].strip()
        text = re.sub(r"\s+", " ", text).strip()
        return text

    def _effective_agent_tools(self, agent_like: Optional[Any]) -> List[str]:
        if agent_like is None:
            return ["skill"]
        raw_tools: Any = []
        restriction_active = False
        if isinstance(agent_like, dict):
            raw_tools = agent_like.get("tools") or agent_like.get("permissions") or []
            restriction_active = bool(agent_like.get("tool_restriction_active"))
        else:
            raw_tools = getattr(agent_like, "tools", None) or getattr(agent_like, "permissions", None) or []
            restriction_active = bool(getattr(agent_like, "tool_restriction_active", False))
        tools: List[str] = []
        for item in list(raw_tools or []):
            normalized = self._normalize_tool_name(item)
            if normalized and normalized not in tools:
                tools.append(normalized)
        if not restriction_active and "skill" not in tools:
            if not tools or any(t in tools for t in ("browser", "desktop", "n8n", "network")):
                tools.append("skill")
        return tools

    @staticmethod
    def _prompt_requests_research(prompt: str) -> bool:
        lower = str(prompt or "").lower()
        if not lower:
            return False
        keywords = (
            "latest",
            "current",
            "real time",
            "realtime",
            "today",
            "recent",
            "news",
            "research",
            "search the web",
            "search for",
            "look up",
            "google",
            "find online",
            "with sources",
            "citations",
            "references",
            "compare",
            "benchmark",
            "pricing",
            "policy",
            "market",
            "trend",
        )
        return any(keyword in lower for keyword in keywords)

    @staticmethod
    def _prompt_requests_document(prompt: str) -> bool:
        lower = str(prompt or "").lower()
        if not lower:
            return False
        
        # Actions that imply turning content into a file
        doc_actions = (
            "save", "export", "make a", "create a file", "download", 
            "to pdf", "as pdf", "as doc", "turn into", "convert to", 
            "render", "make it into", "into pdf", "save as"
        )
        # Keywords that imply the target is a document
        doc_keywords = ("report", "essay", "document", "brief", "summary", "paper", "article", "markdown", ".md", "pdf")
        
        has_action = any(action in lower for action in doc_actions)
        has_keyword = any(word in lower for word in doc_keywords)
        
        # Specific check for "pdf" alone which is a strong tool signal
        if "pdf" in lower and any(verb in lower for verb in ("make", "generate", "create", "turn", "save", "export", "convert", "render")):
            return True
            
        # If it has a keyword but NO save/export/convert action, it's likely just a generation request
        if has_keyword and not has_action:
            # "Write an essay" or "Generate a report" are generation tasks
            if any(verb in lower for verb in ("write", "generate", "draft", "compose")):
                return False
                
        return has_action and has_keyword

    def _extract_search_query(self, prompt: str) -> str:
        text = str(prompt or "").strip()
        if not text:
            return ""
        match = re.search(
            r"(?:search(?: the web)? for|search for|look up|find online|google)\s+(?P<q>.+)$",
            text,
            flags=re.IGNORECASE,
        )
        if match:
            return str(match.group("q") or "").strip().strip("\"'., ")
        if text.lower().startswith("search "):
            return text[7:].strip().strip("\"'., ")
        return ""

    def _extract_agent_research_query(self, prompt: str) -> str:
        text = self._extract_search_query(prompt) or str(prompt or "").strip()
        if not text:
            return ""
        text = re.sub(
            r"^(?:please\s+)?(?:write|create|generate|draft|prepare|make|compose|build|research|summarize|search(?:\s+the\s+web)?\s+for|search\s+for|look\s+up|google|find(?:\s+online)?)\s+",
            "",
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(r"\b(?:a|an|the)\b\s+(?=(report|essay|document|brief|summary|paper|article)\b)", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\b(report|essay|document|brief|summary|paper|article|markdown|pdf)\b", " ", text, flags=re.IGNORECASE)
        text = re.sub(r"(?is)\b(?:and|then)\s+(?:write|create|generate|draft|prepare|make|compose|build|save)\b.*$", "", text)
        text = re.sub(r"(?is)\bwith sources?\b.*$", "", text)
        text = re.sub(r"(?is)\b(?:as|into|for)\s+(?:a|an|the)?\s*(?:report|essay|document|brief|summary|paper|article)\b.*$", "", text)
        about_match = re.search(r"\b(?:about|on|regarding)\s+(.+)$", text, flags=re.IGNORECASE)
        if about_match:
            text = str(about_match.group(1) or "").strip()
        text = re.sub(r"(?is)\b(?:with|including|include)\b.*$", "", text)
        text = re.sub(r"(?is)\n\s*[-*]\s+.+$", "", text)
        text = re.sub(r"\s+", " ", text).strip(" -:.,")
        return text or str(prompt or "").strip()

    def _infer_report_title(self, prompt: str, query: str = "") -> str:
        lower = str(prompt or "").lower()
        
        # Check if it's a referential prompt like "make it into pdf"
        _referential_verbs = ("make", "turn", "convert", "export", "save", "create", "generate", "render", "output")
        _referential_targets = ("pdf", "document", "doc", "report", "file", "it", "this", "that")
        if len(lower) < 100 and any(v in lower for v in _referential_verbs) and any(t in lower for t in _referential_targets):
            return "Report" # Let dispatcher derive from content
            
        suffix = "Report"
        if "essay" in lower:
            suffix = "Essay"
        elif "summary" in lower or "brief" in lower:
            suffix = "Summary"
        elif "document" in lower:
            suffix = "Document"
        topic = str(query or prompt or "").strip()
        topic = re.sub(r"\b(write|create|generate|draft|prepare|make|compose|build|report|essay|document|brief|summary|paper|article|markdown|pdf)\b", " ", topic, flags=re.IGNORECASE)
        topic = re.sub(r"\s+", " ", topic).strip(" -:.,")
        if not topic:
            return f"Automation {suffix}"
        titled = " ".join(word[:1].upper() + word[1:] if word.islower() else word for word in topic.split())[:80].strip()
        if suffix.lower() in titled.lower():
            return titled
        return f"{titled} {suffix}"

    @staticmethod
    def _infer_report_format(prompt: str) -> str:
        lower = str(prompt or "").lower()
        if "pdf" in lower:
            return "pdf"
        if "markdown" in lower or ".md" in lower:
            return "md"
        if "text file" in lower or ".txt" in lower or "plain text" in lower:
            return "txt"
        return "rtf"

    @staticmethod
    def _compose_report_summary(prompt: str, existing_summary: Any = "", research_placeholder: str = "{{last_result}}") -> str:
        clean_prompt = str(prompt or "").strip()
        summary_text = str(existing_summary or "").strip()
        parts: List[str] = []
        if clean_prompt:
            parts.append(f"User request:\n{clean_prompt}")
        if summary_text and summary_text != clean_prompt and "{{step" not in summary_text and "{{last_result}}" not in summary_text:
            parts.append(f"Plan notes:\n{summary_text}")
        if research_placeholder:
            parts.append(f"Live web research notes:\n{research_placeholder}")
        return "\n\n".join(part for part in parts if part).strip()

    def _can_use_live_web_search(self) -> bool:
        try:
            from app.automation.browser import sync_playwright as _sync_playwright  # type: ignore
            return _sync_playwright is not None
        except Exception:
            return False

    def _synthesize_skill_plan_actions(
        self,
        prompt: str,
        agent_like: Optional[Any] = None,
    ) -> List[Dict[str, Any]]:
        clean_prompt = str(prompt or "").strip()
        if not clean_prompt:
            return []
        tools = set(self._effective_agent_tools(agent_like))
        if "skill" not in tools:
            return []
        wants_document = self._prompt_requests_document(clean_prompt)
        wants_research = self._prompt_requests_research(clean_prompt)
        query = self._extract_agent_research_query(clean_prompt) or clean_prompt
        title = self._infer_report_title(clean_prompt, query=query)
        report_format = self._infer_report_format(clean_prompt)
        open_report = "desktop" in tools
        lower = clean_prompt.lower()
        wants_structured_essay = ("include" in lower and ("abstract" in lower or "introduction" in lower or "conclusion" in lower)) or ("essay" in lower and ("abstract" in lower or "key takeaways" in lower))
        if wants_document and query and wants_structured_essay:
            return [
                {"action": "skill.generate_outline", "topic": query, "request": clean_prompt, "min_sections": 3, "max_sections": 5},
                {"action": "skill.expand_outline", "topic": query, "request": clean_prompt, "outline": "{{last_result}}"},
                {"action": "skill.clean_draft", "topic": query, "request": clean_prompt, "draft": "{{last_result}}"},
                {"action": "skill.validate_draft", "topic": query, "request": clean_prompt, "draft": "{{last_result}}"},
                {"action": "skill.write_report", "title": title, "markdown": "{{last_result}}", "format": report_format, "open": open_report},
            ]
        if wants_document:
            return [
                {"action": "skill.write_report", "title": title, "summary": clean_prompt, "format": report_format, "open": open_report},
            ]
        if wants_research and query and self._can_use_live_web_search():
            return [
                {"action": "skill.research_web", "query": query, "max_results": 3},
            ]
        return []

    def _normalize_document_plan_actions(
        self,
        prompt: str,
        plan_actions: Optional[List[Dict[str, Any]]],
        agent_like: Optional[Any] = None,
    ) -> List[Dict[str, Any]]:
        clean_prompt = str(prompt or "").strip()
        actions = [dict(action) for action in list(plan_actions or []) if isinstance(action, dict)]
        if not clean_prompt:
            return actions
        if not self._prompt_requests_document(clean_prompt):
            return actions
        lower = clean_prompt.lower()
        wants_structured_essay = ("include" in lower and ("abstract" in lower or "introduction" in lower or "conclusion" in lower)) or ("essay" in lower and ("abstract" in lower or "key takeaways" in lower))
        if wants_structured_essay:
            synthesized = self._synthesize_skill_plan_actions(clean_prompt, agent_like=agent_like)
            return synthesized or actions
        tools = set(self._effective_agent_tools(agent_like))
        if "skill" not in tools or "browser" not in tools:
            return actions
        if not self._can_use_live_web_search():
            if any(str(action.get("action", "") or "").strip().lower() == "skill.write_report" for action in actions):
                normalized_actions = [
                    dict(action)
                    for action in actions
                    if str(action.get("action", "") or "").strip().lower() != "skill.research_web"
                ]
                for idx, action in enumerate(normalized_actions):
                    if str(action.get("action", "") or "").strip().lower() == "skill.write_report":
                        report_step = dict(action)
                        query = self._extract_agent_research_query(clean_prompt) or clean_prompt
                        normalized_actions[idx] = {
                            "action": "skill.write_report",
                            "title": str(report_step.get("title") or "").strip() or self._infer_report_title(clean_prompt, query=query),
                            "summary": str(report_step.get("summary") or "").strip() or clean_prompt,
                            "format": str(report_step.get("format") or "").strip() or self._infer_report_format(clean_prompt),
                            "open": bool(report_step.get("open")) if report_step.get("open") is not None else ("desktop" in tools),
                        }
                        for key in ("output_path", "path"):
                            value = str(report_step.get(key) or "").strip()
                            if value:
                                normalized_actions[idx][key] = value
                        break
                return normalized_actions
            return actions
        query = self._extract_agent_research_query(clean_prompt) or clean_prompt
        report_index: Optional[int] = None
        for idx, action in enumerate(actions):
            if str(action.get("action", "") or "").strip().lower() == "skill.write_report":
                report_index = idx
                break
        if report_index is None:
            synthesized = self._synthesize_skill_plan_actions(clean_prompt, agent_like=agent_like)
            return synthesized or actions
        report_step = dict(actions[report_index])
        normalized_report: Dict[str, Any] = {
            "action": "skill.write_report",
            "title": str(report_step.get("title") or "").strip() or self._infer_report_title(clean_prompt, query=query),
            "summary": self._compose_report_summary(clean_prompt, report_step.get("summary"), "{{last_result}}"),
            "format": str(report_step.get("format") or "").strip() or self._infer_report_format(clean_prompt),
            "open": bool(report_step.get("open")) if report_step.get("open") is not None else ("desktop" in tools),
        }
        for key in ("output_path", "path"):
            value = str(report_step.get(key) or "").strip()
            if value:
                normalized_report[key] = value
        existing_research = None
        for idx, action in enumerate(actions[:report_index]):
            if str(action.get("action", "") or "").strip().lower() == "skill.research_web":
                existing_research = idx
        if existing_research is not None:
            normalized_actions = [dict(action) for action in actions]
            normalized_actions[report_index] = normalized_report
            return normalized_actions
        normalized_actions = [dict(action) for action in actions]
        normalized_actions[report_index] = normalized_report
        return normalized_actions

    @classmethod
    def _resolve_sequence_value(
        cls,
        value: Any,
        goal: str,
        prior_steps: List[Dict[str, Any]],
    ) -> Any:
        if isinstance(value, str):
            resolved = value
            last = ""
            if prior_steps:
                last = str((prior_steps[-1].get("raw_result") if prior_steps[-1].get("raw_result") is not None else prior_steps[-1].get("result")) or "")
            replacements: Dict[str, str] = {
                "{{goal}}": str(goal or ""),
                "{{last_result}}": last,
            }
            for idx, step in enumerate(prior_steps, start=1):
                step_result = str((step.get("raw_result") if step.get("raw_result") is not None else step.get("result")) or "")
                replacements[f"{{{{step{idx}.result}}}}"] = step_result
                replacements[f"{{{{step_{idx}.result}}}}"] = step_result
            for token, replacement in replacements.items():
                if token in resolved:
                    resolved = resolved.replace(token, replacement)
            return resolved
        if isinstance(value, list):
            return [cls._resolve_sequence_value(item, goal, prior_steps) for item in value]
        if isinstance(value, dict):
            return {key: cls._resolve_sequence_value(item, goal, prior_steps) for key, item in value.items()}
        return value

    @classmethod
    def _resolve_sequence_command(
        cls,
        command: Dict[str, Any],
        goal: str,
        prior_steps: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        return cls._resolve_sequence_value(dict(command or {}), goal, prior_steps)

    def _execute_automation_sequence(
        self,
        action_name: str,
        commands: List[Dict[str, Any]],
        source: str = "sequence",
        goal: str = "",
        agent: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not commands:
            return {"success": False, "action_name": action_name, "error": "No commands to execute."}
        steps: List[Dict[str, Any]] = []
        for idx, cmd in enumerate(commands, start=1):
            step_name = f"{action_name} step {idx}"
            started = time.time()
            resolved_cmd = self._resolve_sequence_command(cmd, goal=goal, prior_steps=steps)
            step_result = self.run_automation(action_name=step_name, command=resolved_cmd, agent=agent)
            soft_success = False
            soft_note = ""
            if not step_result.get("success"):
                try:
                    tool = str(resolved_cmd.get("tool", "") or "").strip().lower()
                    action = str(resolved_cmd.get("action", "") or "").strip().lower()
                    result_text = str(step_result.get("result", "") or "")
                    lowered = result_text.lower()
                    if tool == "skill" and action in ("research_web", "web_search"):
                        if (
                            "playwright is not installed" in lowered
                            or "browser search unavailable" in lowered
                            or "browser not available" in lowered
                            or "no search provider available" in lowered
                            or "executable doesn't exist" in lowered
                            or "install chromium" in lowered
                            or "live source synthesis failed" in lowered
                            or "off-topic" in lowered
                        ):
                            soft_success = True
                            soft_note = "Using internal knowledge to continue without web research."
                except Exception:
                    soft_success = False
                    soft_note = ""
            raw_result = soft_note or str(step_result.get("result", "") or "")
            display_result = raw_result
            try:
                if len(display_result) > 320:
                    display_result = display_result[:300].rstrip() + "…"
            except Exception:
                display_result = raw_result
            steps.append(
                {
                    "index": idx,
                    "action": self._command_label(resolved_cmd),
                    "command": resolved_cmd,
                    "success": bool(step_result.get("success")) or soft_success,
                    "result": display_result,
                    "raw_result": raw_result,
                    "duration_ms": round((time.time() - started) * 1000, 1),
                }
            )
            if not step_result.get("success") and not soft_success:
                break
        success = bool(steps) and all(bool(step.get("success")) for step in steps) and len(steps) == len(commands)
        summary_parts = []
        for step in steps:
            result_text = str(step.get("result", "") or "").strip()
            summary_parts.append(f"step {step.get('index')}: {result_text or ('ok' if step.get('success') else 'failed')}")
        summary = "; ".join(summary_parts).strip()
        payload: Dict[str, Any] = {
            "action_name": action_name,
            "success": success,
            "result": summary,
            "steps": steps,
            "source": source,
            "command": commands[-1] if commands else None,
        }
        if not success:
            payload["error"] = summary or "Unable to execute automation sequence."
        return payload

    def _ai_workaround_for_command(self, command: Dict[str, Any]) -> Dict[str, Any]:
        tool = str(command.get("tool", "")).strip()
        action = str(command.get("action", "")).strip()
        params = command.get("params")
        if params is None:
            params = command.get("arguments", {}) or {}
        prompt = (
            "Convert the following request into a valid automation JSON using only supported actions "
            "(open_app, browser.open_page, browser.search, browser.click_selector, browser.extract_content, "
            "type_text, click_at, press_hotkey, move_mouse, drag_mouse, "
            "right_click, double_click, scroll, move_to_color_target, "
            "move_to_corner_color, move_to_text_target, move_to_icon_target, "
            "move_to_shape_hint, take_screenshot, open_file, close_application, focus_application, "
            "set_volume, stop_music, play_music, create_directory, take_picture, copy, paste, "
            "cut, select_all, wait_for_text, wait_for_app, wait_for_element, assert_text_visible, assert_app_active, check_screen). "
            f"Tool: {tool or 'desktop'} Action: {action} Params: {json.dumps(params)}"
        )
        generated = self.generate_automation_command(prompt=prompt)
        return generated

    def run_automation_from_prompt(
        self,
        prompt: str,
        agent: Optional[Dict[str, Any]] = None,
        approved_plan_actions: Optional[List[Dict[str, Any]]] = None,
        allow_decomposition: bool = True,
    ) -> Dict[str, Any]:
        return self._automation_service.run_automation_from_prompt(
            prompt=prompt,
            agent=agent,
            approved_plan_actions=approved_plan_actions,
            allow_decomposition=allow_decomposition,
        )

    def _execute_brain_action(self, action: Dict[str, Any]) -> Dict[str, Any]:
        action_name = str(action.get("action", "")).strip()
        if action_name == "open_app":
            command = {"tool": "open_app", "arguments": {"application": action.get("application", "")}}
        elif action_name == "screenshot":
            command = {"tool": "desktop", "action": "take_screenshot", "params": action}
        else:
            raise ValueError(f"Brain action is not wired for direct execution: {action_name}")
        result = self._get_dispatcher().dispatch(command)
        return {"success": not str(result).lower().startswith("error"), "result": result}

    def set_automation_policy(self, approval_mode: Optional[str] = None, risk_threshold: Optional[float] = None) -> Dict[str, Any]:
        return self._automation_service.set_automation_policy(approval_mode=approval_mode, risk_threshold=risk_threshold)

    def get_cache_stats(self) -> Dict[str, Any]:
        stats: Dict[str, Any] = {}
        try:
            plan_cache = getattr(self, "_plan_cache", {})
            items = []
            for k, v in (plan_cache or {}).items():
                ts = float(v[0]) if isinstance(v, tuple) and len(v) >= 1 else 0.0
                age = max(0, time.time() - ts)
                items.append({"key": str(k), "age_sec": age, "size": len(v[1]) if isinstance(v, tuple) and len(v) >= 2 and isinstance(v[1], list) else 0})
            stats["plan_cache"] = {"count": len(items), "items": items[:50]}
        except Exception:
            stats["plan_cache"] = {"count": 0, "items": []}
        try:
            dispatcher = self._get_dispatcher()
            if hasattr(dispatcher, "get_skill_cache_stats"):
                stats["skill_cache"] = dispatcher.get_skill_cache_stats()
            else:
                stats["skill_cache"] = {"count": 0, "items": []}
        except Exception:
            stats["skill_cache"] = {"count": 0, "items": []}
        return stats

    def clear_plan_cache(self) -> Dict[str, Any]:
        try:
            self._plan_cache = {}
            return {"success": True}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def clear_skill_cache(self) -> Dict[str, Any]:
        try:
            dispatcher = self._get_dispatcher()
            if hasattr(dispatcher, "clear_skill_cache"):
                dispatcher.clear_skill_cache()
                return {"success": True}
            return {"success": False, "error": "Dispatcher does not support skill cache"}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    # ------------------------------------------------------------------
    # Phase 2: Observe-Act Agent Loop — glue code
    # ------------------------------------------------------------------

    @dataclass
    class WorldState:
        current_app: str = ""
        active_window: str = ""
        visible_elements: List[str] = field(default_factory=list)
        ocr_excerpt: str = ""
        last_updated: float = 0.0

    def _capture_world_state(self, lightweight: bool = True) -> "SecretaryService.WorldState":
        if not SCREEN_STATE_AVAILABLE or ScreenStateCapture is None:
            return SecretaryService.WorldState()
        try:
            dispatcher = self._get_dispatcher()
            desktop_controller = getattr(dispatcher, "desktop", None)
            capture = ScreenStateCapture(
                desktop_controller=desktop_controller,
                enable_ocr=True,
                enable_yolo=bool(desktop_controller),
                enable_ai_description=False,
            )
            state = capture.capture_lightweight() if lightweight else capture.capture()
            elements: List[str] = []
            try:
                ocr = (state.ocr_text or "").splitlines()
                for line in ocr:
                    s = str(line or "").strip()
                    if s:
                        elements.append(s[:80])
                elements = elements[:50]
            except Exception:
                elements = []
            try:
                if dispatcher is not None and hasattr(dispatcher, "get_browser_state_summary"):
                    bs = dispatcher.get_browser_state_summary()
                    if isinstance(bs, dict):
                        for k in ("landmarks", "buttons", "links"):
                            arr = bs.get(k) or []
                            for item in arr[:20]:
                                t = str(item or "").strip()
                                if t:
                                    elements.append(t[:80])
            except Exception:
                pass
            ws = SecretaryService.WorldState(
                current_app=str(state.app_name or ""),
                active_window=str(state.window_title or ""),
                visible_elements=elements[:100],
                ocr_excerpt=(state.ocr_text or "")[:400],
                last_updated=time.time(),
            )
            try:
                self._world_state = ws
            except Exception:
                pass
            return ws
        except Exception:
            return SecretaryService.WorldState()

    def _world_to_prompt_text(self, ws: "SecretaryService.WorldState") -> str:
        parts: List[str] = []
        if ws.current_app:
            parts.append(f"Current app: {ws.current_app}")
        if ws.active_window:
            parts.append(f"Active window: {ws.active_window}")
        if ws.visible_elements:
            vis = "\n".join(f"- {x}" for x in ws.visible_elements[:20])
            parts.append(f"Visible elements:\n{vis}")
        return "\n".join(parts).strip()

    def _refresh_world_state_if_needed(self, cmd: Dict[str, Any]) -> None:
        try:
            action = str(cmd.get("action", "")).strip().lower()
            tool = str(cmd.get("tool", "")).strip().lower()
            recapture = False
            if tool == "browser":
                if action in ("open_page", "click_selector", "click_text", "fill_field", "press_key", "search"):
                    recapture = True
            elif tool in ("desktop", "open_app"):
                if action in ("open_application", "focus_application", "close_application", "type_text", "click_at", "move_to_text_target", "move_to_icon_target"):
                    recapture = True
            if recapture:
                try:
                    self._capture_world_state(lightweight=True)
                except Exception:
                    pass
        except Exception:
            pass

    def _generate_plan_actions(self, prompt: str, agent: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        task_agent_ready = bool(TASK_AGENT_AVAILABLE and TaskAgent is not None)
        effective_tools = self._effective_agent_tools(agent)
        try:
            dispatcher = self._get_dispatcher()
        except Exception:
            dispatcher = None
        approval_mode = None
        cloud_pref = None
        replan_limit_cfg = None
        planning_enabled_cfg = None
        risk_override: Optional[float] = None
        if isinstance(agent, dict):
            try:
                cfg = agent.get("taskAgentConfig") or {}
                if isinstance(cfg, dict):
                    planning_mode = str(cfg.get("planningMode", "") or "").strip().upper()
                    if planning_mode:
                        planning_enabled_cfg = True
                    if cfg.get("replanLimit") is not None:
                        try:
                            replan_limit_cfg = int(cfg.get("replanLimit"))
                        except Exception:
                            pass
                    cloud_pref = str(cfg.get("cloudPreference", "") or "").strip().lower() or None
                    use_cloud = cfg.get("useCloud")
                    if use_cloud is False:
                        cloud_pref = "avoid"
                policies = agent.get("policies") or {}
                if isinstance(policies, dict):
                    approval_mode = str(policies.get("approval_mode", "") or "").strip().lower() or None
                    if policies.get("risk_threshold") is not None:
                        try:
                            risk_override = float(policies.get("risk_threshold"))
                        except Exception:
                            pass
            except Exception:
                pass

        # --- LLM generator callable ---
        # The TaskAgent expects a callable (prompt_text, system_context) -> str.
        # We collect the streaming chunks from the chosen provider into a single string.
        def llm_generator(
            prompt_text: str,
            system_context: Optional[str] = None,
            format: Optional[str] = None,
            images: Optional[List[str]] = None,
        ) -> str:
            chunks: List[str] = []

            # Use cloud LLM if preferred via config or if global provider is cloud
            use_cloud = (cloud_pref == "prefer") or (self._assistant_llm_mode != "ollama" and cloud_pref != "avoid")
            provider = self.cloud_llm if use_cloud else self.ollama

            # Add a one-time log for the provider being used in this loop
            if not getattr(llm_generator, "_logged_provider", False):
                provider_name = self._assistant_cloud_provider if use_cloud else "Ollama (local)"
                vision_status = "enabled" if os.getenv("SECRETARY_VISION_ENABLED", "true").lower() in ("true", "1", "yes", "on") else "disabled"
                self._append_activity(f"Agent using {provider_name} for execution (Vision: {vision_status})", level="info")
                setattr(llm_generator, "_logged_provider", True)

            max_chars = 6000
            try:
                sc = str(system_context or "").lower()
                pt = str(prompt_text or "").lower()
                if "return only a json" in sc or "json array" in sc or "valid json" in sc:
                    max_chars = 12000 if use_cloud else 8000
                if "expand the outline" in pt or "markdown headings" in pt or "## key takeaways" in pt or "write a complete markdown" in pt:
                    max_chars = 24000 if use_cloud else 16000
            except Exception:
                max_chars = 6000
            gen = None
            try:
                gen = provider.generate_response(
                    prompt=prompt_text,
                    system_context=system_context,
                    format=format,
                    images=images,
                )
            except TypeError:
                try:
                    gen = provider.generate_response(
                        prompt=prompt_text,
                        system_context=system_context,
                        format=format,
                    )
                except TypeError:
                    gen = provider.generate_response(
                        prompt=prompt_text,
                        system_context=system_context,
                    )
            for chunk in gen:
                chunks.append(chunk)
                if len("".join(chunks)) > max_chars:
                    break
            return "".join(chunks).strip()

        if dispatcher is not None:
            try:
                dispatcher.set_llm_generator(llm_generator)
            except Exception:
                pass
        
        desktop_controller = getattr(dispatcher, "desktop", None)
        browser_state_provider = None
        if dispatcher is not None and hasattr(dispatcher, "get_browser_state_summary"):
            browser_state_provider = dispatcher.get_browser_state_summary
        proc_memory = None
        if PROCEDURE_MEMORY_AVAILABLE and ProcedureMemory is not None:
            try:
                proc_memory = ProcedureMemory()
            except Exception:
                proc_memory = None

        if dispatcher is not None and approval_mode:
            try:
                dispatcher.governor.mode = approval_mode
            except Exception:
                pass
        if risk_override is not None:
            try:
                set_threshold_override(risk_override)
            except Exception:
                pass
        # ── Early intercept: document/PDF requests go directly to local ──
        # When the user asks for a PDF, report, or document, we skip the
        # TaskAgent LLM planning entirely.  The LLM planner sometimes
        # generates desktop/browser actions (e.g. "open Google Chrome") which
        # is wrong — document generation must happen locally via Python.
        if self._prompt_requests_document(prompt):
            synthesized = self._synthesize_skill_plan_actions(prompt, agent_like=agent)
            if synthesized:
                self._append_activity(
                    f"Document request detected — using local skill (skipping TaskAgent): {prompt[:80]}",
                    level="info",
                )
                return synthesized

        plan_actions: List[Dict[str, Any]] = []
        if task_agent_ready:
            try:
                agent_instance = TaskAgent(
                    llm_generator=llm_generator,
                    action_executor=lambda c: "",
                    desktop_controller=desktop_controller,
                    max_iterations=int(os.getenv("TASK_AGENT_MAX_ITERATIONS", "12")),
                    step_delay=float(os.getenv("TASK_AGENT_STEP_DELAY", "1.0")),
                    enable_vision=os.getenv("SECRETARY_VISION_ENABLED", "true").lower() in ("true", "1", "yes", "on"),
                    browser_state_provider=browser_state_provider,
                    governor=getattr(dispatcher, "governor", None),
                    event_emitter=lambda e, d: None,
                    procedure_memory=proc_memory,
                    planning_enabled=planning_enabled_cfg,
                    replan_limit=replan_limit_cfg,
                    allowed_tools=effective_tools or None,
                    preferred_browser=getattr(self, "_preferred_browser", None),
                    brain=self.brain,
                )
                st = agent_instance._observe()
                ws = self._capture_world_state(lightweight=True)
                ctx = ""
                try:
                    history_snapshot = self._get_memory_cache_snapshot()
                    ctx = self._task_agent_context_text(
                        prompt,
                        max_items=12,
                        history_snapshot=history_snapshot,
                    )
                except Exception:
                    ctx = ""

                world_txt = self._world_to_prompt_text(ws)
                combo_parts: List[str] = [prompt]
                if ctx:
                    combo_parts.append(f"Context:\n{ctx}")
                if world_txt:
                    combo_parts.append(f"World:\n{world_txt}")
                combined_goal = "\n\n".join([p for p in combo_parts if p])
                # Plan caching by combined goal
                cache_key = f"{hash(combined_goal)}:{','.join(effective_tools)}"
                cached = None
                try:
                    cached = (self._plan_cache or {}).get(cache_key)
                except Exception:
                    cached = None
                if cached and (time.time() - float(cached[0])) < 600:
                    cached_actions = list(cached[1] or [])
                    return self._normalize_document_plan_actions(prompt, cached_actions, agent_like=agent)
                plan_actions = agent_instance._generate_plan(goal=combined_goal, state_text=st.to_prompt_context())
                plan_actions = self._normalize_document_plan_actions(prompt, plan_actions, agent_like=agent)
                try:
                    if plan_actions:
                        self._plan_cache[cache_key] = (time.time(), list(plan_actions))
                except Exception:
                    pass
            except Exception:
                plan_actions = []
        plan_actions = self._normalize_document_plan_actions(prompt, plan_actions, agent_like=agent)
        executable_actions, _translated = self._extract_executable_plan_actions(plan_actions)
        if not executable_actions:
            synthesized = self._synthesize_skill_plan_actions(prompt, agent_like=agent)
            if synthesized:
                return synthesized
        return plan_actions

    def _execute_plan_actions(
        self,
        goal: str,
        plan_actions: List[Dict[str, Any]],
        agent: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        plan_actions = self._normalize_document_plan_actions(goal, plan_actions, agent_like=agent)
        executable_actions, translated = self._extract_executable_plan_actions(plan_actions)
        if not translated:
            return {"success": False, "result": "", "steps": [], "source": "planner_executor", "error": "No executable steps"}
        for cmd in translated:
            try:
                self._refresh_world_state_if_needed(cmd)
            except Exception:
                pass
        result = self._execute_automation_sequence(
            action_name="Planner executor",
            commands=translated,
            source="planner_executor",
            goal=goal,
            agent=agent,
        )
        result["goal"] = goal
        result["plan_actions"] = executable_actions
        return result

    @staticmethod
    def _extract_executable_plan_actions(
        plan_actions: Optional[List[Dict[str, Any]]],
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        executable_actions: List[Dict[str, Any]] = []
        translated: List[Dict[str, Any]] = []
        for act in list(plan_actions or []):
            if not isinstance(act, dict):
                continue
            try:
                cmd = TaskAgent._translate_to_dispatcher_command(act)
            except Exception:
                cmd = None
            if isinstance(cmd, dict):
                executable_actions.append(dict(act))
                translated.append(cmd)
        return executable_actions, translated

    def _run_agent_assistant_fallback(
        self,
        prompt: str,
        agent: Optional[Dict[str, Any]] = None,
        reason: str = "",
    ) -> Dict[str, Any]:
        clean_prompt = str(prompt or "").strip()
        if not clean_prompt:
            return {
                "action_name": "Agent assistant fallback",
                "success": False,
                "result": "",
                "steps": [],
                "source": "assistant_agent",
                "error": "Prompt or saved goal is required.",
            }
        try:
            assistant_result = self.ask_secretary(
                prompt=clean_prompt,
                use_persona=True,
                source="gui",
                publish_user_event=False,
            )
            response_text = str(assistant_result.get("response", "") or "").strip()
            elapsed_ms = int(assistant_result.get("elapsed_ms", 0) or 0)
            payload: Dict[str, Any] = {
                "action_name": "Agent assistant fallback",
                "success": bool(response_text),
                "result": response_text or "Assistant completed the task.",
                "steps": [
                    {
                        "index": 1,
                        "action": "assistant.respond",
                        "success": bool(response_text),
                        "result": (response_text or "Assistant completed the task.")[:200],
                        "duration_ms": elapsed_ms,
                    }
                ],
                "source": "assistant_agent",
                "goal": clean_prompt,
            }
            if reason:
                payload["fallback_reason"] = reason
            return payload
        except Exception as exc:
            payload = {
                "action_name": "Agent assistant fallback",
                "success": False,
                "result": "",
                "steps": [
                    {
                        "index": 1,
                        "action": "assistant.respond",
                        "success": False,
                        "result": str(exc)[:200],
                        "duration_ms": 0,
                    }
                ],
                "source": "assistant_agent",
                "goal": clean_prompt,
                "error": str(exc),
            }
            if reason:
                payload["fallback_reason"] = reason
            return payload

    def _decompose_goal_to_subtasks(self, goal: str) -> List[Dict[str, Any]]:
        clean = (goal or "").strip()
        if not clean:
            return []
        lower_goal = clean.lower()
        explicit_app: Optional[str] = None
        if extract_explicit_apps is not None:
            try:
                matches = extract_explicit_apps(clean, limit=1)
            except Exception:
                matches = []
            if matches:
                explicit_app = str(matches[0] or "").strip() or None
        if explicit_app is None:
            try:
                for token in ("cursor", "safari", "chrome", "google chrome", "spotify", "vscode", "visual studio code", "finder"):
                    if re.search(rf"\b{re.escape(token)}\b", lower_goal):
                        explicit_app = self._normalize_app_name(token)
                        break
            except Exception:
                explicit_app = None
        system_context = (
            "Return ONLY a JSON array of subtasks. Each item must have fields: "
            "index (int), name (string), description (string), hint_tools (array of strings). "
            "Focus on clear, atomic steps suitable for desktop/browser automation.\n"
            "CRITICAL: Preserve any explicit application names from the user's request (e.g., 'Cursor', 'Safari', 'Spotify'). "
            "Do not replace them with generic phrases like 'the application'."
        )
        text = ""
        chunks: List[str] = []
        provider = self.cloud_llm if getattr(self, "_assistant_llm_mode", "ollama") != "ollama" else self.ollama
        try:
            gen = provider.generate_response(prompt=clean, system_context=system_context)
        except TypeError:
            gen = provider.generate_response(clean, system_context=system_context)
        for chunk in gen:
            chunks.append(chunk)
            if len("".join(chunks)) > 2000:
                break
        text = "".join(chunks).strip()
        import re, json
        match = re.search(r"\[[\s\S]*\]", text or "")
        steps: List[Dict[str, Any]] = []
        if match:
            try:
                arr = json.loads(match.group(0))
                if isinstance(arr, list):
                    for i, item in enumerate(arr[:8], start=1):
                        if isinstance(item, dict):
                            steps.append({
                                "index": int(item.get("index", i)),
                                "name": str(item.get("name", f"step_{i}") or f"step_{i}"),
                                "description": str(item.get("description", "") or ""),
                                "hint_tools": list(item.get("hint_tools", []) or []),
                            })
            except Exception:
                steps = []
        if explicit_app and steps:
            for s in steps:
                try:
                    name = str(s.get("name", "") or "")
                    desc = str(s.get("description", "") or "")
                    joined = f"{name}\n{desc}".lower()
                    if ("open" in joined or "launch" in joined) and explicit_app.lower() not in joined:
                        if desc:
                            s["description"] = f"Launch {explicit_app}. {desc}"
                        else:
                            s["description"] = f"Launch {explicit_app}."
                except Exception:
                    continue
        return steps

    def _run_decomposed_goal(self, goal: str, steps: List[Dict[str, Any]]) -> Dict[str, Any]:
        try:
            agents = self._agent_manager.list()
        except Exception:
            agents = []
        if not agents:
            return {"success": False, "result": "", "steps": [], "source": "goal_decomposer", "error": "No agents available"}
        summary = ""
        out_steps: List[Dict[str, Any]] = []
        clean_goal = str(goal or "").strip()
        for i, s in enumerate(steps):
            step_goal = f"{s.get('name')}: {s.get('description')}".strip() or s.get("name") or f"step_{i+1}"
            # Carry the original overall goal forward into every subtask.
            # Without this, a subtask like "Open browser: Launch Safari to
            # search the web" has zero reference to what the user actually
            # wanted to search for -- if the model decides to search inside
            # THIS step (since its own text says "to search the web"), it
            # has no real topic to work with and invents one (observed:
            # unrelated queries like "Alibaba Cloud" or "web development
            # tutorials" for a goal that was actually about SpaceX launches).
            if clean_goal and clean_goal.lower() not in step_goal.lower():
                step_goal = f"{step_goal}\n\n(This step is part of the overall task: {clean_goal})"
            # Round-robin, not clamp-to-last: clamping (min(i, len(agents)-1))
            # dumped every subtask past the agent count onto the SAME last
            # agent, which inherits whatever unrelated memory/identity that
            # agent has accumulated (e.g. a "WritingAgent" ends up executing
            # "click the search result" steps and _inject_memory_into_prompt
            # surfaces its writing-related history as if it were relevant).
            aid = agents[i % len(agents)].id
            res = self._agent_manager.run_agent(aid, step_goal, origin="decomposition")
            out_steps.append({"index": i + 1, "agent_id": aid, "action": step_goal, "success": bool(res.get("success")), "result": str(res.get("result") or "")[:200]})
            summary = f"{summary} {res.get('result') or ''}".strip()
        payload = {"success": all(x.get("success") for x in out_steps), "result": summary, "steps": out_steps, "source": "goal_decomposer"}
        return payload

    @staticmethod
    def _task_agent_needs_conversation_context(prompt: str) -> bool:
        text = str(prompt or "").strip().lower()
        if not text:
            return False
        referential_phrases = (
            "make it",
            "turn it",
            "convert it",
            "save it",
            "save that",
            "turn that",
            "convert that",
            "this into",
            "that into",
            "as above",
            "previous answer",
            "last response",
        )
        return any(phrase in text for phrase in referential_phrases)

    @staticmethod
    def _task_agent_needs_file_context(prompt: str) -> bool:
        text = str(prompt or "").strip().lower()
        if not text:
            return False
        file_terms = (
            "file",
            "folder",
            "document",
            "pdf",
            "download",
            "desktop",
            "open recent",
            "latest file",
        )
        return any(term in text for term in file_terms)

    @staticmethod
    def _task_agent_needs_calendar_context(prompt: str) -> bool:
        text = str(prompt or "").strip().lower()
        if not text:
            return False
        calendar_terms = (
            "calendar",
            "schedule",
            "meeting",
            "appointment",
            "event",
            "reminder",
            "agenda",
            "am i free",
            "am i busy",
            "what's on my",
            "whats on my",
            "free time",
        )
        return any(term in text for term in calendar_terms)

    def _task_agent_context_text(
        self,
        prompt: str,
        *,
        max_items: int = 12,
        history_snapshot: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        cm = getattr(self, "_context_manager", None)
        if cm is None or ContextType is None:
            return ""
        context_types = {ContextType.TEMPORAL, ContextType.SYSTEM_STATE}
        if self._task_agent_needs_conversation_context(prompt):
            context_types.add(ContextType.CONVERSATION)
        if self._task_agent_needs_file_context(prompt):
            context_types.add(ContextType.FILE)
        if self._task_agent_needs_calendar_context(prompt):
            context_types.add(ContextType.CALENDAR)
        try:
            return cm.get_context_text(
                goal=prompt,
                max_items=max_items,
                context_types=context_types,
                history=history_snapshot,
            )
        except Exception:
            return ""

    def _get_notifier(self) -> Optional[Notifier]:
        """
        Lazily builds/reuses a Notifier bound to the current event_bus.
        event_bus can be stopped/restarted independently (start_event_bus/
        stop_event_bus), which would swap in a brand new EventBus instance --
        re-create the Notifier if that's happened so it isn't left holding a
        dead reference, but otherwise reuse the same instance so its
        cooldown state persists across calls.
        """
        if self.event_bus is None:
            return None
        if self._notifier is None or self._notifier_bus_ref is not self.event_bus:
            self._notifier = Notifier(self.event_bus, cooldown_seconds=60)
            self._notifier_bus_ref = self.event_bus
        return self._notifier

    def _start_proactive_notifications(self) -> None:
        """
        Starts the background calendar/reminders watcher that lets the
        assistant notice an imminent event and say so unprompted, instead of
        only ever answering when asked. Gated by a single master flag so it
        costs nothing when disabled.
        """
        if not self._env_bool("SECRETARY_PROACTIVE_NOTIFICATIONS_ENABLED", True):
            return
        self._proactive_notified_keys: set = set()
        threading.Thread(target=self._proactive_notification_worker, daemon=True).start()

    def _proactive_notification_worker(self) -> None:
        interval = max(30, int(os.getenv("PROACTIVE_CHECK_INTERVAL_SEC", "300") or "300"))
        lookahead = max(1, int(os.getenv("PROACTIVE_LOOKAHEAD_MIN", "15") or "15"))
        voice_enabled = self._env_bool("SECRETARY_PROACTIVE_VOICE_ENABLED", True)
        while True:
            try:
                self._check_proactive_calendar(lookahead_minutes=lookahead, voice_enabled=voice_enabled)
            except Exception:
                pass
            time.sleep(interval)

    def _check_proactive_calendar(self, *, lookahead_minutes: int, voice_enabled: bool) -> None:
        from app.context.fetchers import CalendarContextFetcher

        items = CalendarContextFetcher.fetch_imminent(lookahead_minutes=lookahead_minutes)
        for item in items:
            title = str(item.get("title", "")).strip()
            kind = str(item.get("kind", "event")).strip() or "event"
            if not title:
                continue
            key = f"{kind}:{title}"
            if key in self._proactive_notified_keys:
                continue
            self._proactive_notified_keys.add(key)

            try:
                minutes = int(item.get("minutes_until", 0))
            except Exception:
                minutes = 0
            verb = "due" if kind == "reminder" else "starts"
            plural = "" if minutes == 1 else "s"
            message = f"Heads up — '{title}' {verb} in about {minutes} minute{plural}."

            self._append_activity(message, level="info")
            notifier = self._get_notifier()
            if notifier is not None:
                try:
                    notifier.notify_user(message, channel="proactive", level="info")
                except Exception:
                    pass
            if voice_enabled and not self._is_tts_active():
                try:
                    self._speak_text_async(message)
                except Exception:
                    pass

        # Bound memory growth for a long-running process -- an occasional
        # repeat notification after this clears is an acceptable tradeoff.
        if len(self._proactive_notified_keys) > 500:
            self._proactive_notified_keys.clear()

    def _run_task_agent(self, prompt: str, agent: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """
        Create a TaskAgent instance, run the observe-act loop, and return
        the result formatted as the standard automation payload dict.

        Returns None if the agent cannot be instantiated or if the result
        should fall through to the legacy path.
        """
        if not TASK_AGENT_AVAILABLE or TaskAgent is None:
            self._append_activity(
                f"[_run_task_agent] cannot run — TASK_AGENT_AVAILABLE={TASK_AGENT_AVAILABLE}, TaskAgent={TaskAgent}",
                level="warning",
            )
            return None

        goal_key = self._task_agent_goal_key(prompt) or re.sub(
            r"\s+",
            " ",
            str(prompt or "").strip().lower(),
        )
        now_ts = time.time()
        with self._task_agent_dedup_lock:
            if self._task_agent_active_goals:
                stale_keys = [
                    key
                    for key, started_at in list(self._task_agent_active_goals.items())
                    if (now_ts - float(started_at)) > float(self._task_agent_active_ttl_sec)
                ]
                for key in stale_keys:
                    self._task_agent_active_goals.pop(key, None)

            if goal_key in self._task_agent_active_goals:
                cached = self._task_agent_last_result if isinstance(self._task_agent_last_result, dict) else None
                self._append_activity(
                    "[_run_task_agent] duplicate in-flight task-agent request detected; skipping re-entry",
                    level="warning",
                )
                if cached:
                    payload = dict(cached)
                    payload["source"] = "task_agent_dedup_cache"
                    payload["deduplicated"] = True
                    payload.setdefault("goal", prompt)
                    payload.setdefault("result", "Skipped duplicate in-flight task-agent run.")
                    return payload
                return {
                    "action_name": "Task agent automation",
                    "success": False,
                    "result": "Skipped duplicate in-flight task-agent run.",
                    "steps": [],
                    "source": "task_agent_dedup_inflight",
                    "goal": prompt,
                    "deduplicated": True,
                }

            if (
                goal_key
                and self._task_agent_last_goal_key == goal_key
                and (now_ts - float(self._task_agent_last_completed_at)) <= float(self._task_agent_dedup_window_sec)
            ):
                cached = self._task_agent_last_result if isinstance(self._task_agent_last_result, dict) else None
                self._append_activity(
                    "[_run_task_agent] duplicate task-agent prompt detected after recent success; returning cached result",
                    level="info",
                )
                if cached:
                    payload = dict(cached)
                    payload["source"] = "task_agent_dedup_cache"
                    payload["deduplicated"] = True
                    payload.setdefault("goal", prompt)
                    return payload
                return {
                    "action_name": "Task agent automation",
                    "success": True,
                    "result": "Skipped duplicate task-agent run (already completed).",
                    "steps": [],
                    "source": "task_agent_dedup_recent",
                    "goal": prompt,
                    "deduplicated": True,
                }

            self._task_agent_active_goals[goal_key] = now_ts
        claimed_goal_key = [goal_key]

        def _release_task_agent_goal(payload: Optional[Dict[str, Any]] = None) -> None:
            key = claimed_goal_key[0]
            if not key:
                return
            with self._task_agent_dedup_lock:
                self._task_agent_active_goals.pop(key, None)
                if isinstance(payload, dict):
                    self._task_agent_last_result = dict(payload)
                    if bool(payload.get("success")):
                        self._task_agent_last_goal_key = key
                        self._task_agent_last_completed_at = time.time()
            claimed_goal_key[0] = ""

        self._append_activity(
            f"Task agent activated for: {prompt[:80]}{'…' if len(prompt) > 80 else ''}",
            level="info",
        )
        agent_id = None
        run_id = None
        cancel_event = None
        if isinstance(agent, dict):
            aid = str(agent.get("id", "")).strip()
            rid = str(agent.get("run_id", "")).strip()
            if aid:
                agent_id = aid
            if rid:
                run_id = rid
            ce = agent.get("__cancel_event")
            if isinstance(ce, threading.Event):
                cancel_event = ce

        # --- LLM generator callable ---
        # The TaskAgent expects a callable (prompt_text, system_context) -> str.
        # We collect the streaming chunks from the chosen provider into a single string.
        def llm_generator(
            prompt_text: str,
            system_context: Optional[str] = None,
            format: Optional[str] = None,
            images: Optional[List[str]] = None,
        ) -> str:
            chunks: List[str] = []

            # Use cloud LLM if preferred via config or if global provider is cloud
            use_cloud = (cloud_pref == "prefer") or (self._assistant_llm_mode != "ollama" and cloud_pref != "avoid")
            provider = self.cloud_llm if use_cloud else self.ollama

            # Add a one-time log for the provider being used in this loop
            if not getattr(llm_generator, "_logged_provider", False):
                provider_name = self._assistant_cloud_provider if use_cloud else "Ollama (local)"
                vision_status = "enabled" if os.getenv("SECRETARY_VISION_ENABLED", "true").lower() in ("true", "1", "yes", "on") else "disabled"
                self._append_activity(f"Agent using {provider_name} for execution (Vision: {vision_status})", level="info")
                setattr(llm_generator, "_logged_provider", True)

            gen = None
            try:
                gen = provider.generate_response(
                    prompt=prompt_text,
                    system_context=system_context,
                    cancel_event=cancel_event,
                    format=format,
                    images=images,
                )
            except TypeError:
                try:
                    gen = provider.generate_response(
                        prompt=prompt_text,
                        system_context=system_context,
                        cancel_event=cancel_event,
                        format=format,
                    )
                except TypeError:
                    gen = provider.generate_response(
                        prompt=prompt_text,
                        system_context=system_context,
                        cancel_event=cancel_event,
                    )
            for chunk in gen:
                chunks.append(chunk)
                # Cloud responses can be more detailed, so we allow a larger buffer
                if len("".join(chunks)) > (12000 if use_cloud else 4000):
                    break
            return "".join(chunks).strip()

        dispatcher = None
        try:
            dispatcher = self._get_dispatcher()
            dispatcher.set_llm_generator(llm_generator)
        except Exception:
            dispatcher = None
            pass

        # --- Action executor callable ---
        # The TaskAgent expects a callable (command_dict) -> str.
        def action_executor(command: Dict[str, Any]) -> str:
            dispatcher = self._get_dispatcher()
            result = dispatcher.dispatch(command)
            # Publish feedback to renderer directly
            try:
                payload = {"command": command, "result": result, "source": "task_agent"}
                if agent_id:
                    payload["agent_id"] = agent_id
                if run_id:
                    payload["run_id"] = run_id
                    seq = self._agent_manager.next_event_seq(run_id)
                    if seq is not None:
                        payload["event_seq"] = seq
                self._emit("ACTION_EXECUTED", payload)
            except Exception:
                pass
            # Also publish to event bus if available
            if self.event_bus is not None:
                try:
                    self.event_bus.publish(
                        "ACTION_EXECUTED",
                        {"command": command, "result": result, "source": "task_agent", "agent_id": agent_id, "run_id": run_id},
                    )
                except Exception:
                    pass
            return str(result or "")

        # --- Event emitter for agent status ---
        def agent_event_emitter(event_type: str, data: Dict[str, Any]) -> None:
            payload = dict(data or {})
            if agent_id:
                payload["agent_id"] = agent_id
            if run_id:
                payload["run_id"] = run_id
                seq = self._agent_manager.next_event_seq(run_id)
                if seq is not None:
                    payload["event_seq"] = seq
            if "step_index" not in payload:
                try:
                    if event_type in ("task_agent_step", "agent_react_step", "agent_react_thought"):
                        if payload.get("iteration") is not None:
                            payload["step_index"] = int(payload.get("iteration"))
                except Exception:
                    pass
            payload["event_type"] = event_type
            self._emit(event_type, payload)
            # Also push to activity log
            msg = data.get("summary") or data.get("reason") or data.get("goal", "")
            if event_type == "task_agent_started":
                self._append_activity(f"Agent loop started: {msg[:120]}", level="info")
            elif event_type == "task_agent_step":
                action = data.get("action", "?")
                iteration = data.get("iteration", "?")
                self._append_activity(
                    f"Agent step {iteration}: {action} {json.dumps(data.get('params', {}))[:100]}",
                    level="info",
                )
            elif event_type == "task_agent_done":
                self._append_activity(f"Agent completed: {msg[:120]}", level="success")
            elif event_type in ("task_agent_stuck", "task_agent_max_iterations"):
                self._append_activity(f"Agent stopped: {msg[:120]}", level="warning")
            # Phase 4/5 — Procedure memory events
            elif event_type == "procedure_stored":
                sc = data.get("steps_count", "?")
                self._append_activity(
                    f"Learned procedure ({sc} steps) for: {msg[:100]}",
                    level="success",
                )
            elif event_type == "procedure_replay_started":
                sim = data.get("similarity", 0)
                sc = data.get("steps_count", "?")
                self._append_activity(
                    f"Replaying learned procedure ({sc} steps, {sim:.0%} match): {msg[:100]}",
                    level="info",
                )
            elif event_type == "procedure_replay_step":
                idx = data.get("step_index", "?")
                total = data.get("step_total", "?")
                action = data.get("action", "?")
                self._append_activity(
                    f"Replay step {idx}/{total}: {action}",
                    level="info",
                )
            elif event_type == "procedure_replay_done":
                sc = data.get("steps_completed", "?")
                dur = data.get("duration_ms", 0)
                self._append_activity(
                    f"Procedure replay completed ({sc} steps, {dur:.0f}ms)",
                    level="success",
                )
            elif event_type == "procedure_replay_failed":
                failed_at = data.get("failed_at", "?")
                result_str = data.get("result", "")[:80]
                self._append_activity(
                    f"Procedure replay failed at step {failed_at}: {result_str}",
                    level="warning",
                )
            elif event_type == "procedure_replay_fallback":
                failed_at = data.get("failed_at", "?")
                self._append_activity(
                    f"Procedure replay failed at step {failed_at}, falling back to full agent loop",
                    level="warning",
                )

        # --- Get the desktop controller from the dispatcher ---
        dispatcher = self._get_dispatcher()
        desktop_controller = getattr(dispatcher, "desktop", None)
        browser_state_provider = None
        if dispatcher is not None and hasattr(dispatcher, "get_browser_state_summary"):
            browser_state_provider = dispatcher.get_browser_state_summary

        # --- Phase 4/5: Procedure memory for learning & replay ---
        proc_memory = None
        if PROCEDURE_MEMORY_AVAILABLE and ProcedureMemory is not None:
            try:
                proc_memory = ProcedureMemory()
            except Exception:
                pass

        try:
            planning_enabled_cfg = None
            replan_limit_cfg = None
            cloud_pref = None
            approval_mode = None
            risk_override: Optional[float] = None
            if isinstance(agent, dict):
                cfg = agent.get("taskAgentConfig") or {}
                if isinstance(cfg, dict):
                    planning_mode = str(cfg.get("planningMode", "") or "").strip().upper()
                    if planning_mode:
                        planning_enabled_cfg = True  # keep planning enabled; mode selection affects cloud usage below
                    if cfg.get("replanLimit") is not None:
                        try:
                            replan_limit_cfg = int(cfg.get("replanLimit"))
                        except Exception:
                            pass
                    cloud_pref = str(cfg.get("cloudPreference", "") or "").strip().lower() or None
                    use_cloud = cfg.get("useCloud")
                    if use_cloud is False:
                        cloud_pref = "avoid"
                policies = agent.get("policies") or {}
                if isinstance(policies, dict):
                    approval_mode = str(policies.get("approval_mode", "") or "").strip().lower() or None
                    if policies.get("risk_threshold") is not None:
                        try:
                            risk_override = float(policies.get("risk_threshold"))
                        except Exception:
                            pass
            if approval_mode:
                try:
                    dispatcher.governor.mode = approval_mode
                except Exception:
                    pass
            if risk_override is not None:
                try:
                    set_threshold_override(risk_override)
                except Exception:
                    pass
            agent_instance = TaskAgent(
                llm_generator=llm_generator,
                action_executor=action_executor,
                desktop_controller=desktop_controller,
                max_iterations=int(os.getenv("TASK_AGENT_MAX_ITERATIONS", "12")),
                step_delay=float(os.getenv("TASK_AGENT_STEP_DELAY", "1.0")),
                enable_vision=os.getenv("SECRETARY_VISION_ENABLED", "true").lower()
                in ("true", "1", "yes", "on"),
                browser_state_provider=browser_state_provider,
                governor=getattr(dispatcher, "governor", None),
                event_emitter=agent_event_emitter,
                procedure_memory=proc_memory,
                planning_enabled=planning_enabled_cfg,
                replan_limit=replan_limit_cfg,
                allowed_tools=self._effective_agent_tools(agent) if isinstance(agent, dict) else None,
                cancel_event=cancel_event,
                preferred_browser=getattr(self, "_preferred_browser", None),
                brain=self.brain,
            )
            if cloud_pref == "avoid":
                try:
                    setattr(agent_instance._cloud_planner, "can_use_cloud_planning", lambda estimated_tokens=1000: False)
                except Exception:
                    pass
            elif cloud_pref == "prefer":
                # leave defaults; optionally could tweak budget but not required
                pass
            elif cloud_pref == "balanced":
                # leave defaults; balanced relies on internal budget heuristics
                pass
        except Exception as exc:
            self._append_activity(f"Task agent init failed: {exc}", level="error")
            _release_task_agent_goal()
            return None

        try:
            combined_goal = prompt
            try:
                ctx = ""
                history_snapshot = self._get_memory_cache_snapshot()
                ctx = self._task_agent_context_text(
                    prompt,
                    max_items=12,
                    history_snapshot=history_snapshot,
                )

                if ctx:
                    combined_goal = f"{prompt}\n\nContext:\n{ctx}"
                    self._emit("context_injected", {"goal": prompt, "context": ctx, "source": "context_manager"})
            except Exception:
                combined_goal = prompt
            agent_result = agent_instance.run(goal=combined_goal)
        except Exception as exc:
            self._append_activity(f"[_run_task_agent] agent.run() raised: {exc}", level="error")
            _release_task_agent_goal()
            # Return a well-formed failure payload instead of None -- None
            # tells the caller to fall through to the legacy quick-automation
            # path, which was never designed to recover from a mid-run agent
            # crash and can itself hang with no clear result reaching the
            # user. An unexpected exception here should surface as a clean,
            # immediate failure, not a second, unrelated attempt.
            return {
                "action_name": "Task agent automation",
                "success": False,
                "result": f"Automation failed: {exc}",
                "steps": [],
                "source": "task_agent",
                "total_iterations": 0,
                "total_duration_ms": 0.0,
                "goal": prompt,
            }

        if agent_result is None:
            self._append_activity("[_run_task_agent] agent.run() returned None", level="warning")
            _release_task_agent_goal()
            return None

        self._append_activity(
            f"[_run_task_agent] completed: success={agent_result.success}, "
            f"iterations={agent_result.total_iterations}, "
            f"steps={len(agent_result.steps or [])}, "
            f"duration={agent_result.total_duration_ms:.0f}ms",
            level="info",
        )

        # --- Format as standard automation payload ---
        steps_summary = []
        for step in (agent_result.steps or []):
            action_desc = "unknown"
            if step.parsed_action:
                action_desc = step.parsed_action.get("action", "unknown")
            steps_summary.append({
                "index": step.iteration,
                "action": action_desc,
                "success": step.success,
                "result": (step.action_result or "")[:200],
                "duration_ms": round(step.duration_ms, 1),
                "time": getattr(step, "time", "") or (
                    datetime.fromtimestamp(getattr(step, "timestamp", 0)).strftime("%H:%M:%S")
                    if getattr(step, "timestamp", 0) else ""
                ),
            })

        payload: Dict[str, Any] = {
            "action_name": "Task agent automation",
            "success": agent_result.success,
            "result": agent_result.summary,
            "steps": steps_summary,
            "source": "task_agent",
            "total_iterations": agent_result.total_iterations,
            "total_duration_ms": round(agent_result.total_duration_ms, 1),
            "goal": agent_result.goal,
        }
        if not agent_result.success:
            payload["error"] = agent_result.summary or "Task agent failed to complete the task."
        if agent_result.learned_procedure:
            payload["learned_procedure"] = agent_result.learned_procedure

        self._emit("automation_result", payload)
        try:
            self._adapt_persona_from_automation_payload(payload)
        except Exception:
            pass

        try:
            clear_threshold_override()
        except Exception:
            pass
        _release_task_agent_goal(payload)
        return payload

    _VERBOSITY_DOWN_PHRASES = (
        "be concise", "short answer", "brief", "keep it short", "keep it brief",
        "make it short", "short and to the point", "less verbose", "to the point",
        "quick answer", "cut to the chase", "in a nutshell", "shorter", "no fluff",
        "just the summary", "tl;dr", "one sentence", "in a sentence",
    )
    _VERBOSITY_UP_PHRASES = (
        "explain", "detailed", "elaborate", "why", "in depth", "more detail",
        "more details", "go deeper", "thorough", "walk me through", "step by step",
        "in detail", "expand on",
    )
    _RISK_TOLERANCE_DOWN_PHRASES = (
        "careful", "confirm", "ask before", "double check", "double-check",
        "make sure", "check with me first", "don't do anything risky",
    )

    def _adapt_persona_from_prompt(self, prompt: str, response: str, source: str) -> None:
        lowered = (prompt or "").lower()
        if any(k in lowered for k in self._VERBOSITY_DOWN_PHRASES):
            self._apply_persona_signal("verbosity", -0.05, confidence=0.95)
        if any(k in lowered for k in self._VERBOSITY_UP_PHRASES):
            self._apply_persona_signal("verbosity", +0.05, confidence=0.95)
        if source == "voice":
            self._apply_persona_signal("tone", +0.02, confidence=0.8)
        if any(k in lowered for k in self._RISK_TOLERANCE_DOWN_PHRASES):
            self._apply_persona_signal("risk_tolerance", -0.05, confidence=0.95)

    @staticmethod
    def _has_personal_sensitive_context(prompt: str) -> bool:
        text = (prompt or "").lower()
        if not text:
            return False
        patterns = (
            r"\bmy\s+(?:health|mental health|medical history|medical record|diagnosis|diagnoses|symptom|symptoms|medication|medications|prescription|prescriptions|therapy|treatment|condition|doctor|resume|contract|invoice|salary)\b",
            r"\bi\s+(?:have|had|am|was|feel|felt|suffer(?:ing)?\s+from|need|take|am taking|was diagnosed with|got diagnosed with)\s+(?:anxiety|depression|panic|symptoms?|medication|therapy|treatment|health|medical|mental health|condition)\b",
            r"\b(?:my diagnosis|my symptoms|my medication|my prescription|my salary|my resume|my contract|my invoice)\b",
        )
        return any(re.search(pattern, text) for pattern in patterns)

    def _is_sensitive_prompt(self, prompt: str) -> bool:
        text = (prompt or "").lower()
        if not text:
            return False

        if (
            "@file(" in text
            or "file context:" in text
            or self.ASSISTANT_FILE_HISTORY_MARKER.lower() in text
        ):
            return True

        always_sensitive_terms = (
            "password",
            "passcode",
            "2fa",
            "otp",
            "ssn",
            "social security",
            "iban",
            "routing number",
            "credit card",
            "debit card",
            "cvv",
            "account number",
        )
        if any(term in text for term in always_sensitive_terms):
            return True
        return self._has_personal_sensitive_context(text)

    def _is_privacy_risk(self, prompt: str) -> bool:
        score = 0
        text = (prompt or "").lower()
        if self._is_sensitive_prompt(text):
            score += 2
        if re.search(r"\b\d{3}-\d{2}-\d{4}\b", text):
            score += 2
        if re.search(r"\b\d{13,19}\b", text):
            score += 2
        if re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text):
            score += 1
        if re.search(r"\b\+?\d[\d\s().-]{7,}\b", text):
            score += 1
        threshold = self._env_int("PRIVACY_RISK_THRESHOLD", 2, min_value=1, max_value=10)
        return score >= threshold

    def _should_prefer_cloud_response(
        self,
        prompt: str,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> bool:
        if not self.cloud_llm.is_configured():
            return False
        if self._assistant_privacy_mode == "strict":
            return False

        prompt_text = str(prompt or "").strip()
        if prompt_text and self._is_cloud_preferred_prompt(prompt_text):
            return True

        recent_user_turns: List[str] = []
        for item in list(history or [])[-6:]:
            if str(item.get("role", "")).strip().lower() != "user":
                continue
            content = str(item.get("content", "")).strip()
            if content:
                recent_user_turns.append(content)

        if not recent_user_turns:
            return False

        combined_prompt = "\n".join(recent_user_turns + ([prompt_text] if prompt_text else []))
        if not combined_prompt:
            return False
        return self._is_cloud_preferred_prompt(combined_prompt)

    def _redact_text_for_cloud(
        self,
        text: str,
        store: IdentityStore,
        replacements: Dict[str, str],
    ) -> str:
        if not text:
            return text
        try:
            redacted, repl = map_placeholders(text, store)
        except Exception:
            redacted, repl = text, {}
        if repl:
            replacements.update(repl)
        counters: Dict[str, int] = {}
        patterns = (
            ("EMAIL", r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
            ("PHONE", r"\b\+?\d[\d\s().-]{7,}\b"),
            ("SSN", r"\b\d{3}-\d{2}-\d{4}\b"),
            ("ID", r"\b\d{13,19}\b"),
        )
        for label, pattern in patterns:
            def _replace(match: re.Match[str], kind: str = label) -> str:
                entity = match.group(0)
                existing = replacements.get(entity)
                if existing:
                    return existing
                counters[kind] = counters.get(kind, 0) + 1
                placeholder = f"<<{kind}_{counters[kind]}>>"
                replacements[entity] = placeholder
                return placeholder

            redacted = re.sub(pattern, _replace, redacted)
        return redacted

    def _redact_history_for_cloud(
        self,
        history: Optional[List[Dict[str, str]]],
        store: IdentityStore,
        replacements: Dict[str, str],
    ) -> Optional[List[Dict[str, str]]]:
        if not history:
            return history
        redacted_history: List[Dict[str, str]] = []
        for item in history:
            role = str(item.get("role", "")).strip()
            content = str(item.get("content", "")).strip()
            if not content:
                continue
            redacted = self._redact_text_for_cloud(content, store, replacements)
            redacted_history.append({"role": role, "content": redacted})
        return redacted_history or history

    @staticmethod
    def _restore_placeholders(text: str, replacements: Dict[str, str]) -> str:
        restored = text or ""
        for entity, code in replacements.items():
            if code and entity:
                try:
                    restored = re.sub(re.escape(code), entity, restored, flags=re.IGNORECASE)
                except Exception:
                    restored = restored.replace(code, entity)
        return restored

    @staticmethod
    def _apply_placeholders(text: str, replacements: Dict[str, str]) -> str:
        redacted = text or ""
        for entity, code in replacements.items():
            if code and entity:
                try:
                    redacted = re.sub(re.escape(entity), code, redacted, flags=re.IGNORECASE)
                except Exception:
                    redacted = redacted.replace(entity, code)
        return redacted

    def _local_privacy_translate(
        self,
        prompt: str,
        store: Optional[IdentityStore] = None,
    ) -> Tuple[str, bool, List[str], Dict[str, str]]:
        store = store or IdentityStore(username=self._assistant_memory_user)
        try:
            base_redacted, replacements = map_placeholders(prompt, store)
        except Exception:
            base_redacted, replacements = str(prompt or ""), {}
        privacy = compute_privacy(prompt)
        risk_labels = sorted({m.get("label") for m in privacy.get("matched", []) if m.get("label")})
        allow_cloud = self._assistant_privacy_mode != "strict"
        if re.search(
            r"\b(do not|don't|never)\s+(share|send|upload)\b.*\b(cloud|external|remote)\b",
            (prompt or "").lower(),
        ):
            allow_cloud = False
        system_context = (
            "You are a privacy translation layer. Rewrite the request into a cloud-safe form. "
            "Aggressively anonymize names, contact details, locations, identifiers, medical specifics, and personal history into abstract placeholders. "
            "Preserve the user's intent and the useful technical or clinical meaning. Keep any existing placeholders (e.g., <<EMAIL_1>>). "
            "Set allow_cloud=true whenever the request can be safely anonymized for remote processing. "
            "Set allow_cloud=false only when the user explicitly forbids cloud use or the meaning depends on raw identifiers that cannot be removed. "
            "Return ONLY JSON with keys: redacted_prompt (string), allow_cloud (boolean), risk_labels (array)."
        )
        try:
            chunks: List[str] = []
            for chunk in self.local_llm.generate_response(
                base_redacted,
                system_context=system_context,
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 2000:
                    break
            raw = "".join(chunks).strip()
            candidate = raw
            if raw.startswith("```"):
                candidate = raw.strip()
                if candidate.startswith("```json"):
                    candidate = candidate[len("```json") :]
                elif candidate.startswith("```"):
                    candidate = candidate[len("```") :]
                candidate = candidate.lstrip()
                if candidate.endswith("```"):
                    candidate = candidate[: -len("```")].rstrip()
            try:
                data = json.loads(candidate)
            except Exception:
                data = {}
            if isinstance(data, dict):
                redacted_prompt = str(data.get("redacted_prompt") or "").strip() or base_redacted
                allow_cloud = bool(data.get("allow_cloud", allow_cloud))
                labels = data.get("risk_labels")
                if isinstance(labels, list):
                    risk_labels = sorted({str(x) for x in labels if str(x).strip()}) or risk_labels
                base_redacted = redacted_prompt
        except Exception:
            pass
        base_redacted = self._redact_text_for_cloud(base_redacted, store, replacements).strip()
        if not base_redacted:
            allow_cloud = False
        return base_redacted, allow_cloud, risk_labels, replacements

    def _prepare_cloud_payload(
        self,
        prompt: str,
        system_context: Optional[str],
        history: Optional[List[Dict[str, str]]],
    ) -> Optional[Dict[str, Any]]:
        store = IdentityStore(username=self._assistant_memory_user)
        redacted_prompt, allow_cloud, risk_labels, replacements = self._local_privacy_translate(prompt, store)
        if not allow_cloud or not redacted_prompt:
            return None
        redacted_system = system_context
        if system_context:
            redacted_system = self._redact_text_for_cloud(system_context, store, replacements)
        redacted_history = self._redact_history_for_cloud(history, store, replacements)
        return {
            "prompt": redacted_prompt,
            "system_context": redacted_system,
            "history": redacted_history,
            "replacements": replacements,
            "risk_labels": risk_labels,
        }

    def _estimate_local_confidence(self, prompt: str, response: str) -> Optional[float]:
        system_context = (
            "Rate your confidence in the answer from 0 to 1. "
            "Return only a number."
        )
        payload = f"Question: {prompt}\nAnswer: {response}\nConfidence:"
        try:
            chunks: List[str] = []
            for chunk in self.local_llm.generate_response(
                payload,
                system_context=system_context,
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 16:
                    break
            text = "".join(chunks).strip()
            value = float(re.findall(r"0?\.\d+|1\.0|1", text)[0])
            return max(0.0, min(1.0, value))
        except Exception:
            return None

    def list_agents(self) -> Dict[str, Any]:
        return self._automation_service.list_agents()

    def save_agent(self, agent_data: Dict[str, Any]) -> Dict[str, Any]:
        existing = self._agent_manager.get(str(agent_data.get("id", "") or ""))
        agent = RuntimeAgent.from_dict(agent_data)
        if existing is not None:
            agent.state = existing.state
            agent.permissions = list(existing.permissions or [])
            agent.memory = list(existing.memory or [])
            agent.short_term_memory = list(existing.short_term_memory or [])
            agent.long_term_memory = list(existing.long_term_memory or [])
            agent.procedures = list(existing.procedures or [])
            agent.console = list(existing.console or [])
        self._agent_manager.save(agent)
        self._agent_manager.persist()
        try:
            self._agent_manager.start_schedulers()
        except Exception:
            pass
        return {"saved": True, "agent": agent.to_dict()}

    def delete_agent(self, agent_id: str) -> Dict[str, Any]:
        return self._automation_service.delete_agent(agent_id)

    def reorder_agents(self, order_ids: List[str]) -> Dict[str, Any]:
        return self._automation_service.reorder_agents(order_ids)

    def list_tasks(self) -> Dict[str, Any]:
        return self._automation_service.list_tasks()

    def pause_tasks(self, paused: bool) -> Dict[str, Any]:
        return self._automation_service.pause_tasks(paused)

    def cancel_task(self, index: int) -> Dict[str, Any]:
        return self._automation_service.cancel_task(index)

    def update_task_priority(self, index: int, priority: int) -> Dict[str, Any]:
        return self._automation_service.update_task_priority(index, priority)

    def retry_task(self, index: int) -> Dict[str, Any]:
        return self._automation_service.retry_task(index)

    def run_agent(
        self,
        agent_id: str,
        prompt: str,
        allowed_tools: Optional[List[str]] = None,
        approved_plan_actions: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        return self._automation_service.run_agent(
            agent_id,
            prompt,
            allowed_tools=allowed_tools,
            approved_plan_actions=approved_plan_actions,
        )

    def start_agent_run(
        self,
        agent_id: str,
        prompt: str,
        allowed_tools: Optional[List[str]] = None,
        approved_plan_actions: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        return self._automation_service.start_agent_run(
            agent_id,
            prompt,
            allowed_tools=allowed_tools,
            approved_plan_actions=approved_plan_actions,
        )

    def cancel_agent_run(self, run_id: str) -> Dict[str, Any]:
        return self._automation_service.cancel_agent_run(run_id)

    def preview_agent_plan(self, agent_id: str, prompt: str) -> Dict[str, Any]:
        return self._automation_service.preview_agent_plan(agent_id=agent_id, prompt=prompt)

    def _quick_automation_sequence(self, prompt: str) -> Optional[List[Dict[str, Any]]]:
        return AgentManager._quick_automation_sequence(self, prompt)

    def _quick_automation_command(self, prompt: str) -> Optional[Dict[str, Any]]:
        return AgentManager._quick_automation_command(self, prompt)

    def _generate_automation_workaround_sequence(self, prompt: str) -> Dict[str, Any]:
        return AgentManager._generate_automation_workaround_sequence(self, prompt)

    # ------------------------------------------------------------------
    # Persona
    # ------------------------------------------------------------------
    def get_persona_values(self, username: str) -> Dict[str, float]:
        manager = self._get_persona_manager(username=username)
        values: Dict[str, float] = {}
        for traits in self.TRAIT_GROUPS.values():
            for trait in traits:
                values[trait] = float(getattr(manager.profile, trait))
        return values

    @staticmethod
    def compose_instruction_from_values(values: Dict[str, float]) -> str:
        if PersonaManager is not None and hasattr(PersonaManager, "compose_instruction_from_values"):
            try:
                return str(PersonaManager.compose_instruction_from_values(values))
            except Exception:
                pass
        return "You are neutral, helpful, and adaptive."

    def preview_persona(self, values: Dict[str, Any]) -> Dict[str, Any]:
        normalized: Dict[str, float] = {}
        defaults = self.default_persona_values()
        for trait, default_value in defaults.items():
            raw = values.get(trait, default_value)
            try:
                cast = float(raw)
            except Exception:
                cast = default_value
            normalized[trait] = min(max(cast, 0.0), 1.0)
        instruction = self.compose_instruction_from_values(normalized)
        return {"values": normalized, "instruction": instruction}

    def load_persona(self, username: str) -> Dict[str, Any]:
        values = self.get_persona_values(username=username)
        manager = self._get_persona_manager(username=username)
        instruction = manager.get_system_instruction()
        self._append_activity("Persona profile loaded.", level="success")
        return {"username": manager.username, "values": values, "instruction": instruction}

    def save_persona(self, username: str, values: Dict[str, Any]) -> Dict[str, Any]:
        manager = self._get_persona_manager(username=username)
        preview = self.preview_persona(values)
        normalized_values = preview["values"]

        for trait, target_value in normalized_values.items():
            current_value = float(getattr(manager.profile, trait))
            delta = target_value - current_value
            if abs(delta) > 1e-6:
                manager.update_trait(trait, delta)

        instruction = manager.get_system_instruction()
        self._append_activity("Persona profile saved.", level="success")
        return {
            "username": manager.username,
            "values": normalized_values,
            "instruction": instruction,
        }

    # ------------------------------------------------------------------
    # Logs
    # ------------------------------------------------------------------
    def refresh_logs(self, limit: int = 50) -> Dict[str, Any]:
        try:
            clean_limit = int(limit)
        except Exception as exc:
            raise ValueError("Log row count must be a number.") from exc
        clean_limit = max(1, min(clean_limit, 1000))

        session = get_sync_session()
        try:
            rows = session.query(Log).order_by(Log.created_at.desc()).limit(clean_limit).all()
            rendered: List[Dict[str, Any]] = []
            for row in rows:
                rendered.append(
                    {
                        "time": row.created_at.isoformat() if row.created_at else "",
                        "level": (row.level or "info").upper(),
                        "message": row.message,
                        "metadata": row.extra_metadata,
                    }
                )
        finally:
            session.close()

        self._append_activity("Log refresh complete.")
        return {"rows": rendered, "count": len(rendered)}

    def _assistant_execution_info(
        self,
        *,
        selected_llm: Optional[Any] = None,
        kind: Optional[str] = None,
        detail: Optional[str] = None,
    ) -> Dict[str, str]:
        resolved_kind = str(kind or "").strip().lower()
        if not resolved_kind:
            if selected_llm is self.cloud_llm:
                resolved_kind = "cloud"
            elif selected_llm is self.local_llm:
                resolved_kind = "local"
            else:
                resolved_kind = "local"

        label_map = {
            "local": "LOCAL",
            "cloud": "CLOUD",
            "tool": "TOOL",
            "automation": "TOOL",
            "heuristic": "LOCAL",
        }
        resolved_label = label_map.get(resolved_kind, resolved_kind.upper() or "LOCAL")
        provider = ""
        model = ""
        if selected_llm is not None:
            provider = str(getattr(selected_llm, "provider", "") or "").strip()
            model = str(getattr(selected_llm, "model", "") or "").strip()
        detail_text = str(detail or "").strip()
        if not detail_text:
            if model and provider:
                detail_text = f"{provider}:{model}"
            elif model:
                detail_text = model
            elif provider:
                detail_text = provider
        return {
            "kind": resolved_kind,
            "label": resolved_label,
            "provider": provider,
            "model": model,
            "detail": detail_text,
        }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def shutdown(self) -> Dict[str, Any]:
        if self._closing:
            return {"closed": True}
        self._closing = True

        try:
            self.stop_voice_interaction()
        except Exception:
            pass

        try:
            self.stop_event_bus()
        except Exception:
            pass

        try:
            if self.dispatcher and self.dispatcher.browser:
                self.dispatcher.browser.close()
        except Exception:
            pass

        try:
            from app.automation.chrome_agent_driver import shutdown_chrome_agent_session

            shutdown_chrome_agent_session()
        except Exception:
            pass

        self._append_activity("Electron bridge service shutdown complete.")
        return {"closed": True}


@dataclass
class RuntimeAgent:
    id: str
    name: str
    goal: str = ""
    strategy: str = ""
    state: str = "idle"
    role: str = "Generalist"
    success_rate: float = 1.0
    avg_quality_score: float = 1.0
    total_runs: int = 0
    tools: List[str] = field(default_factory=list)
    permissions: List[str] = field(default_factory=list)
    policies: Dict[str, Any] = field(default_factory=dict)
    builder_state: Dict[str, Any] = field(default_factory=dict)
    triggers: List[Any] = field(default_factory=list)
    skills: List[Dict[str, Any]] = field(default_factory=list)
    memory: List[Dict[str, Any]] = field(default_factory=list)
    short_term_memory: List[Dict[str, Any]] = field(default_factory=list)
    long_term_memory: List[Dict[str, Any]] = field(default_factory=list)
    procedures: List[Dict[str, Any]] = field(default_factory=list)
    console: List[Dict[str, Any]] = field(default_factory=list)
    auto_run_interval_sec: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "goal": self.goal,
            "strategy": self.strategy,
            "state": self.state,
            "role": self.role,
            "success_rate": self.success_rate,
            "avg_quality_score": self.avg_quality_score,
            "total_runs": self.total_runs,
            "tools": list(self.tools or []),
            "permissions": list(self.permissions or []),
            "policies": dict(self.policies or {}),
            "builder_state": dict(self.builder_state or {}),
            "triggers": list(self.triggers or []),
            "skills": list(self.skills or []),
            "memory": list(self.memory or []),
            "short_term_memory": list(self.short_term_memory or []),
            "long_term_memory": list(self.long_term_memory or []),
            "procedures": list(self.procedures or []),
            "console": list(self.console or []),
            "auto_run_interval_sec": self.auto_run_interval_sec,
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "RuntimeAgent":
        return RuntimeAgent(
            id=str(data.get("id", "") or f"agent_{int(time.time()*1000)}"),
            name=str(data.get("name", "") or "Agent"),
            goal=str(data.get("goal", "") or ""),
            strategy=str(data.get("strategy", "") or ""),
            state=str(data.get("state", "") or "idle"),
            role=str(data.get("role", "") or "Generalist"),
            success_rate=float(data.get("success_rate", 1.0)),
            avg_quality_score=float(data.get("avg_quality_score", 1.0)),
            total_runs=int(data.get("total_runs", 0)),
            tools=list(data.get("tools", []) or []),
            permissions=list(data.get("permissions", []) or []),
            policies=dict(data.get("policies", {}) or {}),
            builder_state=dict(data.get("builder_state", {}) or {}),
            triggers=list(data.get("triggers", []) or []),
            skills=list(data.get("skills", []) or []),
            memory=list(data.get("memory", []) or []),
            short_term_memory=list(data.get("short_term_memory", []) or []),
            long_term_memory=list(data.get("long_term_memory", []) or []),
            procedures=list(data.get("procedures", []) or []),
            console=list(data.get("console", []) or []),
            auto_run_interval_sec=data.get("auto_run_interval_sec"),
        )

class AgentManager:
    def __init__(self, service: SecretaryService) -> None:
        self._service = service
        self._agents: Dict[str, RuntimeAgent] = {}
        self._lock = threading.Lock()
        self._scheduler_threads: Dict[str, threading.Thread] = {}
        self._trigger_threads: Dict[str, threading.Thread] = {}
        self._task_queue: List[Dict[str, Any]] = []
        self._task_thread: Optional[threading.Thread] = None
        self._task_paused: bool = False
        self._active_runs: Dict[str, bool] = {}
        self._action_cache: Dict[str, Any] = {}
        self._run_threads: Dict[str, threading.Thread] = {}
        home = os.path.expanduser("~")
        self._store_path = os.path.join(home, ".secretary_agents.json")

    @property
    def _svc(self) -> "SecretaryService":
        # Several methods below are shared between AgentManager and
        # SecretaryService via _SECRETARY_AGENTMANAGER_COMPAT_METHODS at the
        # bottom of this module, so they must resolve SecretaryService-only
        # state (LLM clients, privacy/routing settings, etc.) through this
        # indirection rather than a hardcoded self._service, since the same
        # function body also runs with self bound to a SecretaryService
        # instance (see SecretaryService._svc below).
        return self._service

    def list(self) -> List[RuntimeAgent]:
        with self._lock:
            return list(self._agents.values())

    def reorder(self, order_ids: List[str]) -> None:
        ordered = [str(x) for x in (order_ids or []) if str(x)]
        with self._lock:
            if not ordered:
                return
            current = dict(self._agents)
            next_agents: Dict[str, RuntimeAgent] = {}
            for aid in ordered:
                if aid in current:
                    next_agents[aid] = current[aid]
            for aid, agent in current.items():
                if aid not in next_agents:
                    next_agents[aid] = agent
            self._agents = next_agents

    def get(self, agent_id: str) -> Optional[RuntimeAgent]:
        with self._lock:
            return self._agents.get(str(agent_id))

    def save(self, agent: RuntimeAgent) -> None:
        with self._lock:
            self._agents[agent.id] = agent

    def delete(self, agent_id: str) -> bool:
        with self._lock:
            return self._agents.pop(str(agent_id), None) is not None

    def load(self) -> None:
        try:
            if not os.path.exists(self._store_path):
                return
            with open(self._store_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            agents = raw.get("agents", [])
            with self._lock:
                self._agents = {}
                for item in agents:
                    try:
                        a = RuntimeAgent.from_dict(item)
                        self._agents[a.id] = a
                    except Exception:
                        pass
        except Exception:
            pass

    def persist(self) -> None:
        try:
            with self._lock:
                data = {"agents": [a.to_dict() for a in self._agents.values()]}
            with open(self._store_path, "w", encoding="utf-8") as f:
                json.dump(data, f)
        except Exception:
            pass

    def run_agent(
        self,
        agent_id: str,
        prompt: str,
        origin: str = "manual",
        allowed_tools: Optional[List[str]] = None,
        approved_plan_actions: Optional[List[Dict[str, Any]]] = None,
        run_id: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        agent = self.get(agent_id)
        if agent is None:
            return {"success": False, "error": "Agent not found"}
            
        # 1. Thread-safe Memory: Create a local copy/snapshot for this execution
        with self._lock:
            agent_payload = agent.to_dict()
            agent.state = "running"
            if run_id:
                agent.activeRunId = str(run_id)

        use_goal = str(agent_payload.get("goal") or "").strip()
        manual_prompt = str(prompt or "").strip()
        effective_prompt = manual_prompt or use_goal
        
        # 2. Pre-execution Guardrails
        guardrails = self._get_pre_exec_guardrails(effective_prompt)
        
        # 3. Memory and Role Injection (with filtering/compression)
        enhanced_prompt = self._inject_memory_into_prompt(agent, effective_prompt)
        
        # Final prompt construction with guardrails
        full_prompt = enhanced_prompt
        if agent_payload.get("role") and agent_payload["role"] != "Generalist":
            full_prompt = f"Role: {agent_payload['role']}\n\n{full_prompt}"
        
        full_prompt = f"{full_prompt}\n\n### HARD CONSTRAINTS (GUARDRAILS):\n{guardrails}"
            
        if not full_prompt:
            return {"success": False, "error": "Prompt or saved goal is required.", "agent": agent_payload}
        
        if cancel_event is not None and cancel_event.is_set():
            return {"success": False, "error": "Canceled", "result": "Canceled", "agent": agent_payload}
            
        if isinstance(allowed_tools, list) and allowed_tools:
            cleaned = [str(t).strip() for t in allowed_tools if str(t).strip()]
            if cleaned:
                agent_payload["tools"] = cleaned
                agent_payload["tool_restriction_active"] = True
        else:
            agent_payload["tools"] = self._service._effective_agent_tools(agent_payload)
            
        if run_id:
            agent_payload["run_id"] = str(run_id)
        if cancel_event is not None:
            agent_payload["__cancel_event"] = cancel_event
            
        # Execute automation. A subtask produced by goal decomposition
        # (origin == "decomposition") must not be decomposed again: its own
        # description often reads as "complex" by is_complex_task, and this
        # call always appends fresh guardrails text that makes it look even
        # more complex — so without allow_decomposition=False here, each
        # subtask recursively re-decomposes into smaller, increasingly
        # incoherent subtasks with no depth limit instead of ever executing.
        result = self._service.run_automation_from_prompt(
            prompt=full_prompt,
            agent=agent_payload,
            approved_plan_actions=approved_plan_actions,
            allow_decomposition=(origin != "decomposition"),
        )
        
        # 4. Advanced Evaluation Metrics + Confidence
        # Pass manual_prompt or prompt to help evaluation compare against intended goal
        prev_run = agent.short_term_memory[-1] if agent.short_term_memory else None
        prev_result_text = prev_run.get("summary") if prev_run else None
        
        metrics = self._evaluate_result_quality(full_prompt, str(result.get("result") or ""), prev_result=prev_result_text)
        result.update(metrics)

        try:
            with self._lock:
                # RE-FETCH actual agent to merge results safely. Must read
                # self._agents directly, not via self.get() -- that method
                # acquires this same non-reentrant lock itself, which would
                # deadlock this thread against itself on every single
                # run_agent call (this was the real root cause behind the
                # apparent agent_run_pipeline hang/cascading lockup found
                # earlier: every completed run_agent call, sync or async,
                # permanently locked out all other AgentManager operations).
                actual_agent = self._agents.get(str(agent_id))
                if not actual_agent: return result
                
                # Merge logic: Append to console and memories safely
                actual_agent.console.append({
                    "timestamp": datetime.now().strftime("%H:%M:%S"),
                    "level": "SUCCESS" if result.get("success") else "ERROR",
                    "event_type": "AGENT_RUN_RESULT",
                    "message": str(result.get("result") or result.get("error") or ""),
                    "metadata": {
                        "source": result.get("source"),
                        "steps_count": len(result.get("steps") or []),
                        "goal": effective_prompt or None,
                        "origin": origin,
                        "run_id": str(run_id) if run_id else None,
                        "metrics": metrics
                    },
                })
                
                actual_agent.console.append({
                    "timestamp": datetime.now().strftime("%H:%M:%S"),
                    "level": "INFO",
                    "event_type": "PLAN_CREATED",
                    "message": f"steps={len(result.get('steps') or [])}",
                    "metadata": {"steps": result.get("steps") or []},
                })
                
                mem_entry = {
                    "goal": effective_prompt,
                    "summary": result.get("result"),
                    "success": bool(result.get("success")),
                    "metrics": metrics,
                    "time": datetime.now().isoformat(timespec="seconds"),
                }
                actual_agent.short_term_memory.append(mem_entry)
                if mem_entry["success"]:
                    actual_agent.long_term_memory.append(mem_entry)
                if result.get("learned_procedure"):
                    actual_agent.procedures.append(result["learned_procedure"])
                
                actual_agent.console = actual_agent.console[-500:]
                actual_agent.short_term_memory = actual_agent.short_term_memory[-200:]
                actual_agent.long_term_memory = actual_agent.long_term_memory[-200:]
                actual_agent.procedures = actual_agent.procedures[-50:]
                
                # Update Performance Metrics (Weighted Agents)
                actual_agent.total_runs += 1
                q_score = metrics.get("quality_score", 0.7)
                success_val = 1.0 if bool(result.get("success")) else 0.0
                # Incremental average: new_avg = old_avg + (new_val - old_avg) / n
                actual_agent.avg_quality_score += (q_score - actual_agent.avg_quality_score) / actual_agent.total_runs
                actual_agent.success_rate += (success_val - actual_agent.success_rate) / actual_agent.total_runs

                next_state = "idle" if result.get("success") else "error"
                if str(result.get("error") or "").strip().lower() == "canceled":
                    next_state = "idle"
                actual_agent.state = next_state
                result["agent"] = actual_agent.to_dict()
        except Exception:
            pass
            
        try:
            self._reflect_and_enqueue(agent, result)
        except Exception:
            pass
        try:
            self._apply_on_success_triggers(agent, result, origin=origin)
        except Exception:
            pass
        return result

    def _get_pre_exec_guardrails(self, prompt: str) -> str:
        """Determines context-aware hard constraints before execution."""
        constraints = [
            "- DO NOT use placeholders like [Insert info here] or {URL}.",
            "- Ensure the output is complete and doesn't end mid-sentence."
        ]
        
        lp = prompt.lower()
        
        # 1. Detect Task Type (Adaptive Guardrails)
        is_creative = any(w in lp for w in ["creative", "story", "poem", "fiction", "brainstorm"])
        is_technical = any(w in lp for w in ["code", "script", "technical", "documentation", "fact-check"])
        
        if is_technical:
            constraints.append("- Use precise technical terminology.")
            constraints.append("- Verify logic for edge cases and provide citations.")
            constraints.append("- Format code in blocks with comments.")
        elif is_creative:
            constraints.append("- Focus on vivid descriptions and emotional resonance.")
            constraints.append("- Avoid rigid formatting; prioritize narrative flow.")
        else:
            # Standard task guardrails
            if "report" in lp or "essay" in lp or "article" in lp:
                constraints.append("- Use professional markdown with clear headings.")
                constraints.append("- Include an Introduction, Body, and Conclusion.")
            if "research" in lp:
                constraints.append("- Cite at least 2 sources if possible.")
            
        return "\n".join(constraints)

    # Generic words that carry no real topical signal on their own; excluded
    # from the keyword-overlap relevance check in _inject_memory_into_prompt
    # so two goals don't look "related" just because they both say "with"
    # or "your" or "this" (this is what let an unrelated agent's writing-
    # related history get surfaced as "relevant past experience" for a
    # browser-navigation subtask).
    _MEMORY_RELEVANCE_STOPWORDS = frozenset({
        "this", "that", "with", "from", "your", "have", "will", "about",
        "into", "then", "them", "they", "their", "there", "when", "what",
        "which", "would", "could", "should", "please", "make", "using",
        "user", "task", "step", "goal", "action", "some", "such", "each",
        "more", "most", "than", "also", "just", "only", "very",
    })

    def _inject_memory_into_prompt(self, agent: RuntimeAgent, prompt: str) -> str:
        """Injects relevant, successful, and compressed past experiences into the prompt."""
        memory_context = []

        if agent.short_term_memory:
            # 1. Filter: Success threshold + Similarity
            keywords = [
                w.lower() for w in prompt.split()
                if len(w) > 3 and w.lower() not in self._MEMORY_RELEVANCE_STOPWORDS
            ]

            # 2. Compress: Extract "Past Insights" rather than full outputs
            relevant_insights = []
            for run in agent.short_term_memory[-20:]:
                run_goal = str(run.get("goal", "")).lower()
                metrics = run.get("metrics", {})

                # Only keep highly successful runs (Quality > 0.75)
                if metrics.get("quality_score", 0.0) > 0.75:
                    # Check for semantic relevance (keyword overlap). Require
                    # both an absolute minimum and a minimum share of the
                    # current goal's real keywords, so a long/generic goal
                    # can't false-positive off two coincidental word matches.
                    matches = [k for k in keywords if k in run_goal]
                    relevance_count = len(matches)
                    relevance_ratio = relevance_count / max(1, len(keywords))
                    if relevance_count >= 2 and relevance_ratio >= 0.3:
                        # Compress output into a brief insight
                        summary = str(run.get("summary", ""))
                        insight = summary[:150] + "..." if len(summary) > 150 else summary
                        relevant_insights.append(f"- Past Insight ({run['goal']}): {insight}")

            if relevant_insights:
                memory_context.append(
                    "### Possibly Relevant Past Experience (background only -- "
                    "IGNORE this section entirely if it does not describe the "
                    "exact same task as the Current Task Instructions below; "
                    "never substitute it for the current goal):\n"
                    + "\n".join(relevant_insights[:2])
                )

        # Inject learned procedures (already compressed)
        if agent.procedures:
            relevant_procs = []
            for proc in agent.procedures:
                if any(k in str(proc.get("name", "")).lower() for k in prompt.split()):
                    relevant_procs.append(f"- Procedure '{proc['name']}': {proc.get('description', '')}")
            
            if relevant_procs:
                memory_context.append("### Learned Procedures:\n" + "\n".join(relevant_procs[:2]))

        if memory_context:
            return "\n\n".join(memory_context) + "\n\n### Current Task Instructions:\n" + prompt
        return prompt

    def _evaluate_result_quality(self, prompt: str, result_text: str, prev_result: Optional[str] = None) -> Dict[str, float]:
        """Uses a hybrid approach (LLM + Rule-based) to evaluate result + multi-signal confidence."""
        if not result_text.strip():
            return {"quality_score": 0.0, "coherence": 0.0, "completeness": 0.0, "confidence_score": 0.0}
            
        # 1. Rule-based scoring
        rule_score = 1.0
        placeholders = ["[insert", "{placeholder", "TODO", "FIXME"]
        if any(p.lower() in result_text.lower() for p in placeholders):
            rule_score -= 0.3
        
        word_count = len(result_text.split())
        if word_count < 20 and len(prompt) > 50:
            rule_score -= 0.2
            
        if len(result_text) < len(prompt) * 1.1 and prompt.lower() in result_text.lower():
            rule_score -= 0.2
            
        rule_score = max(0.0, rule_score)

        # 2. Stability check (if this is a refinement)
        stability_score = 1.0
        if prev_result:
            # Check how much it changed from the previous attempt
            sim = _jaccard_similarity(_tokenise(result_text), _tokenise(prev_result))
            stability_score = sim # High similarity = high stability
            
        # 3. LLM-based scoring
        eval_prompt = (
            f"Task Prompt: {prompt}\n\n"
            f"Generated Result: {result_text}\n\n"
            "Evaluate the result (0.0 to 1.0) for:\n"
            "1. quality_score\n"
            "2. coherence\n"
            "3. completeness\n"
            "4. confidence_score (How certain are you this is correct?)\n\n"
            "Return ONLY JSON: "
            '{"quality_score": 0.8, "coherence": 0.9, "completeness": 0.8, "confidence_score": 0.85}'
        )
        
        llm_metrics = {"quality_score": 0.7, "coherence": 0.7, "completeness": 0.7, "confidence_score": 0.7}
        try:
            eval_response = ""
            # Ollama's client timeout is a per-read timeout, not a total
            # request cap, so a slow/rambling generation can stream tokens
            # indefinitely without ever tripping it. Every other
            # generate_response() call site in this codebase caps the
            # accumulated length; this one didn't, which let a single
            # post-subtask quality evaluation stall a whole automation run.
            for chunk in self._service.ollama.generate_response(eval_prompt):
                eval_response += chunk
                if len(eval_response) > 800:
                    break

            match = re.search(r"\{.*\}", eval_response, re.DOTALL)
            if match:
                llm_metrics = json.loads(match.group(0))
        except:
            pass
            
        # 4. Multi-signal Confidence Calculation
        # confidence = 0.4 * evaluation_score + 0.3 * stability_score + 0.3 * rule_score
        eval_score = llm_metrics.get("quality_score", 0.7)
        final_confidence = round(0.4 * eval_score + 0.3 * stability_score + 0.3 * rule_score, 2)

        # 5. Hybrid Final Metrics
        final_metrics = {
            "quality_score": round(0.6 * eval_score + 0.4 * rule_score, 2),
            "coherence": llm_metrics.get("coherence", 0.7),
            "completeness": llm_metrics.get("completeness", 0.7),
            "confidence_score": final_confidence,
            "stability_score": stability_score
        }
        
        return final_metrics

    def _synthesize_parallel_results(self, goal: str, results: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Intelligently merges multiple parallel results using source weighting."""
        if not results:
            return {"success": False, "error": "No results to merge"}
            
        valid_results = [r for r in results if r.get("success")]
        if not valid_results:
            return results[0]
            
        # 1. Compute Source Weighting
        # Trust agents with higher success rates and quality scores
        weighted_results = []
        for r in valid_results:
            agent_data = r.get("agent", {})
            success_rate = float(agent_data.get("success_rate", 1.0))
            avg_quality = float(agent_data.get("avg_quality_score", 1.0))
            weight = (0.5 * success_rate + 0.5 * avg_quality)
            weighted_results.append((r, weight))

        # 2. Extract agreement and conflicts using LLM
        results_text = "\n\n".join([f"Agent {i+1} (Weight: {w:.2f}):\n{r.get('result')}" for i, (r, w) in enumerate(weighted_results)])
        
        synth_prompt = (
            f"Goal: {goal}\n\n"
            f"The following agents provided results with their respective expertise weights:\n{results_text}\n\n"
            "Synthesize these into a single final output. "
            "IMPORTANT: Give more weight to agents with higher expertise weights. "
            "Detect overlaps, resolve contradictions, and provide the most comprehensive version.\n"
            "Return a JSON object with:\n"
            "- insights: [list of key shared points]\n"
            "- conflicts: [list of contradictions and resolution rationale]\n"
            "- final_output: (the synthesized final text)\n"
            "- confidence_score: (0.4 * agreement + 0.6 * weighted_evaluation)\n\n"
            "Return ONLY the JSON."
        )
        
        try:
            synth_response = ""
            for chunk in self._service.ollama.generate_response(synth_prompt):
                synth_response += chunk
                if len(synth_response) > 3000:
                    break

            match = re.search(r"\{.*\}", synth_response, re.DOTALL)
            if match:
                data = json.loads(match.group(0))
                return {
                    "success": True,
                    "result": data.get("final_output", ""),
                    "metrics": {
                        "insights": data.get("insights", []),
                        "conflicts": data.get("conflicts", []),
                        "confidence_score": data.get("confidence_score", 0.8)
                    }
                }
        except:
            pass
            
        return {
            "success": True,
            "result": "\n\n---\n\n".join([str(r.get("result", "")) for r in valid_results]),
            "metrics": {"confidence_score": 0.5, "note": "Fallback merge used"}
        }

    def _get_semantic_cache_hit(self, agent_id: str, goal: str, context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Checks cache using real embeddings for semantic similarity."""
        try:
            from app.embeddings import embed_text
            import numpy as np
            
            # 1. Exact match check (fast)
            current_key_base = f"{agent_id}_{goal}"
            exact_key = f"{current_key_base}_{json.dumps(context)}"
            if exact_key in self._action_cache:
                return self._action_cache[exact_key]
                
            # 2. Embedding-based Similarity
            # We only do this if Ollama is likely available (performance precaution)
            query_emb = np.array(embed_text(goal))
            
            for cached_key, result in self._action_cache.items():
                if not cached_key.startswith(f"{agent_id}_"):
                    continue
                    
                parts = cached_key.split("_", 2)
                if len(parts) < 2: continue
                cached_goal = parts[1]
                
                cached_emb = np.array(embed_text(cached_goal))
                
                # Cosine Similarity
                norm_a = np.linalg.norm(query_emb)
                norm_b = np.linalg.norm(cached_emb)
                if norm_a == 0 or norm_b == 0: continue
                
                similarity = np.dot(query_emb, cached_emb) / (norm_a * norm_b)
                
                if similarity > 0.95:
                    print(f"Semantic Cache Hit (Similarity: {similarity:.4f})")
                    return result
        except:
            # Fallback to keyword heuristic if embeddings fail
            return self._get_fuzzy_cache_fallback(agent_id, goal, context)
                
        return None

    def _get_fuzzy_cache_fallback(self, agent_id: str, goal: str, context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Keyword-based fallback for semantic cache."""
        for cached_key, result in self._action_cache.items():
            if not cached_key.startswith(f"{agent_id}_"):
                continue
            try:
                parts = cached_key.split("_", 2)
                if len(parts) < 2: continue
                cached_goal = parts[1]
                
                words1 = set(goal.lower().split())
                words2 = set(cached_goal.lower().split())
                if not words1 or not words2: continue
                sim = len(words1 & words2) / max(len(words1), len(words2))
                if sim > 0.95:
                    return result
            except:
                continue
        return None

    def next_event_seq(self, run_id: str) -> Optional[int]:
        rid = str(run_id or "").strip()
        if not rid:
            return None
        with self._lock:
            item = self._active_runs.get(rid)
            if not item:
                return None
            try:
                current = int(item.get("event_seq") or 0)
            except Exception:
                current = 0
            current += 1
            item["event_seq"] = current
            return current

    def start_agent_run(
        self,
        agent_id: str,
        prompt: str,
        origin: str = "manual",
        allowed_tools: Optional[List[str]] = None,
        approved_plan_actions: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        agent = self.get(agent_id)
        if agent is None:
            return {"success": False, "error": "Agent not found"}
        run_id = uuid.uuid4().hex
        cancel_event = threading.Event()
        use_goal = str(agent.goal or "").strip()
        manual_prompt = str(prompt or "").strip()
        effective_prompt = manual_prompt or use_goal
        if not effective_prompt:
            return {"success": False, "error": "Prompt or saved goal is required.", "agent": agent.to_dict()}

        def worker() -> None:
            try:
                seq = self.next_event_seq(run_id)
                self._service._emit(
                    "agent_run_started",
                    {
                        "run_id": run_id,
                        "agent_id": agent_id,
                        "goal": effective_prompt,
                        "origin": origin,
                        "event_seq": seq,
                        "event_type": "agent_run_started",
                    },
                )
            except Exception:
                pass
            try:
                result = self.run_agent(
                    agent_id,
                    effective_prompt,
                    origin=origin,
                    allowed_tools=allowed_tools,
                    approved_plan_actions=approved_plan_actions,
                    run_id=run_id,
                    cancel_event=cancel_event,
                )
                canceled = bool(cancel_event.is_set()) or str(result.get("error") or "").strip().lower() == "canceled"
                try:
                    seq = self.next_event_seq(run_id)
                    self._service._emit(
                        "agent_run_canceled" if canceled else "agent_run_done",
                        {
                            "run_id": run_id,
                            "agent_id": agent_id,
                            "success": bool(result.get("success")) and (not canceled),
                            "result": result.get("result"),
                            "error": result.get("error"),
                            "source": result.get("source"),
                            "steps_count": len(result.get("steps") or []),
                            "agent": result.get("agent"),
                            "event_seq": seq,
                            "event_type": "agent_run_canceled" if canceled else "agent_run_done",
                        },
                    )
                except Exception:
                    pass
            finally:
                with self._lock:
                    self._active_runs.pop(run_id, None)
                    self._run_threads.pop(run_id, None)

        with self._lock:
            self._active_runs[run_id] = {"agent_id": agent_id, "cancel_event": cancel_event, "origin": origin, "event_seq": 0}
            try:
                agent.state = "running"
            except Exception:
                pass
        th = threading.Thread(target=worker, daemon=True)
        th.start()
        with self._lock:
            self._run_threads[run_id] = th
        return {"success": True, "run_id": run_id, "agent": agent.to_dict()}

    def cancel_run(self, run_id: str) -> Dict[str, Any]:
        rid = str(run_id or "").strip()
        if not rid:
            return {"success": False, "error": "run_id is required"}
        with self._lock:
            item = self._active_runs.get(rid)
        if not item:
            return {"success": False, "error": "Run not found"}
        cancel_event = item.get("cancel_event")
        if isinstance(cancel_event, threading.Event):
            cancel_event.set()
        try:
            seq = self.next_event_seq(rid)
            self._service._emit(
                "agent_run_cancel_requested",
                {
                    "run_id": rid,
                    "agent_id": item.get("agent_id"),
                    "event_seq": seq,
                    "event_type": "agent_run_cancel_requested",
                },
            )
        except Exception:
            pass
        return {"success": True, "run_id": rid}

    def start_schedulers(self) -> None:
        with self._lock:
            agents = list(self._agents.values())
        for a in agents:
            try:
                interval = a.auto_run_interval_sec
                prompt = str((a.builder_state or {}).get("prompt", "")).strip()
                if interval and interval > 0 and prompt:
                    if a.id in self._scheduler_threads and self._scheduler_threads[a.id].is_alive():
                        continue
                    th = threading.Thread(target=self._scheduler_worker, args=(a.id, interval, prompt), daemon=True)
                    th.start()
                    self._scheduler_threads[a.id] = th
            except Exception:
                pass
        self._start_triggers()
        self._start_task_worker()

    def _scheduler_worker(self, agent_id: str, interval: int, prompt: str) -> None:
        while True:
            try:
                a = self.get(agent_id)
                g = str(a.goal or "").strip() if a else ""
                self._run_agent_autonomous(agent_id, g or prompt, origin="interval")
            except Exception:
                pass
            time.sleep(max(1, int(interval)))

    def _run_agent_autonomous(self, agent_id: str, prompt: str, origin: str = "autonomous") -> Dict[str, Any]:
        agent = self.get(agent_id)
        if agent is None:
            return {"success": False, "error": "Agent not found"}
        review_required = bool((agent.policies or {}).get("require_plan_review"))
        if review_required:
            if self._would_be_dangerous(prompt, tools=agent.tools):
                with self._lock:
                    agent.console.append({
                        "timestamp": datetime.now().strftime("%H:%M:%S"),
                        "level": "ERROR",
                        "event_type": "PLAN_REVIEW_BLOCKED",
                        "message": "Autonomous execution blocked due to safety review.",
                        "metadata": {"prompt": prompt},
                    })
                    agent.state = "error"
                return {"success": False, "error": "Blocked by autonomous safety review"}
        return self.run_agent(agent_id, prompt, origin=origin)

    def _would_be_dangerous(self, prompt: str, tools: List[str]) -> bool:
        p = (prompt or "").lower()
        # Broad natural-language intent words (this checks a user-facing prompt,
        # not a literal command, so it deliberately stays broader/fuzzier than
        # is_dangerous_text's literal command-pattern matching below).
        broad_hit = any(term in p for term in ["delete", "remove", "format"])
        # Also catch literal dangerous command patterns if they appear verbatim
        # in the prompt, using the same shared list as the command-execution
        # hazard checks (dispatcher._hazard_check, SmartFallbackEngine).
        literal_hit = is_dangerous_text(prompt)
        if broad_hit or literal_hit:
            if "desktop" in tools or "file_system" in tools:
                return True
        return False

    def _start_triggers(self) -> None:
        with self._lock:
            agents = list(self._agents.values())
        for a in agents:
            for trig in list(a.triggers or []):
                try:
                    if isinstance(trig, dict) and trig.get("type") == "file_created":
                        path = str(trig.get("path", "")).strip()
                        if not path or not os.path.isdir(path):
                            continue
                        key = f"file_created:{a.id}:{path}"
                        if key in self._trigger_threads and self._trigger_threads[key].is_alive():
                            continue
                        th = threading.Thread(target=self._file_created_worker, args=(a.id, path), daemon=True)
                        th.start()
                        self._trigger_threads[key] = th
                    if isinstance(trig, dict) and trig.get("type") == "cron":
                        schedule = str(trig.get("schedule", "")).strip()
                        if not schedule:
                            continue
                        prompt = str(trig.get("prompt", "")).strip()
                        require_last_success = bool(trig.get("require_last_success"))
                        trig_id = str(trig.get("id", "")).strip()
                        key = f"cron:{a.id}:{trig_id or schedule}"
                        if key in self._trigger_threads and self._trigger_threads[key].is_alive():
                            continue
                        th = threading.Thread(
                            target=self._cron_worker,
                            args=(a.id, schedule, prompt, require_last_success),
                            daemon=True,
                        )
                        th.start()
                        self._trigger_threads[key] = th
                except Exception:
                    pass

    def _file_created_worker(self, agent_id: str, path: str) -> None:
        seen: set[str] = set()
        try:
            seen = set(os.listdir(path))
        except Exception:
            seen = set()
        while True:
            try:
                current = set(os.listdir(path))
                new_files = [f for f in current if f not in seen]
                if new_files:
                    prompt = f"New files detected in {path}: {', '.join(new_files)}. Organize or process as per goal."
                    self._run_agent_autonomous(agent_id, prompt, origin="file_created")
                seen = current
            except Exception:
                pass
            time.sleep(3)

    def enqueue_task(self, agent_id: str, prompt: str, priority: int = 5, max_retries: int = 1, origin: str = "task", run_at: Optional[float] = None, repeat_interval_sec: Optional[int] = None) -> None:
        now_ts = time.time()
        due_ts = float(run_at) if run_at is not None else now_ts
        item = {
            "agent_id": str(agent_id),
            "prompt": str(prompt),
            "priority": int(priority),
            "retries": 0,
            "max_retries": int(max_retries),
            "time": now_ts,
            "run_at": float(due_ts),
            "repeat_interval_sec": int(repeat_interval_sec) if repeat_interval_sec is not None else None,
            "origin": str(origin or "task"),
        }
        with self._lock:
            self._task_queue.append(item)
            self._task_queue.sort(key=lambda x: (-int(x["priority"]), float(x.get("run_at") or x.get("time") or 0.0)))

    def _start_task_worker(self) -> None:
        if self._task_thread and self._task_thread.is_alive():
            return
        th = threading.Thread(target=self._task_worker, daemon=True)
        th.start()
        self._task_thread = th

    def _task_worker(self) -> None:
        while True:
            try:
                if self._task_paused:
                    time.sleep(0.5)
                    continue
                task = None
                with self._lock:
                    if self._task_queue:
                        top = self._task_queue[0]
                        due = float(top.get("run_at") or top.get("time") or 0.0)
                        if due <= time.time():
                            task = self._task_queue.pop(0)
                if not task:
                    time.sleep(0.2)
                    continue
                result = self._run_agent_autonomous(task["agent_id"], task["prompt"], origin=str(task.get("origin") or "task"))
                if not result.get("success") and task["retries"] < task["max_retries"]:
                    task["retries"] += 1
                    task["priority"] = max(1, int(task["priority"]) - 1)
                    task["time"] = time.time()
                    task["run_at"] = float(task.get("run_at") or task["time"])
                    with self._lock:
                        self._task_queue.append(task)
                        self._task_queue.sort(key=lambda x: (-int(x["priority"]), float(x.get("run_at") or x.get("time") or 0.0)))
                else:
                    if task.get("repeat_interval_sec"):
                        interval = max(1, int(task["repeat_interval_sec"]))
                        task["time"] = time.time()
                        task["run_at"] = float(task["time"] + interval)
                        with self._lock:
                            self._task_queue.append(task)
                            self._task_queue.sort(key=lambda x: (-int(x["priority"]), float(x.get("run_at") or x.get("time") or 0.0)))
                        continue
                    a = self.get(task["agent_id"])
                    if a:
                        with self._lock:
                            a.console.append({
                                "timestamp": datetime.now().strftime("%H:%M:%S"),
                                "level": "INFO",
                                "event_type": "TASK_COMPLETED",
                                "message": str(result.get("result") or result.get("error") or ""),
                                "metadata": {"success": bool(result.get("success"))},
                            })
                            a.console = a.console[-500:]
            except Exception:
                time.sleep(0.5)

    def list_tasks(self) -> List[Dict[str, Any]]:
        with self._lock:
            items = []
            for idx, t in enumerate(self._task_queue):
                try:
                    items.append({
                        "index": idx,
                        "agent_id": t.get("agent_id"),
                        "prompt": t.get("prompt"),
                        "priority": int(t.get("priority", 5)),
                        "retries": int(t.get("retries", 0)),
                        "max_retries": int(t.get("max_retries", 1)),
                        "run_at": float(t.get("run_at") or t.get("time") or 0.0),
                        "repeat_interval_sec": int(t["repeat_interval_sec"]) if t.get("repeat_interval_sec") is not None else None,
                        "origin": str(t.get("origin") or "task"),
                    })
                except Exception:
                    pass
            return items

    def task_paused(self) -> bool:
        return bool(self._task_paused)

    def set_task_paused(self, paused: bool) -> None:
        self._task_paused = bool(paused)

    def cancel_task(self, index: int) -> bool:
        with self._lock:
            if 0 <= index < len(self._task_queue):
                self._task_queue.pop(index)
                return True
        return False

    def update_task_priority(self, index: int, priority: int) -> bool:
        with self._lock:
            if 0 <= index < len(self._task_queue):
                try:
                    self._task_queue[index]["priority"] = int(priority)
                    self._task_queue.sort(key=lambda x: (-int(x["priority"]), float(x["time"])))
                    return True
                except Exception:
                    return False
        return False

    def retry_task(self, index: int) -> bool:
        with self._lock:
            if 0 <= index < len(self._task_queue):
                t = dict(self._task_queue[index])
                try:
                    t["retries"] = 0
                    t["time"] = time.time()
                    self._task_queue.append(t)
                    self._task_queue.sort(key=lambda x: (-int(x["priority"]), float(x["time"])))
                    return True
                except Exception:
                    return False
        return False

    def _apply_on_success_triggers(self, agent: RuntimeAgent, result: Dict[str, Any], origin: str) -> None:
        if origin == "on_success":
            return
        if not bool(result.get("success")):
            return
        triggers = list(agent.triggers or [])
        for trig in triggers:
            if not isinstance(trig, dict) or trig.get("type") != "on_success":
                continue
            prompt = str(trig.get("prompt", "")).strip()
            if not prompt:
                continue
            cooldown_sec = int(trig.get("cooldown_sec") or 60)
            trig_id = str(trig.get("id", "")).strip() or "on_success"
            now = time.time()
            try:
                with self._lock:
                    state = dict(agent.builder_state or {})
                    trig_state = dict(state.get("trigger_state") or {})
                    key = f"on_success:{trig_id}"
                    last = float(trig_state.get(key) or 0.0)
                    if cooldown_sec > 0 and (now - last) < float(cooldown_sec):
                        continue
                    trig_state[key] = now
                    state["trigger_state"] = trig_state
                    agent.builder_state = state
            except Exception:
                pass
            self.enqueue_task(agent.id, prompt, priority=5, max_retries=0, origin="on_success")

    @staticmethod
    def _parse_cron_field(field: str, min_val: int, max_val: int) -> Optional[set[int]]:
        text = str(field or "").strip()
        if not text:
            return None
        out: set[int] = set()
        parts = [p.strip() for p in text.split(",") if p.strip()]
        for part in parts:
            step = None
            base = part
            if "/" in part:
                base, step_txt = part.split("/", 1)
                base = base.strip()
                step_txt = step_txt.strip()
                try:
                    step = int(step_txt)
                except Exception:
                    return None
                if step <= 0:
                    return None
            if base == "*" or base == "":
                start = min_val
                end = max_val
            elif "-" in base:
                a_txt, b_txt = base.split("-", 1)
                try:
                    start = int(a_txt.strip())
                    end = int(b_txt.strip())
                except Exception:
                    return None
            else:
                try:
                    start = int(base)
                except Exception:
                    return None
                end = start if step is None else max_val
            if start < min_val or end > max_val or start > end:
                return None
            inc = step or 1
            for v in range(start, end + 1, inc):
                if min_val <= v <= max_val:
                    out.add(v)
        return out

    @classmethod
    def _parse_cron(cls, schedule: str) -> Optional[Dict[str, Any]]:
        parts = [p for p in str(schedule or "").strip().split() if p]
        if len(parts) != 5:
            return None
        mins = cls._parse_cron_field(parts[0], 0, 59)
        hrs = cls._parse_cron_field(parts[1], 0, 23)
        dom = cls._parse_cron_field(parts[2], 1, 31)
        mon = cls._parse_cron_field(parts[3], 1, 12)
        dow = cls._parse_cron_field(parts[4], 0, 6)
        if mins is None or hrs is None or dom is None or mon is None or dow is None:
            return None
        return {
            "mins": mins,
            "hrs": hrs,
            "dom": dom,
            "mon": mon,
            "dow": dow,
            "dom_any": parts[2] == "*",
            "dow_any": parts[4] == "*",
        }

    def _cron_worker(self, agent_id: str, schedule: str, prompt: str, require_last_success: bool) -> None:
        parsed = self._parse_cron(schedule)
        last_key = ""
        while True:
            try:
                if parsed is None:
                    time.sleep(30)
                    parsed = self._parse_cron(schedule)
                    continue
                now = datetime.now()
                key = now.strftime("%Y%m%d%H%M")
                if key == last_key:
                    time.sleep(1)
                    continue
                minute_ok = now.minute in parsed["mins"]
                hour_ok = now.hour in parsed["hrs"]
                mon_ok = now.month in parsed["mon"]
                dom_ok = now.day in parsed["dom"]
                dow_ok = ((now.weekday() + 1) % 7) in parsed["dow"]
                day_ok = True
                if not parsed["dom_any"] and not parsed["dow_any"]:
                    day_ok = dom_ok or dow_ok
                elif not parsed["dom_any"]:
                    day_ok = dom_ok
                elif not parsed["dow_any"]:
                    day_ok = dow_ok
                if minute_ok and hour_ok and mon_ok and day_ok:
                    last_key = key
                    a = self.get(agent_id)
                    if a:
                        if require_last_success:
                            try:
                                last = None
                                if isinstance(a.short_term_memory, list) and a.short_term_memory:
                                    last = a.short_term_memory[-1]
                                if not (isinstance(last, dict) and bool(last.get("success"))):
                                    time.sleep(1)
                                    continue
                            except Exception:
                                time.sleep(1)
                                continue
                        st_prompt = str((a.builder_state or {}).get("prompt", "")).strip()
                        g = str(a.goal or "").strip()
                        use_prompt = prompt or g or st_prompt
                        if use_prompt:
                            self._run_agent_autonomous(agent_id, use_prompt, origin="cron")
            except Exception:
                pass
            time.sleep(1)

    def _reflect_and_enqueue(self, agent: RuntimeAgent, result: Dict[str, Any]) -> None:
        try:
            success = bool(result.get("success"))
            steps = result.get("steps") or []
            used_browser = any((s.get("action") or "").startswith("browser.") or (s.get("action") == "open_url") for s in steps)
            used_skill = any((s.get("action") or "").startswith("skill.") for s in steps)
            used_desktop = any(
                not (s.get("action") or "").startswith("browser.")
                and not (s.get("action") or "").startswith("skill.")
                and s.get("action") not in ("open_url", "done")
                for s in steps
            )
            hint = ""
            if not success:
                if "browser" in (agent.tools or []) and used_desktop:
                    hint = "If desktop actions failed, try browser actions."
                elif "desktop" in (agent.tools or []) and used_browser:
                    hint = "If browser actions failed, switch to desktop actions."
            if hint:
                p = f"{agent.goal or ''}. {hint}"
                self.enqueue_task(agent.id, p, priority=6, max_retries=1)
            # Agent reflection: store brief analysis in memory
            failures = [s for s in steps if not bool(s.get("success"))]
            successes = [s for s in steps if bool(s.get("success"))]
            improvement = ""
            if not success and used_browser:
                improvement = "Consider switching to Chrome driver or using browser skill actions."
            elif not success and used_skill:
                improvement = "Skill workflow failed; inspect generated sources, summaries, or output paths."
            elif not success and used_desktop:
                improvement = "Prefer browser-driven actions or skill.research when navigating web content."
            elif success and used_browser:
                improvement = "Web-first approach worked; capture selectors or sources for reuse."
            elif success and used_skill:
                improvement = "Skill workflow succeeded; capture reusable research/report patterns."
            elif success and used_desktop:
                improvement = "Desktop flow succeeded; record key shortcuts and app states."
            reflection_text = (
                f"Reflection:\n"
                f"- failed: {len(failures)}\n"
                f"- succeeded: {len(successes)}\n"
                f"- improvement: {improvement or 'None'}"
            )
            with self._lock:
                agent.long_term_memory.append({
                    "goal": agent.goal or "",
                    "reflection": reflection_text,
                    "time": datetime.now().isoformat(timespec="seconds"),
                })
                agent.console.append({
                    "timestamp": datetime.now().strftime("%H:%M:%S"),
                    "level": "INFO",
                    "event_type": "REFLECTION_NOTE",
                    "message": improvement or "No improvement recorded",
                    "metadata": {"failed": len(failures), "succeeded": len(successes)},
                })
                agent.console = agent.console[-500:]
                agent.long_term_memory = agent.long_term_memory[-200:]
            with self._lock:
                agent.console.append({
                    "timestamp": datetime.now().strftime("%H:%M:%S"),
                    "level": "INFO",
                    "event_type": "REFLECTION",
                    "message": "Recorded outcome and scheduled improvement if needed.",
                    "metadata": {"success": success, "steps_count": len(steps)},
                })
                agent.console = agent.console[-500:]
        except Exception:
            pass

    def generate_workflow_from_goal(self, goal: str) -> Dict[str, Any]:
        if not goal:
            return {"success": False, "error": "Goal is required."}

        system_context = self._smart_builder_system_context()
        try:
            # 1. Self-Improvement Analysis: Check if we have a similar goal in history
            optimization_data = self._analyze_past_performance(goal)
            if optimization_data:
                system_context += f"\n\nOptimization Insight from Past Runs: {optimization_data}"
                
            # Use the best available LLM for planning
            llm = self._pick_assistant_llm(goal, system_context=system_context)
            prompt_text = goal
            llm_system_context = system_context
            if llm is self._svc.cloud_llm:
                cloud_payload = self._prepare_cloud_payload(goal, system_context, None)
                if cloud_payload:
                    prompt_text = str(cloud_payload.get("prompt") or "").strip() or goal
                    llm_system_context = cloud_payload.get("system_context")
                else:
                    llm = self._svc.local_llm
            response_text = llm.generate_text(prompt=prompt_text, system_context=llm_system_context)
            
            # Use existing parser to find JSON in response
            commands, _ = self._parse_automation_sequence_json(response_text)
            
            # ... (rest of the implementation)
            if not commands:
                try:
                    parsed = json.loads(response_text)
                    if isinstance(parsed, dict) and "sequence" in parsed:
                        commands = parsed["sequence"]
                except:
                    pass

            if not commands:
                return {"success": False, "error": "Could not generate a valid workflow sequence."}

            return {"success": True, "sequence": commands, "optimization": optimization_data}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def _analyze_past_performance(self, goal: str) -> Optional[str]:
        """Analyzes past runs to find patterns of failure or success for similar goals."""
        insights = []
        agents = self.list()
        for a in agents:
            # Check short-term memory for low-quality scores on similar goals
            failures = [m for m in a.short_term_memory if m.get("metrics", {}).get("quality_score", 1.0) < 0.5]
            if failures:
                insights.append(f"Agent '{a.name}' struggled with similar goals. Consider adding a 'Critic' step after it.")
        
        return " | ".join(insights) if insights else None

    def _smart_builder_system_context(self) -> str:
        agents = [a.to_dict() for a in self.list()]
        agent_info = "\n".join([f"- ID: {a['id']}, Name: {a['name']}, Goal: {a['goal']}" for a in agents])
        return (
            "You are a workflow architect for an AI agent system.\n"
            "Your task is to decompose a high-level goal into a sequence of specialized agents.\n"
            "Available agents:\n"
            f"{agent_info}\n\n"
            "CRITICAL: Design workflows as robust 'collaboration loops' where appropriate.\n"
            "For writing or complex research tasks, use a loop: [Writer/Researcher] -> [Critic] -> [Refiner].\n"
            "The system can automatically skip 'Critic' or 'Refiner' steps if the initial quality is high enough.\n\n"
            "Return a JSON object with a 'sequence' key containing an array of steps.\n"
            "Each step must be an object with:\n"
            "- agent_id: The ID of the agent to use.\n"
            "- goal: A specific, clear goal for this agent in this step.\n"
            "- role: The role (Researcher, Writer, Critic, Refiner, Executor).\n"
            "- is_conditional: (Boolean) If true, this step only runs if previous step quality < 0.8.\n"
            "- parallel_group: (Optional String) Steps with the same group name will run in parallel.\n\n"
            "Example output:\n"
            "{\n"
            "  \"sequence\": [\n"
            "    {\"agent_id\": \"WritingAgent\", \"goal\": \"Research Topic A\", \"role\": \"Researcher\", \"parallel_group\": \"research\"},\n"
            "    {\"agent_id\": \"WritingAgent\", \"goal\": \"Research Topic B\", \"role\": \"Researcher\", \"parallel_group\": \"research\"},\n"
            "    {\"agent_id\": \"WritingAgent\", \"goal\": \"Merge findings\", \"role\": \"Writer\"}\n"
            "  ]\n"
            "}\n"
            "Return ONLY the JSON object."
        )

    def run_graph_workflow_intelligent(self, coordinator_id: str, graph_data: Dict[str, Any], goal: str) -> Dict[str, Any]:
        """
        Executes a workflow graph with smart conditions (regex, confidence, LLM evaluation).
        """
        nodes = graph_data.get("nodes", [])
        edges = graph_data.get("edges", [])
        
        # Find start nodes (triggers)
        current_node = next((n for n in nodes if n.get("kind") == "trigger"), None)
        if not current_node:
            return {"success": False, "error": "No trigger node found in graph."}
            
        last_result = ""
        execution_count = 0
        visited = set()
        
        while current_node and execution_count < 50:
            node_id = current_node.get("id")
            if node_id in visited and current_node.get("kind") != "condition":
                # Basic loop prevention, though conditions can loop intentionally
                break
            visited.add(node_id)
            
            kind = current_node.get("kind")
            if kind == "agent":
                agent_id = current_node.get("data", {}).get("agent_id")
                agent_goal = current_node.get("data", {}).get("goal") or goal
                
                # Use structured context if available
                step_prompt = f"Graph Step. Goal: {agent_goal}. Previous Output: {last_result}"
                res = self.run_agent(agent_id, step_prompt)
                last_result = str(res.get("result") or res.get("error") or "")
                execution_count += 1
                
            elif kind == "action":
                # Final action node
                return {"success": True, "result": last_result, "executed_count": execution_count}
                
            # Find next node based on edges and smart conditions
            out_edges = [e for e in edges if e.get("from") == node_id]
            next_node_id = None
            
            for edge in out_edges:
                cond = edge.get("condition", "always").lower()
                val = str(edge.get("value", "")).lower()
                
                if cond == "always":
                    next_node_id = edge.get("to")
                    break
                elif cond == "contains" and val in last_result.lower():
                    next_node_id = edge.get("to")
                    break
                elif cond == "not_contains" and val not in last_result.lower():
                    next_node_id = edge.get("to")
                    break
                elif cond == "regex":
                    try:
                        if re.search(edge.get("value", ""), last_result, re.IGNORECASE):
                            next_node_id = edge.get("to")
                            break
                    except:
                        pass
                elif cond == "llm_eval":
                    # Smart LLM-based evaluation of the result
                    eval_prompt = f"Evaluate if the following text satisfies this condition: '{val}'\nText: {last_result}\nRespond with ONLY 'YES' or 'NO'."
                    eval_res = self._svc.ollama.generate_response(eval_prompt)
                    if "YES" in eval_res.upper():
                        next_node_id = edge.get("to")
                        break
            
            if next_node_id:
                current_node = next((n for n in nodes if n.get("id") == next_node_id), None)
            else:
                break
                
        return {"success": True, "result": last_result, "executed_count": execution_count}

    def run_pipeline(
        self,
        coordinator_id: str,
        agent_ids: List[str],
        goal: str,
        steps_config: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        # Runs the (potentially multi-minute, multi-step) pipeline on a
        # background thread and returns a run_id immediately, mirroring
        # start_agent_run's async pattern above. A pipeline step calls
        # run_agent synchronously per step, so without this wrapper the
        # bridge request thread blocks for the full pipeline duration with
        # no run_id to poll or cancel in the meantime.
        run_id = uuid.uuid4().hex
        cancel_event = threading.Event()

        def worker() -> None:
            try:
                seq = self.next_event_seq(run_id)
                self._svc._emit(
                    "agent_pipeline_started",
                    {
                        "run_id": run_id,
                        "coordinator_id": coordinator_id,
                        "agent_ids": list(agent_ids or []),
                        "goal": goal,
                        "event_seq": seq,
                        "event_type": "agent_pipeline_started",
                    },
                )
            except Exception:
                pass
            try:
                result = self._run_pipeline_sync(coordinator_id, agent_ids, goal, steps_config=steps_config)
                canceled = bool(cancel_event.is_set())
                try:
                    seq = self.next_event_seq(run_id)
                    self._svc._emit(
                        "agent_pipeline_canceled" if canceled else "agent_pipeline_done",
                        {
                            "run_id": run_id,
                            "coordinator_id": coordinator_id,
                            "success": bool(result.get("success")) and (not canceled),
                            "result": result.get("result"),
                            "context": result.get("context"),
                            "event_seq": seq,
                            "event_type": "agent_pipeline_canceled" if canceled else "agent_pipeline_done",
                        },
                    )
                except Exception:
                    pass
            except Exception as exc:
                try:
                    seq = self.next_event_seq(run_id)
                    self._svc._emit(
                        "agent_pipeline_done",
                        {
                            "run_id": run_id,
                            "coordinator_id": coordinator_id,
                            "success": False,
                            "error": str(exc),
                            "event_seq": seq,
                            "event_type": "agent_pipeline_done",
                        },
                    )
                except Exception:
                    pass
            finally:
                with self._lock:
                    self._active_runs.pop(run_id, None)
                    self._run_threads.pop(run_id, None)

        with self._lock:
            self._active_runs[run_id] = {
                "agent_id": coordinator_id,
                "cancel_event": cancel_event,
                "origin": "pipeline",
                "event_seq": 0,
            }
        th = threading.Thread(target=worker, daemon=True)
        th.start()
        with self._lock:
            self._run_threads[run_id] = th
        return {"success": True, "run_id": run_id}

    def _run_pipeline_sync(self, coordinator_id: str, agent_ids: List[str], goal: str, steps_config: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        pipeline_context = {
            "overall_goal": goal,
            "steps": [],
            "accumulated_results": []
        }
        pipeline_success = True
        
        if not steps_config:
            steps_config = [{"agent_id": aid, "goal": goal} for aid in agent_ids]

        import concurrent.futures
        idx = 0
        while idx < len(steps_config):
            # 1. Group parallel steps
            current_group = []
            group_name = steps_config[idx].get("parallel_group")
            
            if group_name:
                while idx < len(steps_config) and steps_config[idx].get("parallel_group") == group_name:
                    current_group.append(steps_config[idx])
                    idx += 1
            else:
                current_group.append(steps_config[idx])
                idx += 1

            # 2. Execute the group (Parallel or Single)
            def execute_step(step_data):
                aid = step_data.get("agent_id")
                step_goal = step_data.get("goal") or goal
                
                # Planned Conditional Skipping
                if step_data.get("is_conditional") and pipeline_context["steps"]:
                    prev_metrics = pipeline_context["steps"][-1].get("metrics", {})
                    # Skip if quality is high OR confidence is high
                    if prev_metrics.get("quality_score", 1.0) >= 0.8 or prev_metrics.get("confidence_score", 1.0) >= 0.9:
                        return {"skipped": True, "agent_id": aid}

                # Dynamic Role Injection
                current_agent = self.get(aid)
                if current_agent and step_data.get("role"):
                    current_agent.role = step_data["role"]

                # Build context
                step_context = {
                    "step_index": steps_config.index(step_data) + 1,
                    "pipeline_goal": goal,
                    "previous_steps": pipeline_context["steps"][-1:] 
                }
                
                # 3. Semantic Cache check
                cached_result = self._get_semantic_cache_hit(aid, step_goal, step_context)
                if cached_result:
                    if isinstance(cached_result, dict):
                        cached_result.setdefault("agent_id", aid)
                    return cached_result
                
                context_json = json.dumps(step_context, indent=2)
                step_prompt = f"System Instruction: Pipeline step execution.\nGoal: {step_goal}\nStep Context: {context_json}\n\nPlease proceed."
                result = self.run_agent(aid, step_prompt)
                if isinstance(result, dict):
                    result.setdefault("agent_id", aid)
                
                # Update cache
                cache_key = f"{aid}_{step_goal}_{json.dumps(step_context)}"
                self._action_cache[cache_key] = result
                return result

            if len(current_group) > 1:
                # Parallel execution
                with concurrent.futures.ThreadPoolExecutor(max_workers=len(current_group)) as executor:
                    futures = [executor.submit(execute_step, s) for s in current_group]
                    group_results = [f.result() for f in concurrent.futures.as_completed(futures)]
                
                # 4. Structured Merge for parallel group
                merged_result = self._synthesize_parallel_results(goal, group_results)
                results_to_process = [merged_result]
            else:
                # Single execution
                results_to_process = [execute_step(current_group[0])]

            # 5. Process results + Uncertainty Awareness
            for result in results_to_process:
                if result.get("skipped"):
                    continue
                    
                metrics = result.get("metrics", {})
                
                # Uncertainty Awareness: Trigger deeper refinement if confidence is low
                # Convergence Logic: Max attempts and improvement delta
                refinement_count = 0
                max_refinements = 2
                last_score = metrics.get("quality_score", 0.0)
                
                while metrics.get("confidence_score", 1.0) < 0.6 and refinement_count < max_refinements:
                    print(f"Low confidence ({metrics.get('confidence_score')}) detected. Refinement attempt {refinement_count+1}...")
                    refine_prompt = f"The following result has low confidence. Please refine, verify, and improve: {result.get('result')}"

                    refine_agent_id = str(
                        result.get("agent_id")
                        or (result.get("agent", {}) or {}).get("id")
                        or coordinator_id
                    ).strip()
                    if not refine_agent_id:
                        break
                    result = self.run_agent(refine_agent_id, refine_prompt)
                    if isinstance(result, dict):
                        result.setdefault("agent_id", refine_agent_id)
                    result["is_refinement"] = True
                    metrics = result.get("metrics", {})
                    
                    new_score = metrics.get("quality_score", 0.0)
                    if (new_score - last_score) < 0.05:
                        print(f"Refinement converged (delta < 0.05). Stopping.")
                        break
                    
                    last_score = new_score
                    refinement_count += 1

                success = bool(result.get("success"))
                pipeline_success = pipeline_success and success
                
                res_text = str(result.get("result") or result.get("error") or "").strip()
                pipeline_context["accumulated_results"].append(res_text)
                pipeline_context["steps"].append({
                    "agent_id": result.get("agent", {}).get("id") or "unknown",
                    "status": "success" if success else "failed",
                    "result": res_text,
                    "metrics": metrics
                })

        return {
            "success": pipeline_success, 
            "result": "\n\n".join(pipeline_context["accumulated_results"]),
            "context": pipeline_context
        }

    # ------------------------------------------------------------------
    # Phase 1: Screen State Context helpers
    # ------------------------------------------------------------------

    def _get_screen_state_context(self, lightweight: bool = True) -> str:
        """
        Capture the current screen state and return it as a text string
        suitable for injecting into LLM system prompts.

        Args:
            lightweight: If True, skip AI description and use faster capture.

        Returns:
            A multi-line text block describing current screen state,
            or an empty string if capture is unavailable/fails.
        """
        if not SCREEN_STATE_AVAILABLE or ScreenStateCapture is None:
            return ""
        try:
            dispatcher = self._svc._get_dispatcher()
            desktop_controller = getattr(dispatcher, "desktop", None)
            capture = ScreenStateCapture(
                desktop_controller=desktop_controller,
                enable_ocr=True,
                enable_yolo=bool(desktop_controller),
                enable_ai_description=False,
            )
            if lightweight:
                state = capture.capture_lightweight()
            else:
                state = capture.capture()
            return state.to_prompt_context()
        except Exception:
            return ""

    def generate_automation_command(self, prompt: str) -> Dict[str, Any]:
        return self._svc._automation_service.generate_automation_command(prompt=prompt)

    def _generate_automation_workaround_sequence(self, prompt: str) -> Dict[str, Any]:
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            return {"success": False, "commands": [], "source": "workaround", "error": "Prompt is required."}

        base_error = ""
        source = "ollama_workaround"
        notes = ""

        try:
            response_text = self._generate_workaround_sequence_from_ollama(clean_prompt)
            commands, notes = self._parse_automation_sequence_json(response_text)
            valid_commands, errors = self._filter_valid_automation_commands(commands)
            if valid_commands:
                return {
                    "success": True,
                    "commands": valid_commands,
                    "source": source,
                    "notes": notes,
                    "clarifications": [],
                }
            if errors:
                base_error = "; ".join(errors)
        except Exception as exc:
            base_error = str(exc)

        try:
            cloud_llm = self._svc.cloud_llm
            if cloud_llm.is_configured():
                source = "cloud_workaround"
                response_text = self._generate_workaround_sequence_from_cloud(cloud_llm, clean_prompt)
                commands, notes = self._parse_automation_sequence_json(response_text)
                valid_commands, errors = self._filter_valid_automation_commands(commands)
                if valid_commands:
                    return {
                        "success": True,
                        "commands": valid_commands,
                        "source": source,
                        "notes": notes,
                        "clarifications": [],
                    }
                if errors and not base_error:
                    base_error = "; ".join(errors)
        except Exception as exc:
            if not base_error:
                base_error = str(exc)

        return {
            "success": False,
            "commands": [],
            "source": source,
            "clarifications": [
                "Try a simpler command or split into steps using 'and then'.",
                "Examples: 'open spotify', 'stop music', 'set volume to 30'.",
            ],
            "error": base_error or "Unable to generate a workaround sequence.",
        }

    def _maybe_learn_template(self, prompt: str, command: Dict[str, Any]) -> None:
        tool = str(command.get("tool", "")).strip()
        action = str(command.get("action", "")).strip()
        params = command.get("params")
        if params is None:
            params = command.get("arguments", {})
        params = params if isinstance(params, dict) else {}
        if tool not in ("open_app", "desktop"):
            return
        app = ""
        if tool == "open_app":
            app = str(params.get("application", "")).strip()
        elif tool == "desktop" and action == "close_application":
            app = str(params.get("application", "")).strip()
        if not app:
            return
        escaped_app = re.escape(app)
        pattern = re.sub(escaped_app, "(?P<app>.+?)", (prompt or "").strip(), flags=re.IGNORECASE)
        if not pattern or "(?P<app>" not in pattern:
            return
        template = {"pattern": pattern, "tool": tool, "action": action, "app_group": "app"}
        if tool == "open_app":
            template["application"] = ""
        self._svc.add_automation_template(template)

    def _generate_automation_from_ollama(self, prompt: str) -> str:
        system_context = self._automation_llm_system_context()
        chunks: List[str] = []
        for chunk in self._svc.ollama.generate_response(prompt, system_context=system_context):
            chunks.append(chunk)
            if len("".join(chunks)) > 1200:
                break
        return "".join(chunks).strip()

    def _generate_workaround_sequence_from_ollama(self, prompt: str) -> str:
        system_context = self._automation_workaround_system_context()
        chunks: List[str] = []
        for chunk in self._svc.ollama.generate_response(prompt, system_context=system_context):
            chunks.append(chunk)
            if len("".join(chunks)) > 2600:
                break
        return "".join(chunks).strip()

    def _generate_workaround_sequence_from_cloud(self, client: AssistantLLM, prompt: str) -> str:
        system_context = self._automation_workaround_system_context()
        if self._svc._assistant_privacy_mode == "strict":
            return ""
        cloud_payload = self._prepare_cloud_payload(prompt, system_context, None)
        if not cloud_payload:
            return ""
        return client.generate_text(
            prompt=str(cloud_payload.get("prompt") or ""),
            system_context=cloud_payload.get("system_context"),
        )

    @staticmethod
    def _parse_automation_sequence_json(text: str) -> Tuple[List[Dict[str, Any]], str]:
        raw = str(text or "").strip()
        if not raw:
            return [], ""

        candidates: List[str] = [raw]
        for match in re.finditer(r"```(?:json)?\s*([\s\S]*?)```", raw, flags=re.IGNORECASE):
            snippet = str(match.group(1) or "").strip()
            if snippet:
                candidates.insert(0, snippet)
        obj_match = re.search(r"\{[\s\S]*\}", raw)
        if obj_match:
            candidates.append(obj_match.group(0))
        arr_match = re.search(r"\[[\s\S]*\]", raw)
        if arr_match:
            candidates.append(arr_match.group(0))

        parsed: Any = None
        for snippet in candidates:
            try:
                parsed = json.loads(snippet)
                break
            except Exception:
                continue
        if parsed is None:
            return [], ""

        notes = ""
        if isinstance(parsed, list):
            commands = [item for item in parsed if isinstance(item, dict)]
            return commands, notes
        if not isinstance(parsed, dict):
            return [], notes

        notes = str(parsed.get("notes") or parsed.get("note") or parsed.get("reason") or "").strip()
        commands_raw = parsed.get("commands")
        if not isinstance(commands_raw, list):
            for key in ("sequence", "steps", "actions"):
                value = parsed.get(key)
                if isinstance(value, list):
                    commands_raw = value
                    break
        if isinstance(commands_raw, list):
            commands = [item for item in commands_raw if isinstance(item, dict)]
            return commands, notes

        if "tool" in parsed and ("action" in parsed or "params" in parsed or "arguments" in parsed):
            return [parsed], notes
        return [], notes

    def _filter_valid_automation_commands(
        self, commands: List[Dict[str, Any]]
    ) -> Tuple[List[Dict[str, Any]], List[str]]:
        valid_commands: List[Dict[str, Any]] = []
        errors: List[str] = []
        for idx, command in enumerate(list(commands or [])[:8], start=1):
            if not isinstance(command, dict):
                errors.append(f"Step {idx}: command must be a JSON object.")
                continue
            ok, clarifications = self._validate_automation_command(command)
            if ok:
                valid_commands.append(command)
                continue

            recovered = self._svc._ai_workaround_for_command(command)
            recovered_command = recovered.get("command") if isinstance(recovered, dict) else None
            if isinstance(recovered, dict) and recovered.get("success") and isinstance(recovered_command, dict):
                ok2, _ = self._validate_automation_command(recovered_command)
                if ok2:
                    valid_commands.append(recovered_command)
                    continue

            detail = "; ".join(str(c) for c in (clarifications or []) if str(c).strip())
            action_name = str(command.get("action") or command.get("tool") or "unknown").strip()
            if detail:
                errors.append(f"Step {idx} ({action_name}): {detail}")
            else:
                errors.append(f"Step {idx} ({action_name}): unsupported command.")
        return valid_commands, errors

    def _adapt_persona_from_prompt(self, prompt: str, response: str, source: str) -> None:
        lowered = (prompt or "").lower()
        if any(k in lowered for k in ("be concise", "short answer", "brief")):
            self._svc._apply_persona_signal("verbosity", -0.05, confidence=0.95)
        if any(k in lowered for k in ("explain", "detailed", "elaborate", "why")):
            self._svc._apply_persona_signal("verbosity", +0.05, confidence=0.95)
        if source == "voice":
            self._svc._apply_persona_signal("tone", +0.02, confidence=0.8)
        if any(k in lowered for k in ("careful", "confirm", "ask before")):
            self._svc._apply_persona_signal("risk_tolerance", -0.05, confidence=0.95)

    def _adapt_persona_from_automation_payload(self, payload: Dict[str, Any]) -> None:
        result = str(payload.get("result", "")).lower()
        if "denied" in result:
            self._svc._apply_persona_signal("risk_tolerance", -0.05, confidence=1.0)
        elif payload.get("success"):
            self._svc._apply_persona_signal("risk_tolerance", +0.02, confidence=0.7)

    def _assistant_llm_label(self) -> str:
        if self._svc._assistant_llm_mode == "hybrid":
            return f"hybrid(local={self._svc.local_llm.base_url},cloud={self._svc.cloud_llm.base_url})"
        if self._svc._assistant_llm_mode == "cloud":
            return self._svc.cloud_llm.base_url
        return self._svc.local_llm.base_url

    def _assistant_model_label(self) -> str:
        if self._svc._assistant_llm_mode == "hybrid":
            return f"local={self._svc.local_llm.model},cloud={self._svc.cloud_llm.model}"
        if self._svc._assistant_llm_mode == "cloud":
            return self._svc.cloud_llm.model
        return self._svc.local_llm.model

    def _assistant_execution_info(
        self,
        *,
        selected_llm: Optional[Any] = None,
        kind: Optional[str] = None,
        detail: Optional[str] = None,
    ) -> Dict[str, str]:
        resolved_kind = str(kind or "").strip().lower()
        if not resolved_kind:
            if selected_llm is self._svc.cloud_llm:
                resolved_kind = "cloud"
            elif selected_llm is self._svc.local_llm:
                resolved_kind = "local"
            else:
                resolved_kind = "local"

        label_map = {
            "local": "LOCAL",
            "cloud": "CLOUD",
            "tool": "TOOL",
            "automation": "TOOL",
            "heuristic": "LOCAL",
        }
        resolved_label = label_map.get(resolved_kind, resolved_kind.upper() or "LOCAL")
        provider = ""
        model = ""
        if selected_llm is not None:
            provider = str(getattr(selected_llm, "provider", "") or "").strip()
            model = str(getattr(selected_llm, "model", "") or "").strip()
        detail_text = str(detail or "").strip()
        if not detail_text:
            if model and provider:
                detail_text = f"{provider}:{model}"
            elif model:
                detail_text = model
            elif provider:
                detail_text = provider
        return {
            "kind": resolved_kind,
            "label": resolved_label,
            "provider": provider,
            "model": model,
            "detail": detail_text,
        }

    def _pick_assistant_llm(
        self,
        prompt: str,
        system_context: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> AssistantLLM:
        mode = self._svc._assistant_llm_mode
        cloud_llm = self._svc.cloud_llm
        local_llm = self._svc.local_llm
        if mode == "cloud":
            return cloud_llm if cloud_llm.is_configured() else local_llm
        if mode == "local":
            return local_llm
        if self._svc._assistant_privacy_mode == "strict":
            return local_llm
        prompt_text = (prompt or "").lower()
        if not cloud_llm.is_configured():
            return local_llm
        if self._is_cloud_preferred_prompt(prompt_text):
            return cloud_llm
        if self._is_complex_task(prompt_text):
            return cloud_llm
        if self._should_route_to_cloud(prompt, system_context=system_context, history=history):
            return cloud_llm
        return local_llm

    def _is_sensitive_prompt(self, prompt: str) -> bool:
        if not prompt:
            return False
        for group in self._svc.MEMORY_CATEGORY_KEYWORDS.values():
            if any(key in prompt for key in group):
                return True
        sensitive_terms = (
            "password",
            "passcode",
            "2fa",
            "otp",
            "ssn",
            "social security",
            "bank",
            "iban",
            "routing",
            "credit card",
            "debit card",
            "cvv",
            "account number",
            "address",
            "email",
            "phone",
            "medical",
            "health",
            "resume",
            "contract",
            "invoice",
            "salary",
        )
        return any(term in prompt for term in sensitive_terms)

    def _is_cloud_preferred_prompt(self, prompt: str) -> bool:
        if not prompt:
            return False
        lowered = (prompt or "").lower()
        if (
            re.search(r"\b\d+\s*[- ]?(?:page|pages|word|words)\b", lowered)
            and any(term in lowered for term in ("essay", "paper", "report", "article", "thesis", "dissertation", "literature review"))
        ):
            return True
        if any(term in lowered for term in ("essay", "paper", "report", "article", "thesis", "dissertation", "literature review")):
            if any(term in lowered for term in ("write", "draft", "compose", "generate", "prepare", "create", "all aspects", "comprehensive", "in-depth", "detailed", "full", "complete")):
                return True
        cloud_terms = (
            "latest",
            "current",
            "news",
            "research",
            "benchmark",
            "compare",
            "pricing",
            "policy",
            "regulation",
            "market",
            "trend",
        )
        return any(term in prompt for term in cloud_terms)

    @staticmethod
    def _is_complex_task(prompt: str) -> bool:
        if not prompt:
            return False
        terms = (
            "complex reasoning",
            "code generation",
            "generate code",
            "write code",
            "long context",
            "long-context",
            "analysis",
            "research",
            "advanced planning",
            "structured data extraction",
            "extract data",
            "multi-step",
            "multi step",
            "logical thinking",
            "refactor",
            "essay",
            "research paper",
            "thesis",
            "dissertation",
            "literature review",
        )
        if any(term in prompt for term in terms):
            return True
        lowered = (prompt or "").lower()
        return bool(
            re.search(r"\b\d+\s*[- ]?(?:page|pages|word|words)\b", lowered)
            and any(term in lowered for term in ("essay", "paper", "report", "article"))
        )

    def _should_route_to_cloud(
        self,
        prompt: str,
        system_context: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> bool:
        if self._is_privacy_risk(prompt):
            return False
        complexity = self._complexity_score(prompt)
        context_pressure = self._context_pressure(prompt, system_context=system_context, history=history)
        mcs = float(self._svc._system_profile.get("capability_level", 0))
        lfs = (mcs * 0.4) - (context_pressure * 0.3) - (complexity * 0.3)
        threshold = 0.3 - (mcs * 0.05)
        return lfs < threshold

    def _context_pressure(
        self,
        prompt: str,
        system_context: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> float:
        local_ctx = self._parse_env_int("OLLAMA_NUM_CTX") or 2048
        text_parts = [prompt or "", system_context or ""]
        if history:
            for item in history:
                text_parts.append(str(item.get("content", "")))
        total_chars = sum(len(part) for part in text_parts)
        total_tokens = max(1.0, total_chars / 4.0)
        return min(1.0, float(total_tokens / max(1, local_ctx)))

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

    def _complexity_score(self, prompt: str) -> float:
        text = (prompt or "").lower()
        score = 0.0
        if any(term in text for term in ("analyze", "compare", "design architecture")):
            score += 2.0
        if (
            re.search(r"\b\d+\s*[- ]?(?:page|pages|word|words)\b", text)
            and any(term in text for term in ("essay", "paper", "report", "article", "thesis", "dissertation"))
        ):
            score += 2.0
        elif any(term in text for term in ("essay", "paper", "report", "article", "thesis", "dissertation", "literature review")):
            score += 1.5
        if any(term in text for term in ("code generation", "generate code", "write code", "refactor")):
            score += 2.0
        if any(term in text for term in ("multi-step", "multi step", "plan", "planning")):
            score += 2.0
        if any(term in text for term in ("json", "schema", "structured")):
            score += 1.0
        constraints = len(re.findall(r"\b(must|should|need to|require)\b", text))
        if constraints >= 3:
            score += 1.0
        return min(5.0, score)

    def _is_privacy_risk(self, prompt: str) -> bool:
        score = 0
        text = (prompt or "").lower()
        if self._is_sensitive_prompt(text):
            score += 2
        if re.search(r"\b\d{3}-\d{2}-\d{4}\b", text):
            score += 2
        if re.search(r"\b\d{13,19}\b", text):
            score += 2
        if re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text):
            score += 1
        if re.search(r"\b\+?\d[\d\s().-]{7,}\b", text):
            score += 1
        threshold = self._parse_env_int("PRIVACY_RISK_THRESHOLD") or 2
        return score >= threshold

    def _redact_text_for_cloud(
        self,
        text: str,
        store: IdentityStore,
        replacements: Dict[str, str],
    ) -> str:
        if not text:
            return text
        try:
            redacted, repl = map_placeholders(text, store)
        except Exception:
            redacted, repl = text, {}
        if repl:
            replacements.update(repl)
        counters: Dict[str, int] = {}
        patterns = (
            ("EMAIL", r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
            ("PHONE", r"\b\+?\d[\d\s().-]{7,}\b"),
            ("SSN", r"\b\d{3}-\d{2}-\d{4}\b"),
            ("ID", r"\b\d{13,19}\b"),
        )
        for label, pattern in patterns:
            def _replace(match: re.Match[str], kind: str = label) -> str:
                entity = match.group(0)
                existing = replacements.get(entity)
                if existing:
                    return existing
                counters[kind] = counters.get(kind, 0) + 1
                placeholder = f"<<{kind}_{counters[kind]}>>"
                replacements[entity] = placeholder
                return placeholder

            redacted = re.sub(pattern, _replace, redacted)
        return redacted

    def _redact_history_for_cloud(
        self,
        history: Optional[List[Dict[str, str]]],
        store: IdentityStore,
        replacements: Dict[str, str],
    ) -> Optional[List[Dict[str, str]]]:
        if not history:
            return history
        redacted_history: List[Dict[str, str]] = []
        for item in history:
            role = str(item.get("role", "")).strip()
            content = str(item.get("content", "")).strip()
            if not content:
                continue
            redacted = self._redact_text_for_cloud(content, store, replacements)
            redacted_history.append({"role": role, "content": redacted})
        return redacted_history or history

    @staticmethod
    def _restore_placeholders(text: str, replacements: Dict[str, str]) -> str:
        restored = text or ""
        for entity, code in replacements.items():
            if code and entity:
                try:
                    restored = re.sub(re.escape(code), entity, restored, flags=re.IGNORECASE)
                except Exception:
                    restored = restored.replace(code, entity)
        return restored

    @staticmethod
    def _apply_placeholders(text: str, replacements: Dict[str, str]) -> str:
        redacted = text or ""
        for entity, code in replacements.items():
            if code and entity:
                try:
                    redacted = re.sub(re.escape(entity), code, redacted, flags=re.IGNORECASE)
                except Exception:
                    redacted = redacted.replace(entity, code)
        return redacted

    def _local_privacy_translate(
        self,
        prompt: str,
        store: Optional[IdentityStore] = None,
    ) -> Tuple[str, bool, List[str], Dict[str, str]]:
        store = store or IdentityStore(username=self._svc._assistant_memory_user)
        try:
            base_redacted, replacements = map_placeholders(prompt, store)
        except Exception:
            base_redacted, replacements = str(prompt or ""), {}
        privacy = compute_privacy(prompt)
        risk_labels = sorted({m.get("label") for m in privacy.get("matched", []) if m.get("label")})
        allow_cloud = self._svc._assistant_privacy_mode != "strict"
        if re.search(r"\b(do not|don't|never)\s+(share|send|upload)\b.*\b(cloud|external|remote)\b", (prompt or "").lower()):
            allow_cloud = False
        system_context = (
            "You are a privacy translation layer. Rewrite the request into a cloud-safe form. "
            "Aggressively anonymize names, contact details, locations, identifiers, medical specifics, and personal history into abstract placeholders. "
            "Preserve the user's intent and the useful technical or clinical meaning. Keep any existing placeholders (e.g., <<EMAIL_1>>). "
            "Set allow_cloud=true whenever the request can be safely anonymized for remote processing. "
            "Set allow_cloud=false only when the user explicitly forbids cloud use or the meaning depends on raw identifiers that cannot be removed. "
            "Return ONLY JSON with keys: redacted_prompt (string), allow_cloud (boolean), risk_labels (array)."
        )
        try:
            chunks: List[str] = []
            for chunk in self._svc.local_llm.generate_response(
                base_redacted,
                system_context=system_context,
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 2000:
                    break
            raw = "".join(chunks).strip()
            candidate = raw
            if raw.startswith("```"):
                candidate = raw.strip()
                if candidate.startswith("```json"):
                    candidate = candidate[len("```json") :]
                elif candidate.startswith("```"):
                    candidate = candidate[len("```") :]
                candidate = candidate.lstrip()
                if candidate.endswith("```"):
                    candidate = candidate[: -len("```")].rstrip()
            try:
                data = json.loads(candidate)
            except Exception:
                data = {}
            if isinstance(data, dict):
                redacted_prompt = str(data.get("redacted_prompt") or "").strip() or base_redacted
                allow_cloud = bool(data.get("allow_cloud", allow_cloud))
                labels = data.get("risk_labels")
                if isinstance(labels, list):
                    risk_labels = sorted({str(x) for x in labels if str(x).strip()}) or risk_labels
                base_redacted = redacted_prompt
        except Exception:
            pass
        base_redacted = self._redact_text_for_cloud(base_redacted, store, replacements).strip()
        if not base_redacted:
            allow_cloud = False
        return base_redacted, allow_cloud, risk_labels, replacements

    def _prepare_cloud_payload(
        self,
        prompt: str,
        system_context: Optional[str],
        history: Optional[List[Dict[str, str]]],
    ) -> Optional[Dict[str, Any]]:
        store = IdentityStore(username=self._svc._assistant_memory_user)
        redacted_prompt, allow_cloud, risk_labels, replacements = self._local_privacy_translate(prompt, store)
        if not allow_cloud or not redacted_prompt:
            return None
        redacted_system = system_context
        if system_context:
            redacted_system = self._redact_text_for_cloud(system_context, store, replacements)
        redacted_history = self._redact_history_for_cloud(history, store, replacements)
        return {
            "prompt": redacted_prompt,
            "system_context": redacted_system,
            "history": redacted_history,
            "replacements": replacements,
            "risk_labels": risk_labels,
        }

    def _estimate_local_confidence(self, prompt: str, response: str) -> Optional[float]:
        system_context = (
            "Rate your confidence in the answer from 0 to 1. "
            "Return only a number."
        )
        payload = f"Question: {prompt}\nAnswer: {response}\nConfidence:"
        try:
            chunks: List[str] = []
            for chunk in self._svc.local_llm.generate_response(
                payload,
                system_context=system_context,
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 16:
                    break
            text = "".join(chunks).strip()
            value = float(re.findall(r"0?\.\d+|1\.0|1", text)[0])
            return max(0.0, min(1.0, value))
        except Exception:
            return None

    def _build_system_profile(self) -> Dict[str, Any]:
        ram_gb = self._detect_ram_gb()
        gpu_vram = self._detect_gpu_vram_gb()
        model_size = self._parse_model_size_b(self._svc.local_llm.model)
        tokens_per_sec = self._parse_env_float("OLLAMA_TOKENS_PER_SEC")
        mcs = 0
        if ram_gb >= 32:
            mcs += 2
        elif ram_gb >= 16:
            mcs += 1
        if gpu_vram >= 12:
            mcs += 2
        elif gpu_vram >= 6:
            mcs += 1
        if model_size >= 8:
            mcs += 1
        if tokens_per_sec is not None:
            if tokens_per_sec >= 25:
                mcs += 1
            elif tokens_per_sec >= 10:
                mcs += 0.5
        return {
            "ram_gb": ram_gb,
            "gpu_vram_gb": gpu_vram,
            "model_size_b": model_size,
            "tokens_per_sec": tokens_per_sec,
            "capability_level": mcs,
        }

    @staticmethod
    def _detect_ram_gb() -> int:
        try:
            if shutil.which("sysctl"):
                output = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip()
                return int(int(output) / (1024 ** 3))
        except Exception:
            pass
        try:
            if os.path.exists("/proc/meminfo"):
                with open("/proc/meminfo", "r", encoding="utf-8") as handle:
                    for line in handle:
                        if line.startswith("MemTotal:"):
                            parts = line.split()
                            kb = int(parts[1])
                            return int(kb / (1024 ** 2))
        except Exception:
            pass
        return 0

    @staticmethod
    def _detect_gpu_vram_gb() -> int:
        raw = os.getenv("GPU_VRAM_GB", "").strip()
        if raw:
            try:
                return int(float(raw))
            except Exception:
                return 0
        return 0

    @staticmethod
    def _parse_model_size_b(model_name: str) -> int:
        match = re.search(r"(\d+)\s*b", str(model_name or "").lower())
        if match:
            try:
                return int(match.group(1))
            except Exception:
                return 0
        return 0

    def _refine_prompt_for_cloud(self, prompt: str) -> Tuple[str, bool, Dict[str, str]]:
        redacted, allow_cloud, _labels, replacements = self._local_privacy_translate(prompt)
        if not redacted:
            return "", False, {}
        return redacted, bool(allow_cloud), replacements

    def _generate_automation_from_cloud(self, client: AssistantLLM, prompt: str) -> str:
        system_context = self._automation_llm_system_context()
        if self._svc._assistant_privacy_mode == "strict":
            return ""
        cloud_payload = self._prepare_cloud_payload(prompt, system_context, None)
        if not cloud_payload:
            return ""
        return client.generate_text(
            prompt=str(cloud_payload.get("prompt") or ""),
            system_context=cloud_payload.get("system_context"),
        )

    def _llm_parse_music_command(self, prompt: str) -> Optional[Dict[str, Any]]:
        """
        Use local LLM to intelligently parse complex music commands.
        Returns a structured command dict or None if not a music command.
        """
        lowered = (prompt or "").lower()
        
        # Quick check: is this likely a music-related command?
        music_keywords = (
            "play", "start", "resume", "pause", "stop", "music", "playlist",
            "song", "album", "track", "spotify", "apple music", "pandora",
            "soundcloud", "mix", "station", "radio"
        )
        if not any(kw in lowered for kw in music_keywords):
            return None
        
        # Use local LLM to parse the command
        if self._svc.local_llm is None:
            return None
        
        parse_prompt = f'''Parse this music command and extract the action and parameters.

Command: "{prompt}"

Return ONLY a JSON object with these fields (omit fields that aren't specified):
- "action": "play" | "pause" | "stop" | "skip" | "previous"
- "application": the music app name (e.g., "Spotify", "Music", "Apple Music")
- "playlist": playlist name if mentioned
- "song": song name if mentioned
- "artist": artist name if mentioned
- "album": album name if mentioned
- "query": general search query if the content type is unclear

Examples:
- "open spotify and play mind over matter playlist" -> {{"action": "play", "application": "Spotify", "playlist": "mind over matter"}}
- "play lofi beats on spotify" -> {{"action": "play", "application": "Spotify", "query": "lofi beats"}}
- "start my workout playlist" -> {{"action": "play", "playlist": "workout"}}

Return ONLY the JSON, no explanation.'''

        try:
            chunks = []
            for chunk in self._svc.local_llm.generate_response(
                parse_prompt,
                system_context="You are a JSON parser. Return only valid JSON, no markdown or explanation.",
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 500:
                    break
            
            response = "".join(chunks).strip()
            
            # Extract JSON from response (handle markdown code blocks)
            if "```" in response:
                match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", response, re.DOTALL)
                if match:
                    response = match.group(1)
            
            # Try to parse as JSON
            parsed = json.loads(response)
            
            if not isinstance(parsed, dict):
                return None
            
            action = parsed.get("action", "play")
            
            # Build the automation command
            params = {}
            if parsed.get("application"):
                params["application"] = self._normalize_app_name(parsed["application"])
            if parsed.get("playlist"):
                params["playlist"] = parsed["playlist"]
            if parsed.get("song"):
                params["query"] = parsed["song"]
            if parsed.get("artist"):
                params["query"] = parsed.get("query", "") + " " + parsed["artist"]
            if parsed.get("album"):
                params["query"] = parsed.get("query", "") + " " + parsed["album"]
            if parsed.get("query") and "query" not in params:
                params["query"] = parsed["query"]
            
            # Clean up query
            if params.get("query"):
                params["query"] = params["query"].strip()
            
            if action == "play":
                return {"tool": "desktop", "action": "play_music", "params": params}
            elif action in ("pause", "stop"):
                return {"tool": "desktop", "action": "stop_music", "params": params}
            
            return None
            
        except Exception:
            return None

    def _normalize_prompt_for_automation(self, prompt: str) -> str:
        """
        Use the local LLM to normalize a noisy/badly typed command into a concise,
        imperative instruction suitable for quick-path parsing.
        """
        try:
            if self._svc.local_llm is None:
                return ""
            system_context = (
                "Rewrite the user's command into a concise, imperative desktop-automation instruction.\n"
                "- Fix typos and grammar, expand abbreviations\n"
                "- Preserve app/site names and user intent\n"
                "- Remove filler words and greetings\n"
                "- Output a single sentence without explanations"
            )
            chunks: List[str] = []
            for chunk in self._svc.local_llm.generate_response(
                prompt,
                system_context=system_context,
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 400:
                    break
            text = "".join(chunks).strip()
            # Strip code fences or quotes if the model added any
            text = re.sub(r"^```.*?\n|\n```$", "", text, flags=re.DOTALL).strip()
            if text.startswith(("'", '"')) and text.endswith(("'", '"')) and len(text) > 1:
                text = text[1:-1].strip()
            return text
        except Exception:
            return ""

    @staticmethod
    def _normalize_app_name(name: str) -> str:
        m = {
            "chrome": "Google Chrome",
            "google chrome": "Google Chrome",
            "safari": "Safari",
            "firefox": "Firefox",
            "cursor": "Cursor",
            "terminal": "Terminal",
            "vscode": "Visual Studio Code",
            "code": "Visual Studio Code",
            "finder": "Finder",
            "system settings": "System Settings",
            "activity monitor": "Activity Monitor",
            "photo booth": "Photo Booth",
            "photobooth": "Photo Booth",
            "reminders": "Reminders",
            "calendar": "Calendar",
            "weather": "Weather",
            "clock": "Clock",
        }
        lowered = (name or "").strip().lower()
        if lowered in m:
            return m[lowered]
        if resolve_app_name is not None:
            try:
                resolved = str(resolve_app_name(name) or "").strip()
            except Exception:
                resolved = ""
            if resolved:
                return resolved
        return name.strip()

    @staticmethod
    def _is_known_app(name: str) -> bool:
        known = {
            "google chrome",
            "safari",
            "firefox",
            "cursor",
            "terminal",
            "visual studio code",
            "finder",
            "system settings",
            "activity monitor",
            "photo booth",
            "reminders",
            "calendar",
            "weather",
            "clock",
        }
        return (name or "").strip().lower() in known

    def _quick_automation_sequence(self, prompt: str) -> Optional[List[Dict[str, Any]]]:
        raw = (prompt or "").strip()
        if not raw:
            return None
        def _clean_phrase_tail(value: str) -> str:
            cleaned = str(value or "").strip()
            for tail in (" now", " please", " pls", " plz", " thanks", " thank you"):
                if cleaned.lower().endswith(tail):
                    cleaned = cleaned[: -len(tail)].rstrip()
            return cleaned

        def _site_to_url(value: str) -> str:
            site = str(value or "").strip().strip('"').strip("'").strip().lower()
            if not site:
                return ""
            aliases = {
                "youtube": "https://www.youtube.com/",
                "yt": "https://www.youtube.com/",
                "google": "https://www.google.com/",
                "gmail": "https://mail.google.com/",
            }
            if site in aliases:
                return aliases[site]
            if site.startswith("http://") or site.startswith("https://"):
                return site
            if "." in site and " " not in site:
                return f"https://{site}"
            compact = re.sub(r"\s+", "", site)
            if compact:
                return f"https://www.{compact}.com/"
            return ""

        def _infer_browser_sequence(text: str) -> Optional[List[Dict[str, Any]]]:
            lowered = str(text or "").lower()
            browser_name = ""
            browser_aliases = (
                ("google chrome", "Google Chrome"),
                ("chrome", "Google Chrome"),
                ("safari", "Safari"),
                ("firefox", "Firefox"),
            )
            for alias, normalized in browser_aliases:
                if re.search(rf"\b{re.escape(alias)}\b", lowered):
                    browser_name = normalized
                    break
            if not browser_name:
                return None

            wants_new_window = bool(re.search(r"\b(?:new|another)\s+window\b", lowered))
            wants_first_video = bool(re.search(r"\b(?:first|1st)\s+video\b", lowered))
            wants_first_result = bool(re.search(r"\b(?:first|1st)\s+(?:result|link|item|search item|entry)\b", lowered))

            site_url = ""
            m_site = re.search(
                r"\bopen\s+(?:in\s+)?(?:a\s+)?new\s+window\s+"
                r"(?!and\b|then\b|search\b|look\b|find\b)(.+?)"
                r"(?:\s+(?:and|then|,)\s+|$)",
                text,
                flags=re.IGNORECASE,
            )
            if m_site:
                site_value = _clean_phrase_tail(str(m_site.group(1) or "").strip().strip('"').strip("'"))
                site_url = _site_to_url(site_value)
            # Fallback: handle phrasing like "open a new window and open youtube"
            # If a known site is mentioned anywhere, prefer navigating explicitly.
            if not site_url:
                if re.search(r"\byoutube\b", lowered):
                    site_url = "https://www.youtube.com/"
                elif re.search(r"\bgmail\b", lowered):
                    site_url = "https://mail.google.com/"
                elif re.search(r"\bgoogle\b", lowered):
                    site_url = "https://www.google.com/"

            query = ""
            m_query = re.search(
                r"\b(?:search(?:\s+for)?|look\s+up|find)\s+(.+?)(?:\s+(?:and|then|,)\s+.*)?$",
                text,
                flags=re.IGNORECASE,
            )
            if m_query:
                query = _clean_phrase_tail(str(m_query.group(1) or "").strip().strip('"').strip("'"))
                query = re.sub(
                    r"\b(?:on|in)\s+(?:safari|google\s+chrome|chrome|firefox)\b",
                    "",
                    query,
                    flags=re.IGNORECASE,
                ).strip()

            sequence: List[Dict[str, Any]] = [
                {"tool": "open_app", "arguments": {"application": browser_name}},
            ]
            if wants_new_window:
                sequence.append({"tool": "desktop", "action": "press_hotkey", "params": {"keys": ["command", "n"]}})
            if site_url:
                sequence.extend(
                    [
                        {"tool": "desktop", "action": "press_hotkey", "params": {"keys": ["command", "l"]}},
                        {"tool": "desktop", "action": "type_text", "params": {"text": site_url}},
                        {"tool": "desktop", "action": "press_hotkey", "params": {"keys": ["enter"]}},
                    ]
                )
            if query:
                sequence.extend(
                    [
                        {"tool": "desktop", "action": "press_hotkey", "params": {"keys": ["command", "l"]}},
                        {"tool": "desktop", "action": "type_text", "params": {"text": query}},
                        {"tool": "desktop", "action": "press_hotkey", "params": {"keys": ["enter"]}},
                    ]
                )
            if wants_first_video:
                # Ensure we're on YouTube before attempting to click a thumbnail.
                # If no explicit site was provided but "youtube" was mentioned, the navigation above handles it.
                sequence.append(
                    {
                        "tool": "desktop",
                        "action": "move_to_icon_target",
                        "params": {"name": "video thumbnail", "corner": "top_left", "click": True},
                    }
                )
            elif wants_first_result:
                sequence.append(
                    {
                        "tool": "desktop",
                        "action": "move_to_icon_target",
                        "params": {"name": "search result", "corner": "top_left", "click": True},
                    }
                )

            return sequence if len(sequence) > 1 else None

        effective_raw = raw
        for _ in range(3):
            m = re.match(
                r"^\s*(?:please|pls|plz|hey|hi|hello|yo|assistant|secretary|"
                r"can\s+(?:you|u)(?:\s+please)?|could\s+(?:you|u)(?:\s+please)?|would\s+(?:you|u)(?:\s+please)?)\s+",
                effective_raw,
                flags=re.IGNORECASE,
            )
            if not m:
                break
            effective_raw = effective_raw[m.end():].lstrip()

        inferred_browser_sequence = _infer_browser_sequence(effective_raw)
        if inferred_browser_sequence:
            return inferred_browser_sequence
        # Try an LLM-based normalization pass for misspelled/garbled commands.
        # If normalization produces a different string, switch effective_raw
        # so the rest of the quick interceptors work on the cleaned command.
        try:
            _norm = self._normalize_prompt_for_automation(effective_raw)
        except Exception:
            _norm = ""
        if _norm and _norm != effective_raw:
            self._svc._append_activity(
                f"[routing] applying LLM normalization for quick parsing: {_norm[:120]!r}",
                level="info",
            )
            effective_raw = _norm

        m_remind1 = re.search(r"\bremind\s+me\s+(?:to\s+)?(.+)", effective_raw, flags=re.IGNORECASE)
        if m_remind1:
            text = _clean_phrase_tail(str(m_remind1.group(1) or "").strip().strip('"').strip("'"))
            if text:
                return [
                    {"tool": "desktop", "action": "create_reminder", "params": {"text": text}},
                ]
        m_remind2 = re.search(r"\bset\s+(?:a\s+)?reminder\s+(?:to\s+)?(.+)", effective_raw, flags=re.IGNORECASE)
        if m_remind2:
            text = _clean_phrase_tail(str(m_remind2.group(1) or "").strip().strip('"').strip("'"))
            if text:
                return [
                    {"tool": "desktop", "action": "create_reminder", "params": {"text": text}},
                ]
        m_timer = re.search(r"\b(?:set|start)\s+(?:a\s+)?timer\s+(?:for|in)\s+(.+)", effective_raw, flags=re.IGNORECASE)
        if m_timer:
            dur = _clean_phrase_tail(str(m_timer.group(1) or "").strip().strip('"').strip("'"))
            if dur:
                return [
                    {"tool": "desktop", "action": "start_timer", "params": {"duration": dur}},
                ]
        m_event = re.search(r"\b(?:add|create|schedule)\s+(?:an?\s+)?(?:event|meeting|appointment)\s+(.+)", effective_raw, flags=re.IGNORECASE)
        if m_event:
            details = _clean_phrase_tail(str(m_event.group(1) or "").strip().strip('"').strip("'"))
            if details:
                return [
                    {"tool": "desktop", "action": "create_calendar_event", "params": {"text": details}},
                ]
        m_weather = re.search(r"\bweather\b", effective_raw, flags=re.IGNORECASE)
        if m_weather:
            loc = ""
            m_loc = re.search(r"\bweather\s+(?:in|at)\s+(.+)", effective_raw, flags=re.IGNORECASE)
            if m_loc:
                loc = _clean_phrase_tail(str(m_loc.group(1) or "").strip().strip('"').strip("'"))
            params = {"location": loc if loc else "current location"}
            return [
                {"tool": "desktop", "action": "get_weather", "params": params},
            ]

        m_open_and_stop = re.search(
            r"^\s*open\s+(.+?)\s+(?:and|then|,)\s+(?:stop|pause)\s+(?:the\s+)?music\b",
            effective_raw,
            flags=re.IGNORECASE,
        )
        if m_open_and_stop:
            app_name = str(m_open_and_stop.group(1) or "").strip().strip('"').strip("'").strip()
            if not app_name:
                return None
            app_name = _clean_phrase_tail(app_name)
            normalized = self._normalize_app_name(app_name)
            if not normalized:
                return None
            return [
                {"tool": "open_app", "arguments": {"application": normalized}},
                {"tool": "desktop", "action": "stop_music", "params": {"application": normalized}},
            ]

        # "open photo booth and take a picture" / "open photo booth and take a photo"
        m_open_and_picture = re.search(
            r"^\s*open\s+(.+?)\s+(?:and|then|,)\s+(?:take|capture|snap)\s+(?:a\s+)?(?:picture|photo|selfie|image|pic)\b",
            effective_raw,
            flags=re.IGNORECASE,
        )
        if m_open_and_picture:
            app_name = str(m_open_and_picture.group(1) or "").strip().strip('"').strip("'").strip()
            if app_name:
                app_name = _clean_phrase_tail(app_name)
                normalized = self._normalize_app_name(app_name)
                if normalized:
                    return [
                        {"tool": "open_app", "arguments": {"application": normalized}},
                        {"tool": "desktop", "action": "take_picture", "params": {"application": normalized}},
                    ]

        # "open spotify and start mind over matter playlist" / "open spotify and play X"
        # Enhanced pattern that captures playlist/song/album names
        m_open_and_play_content = re.search(
            r"^\s*open\s+(.+?)\s+(?:and|then|,)\s+(?:start|play|resume|put\s+on)\s+"
            r"(?:the\s+)?(?:(?:my\s+)?(.+?)\s+(?:playlist|album|song|track|mix|station|radio)|music)\s*$",
            effective_raw,
            flags=re.IGNORECASE,
        )
        if m_open_and_play_content:
            app_name = str(m_open_and_play_content.group(1) or "").strip().strip('"').strip("'").strip()
            content_name = str(m_open_and_play_content.group(2) or "").strip().strip('"').strip("'").strip()
            if app_name:
                app_name = _clean_phrase_tail(app_name)
                normalized = self._normalize_app_name(app_name)
                if normalized:
                    params = {"application": normalized}
                    if content_name:
                        params["playlist"] = content_name
                    return [
                        {"tool": "open_app", "arguments": {"application": normalized}},
                        {"tool": "desktop", "action": "play_music", "params": params},
                    ]

        # "open spotify and start music" / "open spotify and play music" (simple case)
        m_open_and_play = re.search(
            r"^\s*open\s+(.+?)\s+(?:and|then|,)\s+(?:start|play|resume)\s+(?:the\s+)?music\b",
            effective_raw,
            flags=re.IGNORECASE,
        )
        if m_open_and_play:
            app_name = str(m_open_and_play.group(1) or "").strip().strip('"').strip("'").strip()
            if not app_name:
                return None
            app_name = _clean_phrase_tail(app_name)
            normalized = self._normalize_app_name(app_name)
            if not normalized:
                return None
            return [
                {"tool": "open_app", "arguments": {"application": normalized}},
                {"tool": "desktop", "action": "play_music", "params": {"application": normalized}},
            ]

        m_open_window_search = re.search(
            r"^\s*open\s+(.+?)\s+(?:and|then|,)\s+(?:open\s+)?(?:a\s+)?new\s+window\s+"
            r"(?:and|then|,)\s*(?:search\s+for|search|look\s+up)\s+(.+?)\s*$",
            effective_raw,
            flags=re.IGNORECASE,
        )
        if m_open_window_search:
            app_name = str(m_open_window_search.group(1) or "").strip().strip('"').strip("'").strip()
            query = str(m_open_window_search.group(2) or "").strip().strip('"').strip("'").strip()
            app_name = _clean_phrase_tail(app_name)
            query = _clean_phrase_tail(query)
            normalized = self._normalize_app_name(app_name)
            if normalized.lower() in {"safari", "google chrome", "firefox"} and query:
                return [
                    {"tool": "open_app", "arguments": {"application": normalized}},
                    {"tool": "desktop", "action": "press_hotkey", "params": {"keys": ["command", "n"]}},
                    {"tool": "desktop", "action": "press_hotkey", "params": {"keys": ["command", "l"]}},
                    {"tool": "desktop", "action": "type_text", "params": {"text": query}},
                    {"tool": "desktop", "action": "press_hotkey", "params": {"keys": ["enter"]}},
                ]

        m_open_search = re.search(
            r"^\s*open\s+(.+?)\s+(?:and|then|,)\s*(?:search\s+for|search|look\s+up)\s+(.+?)\s*$",
            effective_raw,
            flags=re.IGNORECASE,
        )
        if m_open_search:
            app_name = str(m_open_search.group(1) or "").strip().strip('"').strip("'").strip()
            query = str(m_open_search.group(2) or "").strip().strip('"').strip("'").strip()
            app_name = _clean_phrase_tail(app_name)
            query = _clean_phrase_tail(query)
            normalized = self._normalize_app_name(app_name)
            if normalized.lower() in {"safari", "google chrome", "firefox"} and query:
                return [
                    {"tool": "open_app", "arguments": {"application": normalized}},
                    {"tool": "desktop", "action": "press_hotkey", "params": {"keys": ["command", "l"]}},
                    {"tool": "desktop", "action": "type_text", "params": {"text": query}},
                    {"tool": "desktop", "action": "press_hotkey", "params": {"keys": ["enter"]}},
                ]

        # Music: open spotify/music and search for X playlist/album/song then play it
        m_music_seq = re.search(
            r"^\s*open\s+(spotify|apple\s+music|music)\s+(?:and|then|,)\s*"
            r"(?:search\s+(?:for\s+)?)?(.+?)\s+"
            r"(playlist|album|song|track|mix|station|radio)"
            r"(?:\s+(?:and|then|,)\s*(?:play(\s+it)?)?)?\s*$",
            effective_raw,
            flags=re.IGNORECASE,
        )
        if m_music_seq:
            app_name = _clean_phrase_tail(str(m_music_seq.group(1) or ""))
            content = _clean_phrase_tail(str(m_music_seq.group(2) or ""))
            normalized = self._normalize_app_name(app_name)
            label = content.strip().strip('"').strip("'")
            if label:
                return [
                    {"tool": "open_app", "arguments": {"application": normalized}},
                    {"tool": "desktop", "action": "play_music", "params": {"application": normalized, "playlist": label}},
                ]
        return None

    def _quick_automation_command(self, prompt: str) -> Optional[Dict[str, Any]]:
        raw = (prompt or "").strip()
        if not raw:
            return None
        tmpl = self._svc._match_template(raw)
        if tmpl:
            if tmpl.get("tool") == "open_app":
                app = str((tmpl.get("arguments") or {}).get("application", "")).strip()
                normalized = self._normalize_app_name(app)
                if self._is_known_app(normalized):
                    return {"tool": "open_app", "arguments": {"application": normalized}}
            if tmpl.get("tool") == "desktop" and tmpl.get("action") == "close_application":
                app = str((tmpl.get("params") or {}).get("application", "")).strip()
                normalized = self._normalize_app_name(app)
                if self._is_known_app(normalized):
                    return {"tool": "desktop", "action": "close_application", "params": {"application": normalized}}
        effective_raw = raw
        addressed = False
        for _ in range(3):
            m = re.match(
                r"^\s*(?:please|pls|plz|hey|hi|hello|yo|assistant|secretary|"
                r"can\s+(?:you|u)(?:\s+please)?|could\s+(?:you|u)(?:\s+please)?|would\s+(?:you|u)(?:\s+please)?)\s+",
                effective_raw,
                flags=re.IGNORECASE,
            )
            if not m:
                break
            effective_raw = effective_raw[m.end():].lstrip()
            addressed = True
        effective_lower = effective_raw.lower()
        if not effective_raw:
            return None

        def _clean_target_label(value: str) -> str:
            label = str(value or "").strip().strip('"').strip("'").strip()
            if not label:
                return ""
            label = re.sub(
                r"\s+(?:in|on)\s+(?:the\s+)?"
                r"(?:top\s+left|top\s+right|bottom\s+left|bottom\s+right|left|right)\s+"
                r"(?:corner|side)(?:\s+of\s+(?:the\s+)?screen)?\b.*$",
                "",
                label,
                flags=re.IGNORECASE,
            ).strip()
            label = re.sub(
                r"\b(?:please|pls|plz|now|thanks|thank\s+you)\b",
                "",
                label,
                flags=re.IGNORECASE,
            )
            label = re.sub(r"\s+", " ", label).strip(" .,!?;:")
            if not re.search(r"[a-z0-9#]", label, flags=re.IGNORECASE):
                return ""
            words = label.split(" ")
            if len(words) > 8:
                label = " ".join(words[:8])
            if len(label) > 48:
                label = label[:48].rstrip()
            return label

        def _extract_explicit_text_target(value: str) -> str:
            raw = str(value or "").strip()
            if not raw:
                return ""
            extracted = re.sub(
                r"^(?:text\s+(?:that\s+)?(?:says|saying)\s+|text\s+)",
                "",
                raw,
                flags=re.IGNORECASE,
            ).strip()
            if extracted == raw:
                return ""
            return _clean_target_label(extracted)

        # open application imperative
        if effective_lower.startswith("open "):
            value = effective_raw[5:].strip().strip('"').strip("'").rstrip("?.!").strip()
            for tail in (" now", " please", " pls", " plz", " thanks", " thank you"):
                if value.lower().endswith(tail):
                    value = value[: -len(tail)].rstrip()
            normalized = self._normalize_app_name(value)
            if (addressed or self._is_known_app(normalized)) and not re.match(r"^https?://", value) and not os.path.exists(os.path.expanduser(value)):
                return {"tool": "open_app", "arguments": {"application": normalized}}
        # close/exit/quit application imperative
        for verb in ("close ", "exit ", "quit "):
            if effective_lower.startswith(verb):
                value = effective_raw[len(verb):].strip().strip('"').strip("'").rstrip("?.!").strip()
                for tail in (" now", " please", " pls", " plz", " thanks", " thank you"):
                    if value.lower().endswith(tail):
                        value = value[: -len(tail)].rstrip()
                if value:
                    normalized = self._normalize_app_name(value)
                    if addressed or self._is_known_app(normalized):
                        return {
                            "tool": "desktop",
                            "action": "close_application",
                            "params": {"application": normalized},
                        }
        m_stop_music = re.search(
            r"(?:^|\b)(?:stop|pause)\s+(?:the\s+)?music(?:\s+(?:in|on)\s+(.+))?$",
            effective_raw,
            flags=re.IGNORECASE,
        )
        if m_stop_music:
            app = str(m_stop_music.group(1) or "").strip().strip('"').strip("'").strip()
            if app:
                app = self._normalize_app_name(app)
                return {"tool": "desktop", "action": "stop_music", "params": {"application": app}}
            return {"tool": "desktop", "action": "stop_music", "params": {}}
        
        # "play X playlist", "start X album", "play X on spotify"
        # Enhanced pattern for playing specific content
        m_play_content = re.search(
            r"(?:^|\b)(?:play|start|put\s+on)\s+(?:the\s+)?(?:my\s+)?(.+?)\s+"
            r"(?:playlist|album|song|track|mix|station|radio)"
            r"(?:\s+(?:in|on|from)\s+(.+?))?$",
            effective_raw,
            flags=re.IGNORECASE,
        )
        if m_play_content:
            content_name = str(m_play_content.group(1) or "").strip().strip('"').strip("'").strip()
            app = str(m_play_content.group(2) or "").strip().strip('"').strip("'").strip()
            if content_name:
                # local tail-cleaning (avoid nested helper scoping issues in type checkers)
                for tail in (" now", " please", " pls", " plz", " thanks", " thank you"):
                    if content_name.lower().endswith(tail):
                        content_name = content_name[: -len(tail)].rstrip()
                params = {"playlist": content_name}
                if app:
                    params["application"] = self._normalize_app_name(app)
                return {"tool": "desktop", "action": "play_music", "params": params}
        
        # "play music", "start music", "resume music"
        m_play_music = re.search(
            r"(?:^|\b)(?:play|start|resume)\s+(?:the\s+)?music(?:\s+(?:in|on)\s+(.+))?$",
            effective_raw,
            flags=re.IGNORECASE,
        )
        if m_play_music:
            app = str(m_play_music.group(1) or "").strip().strip('"').strip("'").strip()
            if app:
                app = self._normalize_app_name(app)
                return {"tool": "desktop", "action": "play_music", "params": {"application": app}}
            return {"tool": "desktop", "action": "play_music", "params": {}}

        # "take a picture", "take a photo", "capture a photo", "snap a selfie"
        m_take_picture = re.search(
            r"(?:^|\b)(?:take|capture|snap)\s+(?:a\s+)?(?:picture|photo|selfie|image|pic)"
            r"(?:\s+(?:with|using|in|on|from)\s+(.+?))?$",
            effective_raw,
            flags=re.IGNORECASE,
        )
        if m_take_picture:
            app = str(m_take_picture.group(1) or "").strip().strip('"').strip("'").strip()
            if app:
                for tail in (" now", " please", " pls", " plz", " thanks", " thank you"):
                    if app.lower().endswith(tail):
                        app = app[: -len(tail)].rstrip()
                app = self._normalize_app_name(app)
            return {"tool": "desktop", "action": "take_picture", "params": {"application": app} if app else {}}

        # volume
        m = re.search(r"(set|change)\s+volume\s+(to\s+)?(\d{1,3})\s*%?", effective_lower)
        if m:
            try:
                level = int(m.group(3))
                return {"tool": "desktop", "action": "set_volume", "params": {"level": level}}
            except Exception:
                return None
        m2 = re.search(r"(increase|raise|turn\s+up)\s+volume\s+(to\s+)?(\d{1,3})\s*%?", effective_lower)
        if m2:
            try:
                level = int(m2.group(3))
                return {"tool": "desktop", "action": "set_volume", "params": {"level": level}}
            except Exception:
                return None
        m3 = re.search(r"(decrease|lower|turn\s+down)\s+volume\s+(to\s+)?(\d{1,3})\s*%?", effective_lower)
        if m3:
            try:
                level = int(m3.group(3))
                return {"tool": "desktop", "action": "set_volume", "params": {"level": level}}
            except Exception:
                return None
        if "increase volume" in effective_lower or "volume up" in effective_lower:
            return {"tool": "desktop", "action": "set_volume", "params": {"delta": +10}}
        if "decrease volume" in effective_lower or "volume down" in effective_lower:
            return {"tool": "desktop", "action": "set_volume", "params": {"delta": -10}}
        if "screenshot" in effective_lower or "screen shot" in effective_lower or "capture screen" in effective_lower:
            path = None
            if "desktop" in effective_lower or "save to desktop" in effective_lower or "save in desktop" in effective_lower:
                path = "~/Desktop"
            params = {"open": True}
            if path:
                params["path"] = path
            return {"tool": "desktop", "action": "take_screenshot", "params": params}
        # text with explicit color hint (must be checked before generic color routing)
        m_text_color = re.search(
            r"(move\s+(?:cursor|mouse)\s+to|click)\s+(?:the\s+)?"
            r"(?:text\s+(?:that\s+)?(?:says|saying)\s+)(.+?)\s+"
            r"(?:written\s+in|in|with)\s+"
            r"(#[0-9a-fA-F]{6}|red|green|blue|yellow|orange|purple|pink|black|white|gray|grey)\b",
            effective_lower,
        )
        if m_text_color:
            verb = m_text_color.group(1)
            label = _clean_target_label(m_text_color.group(2) or "")
            col = (m_text_color.group(3) or "").strip()
            if label:
                return {
                    "tool": "desktop",
                    "action": "move_to_text_target",
                    "params": {"text": label, "color": col, "click": "click" in verb},
                }
        # date/calendar targeting in corners
        m_date = re.search(
            r"(move\s+(?:cursor|mouse)\s+to|click)\s+(?:the\s+)?(date|calendar|time|clock)\s+(?:in\s+(?:the\s+)?)?(top\s+right|top\s+left|bottom\s+right|bottom\s+left)\s+corner(?:\s+of\s+(?:the\s+)?screen)?",
            effective_lower,
        )
        if m_date:
            verb = m_date.group(1)
            target = m_date.group(2).strip()
            corner = m_date.group(3).strip().replace(" ", "_")
            return {
                "tool": "desktop",
                "action": "move_to_icon_target",
                "params": {"name": target, "corner": corner, "click": "click" in verb},
            }
        
        # date/calendar targeting - flexible pattern without "corner" word
        m_date_flexible = re.search(
            r"(move\s+(?:cursor|mouse)\s+to|click)\s+(?:the\s+)?(date|calendar|time|clock)(?:\s+in\s+(?:the\s+)?(top\s+right|top\s+left|bottom\s+right|bottom\s+left)(?:\s+of\s+(?:the\s+)?screen)?)?",
            effective_lower,
        )
        if m_date_flexible:
            verb = m_date_flexible.group(1)
            target = m_date_flexible.group(2).strip()
            corner_match = m_date_flexible.group(3)
            corner = corner_match.strip().replace(" ", "_") if corner_match else "top_right"  # default to top_right for date
            return {
                "tool": "desktop",
                "action": "move_to_icon_target",
                "params": {"name": target, "corner": corner, "click": "click" in verb},
            }
        
        # text looking like date/calendar
        m_date_text = re.search(
            r"(move\s+(?:cursor|mouse)\s+to|click)\s+(?:the\s+)?text\s+(?:that\s+)?(?:looks\s+like|saying|says)\s+(?:a\s+)?(date|calendar|time|clock)(?:\s+in\s+(?:the\s+)?(top\s+right|top\s+left|bottom\s+right|bottom\s+left)(?:\s+of\s+(?:the\s+)?screen)?)?",
            effective_lower,
        )
        if m_date_text:
            verb = m_date_text.group(1)
            target = m_date_text.group(2).strip()
            corner_match = m_date_text.group(3)
            corner = corner_match.strip().replace(" ", "_") if corner_match else "top_right"  # default to top_right for date
            return {
                "tool": "desktop",
                "action": "move_to_text_target",
                "params": {"text": target, "corner": corner, "click": "click" in verb},
            }
        
        # element description: picture-in-picture / pip video/window/player
        m_pip = re.search(
            r"(move\s+(?:cursor|mouse)\s+to|click)\s+(?:the\s+)?(?:(?:picture\s+in\s+picture)|pip)\s+(?:video|window|player)",
            effective_lower,
        )
        if m_pip:
            verb = m_pip.group(1)
            corner = None
            mside = re.search(r"in\s+(?:the\s+)?(right|left)\s+(?:of\s+the\s+screen|side)", effective_lower)
            if mside:
                side = mside.group(1).strip().lower()
                corner = "top_right" if side == "right" else "top_left"
            return {
                "tool": "desktop",
                "action": "move_to_icon_target",
                "params": {"name": "picture in picture video", "corner": corner, "click": "click" in verb},
            }
        # color-based target movement/click
        mverb = re.search(r"(move\s+(?:cursor|mouse)\s+to|click\s+)", effective_lower)
        col_match = None
        verb = ""
        if mverb:
            verb = mverb.group(1)
            tail = effective_lower[mverb.end():]
            col_match = re.search(r"(#[0-9a-fA-F]{6}|red|green|blue|yellow|orange|purple|pink|black|white|gray|grey)\b", tail)
        if col_match:
            col = col_match.group(1)
            mcorner = re.search(r"(top\s+left|top\s+right|bottom\s+left|bottom\s+right|left|right)\s+corner", effective_lower)
            if mcorner:
                raw_corner = mcorner.group(1).strip().lower()
                corner = raw_corner.replace(" ", "_")
                if raw_corner in ("left", "right"):
                    corner = "top_left" if raw_corner == "left" else "top_right"
                return {
                    "tool": "desktop",
                    "action": "move_to_corner_color",
                    "params": {"color": col, "corner": corner, "click": "click" in verb, "tolerance": 28, "min_area": 40},
                }
            return {
                "tool": "desktop",
                "action": "move_to_color_target",
                "params": {"color": col, "click": "click" in verb, "tolerance": 32, "min_area": 160},
            }
        # icon/element description with corner
        m_icon_corner = re.search(
            r"(move\s+(?:cursor|mouse)\s+to|click)\s+(?:the\s+)?(.*?)\s+in\s+(?:the\s+)?(top\s+left|top\s+right|bottom\s+left|bottom\s+right)\s+corner",
            effective_lower,
        )
        if m_icon_corner:
            verb = m_icon_corner.group(1)
            target = m_icon_corner.group(2).strip()
            # sanitize common words around icon names
            corner = m_icon_corner.group(3).strip().replace(" ", "_")
            explicit_text_target = _extract_explicit_text_target(target)
            if explicit_text_target:
                return {
                    "tool": "desktop",
                    "action": "move_to_text_target",
                    "params": {"text": explicit_text_target, "corner": corner, "click": "click" in verb},
                }
            target = re.sub(r"^(?:icon|button)\s+", "", target).strip()
            target = re.sub(r"\s+(?:icon|button)$", "", target).strip()
            target = _clean_target_label(target)
            if target:
                return {
                    "tool": "desktop",
                    "action": "move_to_icon_target",
                    "params": {"name": target, "corner": corner, "click": "click" in verb},
                }
        
        # icon with side phrases (right/left side of screen)
        m_icon_side = re.search(
            r"(move\s+(?:cursor|mouse)\s+to|click)\s+(?:the\s+)?(?:icon\s+)?(.*?)\s+(?:in|on)\s+(?:the\s+)?(right|left)\s+(?:side|(?:of\s+(?:the\s+)?screen))",
            effective_lower,
        )
        if m_icon_side:
            verb = m_icon_side.group(1)
            target = m_icon_side.group(2).strip()
            explicit_text_target = _extract_explicit_text_target(target)
            side = m_icon_side.group(3).strip().lower()
            corner = "top_right" if side == "right" else "top_left"
            if explicit_text_target:
                return {
                    "tool": "desktop",
                    "action": "move_to_text_target",
                    "params": {"text": explicit_text_target, "corner": corner, "click": "click" in verb},
                }
            target = re.sub(r"^(?:icon|button)\s+", "", target).strip()
            target = re.sub(r"\s+(?:icon|button)$", "", target).strip()
            target = _clean_target_label(target)
            if target:
                return {
                    "tool": "desktop",
                    "action": "move_to_icon_target",
                    "params": {"name": target, "corner": corner, "click": "click" in verb},
                }

        # icon with top-of-screen phrasing
        m_icon_top = re.search(
            r"(move\s+(?:cursor|mouse)\s+to|click)\s+(?:the\s+)?(?:icon\s+)?(.*?)\s+(?:in|on)\s+(?:the\s+)?top\s+(?:of\s+(?:the\s+)?screen)?",
            effective_lower,
        )
        if m_icon_top:
            verb = m_icon_top.group(1)
            target = m_icon_top.group(2).strip()
            explicit_text_target = _extract_explicit_text_target(target)
            corner = "top_right"
            if explicit_text_target:
                return {
                    "tool": "desktop",
                    "action": "move_to_text_target",
                    "params": {"text": explicit_text_target, "corner": corner, "click": "click" in verb},
                }
            target = re.sub(r"^(?:icon|button)\s+", "", target).strip()
            target = re.sub(r"\s+(?:icon|button)$", "", target).strip()
            target = _clean_target_label(target)
            if target:
                return {
                    "tool": "desktop",
                    "action": "move_to_icon_target",
                    "params": {"name": target, "corner": corner, "click": "click" in verb},
                }
        
        mtext_direct = re.search(
            r"(move\s+(?:cursor|mouse)\s+to|click)\s+(?:the\s+)?"
            r"(?:text\s+(?:that\s+)?(?:says|saying)\s+)?"
            r"([a-z0-9#][a-z0-9# ':-]{0,120})",
            effective_lower,
        )
        if mtext_direct:
            verb = mtext_direct.group(1)
            label = _clean_target_label(mtext_direct.group(2))
            mcorner2 = re.search(r"(top\s+left|top\s+right|bottom\s+left|bottom\s+right)\s+corner", effective_lower)
            if label:
                params = {"text": label, "click": "click" in verb}
                if mcorner2:
                    params["corner"] = mcorner2.group(1).replace(" ", "_")
                return {"tool": "desktop", "action": "move_to_text_target", "params": params}
        
        # text-based target - quoted/says format (original)
        mtext = re.search(
            r"(move\s+(?:cursor|mouse)\s+to|click)\s+(?:the\s+)?(?:one\s+that\s+)?(?:says\s+([a-z0-9# ]+)|[\"']([a-z0-9# ]+)[\"'])",
            effective_lower,
        )
        if mtext:
            verb = mtext.group(1)
            label = _clean_target_label((mtext.group(2) or mtext.group(3) or "").strip())
            mcorner2 = re.search(r"(top\s+left|top\s+right|bottom\s+left|bottom\s+right)\s+corner", effective_lower)
            if label:
                params = {"text": label, "click": "click" in verb}
                if mcorner2:
                    params["corner"] = mcorner2.group(1).replace(" ", "_")
                return {"tool": "desktop", "action": "move_to_text_target", "params": params}
        if re.search(r"(looks like|shape like).*close button", effective_lower) or "icon that looks like close button" in effective_lower:
            mcorner3 = re.search(r"(top\s+left|top\s+right|bottom\s+left|bottom\s+right|left|right)\s+corner", effective_lower)
            corner = None
            if mcorner3:
                raw = mcorner3.group(1).strip().lower()
                corner = raw.replace(" ", "_")
                if raw in ("left", "right"):
                    corner = "top_left" if raw == "left" else "top_right"
            return {"tool": "desktop", "action": "move_to_shape_hint", "params": {"shape": "close", "corner": corner, "click": True}}
        # directory creation
        if re.search(r"create\s+(?:new\s+)?(?:folder|directory)", effective_lower):
            # Extract directory name and path
            name_match = re.search(r"(?:called|named)\s+([\w\-]+)", effective_lower)
            if not name_match:
                # Try to extract from end of sentence
                name_match = re.search(r"(?:folder|directory)\s+([\w\-]+)", effective_lower)
            
            dir_name = name_match.group(1) if name_match else "New Folder"
            
            # Determine path
            path = "~/Desktop"  # default to desktop
            if "desktop" in effective_lower:
                path = "~/Desktop"
            elif "documents" in effective_lower:
                path = "~/Documents"
            elif "downloads" in effective_lower:
                path = "~/Downloads"
            
            return {
                "tool": "desktop", 
                "action": "create_directory", 
                "params": {"name": dir_name, "path": path}
            }
        
        # LLM-based intelligent fallback for complex music commands
        # This catches commands that regex patterns can't handle
        llm_music_result = self._llm_parse_music_command(raw)
        if llm_music_result:
            return llm_music_result
        
        return None

    def _automation_workaround_system_context(self) -> str:
        base = (
            "Return only JSON. Build the smallest safe automation plan using only supported actions. "
            "When a request is not directly supported, decompose it into a sequence of valid actions. "
            "Output schema: {\"commands\":[...],\"notes\":\"optional short rationale\"}. "
            "Each command must be one valid automation object using one of these tools/actions: "
            "open_app(application), browser.open_page(url), browser.search(query), browser.click_selector(selector), "
            "browser.extract_content(selector), desktop.type_text(text, interval), desktop.click_at(x,y), "
            "desktop.press_hotkey(keys), desktop.move_mouse(x,y), desktop.drag_mouse(from_x,from_y,to_x,to_y), "
            "desktop.right_click(x,y), desktop.double_click(x,y), desktop.scroll(amount), "
            "desktop.move_to_color_target(color,click,tolerance,min_area), desktop.move_to_corner_color(color,corner,click), "
            "desktop.move_to_text_target(text,click,corner,color), desktop.move_to_icon_target(name,corner,click), "
            "desktop.move_to_shape_hint(shape,corner,click), desktop.take_screenshot(open,path), "
            "desktop.open_file(path), desktop.close_application(application), desktop.set_volume(level|delta), "
            "desktop.stop_music(application optional), desktop.play_music(application optional, playlist optional, query optional), desktop.create_directory(name,path), desktop.copy(), desktop.paste(), "
            "desktop.cut(), desktop.select_all(). "
            "Do not invent unknown tools/actions. Do not include markdown or prose outside JSON."
        )
        # Phase 1: inject live screen context so the planner knows what's visible
        try:
            screen_ctx = self._get_screen_state_context(lightweight=True)
            if screen_ctx:
                base += (
                    "\n\nCURRENT SCREEN CONTEXT (use this to make better decisions):\n"
                    + screen_ctx
                )
        except Exception:
            pass
        return base

    def _automation_llm_system_context(self) -> str:
        base = (
            "Return only a JSON object for a single automation command. "
            "If the user asks to open, close, exit, or quit an app, return the appropriate open_app or desktop.close_application command. "
            "If the user mentions volume up/down or set volume, return desktop.set_volume. "
            "If the user asks to stop or pause music, return desktop.stop_music with optional application name. "
            "If the user asks to play, start, or resume music, return desktop.play_music with optional application name. "
            "If the user mentions a specific playlist, album, song, or artist, include it in the 'playlist' or 'query' parameter. "
            "Example: play mind over matter playlist on spotify -> {\"tool\":\"desktop\",\"action\":\"play_music\",\"params\":{\"application\":\"Spotify\",\"playlist\":\"mind over matter\"}}. "
            "If the user asks to create a folder or directory, return desktop.create_directory. "
            "If the user asks to move or drag the mouse, or scroll, or perform copy/paste, return the matching desktop action. "
            "If the user refers to an icon or element category (e.g., 'apple icon', 'settings icon', 'close icon', 'picture in picture video', 'pip video', 'mini player', 'date', 'calendar', 'time', 'clock'), prefer desktop.move_to_icon_target with params {\"name\":\"...\",\"corner\":\"top_left|top_right|bottom_left|bottom_right\",\"click\":true/false}. "
            "If the user refers to visible text (e.g., 'text says play', 'click play'), prefer desktop.move_to_text_target with params {\"text\":\"short label\",\"corner\":\"...\",\"click\":true/false,\"color\":\"optional color hint like green or #00ff00\"}. "
            "Do not echo the entire user sentence as the text value; pick a concise target label inferred from context. "
            "Map side phrases ('on the right of the screen', 'right side') to corner 'top_right'; ('left side') to 'top_left'. "
            "Valid shapes:\n"
            '{"tool":"open_app","arguments":{"application":"App Name"}}\n'
            '{"tool":"browser","action":"open_page","params":{"url":"https://example.com"}}\n'
            '{"tool":"browser","action":"search","params":{"query":"search query"}}\n'
            '{"tool":"browser","action":"click_selector","params":{"selector":"css selector"}}\n'
            '{"tool":"browser","action":"extract_content","params":{"selector":"body"}}\n'
            '{"tool":"desktop","action":"type_text","params":{"text":"...", "interval":0.05}}\n'
            '{"tool":"desktop","action":"click_at","params":{"x":100,"y":200}}\n'
            '{"tool":"desktop","action":"press_hotkey","params":{"keys":["command","shift","p"]}}\n'
            '{"tool":"desktop","action":"move_mouse","params":{"x":100,"y":200}}\n'
            '{"tool":"desktop","action":"drag_mouse","params":{"from_x":100,"from_y":200,"to_x":300,"to_y":400}}\n'
            '{"tool":"desktop","action":"right_click","params":{"x":100,"y":200}}\n'
            '{"tool":"desktop","action":"double_click","params":{"x":100,"y":200}}\n'
            '{"tool":"desktop","action":"scroll","params":{"amount":-500}}\n'
            '{"tool":"desktop","action":"move_to_color_target","params":{"color":"red","click":false,"tolerance":40,"min_area":300}}\n'
            '{"tool":"desktop","action":"move_to_corner_color","params":{"color":"red","corner":"top_right","click":true}}\n'
            '{"tool":"desktop","action":"move_to_text_target","params":{"text":"play","click":true,"corner":"bottom_left"}}\n'
            '{"tool":"desktop","action":"move_to_text_target","params":{"text":"ollama","click":false,"color":"green"}}\n'
            '{"tool":"desktop","action":"move_to_icon_target","params":{"name":"apple icon","corner":"top_left","click":false}}\n'
            '{"tool":"desktop","action":"move_to_icon_target","params":{"name":"date","corner":"top_right","click":true}}\n'
            '{"tool":"desktop","action":"move_to_icon_target","params":{"name":"picture in picture video","corner":"top_right","click":false}}\n'
            '{"tool":"desktop","action":"take_screenshot","params":{"open":true}}\n'
            '{"tool":"desktop","action":"take_screenshot","params":{"open":true,"path":"~/Desktop"}}\n'
            '{"tool":"desktop","action":"open_file","params":{"path":"/path/to/file"}}\n'
            '{"tool":"desktop","action":"close_application","params":{"application":"App Name"}}\n'
            '{"tool":"desktop","action":"set_volume","params":{"level":75}}\n'
            '{"tool":"desktop","action":"stop_music","params":{"application":"Spotify"}}\n'
            '{"tool":"desktop","action":"stop_music","params":{}}\n'
            '{"tool":"desktop","action":"play_music","params":{"application":"Spotify"}}\n'
            '{"tool":"desktop","action":"play_music","params":{}}\n'
            '{"tool":"desktop","action":"play_music","params":{"application":"Spotify","playlist":"mind over matter"}}\n'
            '{"tool":"desktop","action":"play_music","params":{"query":"lofi beats"}}\n'
            '{"tool":"desktop","action":"create_directory","params":{"name":"FolderName","path":"~/Desktop"}}\n'
            '{"tool":"desktop","action":"copy","params":{}}\n'
            '{"tool":"desktop","action":"paste","params":{}}\n'
            '{"tool":"desktop","action":"cut","params":{}}\n'
            '{"tool":"desktop","action":"select_all","params":{}}\n'
            "Do not include markdown or commentary."
        )
        # Phase 1: inject live screen context so the planner knows what's visible
        try:
            screen_ctx = self._get_screen_state_context(lightweight=True)
            if screen_ctx:
                base += (
                    "\n\nCURRENT SCREEN CONTEXT (use this to inform your command choice):\n"
                    + screen_ctx
                )
        except Exception:
            pass
        return base

    @staticmethod
    def _parse_automation_json(text: str) -> Optional[Dict[str, Any]]:
        raw = str(text or "")
        match = re.search(r"\{[\s\S]*\}", raw)
        if not match:
            return None
        snippet = match.group(0)
        try:
            parsed = json.loads(snippet)
        except Exception:
            return None
        if not isinstance(parsed, dict):
            return None
        return parsed

    @staticmethod
    def _validate_automation_command(command: Dict[str, Any]) -> Tuple[bool, List[str]]:
        if not isinstance(command, dict):
            return False, ["Provide a JSON object with tool, action, and params."]
        tool = str(command.get("tool", "")).strip()
        action = str(command.get("action", "")).strip()
        params = command.get("params")
        if params is None:
            params = command.get("arguments", {})
        params = params if isinstance(params, dict) else {}

        if not tool:
            return False, ["Which tool should be used: open_app, browser, or desktop?"]

        if tool == "open_app":
            application = str(params.get("application", "")).strip()
            if not application:
                return False, ["Which application should be opened?"]
            return True, []

        if tool == "browser":
            if not action:
                return False, ["Which browser action: open_page, search, click_selector, extract_content?"]
            if action == "open_page":
                url = str(params.get("url", "")).strip()
                if not url:
                    return False, ["What URL should be opened?"]
                return True, []
            if action == "search":
                query = str(params.get("query", "")).strip()
                if not query:
                    return False, ["What search query should be used?"]
                return True, []
            if action == "click_selector":
                selector = str(params.get("selector", "")).strip()
                if not selector:
                    return False, ["Which CSS selector should be clicked?"]
                return True, []
            if action == "extract_content":
                return True, []
            return False, [f"Unsupported browser action '{action}'. Choose open_page, search, click_selector, extract_content."]

        if tool == "desktop":
            if not action:
                return False, [
                    "Which desktop action: type_text, click_at, press_hotkey, move_mouse, drag_mouse, right_click, double_click, scroll, take_screenshot, open_file, close_application, set_volume, stop_music, play_music, create_directory, copy, paste, cut, select_all?"
                ]
            if action == "move_to_icon_target":
                icon_name = str(params.get("name", "")).strip()
                if not icon_name:
                    return False, ["Provide icon name/description, e.g., 'apple icon' or 'settings icon'."]
                return True, []
            if action == "type_text":
                text = str(params.get("text", "")).strip()
                if not text:
                    return False, ["What text should be typed?"]
                return True, []
            if action == "click_at":
                x = params.get("x")
                y = params.get("y")
                if x is None or y is None:
                    return False, ["Provide both x and y coordinates for the click."]
                return True, []
            if action == "press_hotkey":
                keys = params.get("keys")
                if not isinstance(keys, list) or not keys:
                    return False, ["Which keys should be pressed? Example: [\"command\",\"shift\",\"p\"]."]
                return True, []
            if action == "move_mouse":
                x = params.get("x")
                y = params.get("y")
                if x is None or y is None:
                    return False, ["Provide x and y coordinates."]
                return True, []
            if action == "drag_mouse":
                fx = params.get("from_x")
                fy = params.get("from_y")
                tx = params.get("to_x")
                ty = params.get("to_y")
                if fx is None or fy is None or tx is None or ty is None:
                    return False, ["Provide from_x, from_y, to_x, to_y."]
                return True, []
            if action == "right_click":
                return True, []
            if action == "double_click":
                return True, []
            if action == "scroll":
                amount = params.get("amount")
                if amount is None:
                    return False, ["Provide scroll amount (positive or negative integer)."]
                return True, []
            if action == "move_to_shape_hint":
                shape = str(params.get("shape", "")).strip()
                if not shape:
                    return False, ["Provide a shape hint like 'close'."]
                return True, []
            if action == "move_to_color_target":
                color = str(params.get("color", "")).strip()
                if not color:
                    return False, ["Provide a color name or hex like #ff0000."]
                return True, []
            if action == "move_to_corner_color":
                color = str(params.get("color", "")).strip()
                corner = str(params.get("corner", "")).strip().lower().replace(" ", "_")
                if not color:
                    return False, ["Provide a color name or hex like #ff0000."]
                if corner not in ("top_left", "top_right", "bottom_left", "bottom_right"):
                    return False, ["Provide a valid corner: top_left, top_right, bottom_left, bottom_right."]
                return True, []
            if action == "move_to_text_target":
                text = str(params.get("text", "")).strip()
                if not text:
                    return False, ["Provide target text, e.g., 'play' or 'close'."]
                return True, []
            if action == "take_screenshot":
                return True, []
            if action == "open_file":
                path = str(params.get("path", "")).strip()
                if not path:
                    return False, ["Which file path should be opened?"]
                return True, []
            if action == "close_application":
                application = str(params.get("application", "")).strip()
                if not application:
                    return False, ["Which application should be closed?"]
                return True, []
            if action == "set_volume":
                level = params.get("level")
                delta = params.get("delta")
                if level is None and delta is None:
                    return False, ["Provide level (0-100) or delta (+/- integer)."]
                if level is not None:
                    try:
                        lv = int(level)
                        if lv < 0 or lv > 100:
                            return False, ["Level must be between 0 and 100."]
                    except Exception:
                        return False, ["Level must be an integer between 0 and 100."]
                if delta is not None:
                    try:
                        int(delta)
                    except Exception:
                        return False, ["Delta must be an integer (+/-)."]
                return True, []
            if action == "stop_music":
                return True, []
            if action == "play_music":
                return True, []
            if action == "create_directory":
                name = str(params.get("name", "")).strip()
                if not name:
                    return False, ["Directory name is required."]
                return True, []
            if action in ("copy", "paste", "cut", "select_all"):
                return True, []
            return False, [
                "Unsupported desktop action '"
                + action
                + "'. Choose type_text, click_at, press_hotkey, move_mouse, drag_mouse, right_click, double_click, scroll, take_screenshot, open_file, close_application, set_volume, stop_music, play_music, create_directory, copy, paste, cut, select_all."
            ]

        return False, [f"Unsupported tool '{tool}'. Choose open_app, browser, or desktop."]

    def _augment_automation_command_from_prompt(self, prompt: str, command: Dict[str, Any]) -> Dict[str, Any]:
        lower = (prompt or "").lower()
        tool = str(command.get("tool", "")).strip()
        action = str(command.get("action", "")).strip()
        params = command.get("params")
        if params is None:
            params = command.get("arguments", {})
        if tool == "browser" and action in ("open_page", "open_url"):
            try:
                url = str((params or {}).get("url") or "").strip().strip("`")
            except Exception:
                url = ""
            if url:
                if ("open safari" in lower or "launch safari" in lower) and "safari.app" in url.lower():
                    return {"tool": "open_app", "arguments": {"application": "Safari"}}
        if tool == "desktop" and action == "take_screenshot":
            want_desktop = any(k in lower for k in ("desktop", "save to desktop", "save in desktop"))
            if want_desktop:
                p = dict(params or {})
                p["path"] = "~/Desktop"
                command["params"] = p
        if tool == "desktop":
            if action == "move_to_text_target":
                p = dict(params or {})
                txt = str(p.get("text", "")).strip()
                if not p.get("color") and re.search(r"(written\s+in|in|with)\s+(#[0-9a-fA-F]{6}|red|green|blue|yellow|orange|purple|pink|black|white|gray|grey)\b", lower):
                    mcol = re.search(r"(#[0-9a-fA-F]{6}|red|green|blue|yellow|orange|purple|pink|black|white|gray|grey)\b", lower)
                    if mcol:
                        p["color"] = mcol.group(1)
                if len(txt) > 40:
                    mshort = re.search(r"(?:says|saying)\s+([a-z0-9# ]+)", lower)
                    if mshort:
                        p["text"] = mshort.group(1).strip()
                side = None
                if re.search(r"(right\s+of\s+the\s+screen|right\s+side)", lower):
                    side = "top_right"
                elif re.search(r"(left\s+of\s+the\s+screen|left\s+side)", lower):
                    side = "top_left"
                if side and not p.get("corner"):
                    p["corner"] = side
                command["params"] = p
            elif action in ("move_to_text_target", "move_to_icon_target"):
                if re.search(r"(picture\s+in\s+picture|pip)\s+(video|window|player)", lower):
                    click = bool((params or {}).get("click", False))
                    corner = None
                    if re.search(r"(right\s+of\s+the\s+screen|right\s+side)", lower):
                        corner = "top_right"
                    elif re.search(r"(left\s+of\s+the\s+screen|left\s+side)", lower):
                        corner = "top_left"
                    command = {"tool": "desktop", "action": "move_to_icon_target", "params": {"name": "picture in picture video", "corner": corner, "click": click}}
        return command

    def _extract_search_query(self, prompt: str) -> str:
        text = str(prompt or "").strip()
        if not text:
            return ""
        match = re.search(
            r"(?:search(?: the web)? for|search for|look up|find online|google)\s+(?P<q>.+)$",
            text,
            flags=re.IGNORECASE,
        )
        if match:
            return str(match.group("q") or "").strip().strip("\"'., ")
        if text.lower().startswith("search "):
            return text[7:].strip().strip("\"'., ")
        return ""

    def _run_web_search(self, prompt: str) -> Dict[str, Any]:
        query = self._extract_search_query(prompt)
        if not query:
            return {
                "success": False,
                "action_name": "Web search",
                "clarifications": ["What should I search for?"],
                "source": "web_search",
            }
        command = {"tool": "browser", "action": "search", "params": {"query": query}}
        result = self._svc.run_automation(action_name="Web search", command=command)
        result["source"] = "web_search"
        return result

    def _run_system_control(self, prompt: str) -> Dict[str, Any]:
        quick_cmd = self._quick_automation_command(prompt)
        if quick_cmd:
            result = self._svc.run_automation(action_name="System control", command=quick_cmd)
            result["source"] = "system_control"
            return result
        quick_seq = self._quick_automation_sequence(prompt)
        if quick_seq:
            result = self._svc._execute_automation_sequence(
                action_name="System control sequence",
                commands=quick_seq,
                source="system_control_sequence",
            )
            result["source"] = "system_control"
            return result
        fallback = self._svc.run_automation_from_prompt(prompt)
        fallback["source"] = "system_control"
        return fallback

    def _run_document_analysis(self, prompt: str, file_refs: List[str]) -> Dict[str, Any]:
        if not DOCUMENT_ANALYSIS_AVAILABLE or analyze_pdfs is None:
            return {
                "success": False,
                "action_name": "Document analysis",
                "error": "Document analysis is unavailable (missing PDF parser).",
                "clarifications": ["Install pypdf to enable document analysis."],
                "source": "document_analysis",
            }

        candidates: List[str] = []
        seen: set = set()
        for raw in file_refs or []:
            if not str(raw or "").lower().endswith(".pdf"):
                continue
            resolved = self._svc._resolve_context_path(str(raw))
            if resolved and not resolved[1]:
                path = resolved[0]
                if path not in seen:
                    candidates.append(path)
                    seen.add(path)

        for match in re.findall(r"([\\w\\-./~]+\\.pdf)", prompt or ""):
            resolved = self._svc._resolve_context_path(match)
            if resolved and not resolved[1]:
                path = resolved[0]
                if path not in seen:
                    candidates.append(path)
                    seen.add(path)

        if not candidates:
            return {
                "success": False,
                "action_name": "Document analysis",
                "clarifications": ["Provide a PDF path via @file(path/to/file.pdf)."],
                "source": "document_analysis",
            }

        max_files = self._svc._env_int("DOCUMENT_ANALYSIS_MAX_FILES", 3, 1, 20)
        candidates = candidates[:max_files]
        max_pages = self._svc._env_int("DOCUMENT_ANALYSIS_MAX_PAGES", 6, 1, 50)
        max_chars = self._svc._env_int("DOCUMENT_ANALYSIS_MAX_CHARS", 12000, 1000, 50000)
        max_sentences = self._svc._env_int("DOCUMENT_ANALYSIS_MAX_SENTENCES", 6, 2, 20)
        max_highlights = self._svc._env_int("DOCUMENT_ANALYSIS_MAX_HIGHLIGHTS", 6, 2, 20)
        max_keywords = self._svc._env_int("DOCUMENT_ANALYSIS_MAX_KEYWORDS", 10, 3, 30)
        max_output = self._svc._env_int("DOCUMENT_ANALYSIS_MAX_OUTPUT_CHARS", 6000, 1000, 20000)
        ocr_enabled = self._svc._env_bool("DOCUMENT_ANALYSIS_OCR_ENABLED", False)
        ocr_max_pages = self._svc._env_int("DOCUMENT_ANALYSIS_OCR_MAX_PAGES", 2, 1, 20)
        ocr_max_images = self._svc._env_int("DOCUMENT_ANALYSIS_OCR_MAX_IMAGES", 2, 1, 20)
        ocr_min_chars = self._svc._env_int("DOCUMENT_ANALYSIS_OCR_MIN_TEXT_CHARS", 200, 0, 5000)

        results, errors = analyze_pdfs(
            candidates,
            max_pages=max_pages,
            max_chars=max_chars,
            max_sentences=max_sentences,
            max_highlights=max_highlights,
            max_keywords=max_keywords,
            ocr_enabled=ocr_enabled,
            ocr_max_pages=ocr_max_pages,
            ocr_max_images=ocr_max_images,
            ocr_min_text_chars=ocr_min_chars,
        )
        if not results:
            return {
                "success": False,
                "action_name": "Document analysis",
                "error": "Failed to analyze PDFs.",
                "metadata": {"errors": errors},
                "source": "document_analysis",
            }

        lines: List[str] = []
        for res in results:
            file_path = str(res.get("file", "") or "")
            if file_path.startswith(self._svc._project_root):
                file_path = os.path.relpath(file_path, self._svc._project_root)
            lines.append(f"File: {file_path}")
            summary_text = str(res.get("summary", "") or "").strip()
            if summary_text:
                lines.append(f"Summary: {summary_text}")
            headings = res.get("headings") or []
            if headings:
                lines.append("Headings: " + "; ".join(str(h) for h in headings[:8]))
            highlights = res.get("highlights") or []
            if highlights:
                lines.append("Highlights: " + "; ".join(str(h) for h in highlights[:max_highlights]))
            keywords = res.get("keywords") or []
            if keywords:
                lines.append("Keywords: " + ", ".join(str(k) for k in keywords[:max_keywords]))
            if res.get("ocr_used"):
                lines.append("OCR: used")
            pages = res.get("page_count")
            chars = res.get("chars")
            if pages is not None or chars is not None:
                lines.append(f"Pages: {pages}, Chars: {chars}")
            lines.append("")

        if errors:
            failed_parts = [f"{os.path.basename(k)}: {v}" for k, v in errors.items()]
            lines.append("Failed files: " + "; ".join(failed_parts))

        result_text = "\n".join(lines).strip()
        if len(result_text) > max_output:
            result_text = result_text[:max_output].rstrip() + "..."
        return {
            "success": True,
            "action_name": "Document analysis",
            "result": result_text,
            "metadata": {
                "files": [r.get("file") for r in results],
                "errors": errors,
            },
            "source": "document_analysis",
        }

    @staticmethod
    def _automation_clarifications(command: Optional[Dict[str, Any]]) -> List[str]:
        if command is None:
            return [
                "What kind of action do you want: open app, close app, stop music, open URL, search, click, extract, type, click at, hotkey, screenshot, or open file?",
                "Provide the exact target (app name, URL, selector, text, coordinates, key combo, or file path).",
            ]
        ok, clarifications = SecretaryService._validate_automation_command(command)
        return clarifications if not ok else []

    # ------------------------------------------------------------------
    # Persona
    # ------------------------------------------------------------------
    def get_persona_values(self, username: str) -> Dict[str, float]:
        manager = self._svc._get_persona_manager(username=username)
        values: Dict[str, float] = {}
        for traits in self._svc.TRAIT_GROUPS.values():
            for trait in traits:
                values[trait] = float(getattr(manager.profile, trait))
        return values

    @staticmethod
    def compose_instruction_from_values(values: Dict[str, float]) -> str:
        if PersonaManager is not None and hasattr(PersonaManager, "compose_instruction_from_values"):
            try:
                return str(PersonaManager.compose_instruction_from_values(values))
            except Exception:
                pass
        return "You are neutral, helpful, and adaptive."

    def preview_persona(self, values: Dict[str, Any]) -> Dict[str, Any]:
        normalized: Dict[str, float] = {}
        defaults = self._svc.default_persona_values()
        for trait, default_value in defaults.items():
            raw = values.get(trait, default_value)
            try:
                cast = float(raw)
            except Exception:
                cast = default_value
            normalized[trait] = min(max(cast, 0.0), 1.0)
        instruction = self.compose_instruction_from_values(normalized)
        return {"values": normalized, "instruction": instruction}

    def load_persona(self, username: str) -> Dict[str, Any]:
        values = self.get_persona_values(username=username)
        manager = self._svc._get_persona_manager(username=username)
        instruction = manager.get_system_instruction()
        self._svc._append_activity("Persona profile loaded.", level="success")
        return {"username": manager.username, "values": values, "instruction": instruction}

    def save_persona(self, username: str, values: Dict[str, Any]) -> Dict[str, Any]:
        manager = self._svc._get_persona_manager(username=username)
        preview = self.preview_persona(values)
        normalized_values = preview["values"]

        for trait, target_value in normalized_values.items():
            current_value = float(getattr(manager.profile, trait))
            delta = target_value - current_value
            if abs(delta) > 1e-6:
                manager.update_trait(trait, delta)

        instruction = manager.get_system_instruction()
        self._svc._append_activity("Persona profile saved.", level="success")
        return {
            "username": manager.username,
            "values": normalized_values,
            "instruction": instruction,
        }

    # ------------------------------------------------------------------
    # Logs
    # ------------------------------------------------------------------
    def refresh_logs(self, limit: int = 50) -> Dict[str, Any]:
        try:
            clean_limit = int(limit)
        except Exception as exc:
            raise ValueError("Log row count must be a number.") from exc
        clean_limit = max(1, min(clean_limit, 1000))

        session = get_sync_session()
        try:
            rows = session.query(Log).order_by(Log.created_at.desc()).limit(clean_limit).all()
            rendered: List[Dict[str, Any]] = []
            for row in rows:
                rendered.append(
                    {
                        "time": row.created_at.isoformat() if row.created_at else "",
                        "level": (row.level or "info").upper(),
                        "message": row.message,
                        "metadata": row.extra_metadata,
                    }
                )
        finally:
            session.close()

        self._svc._append_activity("Log refresh complete.")
        return {"rows": rendered, "count": len(rendered)}

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def shutdown(self) -> Dict[str, Any]:
        if self._svc._closing:
            return {"closed": True}
        self._svc._closing = True

        try:
            self._svc.stop_voice_interaction()
        except Exception:
            pass

        try:
            self._svc.stop_event_bus()
        except Exception:
            pass

        try:
            dispatcher = self._svc._get_dispatcher()
            if dispatcher and dispatcher.browser:
                dispatcher.browser.close()
        except Exception:
            pass

        try:
            from app.automation.chrome_agent_driver import shutdown_chrome_agent_session

            shutdown_chrome_agent_session()
        except Exception:
            pass

        self._svc._append_activity("Electron bridge service shutdown complete.")
        return {"closed": True}
        

_SECRETARY_AGENTMANAGER_COMPAT_METHODS = (
    "_adapt_persona_from_automation_payload",
    "_assistant_llm_label",
    "_assistant_model_label",
    "_augment_automation_command_from_prompt",
    "_automation_clarifications",
    "_automation_llm_system_context",
    "_automation_workaround_system_context",
    "_complexity_score",
    "_context_pressure",
    "_filter_valid_automation_commands",
    "_generate_automation_from_gemini",
    "_generate_automation_from_ollama",
    "_generate_workaround_sequence_from_gemini",
    "_generate_workaround_sequence_from_ollama",
    "_is_cloud_preferred_prompt",
    "_is_complex_task",
    "_is_known_app",
    "_llm_parse_music_command",
    "_maybe_learn_template",
    "_normalize_app_name",
    "_normalize_prompt_for_automation",
    "_parse_env_float",
    "_parse_env_int",
    "_parse_automation_json",
    "_parse_automation_sequence_json",
    "_pick_assistant_llm",
    "_run_document_analysis",
    "_run_system_control",
    "_run_web_search",
    "_should_route_to_cloud",
    "_validate_automation_command",
    "_build_system_profile",
    "_detect_ram_gb",
    "_detect_gpu_vram_gb",
    "_parse_model_size_b",
)

for _method_name in _SECRETARY_AGENTMANAGER_COMPAT_METHODS:
    if _method_name not in SecretaryService.__dict__ and _method_name in AgentManager.__dict__:
        setattr(SecretaryService, _method_name, AgentManager.__dict__[_method_name])
