from __future__ import annotations

import json
import queue
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import calendar
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.automation.dispatcher import ActionDispatcher
from app.automation.registry import set_threshold_override, clear_threshold_override
from app.check_bedrock import check_database, check_llm, check_vector_store
from app.core.event_bus import EventBus
from app.database import AssistantMemory, AssistantSetting, Log, get_sync_session, log_event
from app.llm_client import AssistantLLM, GenerationInterrupted, GeminiClient, OllamaClient
try:
    from app.memory_manager import MemoryManager

    MEMORY_MANAGER_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:  # pragma: no cover - runtime environment dependent
    MemoryManager = None  # type: ignore[assignment]
    MEMORY_MANAGER_IMPORT_ERROR = exc

try:
    from app.perception.audio import DragonEar
    DRAGONEAR_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:  # pragma: no cover - runtime environment dependent
    DragonEar = None
    DRAGONEAR_IMPORT_ERROR = exc

try:
    from app.persona.engine import PersonaManager
    PERSONA_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:  # pragma: no cover - runtime environment dependent
    PersonaManager = None  # type: ignore[assignment]
    PERSONA_IMPORT_ERROR = exc

try:
    from app.persona.behavior_loop import BehaviorAnalyzer
    BEHAVIOR_ANALYZER_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:  # pragma: no cover - runtime environment dependent
    BehaviorAnalyzer = None  # type: ignore[assignment]
from app.gui.routing.classifier import classify_intent
from app.gui.routing.classifier import classify_intent, classify_high_level_intent_lightweight
from app.gui.routing.capability_engine import compute_capability_scores
from app.gui.routing.decision_engine import decide_route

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
    from app.automation.wait_conditions import (
        WaitResult,
        wait_for_text,
        wait_for_app,
        wait_for_change,
        assert_text_visible,
        assert_app_active,
    )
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
from dataclasses import dataclass, field

EventEmitter = Callable[[str, Dict[str, Any]], None]


class SecretaryService:
    DEFAULT_EVENT_TYPES = ("USER_SPOKE", "LLM_REPLIED", "ACTION_EXECUTED")
    ASSISTANT_HISTORY_LIMIT = 200
    ASSISTANT_CONTEXT_WINDOW = 32
    ASSISTANT_UI_HISTORY_WINDOW = 60
    ASSISTANT_MEMORY_SNIPPET_LIMIT = 6
    ASSISTANT_MEMORY_CONTEXT_CHAR_LIMIT = 1400
    ASSISTANT_FILE_CONTEXT_MAX_FILES = 4
    ASSISTANT_FILE_CONTEXT_MAX_CHARS = 6000
    ASSISTANT_FILE_CONTEXT_FILE_MAX_CHARS = 2500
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
    ASSISTANT_SEMANTIC_MEMORY_ENABLED = True
    ASSISTANT_SEMANTIC_TOP_K = 6
    ASSISTANT_SEMANTIC_MIN_SCORE = 0.35
    ASSISTANT_SEMANTIC_BOOTSTRAP_LIMIT = 300
    ASSISTANT_SEMANTIC_MEMORY_KINDS: Tuple[str, ...] = ("fact", "summary", "chat")
    EVENT_BUS_AUTO_START_DEFAULT = True
    ONBOARDING_REQUIRED_FIELDS: Tuple[str, ...] = ("name", "goals", "routine", "focus", "tone")
    ONBOARDING_PROFILE_DEFAULT_TONE = "friendly"
    ONBOARDING_PROFILE_MAX_CHARS = 1400
    ONBOARDING_TONE_MAX_CHARS = 80
    VOICE_ACCESS_KEY_SETTING_KEY = "voice_picovoice_key"
    ROUTING_DEBUG_SETTING_KEY = "assistant_routing_debug"
    AUTOMATION_TEMPLATES_SETTING_KEY = "automation_templates"
    PERSONA_MODE_SETTING_KEY = "assistant_persona_mode"
    TTS_BACKEND_VALUES: Tuple[str, ...] = ("auto", "coqui", "system", "none")
    TTS_BACKEND_DEFAULT = "auto"
    TTS_COQUI_MODEL_DEFAULT = "tts_models/en/vctk/vits"
    TTS_ACTIVATION_MESSAGE_DEFAULT = "Voice assistant activated and listening."
    TTS_MAX_CHARS = 800
    TTS_STREAM_MIN_CHARS = 60
    TTS_STREAM_MAX_CHARS = 220
    TTS_STREAM_MIN_SECONDS = 1.2
    MEMORY_KIND_VALUES = ("chat", "fact", "summary")
    MEMORY_SOURCE_VALUES = ("gui", "voice", "memory")
    MEMORY_UNRESTRICTED_SETTING_KEY = "assistant_memory_unrestricted"
    MEMORY_CATEGORY_ORDER = (
        "identity",
        "preferences",
        "goals",
        "work",
        "projects",
        "schedule",
        "relationships",
        "location",
        "health",
        "finance",
        "habits",
        "profile",
    )
    MEMORY_CATEGORY_KEYWORDS: Dict[str, Tuple[str, ...]] = {
        "identity": ("my name is", "call me", "i am ", "i'm ", "years old", "age "),
        "preferences": ("i like", "i love", "i prefer", "favorite", "favourite", "i dislike", "i hate"),
        "goals": ("i want", "my goal", "i plan", "i'm trying", "i am trying", "i need to"),
        "work": ("i work", "my job", "my role", "my company", "client", "startup", "team"),
        "projects": ("project", "repository", "repo", "codebase", "build", "shipping", "feature"),
        "schedule": ("today", "tomorrow", "this week", "deadline", "meeting", "calendar", "schedule"),
        "relationships": (
            "my wife",
            "my husband",
            "my girlfriend",
            "my boyfriend",
            "my friend",
            "my family",
            "my mom",
            "my dad",
        ),
        "location": ("i live", "based in", "i am from", "i'm from", "located in"),
        "health": ("allergy", "medical", "diet", "sleep", "exercise", "medication", "health"),
        "finance": ("budget", "salary", "income", "expenses", "spend", "cost"),
        "habits": ("i usually", "i often", "i always", "i never", "routine", "habit"),
    }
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
        self._closing = False

        self.ollama = OllamaClient(timeout=120)
        self.llm = AssistantLLM()
        self._assistant_llm_mode = str(os.getenv("ASSISTANT_LLM_PROVIDER", "ollama")).strip().lower() or "ollama"
        self._assistant_cloud_provider = (
            str(os.getenv("ASSISTANT_LLM_CLOUD", "gemini")).strip().lower() or "gemini"
        )
        self._assistant_routing_debug = self._env_bool("ASSISTANT_ROUTING_DEBUG", False)
        self.local_llm = AssistantLLM(provider="ollama")
        self.cloud_llm = AssistantLLM(provider=self._assistant_cloud_provider)
        try:
            self._system_profile = self._build_system_profile()
        except Exception:
            self._system_profile = {
                "ram_gb": 0,
                "gpu_vram_gb": 0,
                "model_size_b": 0,
                "tokens_per_sec": None,
                "capability_level": 0,
            }
        self.dispatcher: Optional[ActionDispatcher] = None
        self.event_bus: Optional[EventBus] = None
        self.event_callbacks: Dict[str, Callable[[dict], None]] = {}
        self.persona_manager: Optional[PersonaManager] = None
        self._persona_username: str = "default"
        self._behavior_analyzer: Optional[BehaviorAnalyzer] = None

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

        self._assistant_running = False
        self._assistant_use_persona = True
        self._assistant_persona_mode = normalize_persona_mode(
            os.getenv("ASSISTANT_PERSONA_MODE", PERSONA_MODE_DEFAULT)
        )
        self._last_assistant_response = ""
        self._assistant_cancel_event = threading.Event()
        self._assistant_history: List[Dict[str, Any]] = []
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
        self._assistant_semantic_memory: Optional["MemoryManager"] = None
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
        kind = str(value or "chat").strip().lower() or "chat"
        if kind not in cls.MEMORY_KIND_VALUES:
            return "chat"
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
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                payload = handle.read(max_chars + 1)
        except Exception as exc:
            self._append_activity(f"Failed to read file {path}: {exc}", level="warning")
            return ""
        if len(payload) > max_chars:
            payload = payload[:max_chars].rstrip()
            payload = f"{payload}\n[truncated]"
        return payload.strip()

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
        text = cls._collapse_text(value).lower()
        if not text:
            return []
        categories: List[str] = []
        for category in cls.MEMORY_CATEGORY_ORDER:
            keywords = cls.MEMORY_CATEGORY_KEYWORDS.get(category, ())
            if keywords and any(keyword in text for keyword in keywords):
                categories.append(category)
        if not categories and re.search(r"\b(i|i'm|i am|my|me)\b", text):
            categories.append("profile")
        return categories[:4]

    @classmethod
    def _extract_structured_facts(cls, prompt: str) -> List[Tuple[str, List[str]]]:
        segments = re.split(r"[\n\r\.!?;]+", prompt or "")
        facts: List[Tuple[str, List[str]]] = []
        seen: set[str] = set()
        for segment in segments:
            clean = cls._collapse_text(segment)
            if len(clean) < 8:
                continue
            lowered = clean.lower()
            if lowered.startswith(
                (
                    "can you",
                    "could you",
                    "would you",
                    "please ",
                    "what ",
                    "when ",
                    "where ",
                    "why ",
                    "how ",
                    "do you",
                )
            ):
                continue
            if "?" in clean:
                continue
            if not re.search(r"\b(i|i'm|i am|my|me)\b", lowered):
                continue
            normalized = re.sub(r"\s+", " ", lowered)
            if normalized in seen:
                continue
            seen.add(normalized)
            categories = cls._categorize_text(clean)
            if not categories:
                continue
            facts.append((clean[:260], categories))
            if len(facts) >= 6:
                break
        return facts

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
        importance = 0
        try:
            importance = int(metadata.get("importance", 0))
        except Exception:
            importance = 0
        return {
            "id": row.id,
            "role": role,
            "content": content,
            "source": source,
            "memory_kind": memory_kind,
            "categories": categories,
            "summary_key": summary_key,
            "importance": max(0, importance),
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

    def _get_semantic_memory_manager(self) -> Optional["MemoryManager"]:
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
        manager: PersonaManager,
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
            role = str(item.get("role", "")).strip().lower()
            source = str(item.get("source", "gui")).strip().lower() or "gui"
            memory_kind = self._normalize_memory_kind(item.get("memory_kind", "chat"))
            content = str(item.get("content", "")).strip()
            if role not in ("user", "assistant", "system") or not content:
                continue
            if memory_kind != "chat" or source == "memory":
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
            and self._normalize_memory_kind(item.get("memory_kind", "chat")) == "chat"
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
        with self._activity_lock:
            activity_tail = self._activity[-250:]
        with self._pending_voice_lock:
            pending_count = len(self._pending_voice_prompts)
        with self._assistant_lock:
            assistant_running = self._assistant_running
        with self._assistant_history_lock:
            history_messages = len(self._assistant_history)
        ui_history = self.get_recent_assistant_history(limit=self.ASSISTANT_UI_HISTORY_WINDOW)
        onboarding_state = self.get_onboarding_profile()

        return {
            "health": self._last_health_results.copy(),
            "runtime": self.get_runtime_metrics(),
            "activity": activity_tail,
            "assistant": {
                "base_url": (
                    f"hybrid(local={self.local_llm.base_url},cloud={self.cloud_llm.base_url})"
                    if self._assistant_llm_mode == "hybrid"
                    else (self.cloud_llm.base_url if self._assistant_llm_mode == "cloud" else self.local_llm.base_url)
                ),
                "model": (
                    f"local={self.local_llm.model},cloud={self.cloud_llm.model}"
                    if self._assistant_llm_mode == "hybrid"
                    else (self.cloud_llm.model if self._assistant_llm_mode == "cloud" else self.local_llm.model)
                ),
                "provider": self._assistant_llm_mode,
                "capability_level": self._system_profile.get("capability_level"),
                "routing_debug": self._assistant_routing_debug,
                "running": assistant_running,
                "use_persona": self._assistant_use_persona,
                "persona_mode": self._assistant_persona_mode,
                "persona_modes": self._available_persona_modes(),
                "last_response": self._last_assistant_response,
                "history_messages": history_messages,
                "recent_history": ui_history,
                "memory_persistent": self._assistant_memory_enabled,
                "semantic_memory_enabled": self._assistant_semantic_memory_enabled,
            },
            "voice": {
                "running": self._voice_running,
                "status": self._voice_status,
                "pending_count": pending_count,
                "auto_send": self._voice_auto_send,
                "speak_reply": self._voice_speak_reply,
                "tts_backend": self._tts_backend,
                "announce_on_start": self._voice_announce_on_start,
            },
            "persona_defaults": self.default_persona_values(),
            "onboarding": onboarding_state,
        }

    def set_assistant_options(
        self,
        use_persona: Optional[bool] = None,
        routing_debug: Optional[bool] = None,
        memory_unrestricted: Optional[bool] = None,
        persona_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        if use_persona is not None:
            self._assistant_use_persona = bool(use_persona)
        if routing_debug is not None:
            self._assistant_routing_debug = bool(routing_debug)
            if self._assistant_settings_enabled:
                self._set_assistant_setting(
                    self.ROUTING_DEBUG_SETTING_KEY,
                    "true" if self._assistant_routing_debug else "false",
                )
        if memory_unrestricted is not None:
            self._assistant_memory_unrestricted = bool(memory_unrestricted)
            if self._assistant_settings_enabled:
                self._set_assistant_setting(
                    self.MEMORY_UNRESTRICTED_SETTING_KEY,
                    "true" if self._assistant_memory_unrestricted else "false",
                )
        if persona_mode is not None:
            self._assistant_persona_mode = normalize_persona_mode(persona_mode)
            if self._assistant_settings_enabled:
                self._set_assistant_setting(
                    self.PERSONA_MODE_SETTING_KEY,
                    self._assistant_persona_mode,
                )
        return {
            "use_persona": self._assistant_use_persona,
            "routing_debug": self._assistant_routing_debug,
            "memory_unrestricted": self._assistant_memory_unrestricted,
            "persona_mode": self._assistant_persona_mode,
            "persona_modes": self._available_persona_modes(),
        }

    def get_recent_assistant_history(self, limit: int = 60) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        if not self._assistant_memory_enabled:
            return self._recent_history_from_memory(safe_limit)

        cache_rows = self._get_memory_cache_snapshot()[-safe_limit:]
        history_rows: List[Dict[str, Any]] = []
        for row in cache_rows:
            role = str(row.get("role", "")).strip().lower()
            content = str(row.get("content", "")).strip()
            if role not in ("user", "assistant", "system") or not content:
                continue
            source = self._normalize_memory_source(row.get("source", "gui"))
            memory_kind = self._normalize_memory_kind(row.get("memory_kind", "chat"))
            if memory_kind != "chat" or source == "memory":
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

    def list_assistant_memory(
        self,
        limit: int = 200,
        search: str = "",
        role: Optional[str] = None,
        source: Optional[str] = None,
        memory_kind: Optional[str] = None,
        category: Optional[str] = None,
    ) -> Dict[str, Any]:
        safe_limit = max(1, min(int(limit), 1000))
        clean_search = (search or "").strip()
        clean_role = (role or "").strip().lower()
        clean_source = (source or "").strip().lower()
        clean_kind = (memory_kind or "").strip().lower()
        clean_category = re.sub(r"[^a-z0-9_]+", "_", (category or "").strip().lower()).strip("_")

        if clean_role and clean_role not in ("user", "assistant", "system"):
            raise ValueError("role must be one of: user, assistant, system")
        if clean_source and clean_source not in self.MEMORY_SOURCE_VALUES:
            raise ValueError("source must be one of: gui, voice, memory")
        if clean_kind and clean_kind not in self.MEMORY_KIND_VALUES:
            raise ValueError("memory_kind must be one of: chat, fact, summary")

        if not self._assistant_memory_enabled:
            rows = self._recent_history_from_memory(limit=safe_limit)
            filtered: List[Dict[str, Any]] = []
            for idx, row in enumerate(reversed(rows), start=1):
                row_role = str(row.get("role", "")).strip().lower()
                row_source = self._normalize_memory_source(row.get("source", "gui"))
                row_content = str(row.get("content", ""))
                row_kind = "chat"
                row_categories = self._categorize_text(row_content) if row_role == "user" else []
                if clean_role and row_role != clean_role:
                    continue
                if clean_source and row_source != clean_source:
                    continue
                if clean_kind and row_kind != clean_kind:
                    continue
                if clean_category and clean_category not in row_categories:
                    continue
                if clean_search and clean_search.lower() not in row_content.lower():
                    continue
                filtered.append(
                    {
                        "id": None,
                        "local_id": idx,
                        "role": row_role,
                        "source": row_source,
                        "memory_kind": row_kind,
                        "categories": row_categories,
                        "summary_key": "",
                        "importance": 0,
                        "content": row_content,
                        "preview": row_content[:220],
                        "created_at": str(row.get("timestamp", "")),
                        "timestamp": str(row.get("timestamp", "")),
                        "mentioned_dates": self._extract_mentioned_dates(row_content),
                        "first_seen": "",
                        "last_seen": "",
                        "metadata": {"source": row_source, "memory_kind": row_kind, "categories": row_categories},
                    }
                )
            return {"items": filtered, "count": len(filtered), "persistent": False}

        snapshot = self._get_memory_cache_snapshot()
        fact_seen: Dict[str, Dict[str, datetime]] = {}
        for row in snapshot:
            row_kind = self._normalize_memory_kind(row.get("memory_kind", "chat"))
            if row_kind != "fact":
                continue
            content = self._collapse_text(str(row.get("content", "")))
            if not content:
                continue
            norm = re.sub(r"\s+", " ", content.lower())
            ts = self._parse_datetime(row.get("timestamp")) or self._parse_datetime(
                (row.get("metadata") or {}).get("timestamp")
                if isinstance(row.get("metadata"), dict)
                else None
            )
            if ts is None:
                ts = row.get("created_at") if isinstance(row.get("created_at"), datetime) else None
            if ts is None:
                continue
            if norm not in fact_seen:
                fact_seen[norm] = {"first": ts, "last": ts}
            else:
                fact_seen[norm]["first"] = min(fact_seen[norm]["first"], ts)
                fact_seen[norm]["last"] = max(fact_seen[norm]["last"], ts)

        rows = list(reversed(snapshot))
        items: List[Dict[str, Any]] = []
        for row in rows:
            row_role = str(row.get("role", "")).strip().lower()
            row_source = self._normalize_memory_source(row.get("source", "gui"))
            row_kind = self._normalize_memory_kind(row.get("memory_kind", "chat"))
            row_categories = self._normalize_memory_categories(row.get("categories", []))
            row_content = str(row.get("content", "")).strip()
            if row_role not in ("user", "assistant", "system") or not row_content:
                continue
            if clean_role and row_role != clean_role:
                continue
            if clean_source and row_source != clean_source:
                continue
            if clean_kind and row_kind != clean_kind:
                continue
            if clean_category and clean_category not in row_categories:
                continue
            if clean_search and clean_search.lower() not in row_content.lower():
                continue
            created_at = row.get("created_at")
            ts = self._parse_datetime(row.get("timestamp")) or self._parse_datetime(
                (row.get("metadata") or {}).get("timestamp")
                if isinstance(row.get("metadata"), dict)
                else None
            )
            if ts is None:
                ts = created_at if isinstance(created_at, datetime) else None
            timestamp_str = self._format_datetime(ts)
            mentioned_dates = row.get("mentioned_dates")
            if not isinstance(mentioned_dates, list):
                mentioned_dates = (
                    (row.get("metadata") or {}).get("mentioned_dates")
                    if isinstance(row.get("metadata"), dict)
                    else []
                )
            if not isinstance(mentioned_dates, list):
                mentioned_dates = []
            if not mentioned_dates:
                mentioned_dates = self._extract_mentioned_dates(row_content)
            try:
                row_importance = int(row.get("importance", 0) or 0)
            except Exception:
                row_importance = 0
            first_seen = ""
            last_seen = ""
            if row_kind == "fact":
                norm = re.sub(r"\s+", " ", row_content.lower())
                seen = fact_seen.get(norm)
                if seen:
                    first_seen = self._format_datetime(seen.get("first"))
                    last_seen = self._format_datetime(seen.get("last"))
            items.append(
                {
                    "id": row.get("id"),
                    "role": row_role,
                    "source": row_source,
                    "memory_kind": row_kind,
                    "categories": row_categories,
                    "summary_key": str(row.get("summary_key", "")).strip().lower(),
                    "importance": row_importance,
                    "content": row_content,
                    "preview": row_content[:220],
                    "created_at": created_at.isoformat() if isinstance(created_at, datetime) else "",
                    "timestamp": timestamp_str,
                    "mentioned_dates": mentioned_dates,
                    "first_seen": first_seen,
                    "last_seen": last_seen,
                    "metadata": row.get("metadata") if isinstance(row.get("metadata"), dict) else {},
                }
            )
            if len(items) >= safe_limit:
                break
        return {"items": items, "count": len(items), "persistent": True}

    def delete_assistant_memory_entry(self, memory_id: int) -> Dict[str, Any]:
        try:
            clean_id = int(memory_id)
        except Exception as exc:
            raise ValueError("memory_id must be an integer") from exc
        if clean_id <= 0:
            raise ValueError("memory_id must be a positive integer")
        if not self._assistant_memory_enabled:
            return {"deleted": False, "memory_id": clean_id, "persistent": False}

        session = get_sync_session()
        try:
            deleted = (
                session.query(AssistantMemory)
                .filter(
                    AssistantMemory.user_key == self._assistant_memory_user,
                    AssistantMemory.id == clean_id,
                )
                .delete(synchronize_session=False)
            )
            session.commit()
        except Exception as exc:
            session.rollback()
            self._assistant_memory_enabled = False
            self._append_activity(f"Assistant memory delete failed: {exc}", level="error")
            return {"deleted": False, "memory_id": clean_id, "persistent": False}
        finally:
            session.close()

        if deleted:
            with self._assistant_memory_cache_lock:
                self._assistant_memory_cache = [
                    row for row in self._assistant_memory_cache if int(row.get("id") or -1) != clean_id
                ]
            self._delete_semantic_memory_entry_async(clean_id)
            self._refresh_last_assistant_response_from_cache()
            self._append_activity(f"Assistant memory entry deleted: #{clean_id}")
        else:
            self._append_activity(f"Assistant memory entry not found: #{clean_id}")
        return {"deleted": bool(deleted), "memory_id": clean_id, "persistent": True}

    def clear_assistant_memory(self) -> Dict[str, Any]:
        if not self._assistant_memory_enabled:
            with self._assistant_memory_cache_lock:
                self._assistant_memory_cache = []
            self._clear_semantic_memory_async()
            self._assistant_last_summary_user_count = 0
            with self._onboarding_profile_lock:
                self._onboarding_profile = self._empty_onboarding_profile()
                self._onboarding_completed = False
            return {"cleared": True, "deleted_count": 0, "persistent": False}

        session = get_sync_session()
        try:
            deleted_count = (
                session.query(AssistantMemory)
                .filter(AssistantMemory.user_key == self._assistant_memory_user)
                .delete(synchronize_session=False)
            )
            session.commit()
        except Exception as exc:
            session.rollback()
            self._assistant_memory_enabled = False
            self._append_activity(f"Assistant memory clear failed: {exc}", level="error")
            return {"cleared": False, "deleted_count": 0, "persistent": False}
        finally:
            session.close()

        with self._assistant_memory_cache_lock:
            self._assistant_memory_cache = []
        with self._assistant_history_lock:
            self._assistant_history = []
        self._clear_semantic_memory_async()
        self._assistant_last_summary_user_count = 0
        with self._onboarding_profile_lock:
            self._onboarding_profile = self._empty_onboarding_profile()
            self._onboarding_completed = False
        self._refresh_last_assistant_response_from_cache()
        self._append_activity("All long-term assistant memory was deleted.")
        return {"cleared": True, "deleted_count": int(deleted_count), "persistent": True}

    def reset_assistant_session(self) -> Dict[str, Any]:
        with self._assistant_history_lock:
            self._assistant_history = []
        self._last_assistant_response = ""
        self._append_activity("Assistant session context cleared. Long-term memory preserved.")
        return {"cleared": True, "memory_preserved": True}

    def clear_assistant_context(self) -> Dict[str, Any]:
        session_result = self.reset_assistant_session()
        store_result = self.clear_assistant_memory()
        return {
            "cleared": bool(session_result.get("cleared")),
            "store_cleared": bool(store_result.get("cleared") and store_result.get("persistent")),
            "deleted_count": int(store_result.get("deleted_count", 0)),
        }

    def capture_memory_from_chat(self, prompt: str, persona_role: Optional[str] = None) -> Dict[str, Any]:
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            raise ValueError("Prompt is required.")
        role_hint = str(persona_role or "").strip().lower()
        if role_hint not in ("therapist", "friend", "coach", "assistant", ""):
            role_hint = "assistant"
        guidance = ""
        if role_hint == "therapist":
            guidance = "Categories: wellbeing, triggers, coping, goals."
        elif role_hint == "friend":
            guidance = "Categories: preferences, hobbies, favorites, routines."
        elif role_hint == "coach":
            guidance = "Categories: skills, goals, progress, plans."
        else:
            guidance = "Categories: preferences, bio, work, goals."
        system_context = (
            "Extract structured, concise facts about the USER from the given message.\n"
            "Return ONLY JSON array: [{\"content\":\"...\",\"categories\":[\"...\"],\"importance\":1-3}].\n"
            "Keep each fact short (<=160 chars). "
            + (
                "Include all details; local-only second brain. "
                if self._assistant_memory_unrestricted
                else "Avoid private secrets/credentials. "
            )
            + guidance
        )
        try:
            chunks: List[str] = []
            for chunk in self.local_llm.generate_response(
                clean_prompt,
                system_context=system_context,
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 4000:
                    break
            raw = "".join(chunks).strip()
        except Exception as exc:
            return {"saved": 0, "error": str(exc)}
        match = re.search(r"\[[\s\S]*\]", raw)
        if not match and not self._assistant_memory_unrestricted:
            return {"saved": 0, "error": "Model did not return JSON array."}
        if not match and self._assistant_memory_unrestricted:
            cats = self._categorize_text(clean_prompt) or ["profile"]
            self._persist_assistant_memory(
                role="system",
                content=self._collapse_text(clean_prompt),
                source="memory",
                memory_kind="fact",
                categories=cats,
                importance=2,
                summary_key="",
            )
            self._append_activity("Captured 1 raw memory fact from chat.", level="success")
            self._emit("runtime_metrics", self.get_runtime_metrics())
            return {"saved": 1, "facts": [{"content": clean_prompt, "categories": cats, "importance": 2}], "persona_role": role_hint or "assistant"}
        snippet = match.group(0)
        try:
            data = json.loads(snippet)
        except Exception as exc:
            return {"saved": 0, "error": f"Invalid JSON: {exc}"}
        if not isinstance(data, list):
            return {"saved": 0, "error": "Expected a JSON array."}
        saved = 0
        facts: List[Dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            content = str(item.get("content", "")).strip()
            if not content:
                continue
            cats = item.get("categories", [])
            categories = self._normalize_memory_categories(cats if isinstance(cats, list) else [])
            try:
                importance = int(item.get("importance", 1) or 1)
            except Exception:
                importance = 1
            self._persist_assistant_memory(
                role="system",
                content=self._collapse_text(content),
                source="memory",
                memory_kind="fact",
                categories=categories,
                importance=max(0, importance),
                summary_key="",
            )
            saved += 1
            facts.append({"content": content, "categories": categories, "importance": max(0, importance)})
        self._append_activity(f"Captured {saved} memory facts from chat.", level="success")
        self._emit("runtime_metrics", self.get_runtime_metrics())
        return {"saved": saved, "facts": facts, "persona_role": role_hint or "assistant"}

    def start_memory_session(self, persona_role: Optional[str] = None) -> Dict[str, Any]:
        """Start an interactive memory learning session where AI asks questions."""
        role_hint = str(persona_role or "friend").strip().lower()
        if role_hint not in ("therapist", "friend", "coach"):
            role_hint = "friend"
        
        # Generate initial questions based on persona
        persona_prompts = {
            "friend": "As a close friend, ask 3 warm, casual questions to learn about my personality, interests, and daily life. Make it feel natural like catching up.",
            "therapist": "As a therapist, ask 3 gentle, supportive questions to understand my emotional well-being, stressors, and coping mechanisms. Keep it therapeutic and safe.",
            "coach": "As a life coach, ask 3 focused questions about my goals, challenges, and progress. Make them action-oriented and motivating."
        }
        
        system_context = (
            "You are conducting a memory learning session. Return ONLY a JSON array with 3 questions: "
            "[{\"question\":\"...\",\"category\":\"...\",\"why_asking\":\"...\"}]\n"
            "Each question should be personal but respectful, with a category (personality, goals, wellbeing, etc.) and brief explanation of why you're asking."
        )
        
        try:
            chunks: List[str] = []
            for chunk in self.local_llm.generate_response(
                persona_prompts[role_hint],
                system_context=system_context,
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 2000:
                    break
            
            raw = "".join(chunks).strip()
            match = re.search(r"\[[\s\S]*\]", raw)
            
            if not match:
                # Fallback questions if AI doesn't return proper JSON
                fallback_questions = {
                    "friend": [
                        {"question": "What's something that always makes you smile, no matter how your day is going?", "category": "joy", "why_asking": "To understand what brings you happiness"},
                        {"question": "When you have a completely free weekend, how do you usually like to spend it?", "category": "leisure", "why_asking": "To learn about your relaxation preferences"},
                        {"question": "What's a small thing that people might not notice about you, but you wish they would?", "category": "personality", "why_asking": "To understand your self-perception"}
                    ],
                    "therapist": [
                        {"question": "What helps you feel grounded when you're feeling overwhelmed or stressed?", "category": "coping", "why_asking": "To understand your stress management"},
                        {"question": "Can you tell me about a time when you felt really proud of how you handled a difficult situation?", "category": "resilience", "why_asking": "To identify your strengths"},
                        {"question": "What does self-care look like for you, and how often do you make time for it?", "category": "wellbeing", "why_asking": "To understand your self-care practices"}
                    ],
                    "coach": [
                        {"question": "What's a goal you've been thinking about lately, and what's been holding you back from starting?", "category": "goals", "why_asking": "To identify potential obstacles"},
                        {"question": "When you think about your future, what does success look like to you personally?", "category": "vision", "why_asking": "To understand your definition of success"},
                        {"question": "What's one skill you'd love to develop, and why is it important to you?", "category": "growth", "why_asking": "To identify learning priorities"}
                    ]
                }
                questions = fallback_questions[role_hint]
            else:
                try:
                    questions = json.loads(match.group(0))
                    if not isinstance(questions, list) or len(questions) != 3:
                        questions = fallback_questions[role_hint]
                except:
                    questions = fallback_questions[role_hint]
            
            return {
                "session_id": f"memory_session_{int(time.time())}",
                "persona": role_hint,
                "questions": questions,
                "current_question": 0,
                "status": "active"
            }
            
        except Exception as exc:
            return {"error": str(exc), "status": "failed"}

    def continue_memory_session(self, session_id: str, answer: str, current_question: int, persona_role: str) -> Dict[str, Any]:
        """Continue the memory session with user's answer and get next question."""
        if not answer.strip():
            return {"error": "Answer is required", "status": "failed"}
        
        # First, capture the answer as memory
        try:
            # Extract facts from the answer
            system_context = (
                "Extract 1-2 key facts about the USER from this answer. Return ONLY JSON array: "
                "[{\"content\":\"...\",\"categories\":[\"...\"],\"importance\":1-3}]\n"
                "Keep facts concise (<=120 chars) and relevant to building a personal profile."
            )
            
            chunks: List[str] = []
            for chunk in self.local_llm.generate_response(
                answer,
                system_context=system_context,
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 1000:
                    break
            
            raw = "".join(chunks).strip()
            match = re.search(r"\[[\s\S]*\]", raw)
            
            saved_facts = []
            if match:
                try:
                    facts = json.loads(match.group(0))
                    if isinstance(facts, list):
                        for fact in facts:
                            if isinstance(fact, dict) and fact.get("content"):
                                content = str(fact["content"]).strip()
                                if content:
                                    categories = fact.get("categories", ["profile"])
                                    importance = min(3, max(1, int(fact.get("importance", 2))))
                                    
                                    self._persist_assistant_memory(
                                        role="user",
                                        content=content,
                                        source="memory_session",
                                        memory_kind="fact",
                                        categories=categories if isinstance(categories, list) else ["profile"],
                                        importance=importance,
                                        summary_key="",
                                    )
                                    saved_facts.append(content)
                except:
                    pass
            
            # If no facts extracted, save the whole answer
            if not saved_facts and self._assistant_memory_unrestricted:
                self._persist_assistant_memory(
                    role="user",
                    content=self._collapse_text(answer),
                    source="memory_session",
                    memory_kind="fact",
                    categories=["profile"],
                    importance=2,
                    summary_key="",
                )
                saved_facts.append(answer[:120] + ("..." if len(answer) > 120 else ""))
            
            # Generate follow-up question based on the answer
            followup_prompts = {
                "friend": f"Based on this answer: \"{answer[:100]}...\", ask ONE natural follow-up question to learn more about them. Make it conversational and show genuine interest.",
                "therapist": f"Given this response: \"{answer[:100]}...\", ask ONE gentle, supportive follow-up question that encourages deeper reflection and self-awareness.",
                "coach": f"Based on this answer: \"{answer[:100]}...\", ask ONE targeted follow-up question that helps identify specific actions, timelines, or next steps."
            }
            
            system_context = (
                "Return ONLY JSON: {\"question\":\"...\",\"category\":\"...\",\"why_asking\":\"...\"}\n"
                "Ask ONE thoughtful follow-up question based on their previous answer."
            )
            
            chunks = []
            for chunk in self.local_llm.generate_response(
                followup_prompts[persona_role],
                system_context=system_context,
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 1500:
                    break
            
            raw = "".join(chunks).strip()
            match = re.search(r"\{[\s\S]*\}", raw)
            
            if match:
                try:
                    followup = json.loads(match.group(0))
                    if isinstance(followup, dict) and followup.get("question"):
                        return {
                            "session_id": session_id,
                            "persona": persona_role,
                            "next_question": followup,
                            "current_question": current_question + 1,
                            "saved_facts": saved_facts,
                            "status": "active"
                        }
                except:
                    pass
            
            # Fallback follow-up if AI fails
            fallback_followups = {
                "friend": {"question": "That's really interesting! Can you tell me more about what makes that special to you?", "category": "deeper", "why_asking": "To understand personal significance"},
                "therapist": {"question": "How does that experience influence the way you approach similar situations now?", "category": "reflection", "why_asking": "To understand learned patterns"},
                "coach": {"question": "What would be the first small step you'd take to move forward with this?", "category": "action", "why_asking": "To identify concrete next steps"}
            }
            
            return {
                "session_id": session_id,
                "persona": persona_role,
                "next_question": fallback_followups[persona_role],
                "current_question": current_question + 1,
                "saved_facts": saved_facts,
                "status": "active"
            }
            
        except Exception as exc:
            return {"error": str(exc), "status": "failed"}

    def end_memory_session(self, session_id: str) -> Dict[str, Any]:
        """End the memory session and return summary."""
        return {
            "session_id": session_id,
            "status": "ended",
            "message": "Memory learning session completed. I've learned valuable insights about you!"
        }

    def interrupt_assistant(self) -> Dict[str, Any]:
        with self._assistant_lock:
            running = self._assistant_running
        if not running:
            return {"interrupted": False, "message": "Assistant is not running."}

        self._assistant_cancel_event.set()
        self.local_llm.cancel_active_stream()
        self.cloud_llm.cancel_active_stream()
        self._emit("assistant_interrupt_requested", {"requested": True})
        self._append_activity("Assistant interruption requested.")
        return {"interrupted": True}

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
            return True
        if len(response_text) >= 320 and not re.search(r"[.!?][\"'\\]\\)]?\\s*$", response_text):
            return True
        return False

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
        role = str(row.get("role", "")).strip().lower()
        memory_kind = self._normalize_memory_kind(row.get("memory_kind", "chat"))
        categories = set(self._normalize_memory_categories(row.get("categories", [])))
        content_lower = str(row.get("content", "")).lower()
        try:
            importance = int(row.get("importance", 0) or 0)
        except Exception:
            importance = 0

        score = 0
        if memory_kind == "fact":
            score += int(60 * w_kind)
        elif memory_kind == "summary":
            score += int(52 * w_kind)
        elif role == "user":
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

        if memory_kind == "chat" and role == "assistant":
            score -= 30

        semantic_score = float(row.get("_semantic_score", 0.0) or 0.0)
        semantic_score = max(0.0, min(1.0, semantic_score))
        score += int(round(semantic_score * int(38 * w_semantic)))

        # Light recency bonus: rank 0 means newest.
        score += int(w_recency * max(0, 10 - min(10, recency_rank // 5)))
        return score

    def _get_memory_candidates(self, prompt: str, limit: int) -> List[Dict[str, Any]]:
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

            memory_kind = self._normalize_memory_kind(raw.get("memory_kind", "chat"))
            source = self._normalize_memory_source(raw.get("source", "gui"))
            if memory_kind == "chat" and role == "assistant":
                continue

            categories = self._normalize_memory_categories(raw.get("categories", []))
            if memory_kind == "chat" and role in ("user", "system") and not categories:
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

        summary_rows = [row for row in indexed_rows if row.get("memory_kind") == "summary"]
        fact_rows = [row for row in indexed_rows if row.get("memory_kind") == "fact"]
        chat_rows = [
            row
            for row in indexed_rows
            if row.get("memory_kind") == "chat" and str(row.get("role", "")).lower() in ("user", "system")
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
                for row in (fact_rows + summary_rows)
                if any(cat in set(row.get("categories", [])) for cat in ("identity", "profile"))
            ]
            _push(_sorted(identity_structured), max_items=max(2, safe_limit // 2))
            if len(selected) < safe_limit and has_query_terms:
                _push(_sorted(fact_rows), require_match=True)
            if len(selected) < safe_limit and has_query_terms:
                _push(_sorted(summary_rows), require_match=True)
        else:
            if has_query_terms:
                _push(_sorted(summary_rows), require_match=True)
                if len(selected) < safe_limit:
                    _push(_sorted(fact_rows), require_match=True)
                if len(selected) < safe_limit:
                    _push(_sorted(chat_rows), require_match=True)
            else:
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
                _push(_sorted(default_summary), max_items=2)
                if len(selected) < safe_limit:
                    _push(_sorted(default_facts), max_items=2)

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

    def _build_long_term_memory_context(self, prompt: str) -> str:
        rows = self._get_memory_candidates(prompt, limit=self._assistant_memory_snippet_limit)
        if not rows:
            return ""

        lines: List[str] = []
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
            memory_kind = self._normalize_memory_kind(row.get("memory_kind", "chat"))
            categories = self._normalize_memory_categories(row.get("categories", []))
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
            lines.append(line)
            total_chars += len(line)

        episodes_lines: List[str] = []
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

        if not lines and not episodes_lines:
            return ""
        context_parts: List[str] = []
        context_parts.append("You are given persisted long-term memory snippets about this user from previous conversations.")
        context_parts.append("Prioritize structured facts/summaries first, then raw snippets when needed.")
        context_parts.append("Do not claim you cannot remember the user when these snippets are present.")
        context_parts.append("If memory is incomplete or conflicting, say what you do know and ask a clarifying question.")
        context_parts.append("If the user uses relative dates (today/yesterday/last week), resolve against the current time above and mention the absolute date.")
        context_parts.append("Long-term memory about the user:")
        context_parts.append("\n".join(lines))
        if episodes_lines:
            context_parts.append("Recent episodes:")
            context_parts.append("\n".join(episodes_lines))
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
            row = AssistantMemory(
                user_key=self._assistant_memory_user,
                role=clean_role,
                content=clean_content,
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
            if self._normalize_memory_kind(row.get("memory_kind", "chat")) == "fact"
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
            and self._normalize_memory_kind(row.get("memory_kind", "chat")) == "chat"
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
            if self._normalize_memory_kind(row.get("memory_kind", "chat")) != "summary":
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
                "memory_kind": "summary",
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
                    existing["memory_kind"] = "summary"
                    existing["summary_key"] = summary_key
                    existing["source"] = "memory"
                    existing["metadata"] = metadata
            else:
                self._persist_assistant_memory(
                    role="system",
                    content=content,
                    source="memory",
                    memory_kind="summary",
                    categories=categories,
                    importance=max(0, importance),
                    summary_key=summary_key,
                )

        self._assistant_last_summary_user_count = user_chat_count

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
            if self._normalize_memory_kind(row.get("memory_kind", "chat")) != "fact":
                continue
            normalized = re.sub(r"\s+", " ", str(row.get("content", "")).strip().lower())
            if normalized:
                existing_fact_keys.add(normalized)

        inserted = 0
        for fact_text, fact_categories in facts:
            normalized_fact = re.sub(r"\s+", " ", fact_text.strip().lower())
            if not normalized_fact or normalized_fact in existing_fact_keys:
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
                memory_kind="fact",
                categories=merged_categories,
                importance=importance,
                extra_metadata={"mentioned_dates": mentioned_dates} if mentioned_dates else None,
            )
            existing_fact_keys.add(normalized_fact)
            inserted += 1

        self._refresh_memory_summaries(force=inserted > 0)

    def _append_assistant_history(self, prompt: str, response: str, source: str = "gui") -> None:
        clean_prompt = (prompt or "").strip()
        clean_response = (response or "").strip()
        clean_source = self._normalize_memory_source(source)
        if not clean_prompt and not clean_response:
            return

        prompt_categories: List[str] = self._categorize_text(clean_prompt) if clean_prompt else []

        with self._assistant_history_lock:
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
                memory_kind="chat",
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
                memory_kind="chat",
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
            self._append_activity("Bedrock health check completed.", level="success")
        else:
            self._append_activity("Bedrock health check found failures.", level="error")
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
    def _get_persona_manager(self, username: Optional[str] = None) -> PersonaManager:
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

    def _ensure_behavior_analyzer(self, manager: Optional[PersonaManager] = None) -> None:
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

    def _get_coqui_engine(self) -> Optional[Any]:
        if self._tts_backend not in ("auto", "coqui"):
            return None

        with self._tts_engine_lock:
            if self._coqui_engine is not None:
                return self._coqui_engine
            if self._coqui_init_attempted:
                return None
            self._coqui_init_attempted = True

            try:
                from TTS.api import TTS as CoquiTTS  # type: ignore
            except Exception as exc:
                self._append_activity(f"Coqui TTS unavailable: {exc}", level="warning")
                return None

            try:
                self._coqui_engine = CoquiTTS(model_name=self._tts_coqui_model, progress_bar=False, gpu=False)
            except Exception as exc:
                self._append_activity(f"Coqui TTS init failed ({self._tts_coqui_model}): {exc}", level="warning")
                self._coqui_engine = None
                return None

            self._append_activity(f"Coqui TTS ready ({self._tts_coqui_model}).", level="success")
            return self._coqui_engine

    def _run_tts_process(self, cmd: List[str]) -> bool:
        try:
            process = subprocess.Popen(cmd)
        except Exception:
            return False
        with self._tts_process_lock:
            self._tts_process = process
        try:
            process.wait()
        finally:
            with self._tts_process_lock:
                if self._tts_process is process:
                    self._tts_process = None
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
                if self._tts_coqui_speaker:
                    kwargs["speaker"] = self._tts_coqui_speaker
                if self._tts_coqui_language:
                    kwargs["language"] = self._tts_coqui_language

                engine.tts_to_file(text=payload, file_path=output_path, **kwargs)

            if self._play_audio_file(output_path):
                return True

            self._append_activity(
                "Coqui generated audio but no compatible player was found; trying system TTS fallback.",
                level="warning",
            )
            return False
        except Exception as exc:
            self._append_activity(f"Coqui speech generation failed: {exc}", level="warning")
            return False
        finally:
            if output_path:
                try:
                    os.remove(output_path)
                except Exception:
                    pass

    def _speak_with_coqui_cli(self, payload: str, output_path: str) -> bool:
        cli_path = self._tts_coqui_cli
        if not cli_path:
            return False
        if not os.path.isfile(cli_path):
            self._append_activity(f"Configured Coqui CLI not found: {cli_path}", level="warning")
            return False

        cmd = [
            cli_path,
            "--text",
            payload,
            "--model_name",
            self._tts_coqui_model,
            "--out_path",
            output_path,
        ]
        if self._tts_coqui_speaker:
            cmd.extend(["--speaker_idx", self._tts_coqui_speaker])
        if self._tts_coqui_language:
            cmd.extend(["--language_idx", self._tts_coqui_language])

        try:
            result = subprocess.run(cmd, check=False, capture_output=True, text=True)
        except Exception as exc:
            self._append_activity(f"Coqui CLI failed to run: {exc}", level="warning")
            return False

        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            self._append_activity(
                f"Coqui CLI synthesis failed (code={result.returncode}): {stderr or 'unknown error'}",
                level="warning",
            )
            return False
        return True

    def _ensure_tts_worker(self) -> None:
        if self._tts_worker_started:
            return
        self._tts_worker_started = True

        def worker() -> None:
            while True:
                item = self._tts_queue.get()
                if item is None:
                    break
                request_id, payload = item
                if request_id != self._tts_request_id:
                    continue
                try:
                    spoken = False
                    if self._tts_backend in ("auto", "coqui"):
                        spoken = self._speak_with_coqui_tts(payload)
                    if not spoken and self._tts_backend in ("auto", "coqui", "system"):
                        spoken = self._speak_with_system_tts(payload)
                    if not spoken and self._tts_backend != "none":
                        self._append_activity("No working TTS backend found for speech output.", level="warning")
                except Exception as exc:
                    self._append_activity(f"TTS failed: {exc}", level="error")

        threading.Thread(target=worker, daemon=True).start()

    def _drain_tts_queue_locked(self) -> None:
        while not self._tts_queue.empty():
            try:
                self._tts_queue.get_nowait()
            except queue.Empty:
                break

    def _stop_tts_playback(self) -> None:
        with self._tts_queue_lock:
            self._tts_request_id += 1
            self._drain_tts_queue_locked()
        process = None
        with self._tts_process_lock:
            process = self._tts_process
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
        with self._tts_process_lock:
            process = self._tts_process
        if process and process.poll() is None:
            return True
        with self._tts_queue_lock:
            return not self._tts_queue.empty()

    def _handle_wake_detected(self) -> None:
        self._stop_tts_playback()
        self.interrupt_assistant()

    def _speak_text_async(self, text: str, request_id: Optional[int] = None) -> None:
        payload = (text or "").strip()
        if not payload:
            return
        payload = payload[: self.TTS_MAX_CHARS]
        self._ensure_tts_worker()
        active_request_id = self._tts_request_id if request_id is None else int(request_id)
        self._tts_queue.put((active_request_id, payload))

    def _take_speech_chunk(self, buffer: str) -> Tuple[str, str]:
        if not buffer:
            return "", ""
        if len(buffer) >= self.TTS_STREAM_MAX_CHARS:
            chunk = buffer[: self.TTS_STREAM_MAX_CHARS]
            return chunk.strip(), buffer[len(chunk) :].lstrip()
        match = re.search(r"[.!?]\s", buffer)
        if match and match.end() >= self.TTS_STREAM_MIN_CHARS:
            end = match.end()
            chunk = buffer[:end]
            return chunk.strip(), buffer[end:].lstrip()
        return "", buffer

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
        cleaned_prompt, file_refs = self._extract_file_references(prompt)
        prompt_for_llm = cleaned_prompt or (prompt or "")
        resolved_persona_mode = normalize_persona_mode(persona_mode)
        base_system_context: Optional[str] = None
        if use_persona:
            manager = self._get_persona_manager()
            base_system_context = self._compose_mode_aware_persona_instruction(
                manager=manager,
                mode_id=resolved_persona_mode,
            )

        context_parts: List[str] = []
        if base_system_context:
            context_parts.append(base_system_context)
        context_parts.append(self._current_time_context())
        mode_overlay = self._compose_persona_mode_overlay(resolved_persona_mode)
        if mode_overlay:
            context_parts.append(mode_overlay)

        onboarding_context = self._build_onboarding_profile_context()
        if onboarding_context:
            context_parts.append(onboarding_context)

        memory_context = self._build_long_term_memory_context(prompt_for_llm)
        if memory_context:
            context_parts.append(memory_context)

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
            }
            if self._assistant_routing_debug and routing_info:
                result["routing"] = routing_info
            self._emit("assistant_complete", result)
            return result

        intent_hint = classify_high_level_intent_lightweight(prompt_for_llm, file_refs)
        intent_min_conf = self._env_float("SECRETARY_INTENT_ROUTE_MIN_CONF", 0.7)
        if intent_hint and float(intent_hint.get("confidence", 0.0)) >= intent_min_conf:
            route = str(intent_hint.get("route", "") or "").strip().lower()
            self._append_activity(
                f"[routing] intent_classifier route={route!r} conf={intent_hint.get('confidence')}",
                level="info",
            )
            routing_debug = {"intent": intent_hint} if self._assistant_routing_debug else None
            if route == "document_analysis":
                tool_payload = self._run_document_analysis(prompt_for_llm, file_refs)
                return _respond_with_tool_payload(tool_payload, source_override="document_analysis", routing_info=routing_debug)
            if route == "web_search":
                tool_payload = self._run_web_search(prompt_for_llm)
                return _respond_with_tool_payload(tool_payload, source_override="web_search", routing_info=routing_debug)
            if route == "system_control":
                tool_payload = self._run_system_control(prompt_for_llm)
                return _respond_with_tool_payload(tool_payload, source_override="system_control", routing_info=routing_debug)
            if route == "task_agent":
                if TASK_AGENT_AVAILABLE:
                    agent_payload = self._run_task_agent(prompt_for_llm)
                    if agent_payload is None:
                        agent_payload = self.run_automation_from_prompt(prompt_for_llm)
                else:
                    agent_payload = self.run_automation_from_prompt(prompt_for_llm)
                return _respond_with_tool_payload(agent_payload, source_override="task_agent", routing_info=routing_debug)
            if route == "automation":
                tool_payload = self.run_automation_from_prompt(prompt_for_llm)
                return _respond_with_tool_payload(tool_payload, source_override="automation", routing_info=routing_debug)

        file_context = self._build_file_context(file_refs)
        if file_context:
            context_parts.append(file_context)

        system_context = "\n\n".join(part for part in context_parts if part) or None

        history = self._get_assistant_history_snapshot()
        chunks: List[str] = []
        chunk_count = 0
        interrupted = False

        # ── Routing decision: complex-task agent vs quick interceptors ──
        # Complex tasks MUST skip the quick regex interceptors and go
        # straight to the agent loop (via run_automation_from_prompt).
        _is_complex = TASK_AGENT_AVAILABLE and is_complex_task is not None and is_complex_task(prompt_for_llm)
        self._append_activity(
            f"[routing] is_complex_task={_is_complex}, TASK_AGENT_AVAILABLE={TASK_AGENT_AVAILABLE}, prompt={prompt_for_llm[:100]!r}",
            level="info",
        )

        if not _is_complex:
            # Early quick automation check (supports multi-step compound commands).
            quick_sequence = self._quick_automation_sequence(prompt_for_llm)
            if quick_sequence:
                self._append_activity(
                    f"[routing] quick_sequence matched ({len(quick_sequence)} commands) — using legacy quick path",
                    level="info",
                )
                tool_payload = self._execute_automation_sequence(
                    action_name="Quick Command Sequence",
                    commands=quick_sequence,
                    source="quick_sequence",
                )
                # If quick path fails, escalate to agent loop for robust recovery
                if not tool_payload.get("success"):
                    self._append_activity(
                        "[routing] quick path failed — escalating to agent loop",
                        level="warning",
                    )
                    agent_result = self.run_automation_from_prompt(prompt_for_llm)
                    steps = agent_result.get("steps") or []
                    if agent_result.get("success"):
                        header = f"{agent_result.get('action_name','Action')}: {agent_result.get('result','')}"
                    else:
                        header = str(agent_result.get("error") or agent_result.get("result") or "Escalated to agent loop.")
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
                    elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
                    result = {
                        "request_id": request_id,
                        "response": response_text,
                        "elapsed_ms": elapsed_ms,
                        "chars": len(response_text),
                        "source": "agent_fallback",
                        "use_persona": use_persona,
                        "persona_mode": resolved_persona_mode,
                        "interrupted": False,
                        "prompt_used": prompt_for_llm,
                    }
                    self._emit("assistant_complete", result)
                    return result
                else:
                    response_text = str(tool_payload.get("result", "")) or f"Executed: {tool_payload.get('action_name', 'Command')}."
                    elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
                    result = {
                        "request_id": request_id,
                        "response": response_text,
                        "elapsed_ms": elapsed_ms,
                        "chars": len(response_text),
                        "source": "quick_automation",
                        "use_persona": use_persona,
                        "persona_mode": resolved_persona_mode,
                        "interrupted": False,
                        "prompt_used": prompt_for_llm,
                    }
                    self._emit("assistant_complete", result)
                    return result

            quick_cmd = self._quick_automation_command(prompt_for_llm)
            if quick_cmd:
                self._append_activity(
                    f"[routing] quick_command matched: {json.dumps(quick_cmd)[:120]} — using legacy quick path",
                    level="info",
                )
                tool_payload = self.run_automation(action_name="Quick Command", command=quick_cmd)
                response_text = ""
                if tool_payload.get("success"):
                    response_text = str(tool_payload.get("result", "")) or f"Executed: {tool_payload.get('action_name', 'Command')}."
                else:
                    response_text = str(tool_payload.get("error", "Failed."))
                
                elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
                result = {
                    "request_id": request_id,
                    "response": response_text,
                    "elapsed_ms": elapsed_ms,
                    "chars": len(response_text),
                    "source": "quick_automation",
                    "use_persona": use_persona,
                    "persona_mode": resolved_persona_mode,
                    "interrupted": False,
                    "prompt_used": prompt_for_llm,
                }
                self._emit("assistant_complete", result)
                return result

            self._append_activity(
                "[routing] no quick match, proceeding to intent router",
                level="info",
            )
        else:
            self._append_activity(
                "[routing] complex task detected — skipping quick interceptors, forcing tool route to agent loop",
                level="info",
            )

        router_result = classify_intent(prompt_for_llm)
        scores = compute_capability_scores(self, router_result, prompt_for_llm)
        fast_mode = bool(self._env_bool("ASSISTANT_FAST_MODE", False))
        decision = decide_route(router_result, scores, user_fast_mode=fast_mode)

        # Override: if is_complex_task flagged it, force the tool route so
        # the agent loop in run_automation_from_prompt handles it.
        if _is_complex and decision.get("route") != "tool":
            self._append_activity(
                f"[routing] overriding route from {decision.get('route')!r} to 'tool' because is_complex_task=True",
                level="info",
            )
            decision["route"] = "tool"

        self._append_activity(
            f"[routing] intent router decided route={decision.get('route')!r}",
            level="info",
        )

        privacy_mode = self._assistant_privacy_mode
        if decision.get("route") != "tool":
            if privacy_mode == "strict":
                decision["route"] = "local"
            elif privacy_mode == "cloud":
                decision["route"] = "cloud" if self.cloud_llm.is_configured() else "local"

        prepared_prompt = prompt_for_llm
        selected_llm = self.local_llm
        if decision.get("route") == "tool":
            tool_payload = self.run_automation_from_prompt(prompt_for_llm)
            routing_info = None
            if self._assistant_routing_debug:
                routing_info = {
                    "router": router_result,
                    "scores": scores,
                    "decision": decision,
                }
            return _respond_with_tool_payload(tool_payload, routing_info=routing_info)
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
        placeholder_map: Dict[str, str] = {}
        cloud_system_context = system_context
        cloud_history = history
        if decision.get("route") == "cloud" and self.cloud_llm.is_configured() and privacy_mode != "strict":
            cloud_payload = self._prepare_cloud_payload(prompt_for_llm, system_context, history)
            if cloud_payload:
                prepared_prompt = str(cloud_payload.get("prompt") or "").strip() or prompt_for_llm
                cloud_system_context = cloud_payload.get("system_context")
                cloud_history = cloud_payload.get("history")
                placeholder_map = dict(cloud_payload.get("replacements") or {})
                selected_llm = self.cloud_llm
            else:
                selected_llm = self.local_llm
                prepared_prompt = prompt_for_llm
        else:
            selected_llm = self.local_llm
            prepared_prompt = prompt_for_llm
        try:
            for chunk in selected_llm.generate_response(
                prepared_prompt,
                system_context=cloud_system_context if selected_llm is self.cloud_llm else system_context,
                history=cloud_history if selected_llm is self.cloud_llm else history,
                cancel_event=self._assistant_cancel_event,
            ):
                chunk_count += 1
                if selected_llm is self.cloud_llm and placeholder_map:
                    chunk = self._restore_placeholders(chunk, placeholder_map)
                chunks.append(chunk)
                self._emit(
                    "assistant_chunk",
                    {
                        "request_id": request_id,
                        "chunk_index": chunk_count,
                        "chunk": chunk,
                        "source": source,
                    },
                )
                if stream_speech and chunk:
                    speech_buffer = f"{speech_buffer}{chunk}"
                    now = time.monotonic()
                    if now - last_speech_at >= self.TTS_STREAM_MIN_SECONDS:
                        to_speak, speech_buffer = self._take_speech_chunk(speech_buffer)
                        if to_speak:
                            spoke_any = True
                            last_speech_at = now
                            self._speak_text_async(to_speak, request_id=tts_request_id)
        except GenerationInterrupted:
            interrupted = True

        response_text = "".join(chunks).strip()
        if selected_llm is self.cloud_llm and placeholder_map:
            response_text = self._restore_placeholders(response_text, placeholder_map)
        if not interrupted and not response_text:
            raise RuntimeError(
                "LLM returned an empty response. "
                f"Verify LLM service/model (provider={selected_llm.base_url}, model={selected_llm.model})."
            )
        if (
            not interrupted
            and memory_context
            and self._is_identity_memory_query(prompt_for_llm)
            and self._response_denies_memory(response_text)
        ):
            memory_lines = self._extract_memory_lines_from_context(memory_context)
            rewritten = self._compose_memory_recall_reply(memory_lines)
            if rewritten:
                response_text = rewritten
                self._append_activity(
                    "Assistant reply rewritten to use long-term memory for identity query.",
                    level="warning",
                )

        if (
            self._assistant_llm_mode == "hybrid"
            and self._assistant_privacy_mode == "balanced"
            and selected_llm is self.local_llm
            and self.cloud_llm.is_configured()
        ):
            confidence = self._estimate_local_confidence(prompt_for_llm, response_text)
            if confidence is not None and confidence < 0.65:
                cloud_payload = self._prepare_cloud_payload(prompt_for_llm, system_context, history)
                if cloud_payload:
                    placeholder_map = dict(cloud_payload.get("replacements") or {})
                    cloud_chunks: List[str] = []
                    for chunk in self.cloud_llm.generate_response(
                        str(cloud_payload.get("prompt") or ""),
                        system_context=cloud_payload.get("system_context"),
                        history=cloud_payload.get("history"),
                        cancel_event=self._assistant_cancel_event,
                    ):
                        cloud_chunks.append(chunk)
                    cloud_response = "".join(cloud_chunks).strip()
                    if cloud_response:
                        if placeholder_map:
                            for entity, code in placeholder_map.items():
                                cloud_response = cloud_response.replace(code, entity)
                        response_text = cloud_response
                        selected_llm = self.cloud_llm

        if self._should_auto_continue_response(response_text, interrupted, selected_llm):
            attempts = 0
            while attempts < self._assistant_auto_continue_max:
                if not self._should_auto_continue_response(response_text, interrupted, selected_llm):
                    break
                attempts += 1
                self._append_activity(
                    "Assistant reply may be truncated; requesting continuation.",
                    level="info",
                )
                if selected_llm is self.cloud_llm:
                    continuation_history = list(cloud_history or [])
                    continuation_history.append({"role": "user", "content": prepared_prompt})
                    redacted_response = self._apply_placeholders(response_text, placeholder_map) if placeholder_map else response_text
                    continuation_history.append({"role": "assistant", "content": redacted_response})
                else:
                    continuation_history = list(history or [])
                    continuation_history.append({"role": "user", "content": prompt_for_llm})
                    continuation_history.append({"role": "assistant", "content": response_text})
                prev_len = len(response_text)
                try:
                    for chunk in selected_llm.generate_response(
                        "Continue from where you left off. Do not repeat earlier text.",
                        system_context=cloud_system_context if selected_llm is self.cloud_llm else system_context,
                        history=continuation_history,
                        cancel_event=self._assistant_cancel_event,
                    ):
                        chunk_count += 1
                        if selected_llm is self.cloud_llm and placeholder_map:
                            chunk = self._restore_placeholders(chunk, placeholder_map)
                        chunks.append(chunk)
                        self._emit(
                            "assistant_chunk",
                            {
                                "request_id": request_id,
                                "chunk_index": chunk_count,
                                "chunk": chunk,
                                "source": source,
                            },
                        )
                        if stream_speech and chunk:
                            speech_buffer = f"{speech_buffer}{chunk}"
                            now = time.monotonic()
                            if now - last_speech_at >= self.TTS_STREAM_MIN_SECONDS:
                                to_speak, speech_buffer = self._take_speech_chunk(speech_buffer)
                                if to_speak:
                                    spoke_any = True
                                    last_speech_at = now
                                    self._speak_text_async(to_speak, request_id=tts_request_id)
                except GenerationInterrupted:
                    interrupted = True
                    break
                response_text = "".join(chunks).strip()
                if len(response_text) <= prev_len:
                    break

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
        }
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
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            raise ValueError("Prompt is required.")

        resolved_use_persona = self._assistant_use_persona if use_persona is None else bool(use_persona)
        resolved_persona_mode = (
            self._assistant_persona_mode if persona_mode is None else normalize_persona_mode(persona_mode)
        )
        request_source = source if source in ("gui", "voice") else "gui"

        with self._assistant_lock:
            if self._assistant_running:
                raise RuntimeError("Assistant is already generating a response.")
            self._assistant_running = True
        self._assistant_cancel_event.clear()

        self._emit(
            "assistant_status",
            {
                "running": True,
                "request_id": request_id,
                "source": request_source,
            },
        )

        try:
            result = self._run_assistant_request(
                prompt=clean_prompt,
                use_persona=resolved_use_persona,
                persona_mode=resolved_persona_mode,
                source=request_source,
                request_id=request_id,
                publish_user_event=publish_user_event,
            )
            prompt_used = result.get("prompt_used") or clean_prompt
            self._append_assistant_history(
                prompt_used,
                result.get("response", ""),
                source=request_source,
            )
            if result.get("interrupted"):
                self._append_activity("Assistant generation interrupted.")
            else:
                self._append_activity("Assistant generated a response.", level="success")
            return result
        except Exception as exc:
            self._append_activity(f"Assistant request failed: {exc}", level="error")
            self._emit(
                "assistant_error",
                {
                    "request_id": request_id,
                    "source": request_source,
                    "error": str(exc),
                },
            )
            raise
        finally:
            with self._assistant_lock:
                self._assistant_running = False
            self._assistant_cancel_event.clear()
            self._emit(
                "assistant_status",
                {
                    "running": False,
                    "request_id": request_id,
                    "source": request_source,
                },
            )
            self._drain_pending_voice_prompts()

    # ------------------------------------------------------------------
    # Voice
    # ------------------------------------------------------------------
    def set_voice_options(
        self,
        auto_send: Optional[bool] = None,
        speak_reply: Optional[bool] = None,
    ) -> Dict[str, Any]:
        if auto_send is not None:
            self._voice_auto_send = bool(auto_send)
        if speak_reply is not None:
            self._voice_speak_reply = bool(speak_reply)
        with self._pending_voice_lock:
            pending_count = len(self._pending_voice_prompts)
        return {
            "auto_send": self._voice_auto_send,
            "speak_reply": self._voice_speak_reply,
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
        if self._voice_running:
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
            if not re.fullmatch(r"[A-Za-z0-9_\-+=/.]{20,}", clean_key):
                raise RuntimeError(
                    "Invalid Picovoice key format. Paste only the raw key string from Picovoice Console."
                )

        self._voice_status = "Starting DragonEar..."
        self._emit("voice_status", {"status": self._voice_status})

        def _status_callback(text: str) -> None:
            self._voice_status = text
            self._emit("voice_status", {"status": text})

        ear = DragonEar(
            wake_word=clean_wake_word,
            callback=self._on_voice_transcript_from_thread,
            wake_callback=self._handle_wake_detected,
            barge_in=not resolved_open_mic,
            barge_in_check=self._is_tts_active,
            barge_in_frames=8,
            barge_in_cooldown=2.5,
            barge_in_level=1.8,
            barge_in_min_level=900.0,
            wake_sensitivity=self._voice_wake_sensitivity,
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

        self.voice_agent = ear
        self._voice_running = True
        if resolved_open_mic:
            self._voice_status = f"Open mic listening [{clean_model_size}]"
        else:
            self._voice_status = f"Listening for '{clean_wake_word}' [{clean_model_size}]"
        self._emit("voice_started", {"wake_word": clean_wake_word, "model_size": clean_model_size})
        self._emit("voice_status", {"status": self._voice_status})
        self._append_activity("Voice engine started.", level="success")
        if self._voice_announce_on_start:
            self._speak_text_async(self._voice_activation_message)

        return {
            "started": True,
            "wake_word": clean_wake_word,
            "model_size": clean_model_size,
            "device_index": device_index,
            "status": self._voice_status,
        }

    def stop_voice_interaction(self) -> Dict[str, Any]:
        if not self._voice_running or self.voice_agent is None:
            self._voice_status = "Voice idle"
            self._emit("voice_status", {"status": self._voice_status})
            return {"stopped": False, "message": "Voice engine is not running."}

        agent = self.voice_agent
        self.voice_agent = None
        self._voice_running = False
        self._voice_status = "Stopping voice engine..."
        self._emit("voice_status", {"status": self._voice_status})

        try:
            agent.stop()
            agent.join(timeout=2.0)
        except Exception as exc:
            self._voice_status = "Voice stop failed"
            self._append_activity(f"Voice stop failed: {exc}", level="error")
            self._emit("voice_error", {"error": str(exc)})
            self._emit("voice_status", {"status": self._voice_status})
            raise

        self._voice_status = "Voice idle"
        self._emit("voice_status", {"status": self._voice_status})
        self._emit("voice_stopped", {"stopped": True})
        self._append_activity("Voice engine stopped.", level="success")
        return {"stopped": True}

    def list_audio_devices(self) -> Dict[str, Any]:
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

        self._emit("audio_devices", {"devices": devices})
        if devices:
            self._append_activity("Audio devices loaded.", level="success")
        else:
            self._append_activity("No audio input devices found.", level="error")
        return {"devices": devices}

    def _on_voice_transcript_from_thread(self, transcript: str) -> None:
        self._handle_voice_transcript(transcript)

    def _handle_voice_transcript(self, transcript: str) -> None:
        text = (transcript or "").strip()
        if not text:
            return

        self._voice_status = "Transcript received"
        self._emit("voice_status", {"status": self._voice_status})
        self._emit(
            "voice_transcript",
            {
                "timestamp": datetime.now().strftime("%H:%M:%S"),
                "text": text,
            },
        )
        self._append_activity("Voice transcript captured.", level="success")

        if self.event_bus is not None:
            self.event_bus.publish("USER_SPOKE", {"text": text, "source": "voice"})

        if self._voice_auto_send:
            self._enqueue_voice_prompt(text)

    def _enqueue_voice_prompt(self, prompt: str) -> None:
        with self._assistant_lock:
            assistant_busy = self._assistant_running

        if assistant_busy:
            with self._pending_voice_lock:
                self._pending_voice_prompts.append(prompt)
                pending_count = len(self._pending_voice_prompts)
            self._emit("voice_pending", {"pending_count": pending_count})
            self._voice_status = "Assistant busy. Transcript queued."
            self._emit("voice_status", {"status": self._voice_status})
            return

        self._run_voice_prompt_async(prompt)

    def _drain_pending_voice_prompts(self) -> None:
        with self._assistant_lock:
            if self._assistant_running:
                return

        next_prompt: Optional[str] = None
        with self._pending_voice_lock:
            if self._pending_voice_prompts:
                next_prompt = self._pending_voice_prompts.pop(0)
            pending_count = len(self._pending_voice_prompts)
        self._emit("voice_pending", {"pending_count": pending_count})

        if next_prompt:
            self._run_voice_prompt_async(next_prompt)

    def _run_voice_prompt_async(self, prompt: str) -> None:
        def worker() -> None:
            try:
                self.ask_secretary(
                    prompt=prompt,
                    use_persona=None,
                    source="voice",
                    request_id=None,
                    publish_user_event=False,
                )
                self._voice_status = "Voice prompt handled"
                self._emit("voice_status", {"status": self._voice_status})
            except Exception as exc:
                self._voice_status = "Voice prompt failed"
                self._emit("voice_status", {"status": self._voice_status})
                self._emit("voice_error", {"error": str(exc)})

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Automation
    # ------------------------------------------------------------------
    def _get_dispatcher(self) -> ActionDispatcher:
        if self.dispatcher is None:
            self.dispatcher = ActionDispatcher()
        return self.dispatcher

    def run_automation(self, action_name: str, command: Dict[str, Any], agent: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if not isinstance(command, dict):
            raise ValueError("Automation command must be an object.")

        dispatcher = self._get_dispatcher()
        prior_mode = getattr(dispatcher.governor, "mode", None)
        try:
            # Permission enforcement: block tools not allowed by agent
            if isinstance(agent, dict):
                requested_tool = str(command.get("tool", "") or "").strip()
                requested_action = str(command.get("action", "") or "").strip()
                perms = list(agent.get("permissions", []) or agent.get("tools", []) or [])
                if perms:
                    # Map actions to permissions
                    perm_map = {
                        "browser": "browser",
                        "open_app": "desktop",
                        "desktop": "desktop",
                        "n8n": "network",
                        "skill": "skill",
                        "shell": "terminal",
                        "terminal": "terminal",
                        "filesystem": "files",
                        "file": "files",
                        "messages": "messages",
                    }
                    required = perm_map.get(requested_tool or "", requested_tool or "")
                    if required not in perms:
                        return {
                            "action_name": action_name,
                            "result": f"Denied by permissions: requires '{required}'",
                            "success": False,
                            "error": f"Permission '{required}' not granted",
                        }
            if isinstance(agent, dict):
                policies = agent.get("policies") or {}
                if isinstance(policies, dict):
                    mode = str(policies.get("approval_mode", "") or "").strip().lower()
                    if mode:
                        try:
                            dispatcher.governor.mode = mode
                        except Exception:
                            pass
                    if policies.get("risk_threshold") is not None:
                        try:
                            set_threshold_override(float(policies.get("risk_threshold")))
                        except Exception:
                            try:
                                set_threshold_override(policies.get("risk_threshold"))
                            except Exception:
                                pass
            result = dispatcher.dispatch(command)
        finally:
            try:
                clear_threshold_override()
            except Exception:
                pass
            if prior_mode is not None:
                try:
                    dispatcher.governor.mode = prior_mode
                except Exception:
                    pass
        if self.event_bus is not None:
            self.event_bus.publish(
                "ACTION_EXECUTED",
                {"command": command, "result": result, "source": "electron"},
            )

        result_str = str(result or "")
        lowered = result_str.lower()
        success = "error" not in lowered and "failed" not in lowered and "denied" not in lowered and "unknown" not in lowered
        try:
            tool = str(command.get("tool", "") or "desktop").strip()
            action = str(command.get("action", "")).strip()
            params = command.get("params")
            if params is None:
                params = command.get("arguments", {}) or {}
            if success and tool == "desktop" and action == "play_music":
                ok = dispatcher.desktop.verify_music_playing(
                    application=params.get("application"),
                    playlist=params.get("playlist"),
                    query=params.get("query"),
                )
                if ok:
                    result_str = result_str.rstrip() + " Verified."
                else:
                    result_str = result_str.rstrip() + " Verification failed."
                    success = False
        except Exception:
            pass
        if success:
            self._append_activity(f"{action_name}: {result_str}", level="success")
        else:
            self._append_activity(f"{action_name} failed: {result_str}", level="error")
            if "unknown" in lowered:
                fallback = self._ai_workaround_for_command(command)
                if fallback.get("success") and isinstance(fallback.get("command"), dict):
                    next_cmd = fallback["command"]
                    next_result = self._get_dispatcher().dispatch(next_cmd)
                    next_lowered = str(next_result or "").lower()
                    next_success = "error" not in next_lowered and "failed" not in next_lowered and "denied" not in next_lowered and "unknown" not in next_lowered
                    payload = {
                        "action_name": action_name,
                        "result": str(next_result or ""),
                        "success": next_success,
                        "command": next_cmd,
                        "source": fallback.get("source"),
                    }
                    self._emit("automation_result", payload)
                    try:
                        self._adapt_persona_from_automation_payload(payload)
                    except Exception:
                        pass
                    return payload

        payload = {
            "action_name": action_name,
            "result": result_str,
            "success": success,
        }
        self._emit("automation_result", payload)
        try:
            self._adapt_persona_from_automation_payload(payload)
        except Exception:
            pass
        return payload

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
        doc_keywords = ("report", "essay", "document", "brief", "summary", "paper", "article", "markdown", ".md", "pdf")
        doc_verbs = ("write", "create", "generate", "draft", "prepare", "make", "compose", "build", "save")
        return any(word in lower for word in doc_keywords) and any(verb in lower for verb in doc_verbs)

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
        text = re.sub(r"\b(?:and|then)\s+(?:write|create|generate|draft|prepare|make|compose|build|save)\b.*$", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\bwith sources?\b.*$", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\b(?:as|into|for)\s+(?:a|an|the)?\s*(?:report|essay|document|brief|summary|paper|article)\b.*$", "", text, flags=re.IGNORECASE)
        about_match = re.search(r"\b(?:about|on|regarding)\s+(.+)$", text, flags=re.IGNORECASE)
        if about_match:
            text = str(about_match.group(1) or "").strip()
        text = re.sub(r"\b(?:with|including|include)\b.*$", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s+", " ", text).strip(" -:.,")
        return text or str(prompt or "").strip()

    def _infer_report_title(self, prompt: str, query: str = "") -> str:
        lower = str(prompt or "").lower()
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
        if wants_document and "browser" in tools and query:
            return [
                {"action": "skill.research_web", "query": query, "max_results": 3},
                {
                    "action": "skill.write_report",
                    "title": title,
                    "summary": self._compose_report_summary(clean_prompt, research_placeholder="{{last_result}}"),
                    "format": report_format,
                    "open": open_report,
                },
            ]
        if wants_document:
            return [
                {"action": "skill.write_report", "title": title, "summary": clean_prompt, "format": report_format, "open": open_report},
            ]
        if wants_research and query:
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
        tools = set(self._effective_agent_tools(agent_like))
        if "skill" not in tools or "browser" not in tools:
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
        research_step = {
            "action": "skill.research_web",
            "query": query,
            "max_results": 3,
        }
        return actions[:report_index] + [research_step, normalized_report] + actions[report_index + 1 :]

    @classmethod
    def _resolve_sequence_value(
        cls,
        value: Any,
        goal: str,
        prior_steps: List[Dict[str, Any]],
    ) -> Any:
        if isinstance(value, str):
            resolved = value
            replacements: Dict[str, str] = {
                "{{goal}}": str(goal or ""),
                "{{last_result}}": str((prior_steps[-1].get("result") if prior_steps else "") or ""),
            }
            for idx, step in enumerate(prior_steps, start=1):
                step_result = str(step.get("result", "") or "")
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
            steps.append(
                {
                    "index": idx,
                    "action": self._command_label(resolved_cmd),
                    "command": resolved_cmd,
                    "success": bool(step_result.get("success")),
                    "result": str(step_result.get("result", "") or ""),
                    "duration_ms": round((time.time() - started) * 1000, 1),
                }
            )
            if not step_result.get("success"):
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
    ) -> Dict[str, Any]:
        # ── Phase 2: Observe-Act Agent Loop for complex tasks ──
        # MUST run BEFORE quick interceptors.  Complex multi-step prompts
        # (e.g. "open spotify and search for piano playlist and play it")
        # would otherwise be swallowed by the regex-based quick paths which
        # only execute the first verb ("open spotify") and ignore the rest.
        _complex = TASK_AGENT_AVAILABLE and (agent is not None or is_complex_task(prompt))
        self._append_activity(
            f"[run_automation_from_prompt] is_complex={_complex}, prompt={prompt[:100]!r}",
            level="info",
        )
        if _complex and isinstance(approved_plan_actions, list):
            plan_actions = [dict(step) for step in approved_plan_actions if isinstance(step, dict)]
            if plan_actions:
                if any(str(step.get("action", "") or "").strip().lower() == "assistant.respond" for step in plan_actions):
                    return self._run_agent_assistant_fallback(
                        prompt=prompt,
                        agent=agent,
                        reason="approved_plan_requires_assistant",
                    )
                try:
                    self._append_activity(
                        f"[run_automation_from_prompt] executing approved plan ({len(plan_actions)} steps)",
                        level="info",
                    )
                except Exception:
                    pass
                try:
                    planned_result = self._execute_plan_actions(goal=prompt, plan_actions=plan_actions, agent=agent)
                except Exception as exc:
                    planned_result = {"success": False, "error": str(exc), "steps": [], "source": "approved_plan"}
                planned_result["source"] = "approved_plan"
                return planned_result
        # Procedure replay shortcut: skip planning if a stored procedure exists
        if _complex and PROCEDURE_MEMORY_AVAILABLE and ProcedureMemory is not None:
            try:
                proc = ProcedureMemory()
                def _exec(cmd: Dict[str, Any]) -> str:
                    r = self.run_automation(action_name="Procedure step", command=cmd, agent=agent)
                    return str(r.get("result") or "")
                replay = proc.generalize_and_replay(goal=prompt, action_executor=_exec, event_emitter=lambda e, d: None)
            except Exception:
                replay = None
            if replay and replay.success:
                payload = {
                    "success": True,
                    "result": f"Replayed learned procedure: {replay.message}",
                    "steps": [],
                    "source": "procedure_replay",
                }
                return payload
        if _complex:
            try:
                steps = self._decompose_goal_to_subtasks(prompt)
            except Exception:
                steps = []
            if isinstance(steps, list) and len(steps) >= 2:
                try:
                    self._append_activity(
                        "[run_automation_from_prompt] executing decomposed subtasks",
                        level="info",
                    )
                except Exception:
                    pass
                try:
                    decomp_result = self._run_decomposed_goal(prompt, steps)
                except Exception as exc:
                    decomp_result = {"success": False, "error": str(exc), "steps": [], "source": "goal_decomposer"}
                if decomp_result.get("success") or len(decomp_result.get("steps") or []) > 0:
                    return decomp_result
        if _complex:
            try:
                plan_actions = self._generate_plan_actions(prompt, agent)
            except Exception:
                plan_actions = []
            if plan_actions:
                try:
                    self._append_activity(
                        "[run_automation_from_prompt] executing planned steps",
                        level="info",
                    )
                except Exception:
                    pass
                try:
                    planned_result = self._execute_plan_actions(goal=prompt, plan_actions=plan_actions, agent=agent)
                except Exception as exc:
                    planned_result = {"success": False, "error": str(exc), "steps": [], "source": "planner_executor"}
                if planned_result.get("success") or len(planned_result.get("steps") or []) > 0:
                    try:
                        self._append_activity(
                            f"[run_automation_from_prompt] planner executor returned success={planned_result.get('success')}",
                            level="info",
                        )
                    except Exception:
                        pass
                    return planned_result
        if _complex:
            try:
                self._append_activity(
                    "[run_automation_from_prompt] dispatching to _run_task_agent (agent loop)",
                    level="info",
                )
                agent_result = self._run_task_agent(prompt, agent=agent)
                if agent_result is not None:
                    if agent is not None and (not agent_result.get("success")) and not (agent_result.get("steps") or []):
                        return self._run_agent_assistant_fallback(
                            prompt=prompt,
                            agent=agent,
                            reason="task_agent_unavailable_for_goal",
                        )
                    self._append_activity(
                        f"[run_automation_from_prompt] agent returned success={agent_result.get('success')}",
                        level="info",
                    )
                    return agent_result
                # Agent returned None → fall through to legacy quick paths
                self._append_activity(
                    "[run_automation_from_prompt] agent returned None — falling through to legacy",
                    level="warning",
                )
            except Exception as exc:
                self._append_activity(
                    f"[run_automation_from_prompt] agent error, falling back to legacy: {exc}",
                    level="warning",
                )

        quick_sequence = self._quick_automation_sequence(prompt)
        if quick_sequence is not None:
            self._append_activity(
                f"[run_automation_from_prompt] quick_sequence matched ({len(quick_sequence)} cmds)",
                level="info",
            )
            return self._execute_automation_sequence(
                action_name="Quick automation sequence",
                commands=quick_sequence,
                source="quick_sequence",
                goal=prompt,
                agent=agent,
            )

        # Prioritize quick commands for screenshot requests to ensure Desktop path works reliably
        quick_command = self._quick_automation_command(prompt)
        if quick_command is not None:
            self._append_activity(
                f"[run_automation_from_prompt] quick_command matched: {json.dumps(quick_command)[:120]}",
                level="info",
            )
            try:
                return self.run_automation(action_name="Quick automation", command=quick_command, agent=agent)
            except Exception:
                pass

        # Fall back to LLM for other commands
        self._append_activity(
            "[run_automation_from_prompt] no quick match — falling back to LLM-generated command",
            level="info",
        )
        generated = self.generate_automation_command(prompt=prompt)
        if generated.get("success") and isinstance(generated.get("command"), dict):
            command = generated["command"]
            try:
                command = self._augment_automation_command_from_prompt(prompt, command)
            except Exception:
                pass
            result = self.run_automation(action_name=generated.get("action_name", "Automation action"), command=command, agent=agent)
            result["command"] = command
            result["source"] = generated.get("source")
            try:
                self._maybe_learn_template(prompt, command)
            except Exception:
                pass
            return result

        workaround = self._generate_automation_workaround_sequence(prompt=prompt)
        if workaround.get("success") and isinstance(workaround.get("commands"), list):
            commands = workaround.get("commands") or []
            sequence_result = self._execute_automation_sequence(
                action_name="Automation workaround sequence",
                commands=commands,
                source=str(workaround.get("source", "workaround")),
                goal=prompt,
                agent=agent,
            )
            sequence_result["commands"] = commands
            sequence_result["source"] = workaround.get("source", "workaround")
            if workaround.get("notes"):
                sequence_result["notes"] = workaround.get("notes")
            return sequence_result

        generated_clarifications = generated.get("clarifications") or []
        workaround_clarifications = workaround.get("clarifications") or []
        merged_clarifications: List[str] = []
        for item in list(generated_clarifications) + list(workaround_clarifications):
            text = str(item or "").strip()
            if text and text not in merged_clarifications:
                merged_clarifications.append(text)

        if agent is not None:
            return self._run_agent_assistant_fallback(
                prompt=prompt,
                agent=agent,
                reason="automation_path_could_not_handle_goal",
            )

        return {
            "success": False,
            "command": generated.get("command"),
            "source": workaround.get("source") or generated.get("source"),
            "clarifications": merged_clarifications,
            "error": workaround.get("error")
            or generated.get("error")
            or "Unable to generate a valid automation command.",
        }

    def set_automation_policy(self, approval_mode: Optional[str] = None, risk_threshold: Optional[float] = None) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        try:
            import os
            if approval_mode is not None:
                mode = str(approval_mode).strip().lower()
                os.environ["AUTOMATION_APPROVAL_MODE"] = mode
                dispatcher = self._get_dispatcher()
                try:
                    dispatcher.governor.mode = mode
                except Exception:
                    pass
                result["approval_mode"] = mode
            if risk_threshold is not None:
                try:
                    threshold_str = str(float(risk_threshold))
                except Exception:
                    threshold_str = str(risk_threshold)
                os.environ["AUTOMATION_RISK_THRESHOLD"] = threshold_str
                result["risk_threshold"] = float(os.getenv("AUTOMATION_RISK_THRESHOLD", threshold_str))
            if result:
                self._append_activity("Automation policy updated.", level="info")
                self._emit("runtime_metrics", self.get_runtime_metrics())
        except Exception as exc:
            self._append_activity(f"Automation policy update failed: {exc}", level="error")
            return {"error": str(exc)}
        return result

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
        def llm_generator(prompt_text: str, system_context: Optional[str] = None, format: Optional[str] = None) -> str:
            chunks: List[str] = []
            for chunk in self.ollama.generate_response(prompt_text, system_context=system_context, format=format):
                chunks.append(chunk)
                if len("".join(chunks)) > 4000:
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
        plan_actions: List[Dict[str, Any]] = []
        if task_agent_ready:
            try:
                agent_instance = TaskAgent(
                    llm_generator=llm_generator,
                    action_executor=lambda c: "",
                    desktop_controller=desktop_controller,
                    max_iterations=int(os.getenv("TASK_AGENT_MAX_ITERATIONS", "12")),
                    step_delay=float(os.getenv("TASK_AGENT_STEP_DELAY", "1.0")),
                    enable_vision=os.getenv("SECRETARY_VISION_ENABLED", "false").lower() in ("true", "1", "yes", "on"),
                    browser_state_provider=browser_state_provider,
                    governor=getattr(dispatcher, "governor", None),
                    event_emitter=lambda e, d: None,
                    procedure_memory=proc_memory,
                    planning_enabled=planning_enabled_cfg,
                    replan_limit=replan_limit_cfg,
                    allowed_tools=effective_tools or None,
                )
                st = agent_instance._observe()
                ws = self._capture_world_state(lightweight=True)
                ctx = ""
                try:
                    cm = getattr(self, "_context_manager", None)
                    if cm is not None:
                        ctx = cm.get_context_text(goal=prompt, max_items=12)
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
        system_context = (
            "Return ONLY a JSON array of subtasks. Each item must have fields: "
            "index (int), name (string), description (string), hint_tools (array of strings). "
            "Focus on clear, atomic steps suitable for desktop/browser automation."
        )
        text = ""
        chunks: List[str] = []
        for chunk in self.ollama.generate_response(clean, system_context=system_context, format=None):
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
        for i, s in enumerate(steps):
            step_goal = f"{s.get('name')}: {s.get('description')}".strip() or s.get("name") or f"step_{i+1}"
            aid = agents[min(i, len(agents) - 1)].id
            res = self._agent_manager.run_agent(aid, step_goal, origin="decomposition")
            out_steps.append({"index": i + 1, "agent_id": aid, "action": step_goal, "success": bool(res.get("success")), "result": str(res.get("result") or "")[:200]})
            summary = f"{summary} {res.get('result') or ''}".strip()
        payload = {"success": all(x.get("success") for x in out_steps), "result": summary, "steps": out_steps, "source": "goal_decomposer"}
        return payload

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

        self._append_activity(
            f"Task agent activated for: {prompt[:80]}{'…' if len(prompt) > 80 else ''}",
            level="info",
        )

        # --- LLM generator callable ---
        # The TaskAgent expects a callable (prompt_text, system_context) -> str.
        # We collect the streaming chunks from Ollama into a single string.
        def llm_generator(prompt_text: str, system_context: Optional[str] = None, format: Optional[str] = None) -> str:
            chunks: List[str] = []
            for chunk in self.ollama.generate_response(
                prompt_text,
                system_context=system_context,
                format=format,
            ):
                chunks.append(chunk)
                # Safety limit: agent prompts should not need huge responses
                if len("".join(chunks)) > 4000:
                    break
            return "".join(chunks).strip()

        try:
            dispatcher.set_llm_generator(llm_generator)
        except Exception:
            pass

        # --- Action executor callable ---
        # The TaskAgent expects a callable (command_dict) -> str.
        def action_executor(command: Dict[str, Any]) -> str:
            dispatcher = self._get_dispatcher()
            result = dispatcher.dispatch(command)
            # Publish feedback to renderer directly
            try:
                self._emit("ACTION_EXECUTED", {"command": command, "result": result, "source": "task_agent"})
            except Exception:
                pass
            # Also publish to event bus if available
            if self.event_bus is not None:
                try:
                    self.event_bus.publish(
                        "ACTION_EXECUTED",
                        {"command": command, "result": result, "source": "task_agent"},
                    )
                except Exception:
                    pass
            return str(result or "")

        # --- Event emitter for agent status ---
        def agent_event_emitter(event_type: str, data: Dict[str, Any]) -> None:
            self._emit(event_type, data)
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
                pid = data.get("procedure_id", "?")
                sc = data.get("steps_count", "?")
                self._append_activity(
                    f"Learned procedure ({sc} steps) for: {msg[:100]}",
                    level="success",
                )
            elif event_type == "procedure_replay_started":
                pid = data.get("procedure_id", "?")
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
                pid = data.get("procedure_id", "?")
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
                enable_vision=os.getenv("SECRETARY_VISION_ENABLED", "false").lower()
                in ("true", "1", "yes", "on"),
                browser_state_provider=browser_state_provider,
                governor=getattr(dispatcher, "governor", None),
                event_emitter=agent_event_emitter,
                procedure_memory=proc_memory,
                planning_enabled=planning_enabled_cfg,
                replan_limit=replan_limit_cfg,
                allowed_tools=self._effective_agent_tools(agent) if isinstance(agent, dict) else None,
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
            return None

        try:
            combined_goal = prompt
            try:
                ctx = ""
                cm = getattr(self, "_context_manager", None)
                if cm is not None:
                    ctx = cm.get_context_text(goal=prompt, max_items=12)
                if ctx:
                    combined_goal = f"{prompt}\n\nContext:\n{ctx}"
                    self._emit("context_injected", {"goal": prompt, "context": ctx, "source": "context_manager"})
            except Exception:
                combined_goal = prompt
            agent_result = agent_instance.run(goal=combined_goal)
        except Exception as exc:
            self._append_activity(f"[_run_task_agent] agent.run() raised: {exc}", level="error")
            return None

        if agent_result is None:
            self._append_activity("[_run_task_agent] agent.run() returned None", level="warning")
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
        return payload

    def generate_automation_command(self, prompt: str) -> Dict[str, Any]:
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            raise ValueError("Prompt is required.")
        system_context = (
            "Return only a JSON object for a single automation command. "
            "Fields: tool, action, and params (or arguments). "
            "Allowed tools: open_app, browser, desktop. "
            "Do not include commentary or markdown."
        )
        text = ""
        try:
            chunks: List[str] = []
            for chunk in self.ollama.generate_response(clean_prompt, system_context=system_context):
                chunks.append(chunk)
                if len("".join(chunks)) > 1200:
                    break
            text = "".join(chunks).strip()
        except Exception as exc:
            error = str(exc)
            return {
                "success": False,
                "command": None,
                "source": "ollama",
                "clarifications": [
                    "Provide the tool (open_app, browser, or desktop).",
                    "Specify action and required parameters."
                ],
                "error": error or "LLM generation failed.",
            }
        import re, json
        match = re.search(r"\{[\s\S]*\}", text or "")
        command = None
        if match:
            try:
                command = json.loads(match.group(0))
            except Exception:
                command = None
        if isinstance(command, dict):
            tool = str(command.get("tool", "")).strip()
            action = str(command.get("action", "")).strip()
            params = command.get("params") or command.get("arguments") or {}
            if isinstance(params, dict) and tool:
                return {"success": True, "command": command, "source": "ollama", "clarifications": []}
        clarifications = [
            "What kind of action do you want: open app, open URL, search, click, extract, type, hotkey, screenshot, or open file?",
            "Provide the exact target (app name, URL, selector, text, coordinates, key combo, or file path).",
        ]
        return {
            "success": False,
            "command": command if isinstance(command, dict) else None,
            "source": "ollama",
            "clarifications": clarifications,
            "error": "Unable to generate a valid automation command.",
        }

    def _adapt_persona_from_prompt(self, prompt: str, response: str, source: str) -> None:
        lowered = (prompt or "").lower()
        if any(k in lowered for k in ("be concise", "short answer", "brief")):
            self._apply_persona_signal("verbosity", -0.05, confidence=0.95)
        if any(k in lowered for k in ("explain", "detailed", "elaborate", "why")):
            self._apply_persona_signal("verbosity", +0.05, confidence=0.95)
        if source == "voice":
            self._apply_persona_signal("tone", +0.02, confidence=0.8)
        if any(k in lowered for k in ("careful", "confirm", "ask before")):
            self._apply_persona_signal("risk_tolerance", -0.05, confidence=0.95)

    def _is_sensitive_prompt(self, prompt: str) -> bool:
        if not prompt:
            return False
        for group in self.MEMORY_CATEGORY_KEYWORDS.values():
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

    def _redact_text_for_cloud(
        self,
        text: str,
        store: IdentityStore,
        replacements: Dict[str, str],
    ) -> str:
        if not text:
            return text
        redacted, repl = map_placeholders(text, store)
        if repl:
            replacements.update(repl)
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
        base_redacted, replacements = map_placeholders(prompt, store)
        privacy = compute_privacy(prompt)
        risk_labels = sorted({m.get("label") for m in privacy.get("matched", []) if m.get("label")})
        allow_cloud = not self._is_privacy_risk(prompt)
        if re.search(
            r"\b(do not|don't|never)\s+(share|send|upload)\b.*\b(cloud|external|remote)\b",
            (prompt or "").lower(),
        ):
            allow_cloud = False
        system_context = (
            "You are a privacy translation layer. Rewrite the request to remove personal or sensitive data. "
            "Preserve intent and necessary technical details. Keep any existing placeholders (e.g., <<EMAIL_1>>). "
            "Return ONLY JSON with keys: redacted_prompt (string), allow_cloud (boolean), risk_labels (array). "
            "If unsure about safety, set allow_cloud=false."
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
        if self._is_privacy_risk(prompt):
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
        items = [a.to_dict() for a in self._agent_manager.list()]
        return {"agents": items, "count": len(items)}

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
        ok = self._agent_manager.delete(agent_id)
        self._agent_manager.persist()
        return {"deleted": bool(ok)}

    def reorder_agents(self, order_ids: List[str]) -> Dict[str, Any]:
        self._agent_manager.reorder(order_ids)
        self._agent_manager.persist()
        return {"reordered": True, "count": len(self._agent_manager.list())}

    def list_tasks(self) -> Dict[str, Any]:
        return {"tasks": self._agent_manager.list_tasks(), "paused": self._agent_manager.task_paused()}

    def pause_tasks(self, paused: bool) -> Dict[str, Any]:
        self._agent_manager.set_task_paused(bool(paused))
        return {"paused": self._agent_manager.task_paused()}

    def cancel_task(self, index: int) -> Dict[str, Any]:
        ok = self._agent_manager.cancel_task(int(index))
        return {"canceled": bool(ok)}

    def update_task_priority(self, index: int, priority: int) -> Dict[str, Any]:
        ok = self._agent_manager.update_task_priority(int(index), int(priority))
        return {"updated": bool(ok)}

    def retry_task(self, index: int) -> Dict[str, Any]:
        ok = self._agent_manager.retry_task(int(index))
        return {"retried": bool(ok)}

    def run_agent(
        self,
        agent_id: str,
        prompt: str,
        allowed_tools: Optional[List[str]] = None,
        approved_plan_actions: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        return self._agent_manager.run_agent(
            agent_id,
            prompt,
            origin="manual",
            allowed_tools=allowed_tools,
            approved_plan_actions=approved_plan_actions,
        )

    def preview_agent_plan(self, agent_id: str, prompt: str) -> Dict[str, Any]:
        task_agent_ready = bool(TASK_AGENT_AVAILABLE and TaskAgent is not None)
        agent = self._agent_manager.get(agent_id)
        if agent is None:
            return {"success": False, "error": "Agent not found"}
        effective_tools = self._effective_agent_tools(agent)
        try:
            dispatcher = self._get_dispatcher()
        except Exception as exc:
            dispatcher = None
        def llm_generator(prompt_text: str, system_context: Optional[str] = None, format: Optional[str] = None) -> str:
            chunks: List[str] = []
            for chunk in self.ollama.generate_response(prompt_text, system_context=system_context, format=format):
                chunks.append(chunk)
                if len("".join(chunks)) > 4000:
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
        approval_mode = None
        cloud_pref = None
        replan_limit_cfg = None
        planning_enabled_cfg = None
        risk_override: Optional[float] = None
        try:
            cfg = agent.builder_state if isinstance(agent.builder_state, dict) else {}
            ta_cfg = (agent.to_dict().get("taskAgentConfig") if hasattr(agent, "to_dict") else None) or {}
            if isinstance(ta_cfg, dict):
                planning_mode = str(ta_cfg.get("planningMode", "") or "").strip().upper()
                if planning_mode:
                    planning_enabled_cfg = True
                cloud_pref = str(ta_cfg.get("cloudPreference", "") or "").strip().lower() or None
                use_cloud = ta_cfg.get("useCloud")
                if use_cloud is False:
                    cloud_pref = "avoid"
                if ta_cfg.get("replanLimit") is not None:
                    try:
                        replan_limit_cfg = int(ta_cfg.get("replanLimit"))
                    except Exception:
                        pass
            policies = agent.policies if isinstance(agent.policies, dict) else {}
            approval_mode = str(policies.get("approval_mode", "") or "").strip().lower() or None
            if policies.get("risk_threshold") is not None:
                try:
                    risk_override = float(policies.get("risk_threshold"))
                except Exception:
                    pass
        except Exception:
            pass

        prior_mode = None
        has_prior_mode = False
        if dispatcher is not None:
            try:
                prior_mode = getattr(dispatcher.governor, "mode", None)
                has_prior_mode = True
            except Exception:
                prior_mode = None
                has_prior_mode = False

        payload: Dict[str, Any] = {
            "success": False,
            "steps": [],
            "plan_actions": [],
            "source": "plan_preview",
            "goal": str(prompt or "") or str(agent.goal or ""),
            "error": "No executable plan could be generated.",
        }
        agent_snapshot = agent.to_dict()

        try:
            if approval_mode and dispatcher is not None:
                try:
                    dispatcher.governor.mode = approval_mode
                except Exception:
                    pass
            if risk_override is not None:
                try:
                    set_threshold_override(risk_override)
                except Exception:
                    pass

            combined_goal = str(prompt or "").strip() or str(agent.goal or "")
            if not combined_goal:
                payload["error"] = "Prompt or saved goal is required."
                return payload

            ctx = ""
            cm = getattr(self, "_context_manager", None)
            if cm is not None:
                try:
                    ctx = cm.get_context_text(goal=combined_goal, max_items=12)
                except Exception:
                    ctx = ""
            if ctx:
                combined_goal = f"{combined_goal}\n\nContext:\n{ctx}"

            plan_actions: List[Dict[str, Any]] = []
            if task_agent_ready:
                try:
                    agent_instance = TaskAgent(
                        llm_generator=llm_generator,
                        action_executor=lambda c: "",
                        desktop_controller=desktop_controller,
                        max_iterations=int(os.getenv("TASK_AGENT_MAX_ITERATIONS", "12")),
                        step_delay=float(os.getenv("TASK_AGENT_STEP_DELAY", "1.0")),
                        enable_vision=os.getenv("SECRETARY_VISION_ENABLED", "false").lower() in ("true", "1", "yes", "on"),
                        browser_state_provider=browser_state_provider,
                        governor=getattr(dispatcher, "governor", None),
                        event_emitter=lambda e, d: None,
                        procedure_memory=proc_memory,
                        planning_enabled=planning_enabled_cfg,
                        replan_limit=replan_limit_cfg,
                        allowed_tools=effective_tools or None,
                    )
                    if cloud_pref == "avoid":
                        try:
                            setattr(agent_instance._cloud_planner, "can_use_cloud_planning", lambda estimated_tokens=1000: False)
                        except Exception:
                            pass
                    st = agent_instance._observe()
                    plan_actions = agent_instance._generate_plan(goal=combined_goal, state_text=st.to_prompt_context())
                except Exception:
                    plan_actions = []

            plan_actions = self._normalize_document_plan_actions(
                str(prompt or "") or str(agent.goal or ""),
                plan_actions,
                agent_like=agent,
            )
            executable_actions, _translated = self._extract_executable_plan_actions(plan_actions)
            if not executable_actions:
                plan_actions = self._synthesize_skill_plan_actions(
                    str(prompt or "") or str(agent.goal or ""),
                    agent_like=agent,
                )
                executable_actions, _translated = self._extract_executable_plan_actions(plan_actions)
            if not executable_actions:
                return payload

            steps: List[Dict[str, Any]] = []
            for idx, act in enumerate(executable_actions[:8], start=1):
                desc = str(act.get("action", "unknown") or "unknown")
                params = {k: v for k, v in act.items() if k != "action"}
                steps.append({"index": idx, "action": desc, "params": params})

            payload = {
                "success": True,
                "steps": steps,
                "plan_actions": executable_actions,
                "source": "plan_preview",
                "goal": str(prompt or "") or str(agent.goal or ""),
            }

            try:
                with self._agent_manager._lock:
                    agent.console.append({
                        "timestamp": datetime.now().strftime("%H:%M:%S"),
                        "level": "INFO",
                        "event_type": "PLAN_PREVIEW",
                        "message": f"steps={len(steps)}",
                        "metadata": {"steps": steps},
                    })
                    agent.console = agent.console[-500:]
                    agent_snapshot = agent.to_dict()
            except Exception:
                agent_snapshot = agent.to_dict()

            return payload
        finally:
            try:
                clear_threshold_override()
            except Exception:
                pass
            if dispatcher is not None and has_prior_mode:
                try:
                    dispatcher.governor.mode = prior_mode
                except Exception:
                    pass
            payload["agent"] = agent_snapshot

    def _quick_automation_sequence(self, prompt: str) -> Optional[List[Dict[str, Any]]]:
        raw = (prompt or "").strip()
        if not raw:
            return None
        return None

    def _quick_automation_command(self, prompt: str) -> Optional[Dict[str, Any]]:
        raw = (prompt or "").strip()
        if not raw:
            return None
        return None

    def _generate_automation_workaround_sequence(self, prompt: str) -> Dict[str, Any]:
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            return {"success": False, "commands": [], "source": "workaround", "clarifications": ["Prompt required"], "error": "Prompt is required."}
        return {"success": False, "commands": [], "source": "workaround", "clarifications": ["Specify action and parameters"], "error": "No workaround available"}

@dataclass
class RuntimeAgent:
    id: str
    name: str
    goal: str = ""
    strategy: str = ""
    state: str = "idle"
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
        home = os.path.expanduser("~")
        self._store_path = os.path.join(home, ".secretary_agents.json")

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
    ) -> Dict[str, Any]:
        agent = self.get(agent_id)
        if agent is None:
            return {"success": False, "error": "Agent not found"}
        use_goal = str(agent.goal or "").strip()
        manual_prompt = str(prompt or "").strip()
        effective_prompt = manual_prompt or use_goal
        if not effective_prompt:
            return {"success": False, "error": "Prompt or saved goal is required.", "agent": agent.to_dict()}
        try:
            with self._lock:
                agent.state = "running"
        except Exception:
            pass
        agent_payload = agent.to_dict()
        if isinstance(allowed_tools, list) and allowed_tools:
            cleaned = []
            for t in allowed_tools:
                s = str(t or "").strip()
                if s:
                    cleaned.append(s)
            if cleaned:
                agent_payload["tools"] = cleaned
                agent_payload["tool_restriction_active"] = True
        else:
            agent_payload["tools"] = self._service._effective_agent_tools(agent_payload)
        result = self._service.run_automation_from_prompt(
            prompt=effective_prompt,
            agent=agent_payload,
            approved_plan_actions=approved_plan_actions,
        )
        agent_snapshot = agent.to_dict()
        try:
            with self._lock:
                agent.console.append({
                    "timestamp": datetime.now().strftime("%H:%M:%S"),
                    "level": "SUCCESS" if result.get("success") else "ERROR",
                    "event_type": "AGENT_RUN_RESULT",
                    "message": str(result.get("result") or result.get("error") or ""),
                    "metadata": {
                        "source": result.get("source"),
                        "steps_count": len(result.get("steps") or []),
                        "goal": effective_prompt or None,
                        "origin": origin,
                    },
                })
                entry = {
                    "timestamp": datetime.now().strftime("%H:%M:%S"),
                    "level": "INFO",
                    "event_type": "PLAN_CREATED",
                    "message": f"steps={len(result.get('steps') or [])}",
                    "metadata": {"steps": result.get("steps") or []},
                }
                agent.console.append(entry)
                mem_entry = {
                    "goal": effective_prompt,
                    "summary": result.get("result"),
                    "success": bool(result.get("success")),
                    "time": datetime.now().isoformat(timespec="seconds"),
                }
                agent.short_term_memory.append(mem_entry)
                if mem_entry["success"]:
                    agent.long_term_memory.append(mem_entry)
                if result.get("learned_procedure"):
                    agent.procedures.append(result["learned_procedure"])
                agent.console = agent.console[-500:]
                agent.short_term_memory = agent.short_term_memory[-200:]
                agent.long_term_memory = agent.long_term_memory[-200:]
                agent.procedures = agent.procedures[-50:]
                agent.state = "idle" if result.get("success") else "error"
                agent_snapshot = agent.to_dict()
        except Exception:
            pass
        result["agent"] = agent_snapshot
        try:
            self._reflect_and_enqueue(agent, result)
        except Exception:
            pass
        try:
            self._apply_on_success_triggers(agent, result, origin=origin)
        except Exception:
            pass
        return result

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
        if any(term in p for term in ["delete", "remove", "format", "rm -rf", "shutdown"]):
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

    def run_pipeline(self, coordinator_id: str, agent_ids: List[str], goal: str) -> Dict[str, Any]:
        summary = ""
        pipeline_success = True
        for idx, aid in enumerate(agent_ids):
            step_prompt = f"{goal}. Context: {summary}" if summary else goal
            with self._lock:
                a = self.get(coordinator_id)
                if a:
                    a.console.append({
                        "timestamp": datetime.now().strftime("%H:%M:%S"),
                        "level": "INFO",
                        "event_type": "COORDINATOR_STEP",
                        "message": f"Dispatching to agent {aid}",
                        "metadata": {"index": idx},
                    })
                    a.console = a.console[-500:]
            result = self.run_agent(aid, step_prompt)
            pipeline_success = pipeline_success and bool(result.get("success"))
            summary = f"{summary} {result.get('result') or ''}".strip()
        payload = {"success": pipeline_success, "result": summary}
        return payload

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
            dispatcher = self._get_dispatcher()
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
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            raise ValueError("Prompt is required.")

        base_error = ""
        command = None
        clarifications: List[str] = []
        source = "ollama"

        try:
            response_text = self._generate_automation_from_ollama(clean_prompt)
            command = self._parse_automation_json(response_text)
            if command is not None:
                ok, clarifications = self._validate_automation_command(command)
                if ok:
                    return {"success": True, "command": command, "source": source, "clarifications": []}
        except Exception as exc:
            base_error = str(exc)

        try:
            gemini = GeminiClient()
            if gemini.api_key:
                source = "gemini"
                response_text = self._generate_automation_from_gemini(gemini, clean_prompt)
                command = self._parse_automation_json(response_text)
                if command is not None:
                    ok, clarifications = self._validate_automation_command(command)
                    if ok:
                        return {"success": True, "command": command, "source": source, "clarifications": []}
        except Exception as exc:
            if not base_error:
                base_error = str(exc)

        if not clarifications:
            clarifications = self._automation_clarifications(command)

        return {
            "success": False,
            "command": command,
            "source": source,
            "clarifications": clarifications,
            "error": base_error or "Unable to generate a valid automation command.",
        }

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
            gemini = GeminiClient()
            if gemini.api_key:
                source = "gemini_workaround"
                response_text = self._generate_workaround_sequence_from_gemini(gemini, clean_prompt)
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
        self.add_automation_template(template)

    def _generate_automation_from_ollama(self, prompt: str) -> str:
        system_context = self._automation_llm_system_context()
        chunks: List[str] = []
        for chunk in self.ollama.generate_response(prompt, system_context=system_context):
            chunks.append(chunk)
            if len("".join(chunks)) > 1200:
                break
        return "".join(chunks).strip()

    def _generate_workaround_sequence_from_ollama(self, prompt: str) -> str:
        system_context = self._automation_workaround_system_context()
        chunks: List[str] = []
        for chunk in self.ollama.generate_response(prompt, system_context=system_context):
            chunks.append(chunk)
            if len("".join(chunks)) > 2600:
                break
        return "".join(chunks).strip()

    def _generate_workaround_sequence_from_gemini(self, client: GeminiClient, prompt: str) -> str:
        system_context = self._automation_workaround_system_context()
        if self._assistant_privacy_mode == "strict":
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

            recovered = self._ai_workaround_for_command(command)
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
            self._apply_persona_signal("verbosity", -0.05, confidence=0.95)
        if any(k in lowered for k in ("explain", "detailed", "elaborate", "why")):
            self._apply_persona_signal("verbosity", +0.05, confidence=0.95)
        if source == "voice":
            self._apply_persona_signal("tone", +0.02, confidence=0.8)
        if any(k in lowered for k in ("careful", "confirm", "ask before")):
            self._apply_persona_signal("risk_tolerance", -0.05, confidence=0.95)

    def _adapt_persona_from_automation_payload(self, payload: Dict[str, Any]) -> None:
        result = str(payload.get("result", "")).lower()
        if "denied" in result:
            self._apply_persona_signal("risk_tolerance", -0.05, confidence=1.0)
        elif payload.get("success"):
            self._apply_persona_signal("risk_tolerance", +0.02, confidence=0.7)
    def _assistant_llm_label(self) -> str:
        if self._assistant_llm_mode == "hybrid":
            return f"hybrid(local={self.local_llm.base_url},cloud={self.cloud_llm.base_url})"
        if self._assistant_llm_mode == "cloud":
            return self.cloud_llm.base_url
        return self.local_llm.base_url

    def _assistant_model_label(self) -> str:
        if self._assistant_llm_mode == "hybrid":
            return f"local={self.local_llm.model},cloud={self.cloud_llm.model}"
        if self._assistant_llm_mode == "cloud":
            return self.cloud_llm.model
        return self.local_llm.model

    def _pick_assistant_llm(
        self,
        prompt: str,
        system_context: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> AssistantLLM:
        mode = self._assistant_llm_mode
        if mode == "cloud":
            return self.cloud_llm if self.cloud_llm.is_configured() else self.local_llm
        if mode == "local":
            return self.local_llm
        prompt_text = (prompt or "").lower()
        if self._is_sensitive_prompt(prompt_text):
            return self.local_llm
        if not self.cloud_llm.is_configured():
            return self.local_llm
        if self._is_cloud_preferred_prompt(prompt_text):
            return self.cloud_llm
        if self._is_complex_task(prompt_text):
            return self.cloud_llm
        if self._should_route_to_cloud(prompt, system_context=system_context, history=history):
            return self.cloud_llm
        return self.local_llm

    def _is_sensitive_prompt(self, prompt: str) -> bool:
        if not prompt:
            return False
        for group in self.MEMORY_CATEGORY_KEYWORDS.values():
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
        )
        return any(term in prompt for term in terms)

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
        mcs = float(self._system_profile.get("capability_level", 0))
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
        redacted, repl = map_placeholders(text, store)
        if repl:
            replacements.update(repl)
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
        base_redacted, replacements = map_placeholders(prompt, store)
        privacy = compute_privacy(prompt)
        risk_labels = sorted({m.get("label") for m in privacy.get("matched", []) if m.get("label")})
        allow_cloud = not self._is_privacy_risk(prompt)
        if re.search(r"\b(do not|don't|never)\s+(share|send|upload)\b.*\b(cloud|external|remote)\b", (prompt or "").lower()):
            allow_cloud = False
        system_context = (
            "You are a privacy translation layer. Rewrite the request to remove personal or sensitive data. "
            "Preserve intent and necessary technical details. Keep any existing placeholders (e.g., <<EMAIL_1>>). "
            "Return ONLY JSON with keys: redacted_prompt (string), allow_cloud (boolean), risk_labels (array). "
            "If unsure about safety, set allow_cloud=false."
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
        if self._is_privacy_risk(prompt):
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

    def _build_system_profile(self) -> Dict[str, Any]:
        ram_gb = self._detect_ram_gb()
        gpu_vram = self._detect_gpu_vram_gb()
        model_size = self._parse_model_size_b(self.local_llm.model)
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

    def _generate_automation_from_gemini(self, client: GeminiClient, prompt: str) -> str:
        system_context = self._automation_llm_system_context()
        if self._assistant_privacy_mode == "strict":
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
        if not hasattr(self, "local_llm") or self.local_llm is None:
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
            for chunk in self.local_llm.generate_response(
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
            if not hasattr(self, "local_llm") or self.local_llm is None:
                return ""
            system_context = (
                "Rewrite the user's command into a concise, imperative desktop-automation instruction.\n"
                "- Fix typos and grammar, expand abbreviations\n"
                "- Preserve app/site names and user intent\n"
                "- Remove filler words and greetings\n"
                "- Output a single sentence without explanations"
            )
            chunks: List[str] = []
            for chunk in self.local_llm.generate_response(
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
        return m.get(lowered, name.strip())

    @staticmethod
    def _is_known_app(name: str) -> bool:
        known = {
            "google chrome",
            "safari",
            "firefox",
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
            wants_first_result = bool(re.search(r"\b(?:first|1st)\s+(?:result|link)\b", lowered))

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
            self._append_activity(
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
        tmpl = self._match_template(raw)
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
        result = self.run_automation(action_name="Web search", command=command)
        result["source"] = "web_search"
        return result

    def _run_system_control(self, prompt: str) -> Dict[str, Any]:
        quick_cmd = self._quick_automation_command(prompt)
        if quick_cmd:
            result = self.run_automation(action_name="System control", command=quick_cmd)
            result["source"] = "system_control"
            return result
        quick_seq = self._quick_automation_sequence(prompt)
        if quick_seq:
            result = self._execute_automation_sequence(
                action_name="System control sequence",
                commands=quick_seq,
                source="system_control_sequence",
            )
            result["source"] = "system_control"
            return result
        fallback = self.run_automation_from_prompt(prompt)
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
            resolved = self._resolve_context_path(str(raw))
            if resolved and not resolved[1]:
                path = resolved[0]
                if path not in seen:
                    candidates.append(path)
                    seen.add(path)

        for match in re.findall(r"([\\w\\-./~]+\\.pdf)", prompt or ""):
            resolved = self._resolve_context_path(match)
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

        max_files = self._env_int("DOCUMENT_ANALYSIS_MAX_FILES", 3, 1, 20)
        candidates = candidates[:max_files]
        max_pages = self._env_int("DOCUMENT_ANALYSIS_MAX_PAGES", 6, 1, 50)
        max_chars = self._env_int("DOCUMENT_ANALYSIS_MAX_CHARS", 12000, 1000, 50000)
        max_sentences = self._env_int("DOCUMENT_ANALYSIS_MAX_SENTENCES", 6, 2, 20)
        max_highlights = self._env_int("DOCUMENT_ANALYSIS_MAX_HIGHLIGHTS", 6, 2, 20)
        max_keywords = self._env_int("DOCUMENT_ANALYSIS_MAX_KEYWORDS", 10, 3, 30)
        max_output = self._env_int("DOCUMENT_ANALYSIS_MAX_OUTPUT_CHARS", 6000, 1000, 20000)
        ocr_enabled = self._env_bool("DOCUMENT_ANALYSIS_OCR_ENABLED", False)
        ocr_max_pages = self._env_int("DOCUMENT_ANALYSIS_OCR_MAX_PAGES", 2, 1, 20)
        ocr_max_images = self._env_int("DOCUMENT_ANALYSIS_OCR_MAX_IMAGES", 2, 1, 20)
        ocr_min_chars = self._env_int("DOCUMENT_ANALYSIS_OCR_MIN_TEXT_CHARS", 200, 0, 5000)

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
            if file_path.startswith(self._project_root):
                file_path = os.path.relpath(file_path, self._project_root)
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

        self._append_activity("Electron bridge service shutdown complete.")
        return {"closed": True}
