from __future__ import annotations

import json
import math
import os
import queue
import random
import re
import subprocess
import threading
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Any, Callable, Dict, List, Optional, Tuple
import time

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

from app.automation.dispatcher import ActionDispatcher
from app.check_bedrock import check_database, check_llm, check_vector_store
from app.core.event_bus import EventBus
from app.database import Log, get_sync_session
from app.llm_client import AssistantLLM
from app.gui.secretary_service import SecretaryService
from app.cloud import SecurityGuard
try:
    from app.perception.audio import DragonEar
    DRAGONEAR_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:  # pragma: no cover - runtime environment dependent
    DragonEar = None
    DRAGONEAR_IMPORT_ERROR = exc
from app.persona.engine import PersonaManager

UiCallback = Tuple[Callable[..., None], tuple, dict]


class SecretaryControlPanel(tk.Tk):
    POLL_INTERVAL_MS = 75
    STATS_INTERVAL_MS = 1000
    DEFAULT_EVENT_TYPES = ("USER_SPOKE", "LLM_REPLIED", "ACTION_EXECUTED")

    DOMAIN_ORDER = (
        ("overview", "Overview"),
        ("assistant", "Assistant"),
        ("automation", "Automation"),
        ("event_bus", "Event Bus"),
        ("persona", "Persona Engine"),
        ("agents", "Agents"),
        ("logs", "Logs"),
    )

    TRAIT_GROUPS = {
        "Personality": [
            "openness",
            "conscientiousness",
            "extraversion",
            "agreeableness",
            "neuroticism",
        ],
        "Behavioral Modifiers": ["verbosity", "tone", "risk_tolerance"],
    }

    def __init__(self) -> None:
        super().__init__()
        self.title("Cognitive Secretary - Operator Console")
        self.geometry("1360x880")
        self.minsize(1200, 780)

        self.ui_queue: "queue.Queue[UiCallback]" = queue.Queue()
        self._closing = False

        self._assistant_llm_mode = str(os.getenv("ASSISTANT_LLM_PROVIDER", "ollama")).strip().lower() or "ollama"
        self._assistant_cloud_provider = (
            str(os.getenv("ASSISTANT_LLM_CLOUD", "gemini")).strip().lower() or "gemini"
        )
        self.local_llm = AssistantLLM(provider="ollama")
        self.cloud_llm = AssistantLLM(provider=self._assistant_cloud_provider)
        self.llm = self.local_llm
        self.security_guard = SecurityGuard()
        self.dispatcher: Optional[ActionDispatcher] = None
        self.event_bus: Optional[EventBus] = None
        self.event_callbacks: Dict[str, Callable[[dict], None]] = {}
        self.service = SecretaryService(event_emitter=self._handle_service_event)
        self.persona_manager: Optional[PersonaManager] = None
        self.voice_agent: Optional[Any] = None
        self._voice_running = False
        self._voice_wave_job: Optional[str] = None
        self._voice_wave_phase = 0.0
        self._pending_voice_prompts: List[str] = []
        self._last_assistant_response: str = ""

        self._status_state = "idle"
        self._status_pulse_job: Optional[str] = None
        self._status_pulse_flag = False
        self._stream_cursor_job: Optional[str] = None
        self._stream_cursor_visible = False
        self._stream_cursor_phase = 0
        self._active_domain: Optional[str] = None
        self._new_event_counter = 0
        self._ambient_job: Optional[str] = None
        self._ambient_phase = 0.0
        self._presence_job: Optional[str] = None
        self._presence_phase = 0.0
        self._presence_state = "idle"
        self._response_glow_job: Optional[str] = None
        self._response_glow_phase = 0.0
        self._activity_flash_counter = 0
        self._last_health_results: Dict[str, bool] = {
            "LLM": False,
            "PostgreSQL": False,
            "Qdrant": False,
        }

        self._init_palette()
        self._init_styles()
        self._build_shell()
        self._build_overview_domain()
        self._build_assistant_domain()
        self._build_automation_domain()
        self._build_agents_domain()
        self._build_event_bus_domain()
        self._build_persona_domain()
        self._build_logs_domain()

        self.show_domain("overview")
        self.set_status("idle", "Ready")

    def _pick_assistant_llm(self, prompt: str) -> AssistantLLM:
        """Pick the appropriate LLM based on prompt sensitivity and configuration."""
        mode = self._assistant_llm_mode
        if mode == "cloud":
            return self.cloud_llm if self.cloud_llm.is_configured() else self.local_llm
        if mode == "local":
            return self.local_llm
        
        prompt_text = (prompt or "").lower()
        
        # Use enhanced security guard for sensitivity detection
        if self.security_guard.is_sensitive_request(prompt_text):
            print(f"[SecurityGuard] Sensitive request detected, forcing local LLM")
            return self.local_llm
            
        # Check if cloud is preferred for this prompt
        if self._is_cloud_preferred_prompt(prompt_text) and self.cloud_llm.is_configured():
            return self.cloud_llm
            
        return self.local_llm

    @staticmethod
    def _is_sensitive_prompt(prompt: str) -> bool:
        if not prompt:
            return False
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

    @staticmethod
    def _is_cloud_preferred_prompt(prompt: str) -> bool:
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
        self._append_activity("Operator console initialized.")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(self.POLL_INTERVAL_MS, self._drain_ui_queue)
        self.after(self.STATS_INTERVAL_MS, self._refresh_runtime_stats)

    def _init_palette(self) -> None:
        self.palette = {
            "bg_primary": "#070E1B",
            "bg_surface": "#0E1A2F",
            "bg_elevated": "#15243A",
            "bg_elevated_soft": "#1A2D47",
            "border": "#2A3F5D",
            "border_focus": "#3A627F",
            "text_primary": "#E9F2FF",
            "text_secondary": "#9CB1CC",
            "accent": "#22D3C5",
            "accent_soft": "#17B7A9",
            "accent_alt": "#4DA7FF",
            "success": "#22C884",
            "warning": "#F6B24B",
            "danger": "#FF5D6C",
            "log_bg": "#071224",
            "rail_bg": "#081224",
            "rail_hover": "#152942",
            "input_bg": "#07162D",
            "input_border": "#365679",
            "activity_flash": "#22395A",
        }

    def _init_styles(self) -> None:
        self.configure(bg=self.palette["bg_primary"])
        self.option_add("*Font", "{Avenir Next} 11")

        style = ttk.Style(self)
        style.theme_use("clam")

        style.configure(
            "Dark.Treeview",
            background=self.palette["bg_surface"],
            fieldbackground=self.palette["bg_surface"],
            foreground=self.palette["text_primary"],
            bordercolor=self.palette["border"],
            rowheight=28,
            relief="flat",
        )
        style.configure(
            "Dark.Treeview.Heading",
            background=self.palette["bg_elevated"],
            foreground=self.palette["text_primary"],
            relief="flat",
            font=("Avenir Next Demi Bold", 10),
        )
        style.map(
            "Dark.Treeview",
            background=[("selected", "#1D3B63")],
            foreground=[("selected", self.palette["text_primary"])],
        )

    def _hex_to_rgb(self, value: str) -> Tuple[int, int, int]:
        raw = value.lstrip("#")
        if len(raw) != 6:
            return (0, 0, 0)
        return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))

    def _mix_color(self, color_a: str, color_b: str, t: float) -> str:
        ratio = min(1.0, max(0.0, t))
        a_r, a_g, a_b = self._hex_to_rgb(color_a)
        b_r, b_g, b_b = self._hex_to_rgb(color_b)
        r = int(a_r + (b_r - a_r) * ratio)
        g = int(a_g + (b_g - a_g) * ratio)
        b = int(a_b + (b_b - a_b) * ratio)
        return f"#{r:02X}{g:02X}{b:02X}"

    def _build_shell(self) -> None:
        self.root_frame = tk.Frame(self, bg=self.palette["bg_primary"])
        self.root_frame.pack(fill="both", expand=True)

        self._build_top_command_bar()

        body = tk.Frame(self.root_frame, bg=self.palette["bg_primary"])
        body.pack(fill="both", expand=True, padx=18, pady=(0, 18))

        self.nav_rail = tk.Frame(
            body,
            bg=self.palette["rail_bg"],
            width=240,
            highlightthickness=1,
            highlightbackground=self.palette["border_focus"],
        )
        self.nav_rail.pack(side="left", fill="y", padx=(0, 16))
        self.nav_rail.pack_propagate(False)

        self.workspace = tk.Frame(
            body,
            bg=self.palette["bg_surface"],
            highlightthickness=1,
            highlightbackground=self.palette["border_focus"],
        )
        self.workspace.pack(side="left", fill="both", expand=True)

        self.domain_frames: Dict[str, tk.Frame] = {}
        self.nav_items: Dict[str, Dict[str, Any]] = {}

        self._build_navigation_rail()

    def _build_top_command_bar(self) -> None:
        shell = tk.Frame(
            self.root_frame,
            bg=self.palette["bg_surface"],
            highlightthickness=1,
            highlightbackground=self.palette["border"],
        )
        shell.pack(fill="x", padx=18, pady=(18, 12))

        top = tk.Frame(shell, bg=self.palette["bg_surface"])
        top.pack(fill="x", padx=14, pady=(12, 10))

        left = tk.Frame(top, bg=self.palette["bg_surface"])
        left.pack(side="left", fill="x", expand=True)

        tk.Label(
            left,
            text="Cognitive Secretary",
            bg=self.palette["bg_surface"],
            fg=self.palette["text_primary"],
            font=("Avenir Next Demi Bold", 17),
        ).pack(anchor="w")

        tk.Label(
            left,
            text="Your calm co-pilot for coding, operations, and day-to-day decisions",
            bg=self.palette["bg_surface"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(anchor="w", pady=(2, 0))

        right = tk.Frame(top, bg=self.palette["bg_surface"])
        right.pack(side="right")

        self.status_pill = tk.Label(
            right,
            text="IDLE  Ready",
            bg=self.palette["text_secondary"],
            fg="#0A1320",
            font=("Avenir Next Demi Bold", 10),
            padx=14,
            pady=8,
        )
        self.status_pill.pack(side="right")

        self.quick_health_button = self._create_button(
            right,
            "Run Health",
            self.run_health_check,
            variant="secondary",
            width=12,
        )
        self.quick_health_button.pack(side="right", padx=(0, 10))

        presence_card = tk.Frame(
            right,
            bg=self.palette["bg_elevated"],
            highlightthickness=1,
            highlightbackground=self.palette["border_focus"],
        )
        presence_card.pack(side="right", padx=(0, 10))

        self.presence_orb_canvas = tk.Canvas(
            presence_card,
            width=20,
            height=20,
            bg=self.palette["bg_elevated"],
            highlightthickness=0,
            bd=0,
        )
        self.presence_orb_canvas.pack(side="left", padx=(8, 6), pady=7)
        self.presence_orb = self.presence_orb_canvas.create_oval(4, 4, 16, 16, fill=self.palette["accent"], outline="")

        self.presence_text_var = tk.StringVar(value="Companion idle")
        tk.Label(
            presence_card,
            textvariable=self.presence_text_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_primary"],
            font=("Avenir Next Demi Bold", 10),
            padx=4,
            pady=8,
        ).pack(side="left", padx=(0, 10))

        self.top_ambient_canvas = tk.Canvas(
            shell,
            height=8,
            bg=self.palette["bg_surface"],
            highlightthickness=0,
            bd=0,
        )
        self.top_ambient_canvas.pack(fill="x")
        self.top_ambient_canvas.bind("<Configure>", lambda _e: self._draw_top_ambient_strip())
        self._start_top_ambient_animation()
        self._start_presence_animation()

    def _draw_top_ambient_strip(self) -> None:
        canvas = getattr(self, "top_ambient_canvas", None)
        if canvas is None:
            return
        width = max(1, canvas.winfo_width())
        height = max(1, canvas.winfo_height())
        canvas.delete("all")

        steps = 42
        for idx in range(steps):
            phase = self._ambient_phase + idx * 0.25
            glow = (math.sin(phase) + 1.0) / 2.0
            color = self._mix_color(self.palette["bg_surface"], self.palette["accent"], 0.08 + glow * 0.18)
            x0 = int((idx / steps) * width)
            x1 = int(((idx + 1) / steps) * width) + 1
            canvas.create_rectangle(x0, 0, x1, height, fill=color, outline="")

        beam_pos = (math.sin(self._ambient_phase * 0.7) + 1.0) / 2.0
        beam_center = int(width * beam_pos)
        beam_width = max(40, width // 9)
        canvas.create_rectangle(
            beam_center - beam_width,
            0,
            beam_center + beam_width,
            height,
            fill=self._mix_color(self.palette["accent_alt"], self.palette["accent"], 0.55),
            outline="",
        )

    def _start_top_ambient_animation(self) -> None:
        if self._ambient_job is not None:
            return
        if not hasattr(self, "top_ambient_canvas"):
            return

        def animate() -> None:
            if self._closing:
                self._ambient_job = None
                return
            self._ambient_phase += 0.18
            self._draw_top_ambient_strip()
            self._ambient_job = self.after(90, animate)

        animate()

    def _stop_top_ambient_animation(self) -> None:
        if self._ambient_job is not None:
            self.after_cancel(self._ambient_job)
            self._ambient_job = None

    def _set_presence_state(self, state: str, message: str) -> None:
        self._presence_state = state
        if hasattr(self, "presence_text_var"):
            self.presence_text_var.set(message)

    def _start_presence_animation(self) -> None:
        if self._presence_job is not None:
            return
        if not hasattr(self, "presence_orb_canvas"):
            return

        def animate() -> None:
            if self._closing:
                self._presence_job = None
                return

            self._presence_phase += 0.25
            pulse = (math.sin(self._presence_phase) + 1.0) / 2.0

            if self._presence_state == "running":
                base = self.palette["warning"]
                lift = 0.28 + pulse * 0.35
            elif self._presence_state == "healthy":
                base = self.palette["success"]
                lift = 0.22 + pulse * 0.24
            elif self._presence_state == "error":
                base = self.palette["danger"]
                lift = 0.25 + pulse * 0.30
            else:
                base = self.palette["accent_alt"]
                lift = 0.18 + pulse * 0.20

            fill_color = self._mix_color(base, "#FFFFFF", lift)
            outline_color = self._mix_color(base, "#020617", 0.3)
            radius = 5 + int(pulse * 2)
            self.presence_orb_canvas.coords(self.presence_orb, 10 - radius, 10 - radius, 10 + radius, 10 + radius)
            self.presence_orb_canvas.itemconfig(self.presence_orb, fill=fill_color, outline=outline_color)

            self._presence_job = self.after(95, animate)

        animate()

    def _stop_presence_animation(self) -> None:
        if self._presence_job is not None:
            self.after_cancel(self._presence_job)
            self._presence_job = None

    def _build_navigation_rail(self) -> None:
        header = tk.Label(
            self.nav_rail,
            text="MISSION DOMAINS",
            bg=self.palette["rail_bg"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next Demi Bold", 10),
            padx=16,
            pady=16,
        )
        header.pack(anchor="w")

        icon_map = {
            "overview": "01",
            "assistant": "02",
            "automation": "03",
            "event_bus": "04",
            "persona": "05",
            "logs": "06",
        }

        for key, label in self.DOMAIN_ORDER:
            row = tk.Frame(self.nav_rail, bg=self.palette["rail_bg"], height=48)
            row.pack(fill="x", padx=10, pady=4)
            row.pack_propagate(False)

            indicator = tk.Frame(row, bg=self.palette["rail_bg"], width=4)
            indicator.pack(side="left", fill="y")

            button = tk.Label(
                row,
                text=f"{icon_map.get(key, '--')}  {label}",
                bg=self.palette["rail_bg"],
                fg=self.palette["text_secondary"],
                font=("Avenir Next Demi Bold", 11),
                anchor="w",
                padx=12,
                cursor="hand2",
            )
            button.pack(side="left", fill="both", expand=True)

            button.bind("<Button-1>", lambda _e, domain=key: self.show_domain(domain))
            row.bind("<Button-1>", lambda _e, domain=key: self.show_domain(domain))

            button.bind("<Enter>", lambda _e, domain=key: self._set_nav_hover(domain, True))
            button.bind("<Leave>", lambda _e, domain=key: self._set_nav_hover(domain, False))
            row.bind("<Enter>", lambda _e, domain=key: self._set_nav_hover(domain, True))
            row.bind("<Leave>", lambda _e, domain=key: self._set_nav_hover(domain, False))

            self.nav_items[key] = {"row": row, "indicator": indicator, "button": button}

    def _set_nav_hover(self, domain: str, is_hover: bool) -> None:
        if domain == self._active_domain:
            return
        item = self.nav_items.get(domain)
        if not item:
            return
        color = self.palette["rail_hover"] if is_hover else self.palette["rail_bg"]
        item["row"].configure(bg=color)
        item["button"].configure(bg=color)
        indicator_color = self._mix_color(self.palette["rail_bg"], self.palette["accent_alt"], 0.35) if is_hover else self.palette["rail_bg"]
        item["indicator"].configure(bg=indicator_color)

    def show_domain(self, domain: str) -> None:
        if domain == self._active_domain:
            return
        frame = self.domain_frames.get(domain)
        if frame is None:
            return

        if self._active_domain and self._active_domain in self.domain_frames:
            self.domain_frames[self._active_domain].pack_forget()

        frame.pack(fill="both", expand=True)
        self._active_domain = domain

        for key, item in self.nav_items.items():
            if key == domain:
                item["row"].configure(bg=self.palette["bg_elevated"])
                item["button"].configure(bg=self.palette["bg_elevated"], fg=self.palette["text_primary"])
                item["indicator"].configure(bg=self.palette["accent"])
            else:
                item["row"].configure(bg=self.palette["rail_bg"])
                item["button"].configure(bg=self.palette["rail_bg"], fg=self.palette["text_secondary"])
                item["indicator"].configure(bg=self.palette["rail_bg"])

    def _create_domain_container(self, title: str, subtitle: str) -> Tuple[tk.Frame, tk.Frame]:
        outer = tk.Frame(self.workspace, bg=self.palette["bg_surface"])

        header = tk.Frame(outer, bg=self.palette["bg_surface"])
        header.pack(fill="x", padx=24, pady=(24, 14))

        tk.Label(
            header,
            text=title,
            bg=self.palette["bg_surface"],
            fg=self.palette["text_primary"],
            font=("Avenir Next Demi Bold", 13),
        ).pack(anchor="w")

        tk.Label(
            header,
            text=subtitle,
            bg=self.palette["bg_surface"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(anchor="w", pady=(2, 0))

        content = tk.Frame(outer, bg=self.palette["bg_surface"])
        content.pack(fill="both", expand=True, padx=24, pady=(0, 24))
        return outer, content

    def _create_card(self, parent: tk.Widget, title: str, subtitle: str = "") -> tk.Frame:
        card = tk.Frame(
            parent,
            bg=self.palette["bg_elevated"],
            highlightthickness=1,
            highlightbackground=self.palette["border"],
            bd=0,
        )
        if title:
            tk.Label(
                card,
                text=title,
                bg=self.palette["bg_elevated"],
                fg=self.palette["text_primary"],
                font=("Avenir Next Demi Bold", 12),
            ).pack(anchor="w", padx=16, pady=(14, 2))
        if subtitle:
            tk.Label(
                card,
                text=subtitle,
                bg=self.palette["bg_elevated"],
                fg=self.palette["text_secondary"],
                font=("Avenir Next", 10),
            ).pack(anchor="w", padx=16, pady=(0, 10))

        def on_enter(_event: tk.Event) -> None:
            card.configure(
                highlightbackground=self.palette["border_focus"],
                bg=self.palette["bg_elevated_soft"],
            )

        def on_leave(_event: tk.Event) -> None:
            card.configure(
                highlightbackground=self.palette["border"],
                bg=self.palette["bg_elevated"],
            )

        card.bind("<Enter>", on_enter)
        card.bind("<Leave>", on_leave)
        return card

    def _create_button(
        self,
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        variant: str = "primary",
        width: Optional[int] = None,
    ) -> tk.Button:
        if variant == "primary":
            base_bg = self.palette["accent"]
            hover_bg = self._mix_color(self.palette["accent"], self.palette["accent_alt"], 0.28)
            fg = "#042228"
        else:
            base_bg = self.palette["bg_surface"]
            hover_bg = self._mix_color(self.palette["rail_hover"], self.palette["accent_alt"], 0.12)
            fg = self.palette["text_primary"]

        button = tk.Button(
            parent,
            text=text,
            command=command,
            bg=base_bg,
            fg=fg,
            activebackground=hover_bg,
            activeforeground=fg,
            relief="flat",
            bd=0,
            padx=12,
            pady=7,
            font=("Avenir Next Demi Bold", 10),
            cursor="hand2",
            highlightthickness=1,
            highlightbackground=self.palette["border"],
            disabledforeground="#627086",
            width=width,
        )

        def on_enter(_event: tk.Event) -> None:
            if button["state"] == "normal":
                button.configure(bg=hover_bg)

        def on_leave(_event: tk.Event) -> None:
            if button["state"] == "normal":
                button.configure(bg=base_bg)

        def on_press(_event: tk.Event) -> None:
            if button["state"] == "normal":
                button.configure(pady=8)

        def on_release(_event: tk.Event) -> None:
            if button["state"] == "normal":
                button.configure(pady=7)

        button.bind("<Enter>", on_enter)
        button.bind("<Leave>", on_leave)
        button.bind("<ButtonPress-1>", on_press)
        button.bind("<ButtonRelease-1>", on_release)
        return button

    def _styled_entry(self, parent: tk.Widget, textvariable: tk.StringVar) -> tk.Entry:
        return tk.Entry(
            parent,
            textvariable=textvariable,
            bg=self.palette["input_bg"],
            fg=self.palette["text_primary"],
            insertbackground=self.palette["text_primary"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=self.palette["input_border"],
            highlightcolor=self.palette["accent"],
            font=("Avenir Next", 11),
        )

    def _styled_text(self, parent: tk.Widget, height: int = 6, mono: bool = False) -> tk.Text:
        return tk.Text(
            parent,
            height=height,
            wrap="word",
            bg=self.palette["input_bg"],
            fg=self.palette["text_primary"],
            insertbackground=self.palette["text_primary"],
            relief="flat",
            padx=10,
            pady=10,
            font=("Menlo", 10) if mono else ("Avenir Next", 11),
            highlightthickness=1,
            highlightbackground=self.palette["input_border"],
            highlightcolor=self.palette["accent"],
        )

    def _styled_scrolled_output(self, parent: tk.Widget, mono: bool = False) -> ScrolledText:
        widget = ScrolledText(
            parent,
            wrap="word",
            state="disabled",
            bg=self.palette["log_bg"],
            fg=self.palette["text_primary"],
            insertbackground=self.palette["text_primary"],
            font=("Menlo", 10) if mono else ("Avenir Next", 11),
            relief="flat",
            padx=10,
            pady=10,
            highlightthickness=1,
            highlightbackground=self.palette["input_border"],
            highlightcolor=self.palette["accent"],
        )
        return widget

    # ------------------------------------------------------------------
    # Domain: Overview
    # ------------------------------------------------------------------
    def _build_overview_domain(self) -> None:
        frame, content = self._create_domain_container(
            "Overview",
            "System health, runtime metrics, and activity timeline",
        )
        self.domain_frames["overview"] = frame

        top = tk.Frame(content, bg=self.palette["bg_surface"])
        top.pack(fill="x")
        top.columnconfigure(0, weight=1)
        top.columnconfigure(1, weight=1)

        health_card = self._create_card(top, "System Health", "Current state of core services")
        health_card.grid(row=0, column=0, sticky="nsew", padx=(0, 12), pady=(0, 16))

        self.health_rows: Dict[str, Dict[str, tk.Widget]] = {}
        for service in ("LLM", "PostgreSQL", "Qdrant"):
            row = tk.Frame(health_card, bg=self.palette["bg_elevated"])
            row.pack(fill="x", padx=16, pady=6)
            dot = tk.Label(row, text="●", bg=self.palette["bg_elevated"], fg=self.palette["danger"], font=("Menlo", 12))
            dot.pack(side="left")
            label = tk.Label(
                row,
                text=service,
                bg=self.palette["bg_elevated"],
                fg=self.palette["text_primary"],
                font=("Avenir Next", 11),
            )
            label.pack(side="left", padx=(8, 0))
            status = tk.Label(
                row,
                text="Unavailable",
                bg=self.palette["bg_elevated"],
                fg=self.palette["text_secondary"],
                font=("Avenir Next", 10),
            )
            status.pack(side="right")
            self.health_rows[service] = {"dot": dot, "status": status}

        self.overview_health_button = self._create_button(
            health_card,
            "Run Bedrock Check",
            self.run_health_check,
            variant="primary",
        )
        self.overview_health_button.pack(anchor="w", padx=16, pady=(8, 14))

        runtime_card = self._create_card(top, "Runtime Metrics", "Live operational counters")
        runtime_card.grid(row=0, column=1, sticky="nsew", padx=(12, 0), pady=(0, 16))

        self.event_bus_status_var = tk.StringVar(value="Stopped")
        self.event_queue_size_var = tk.StringVar(value="0")
        self.last_event_var = tk.StringVar(value="-")

        metrics_wrap = tk.Frame(runtime_card, bg=self.palette["bg_elevated"])
        metrics_wrap.pack(fill="x", padx=16, pady=(4, 8))

        self._build_metric_block(metrics_wrap, "Event Bus", self.event_bus_status_var).pack(
            side="left", expand=True, fill="x", padx=(0, 8)
        )
        self._build_metric_block(metrics_wrap, "Queue Depth", self.event_queue_size_var).pack(
            side="left", expand=True, fill="x", padx=8
        )
        self._build_metric_block(metrics_wrap, "Last Event", self.last_event_var).pack(
            side="left", expand=True, fill="x", padx=(8, 0)
        )

        controls = tk.Frame(runtime_card, bg=self.palette["bg_elevated"])
        controls.pack(fill="x", padx=16, pady=(6, 14))

        self.start_bus_button = self._create_button(
            controls,
            "Start Event Bus",
            self.start_event_bus,
            variant="primary",
        )
        self.start_bus_button.pack(side="left")

        self.stop_bus_button = self._create_button(
            controls,
            "Stop Event Bus",
            self.stop_event_bus,
            variant="secondary",
        )
        self.stop_bus_button.pack(side="left", padx=(8, 0))

        timeline_card = self._create_card(content, "Activity Timeline", "Structured stream of operational events")
        timeline_card.pack(fill="both", expand=True)

        self.activity_feed = self._styled_scrolled_output(timeline_card, mono=True)
        self.activity_feed.pack(fill="both", expand=True, padx=16, pady=(8, 16))
        self.activity_feed.tag_config("ts", foreground=self.palette["text_secondary"])
        self.activity_feed.tag_config("event", foreground=self.palette["accent"])
        self.activity_feed.tag_config("error", foreground=self.palette["danger"])
        self.activity_feed.tag_config("success", foreground=self.palette["success"])

    def _build_metric_block(self, parent: tk.Widget, label: str, variable: tk.StringVar) -> tk.Frame:
        block = tk.Frame(parent, bg=self.palette["bg_surface"], highlightthickness=1, highlightbackground=self.palette["border"])
        tk.Label(
            block,
            text=label,
            bg=self.palette["bg_surface"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(anchor="w", padx=10, pady=(8, 2))
        tk.Label(
            block,
            textvariable=variable,
            bg=self.palette["bg_surface"],
            fg=self.palette["text_primary"],
            font=("Avenir Next Demi Bold", 16),
        ).pack(anchor="w", padx=10, pady=(0, 8))
        return block

    # ------------------------------------------------------------------
    # Domain: Assistant
    # ------------------------------------------------------------------
    def _build_assistant_domain(self) -> None:
        frame, content = self._create_domain_container(
            "Assistant",
            "Prompt, voice control, and streamed responses with persona-aware context",
        )
        self.domain_frames["assistant"] = frame

        companion_banner = tk.Frame(
            content,
            bg=self.palette["bg_elevated_soft"],
            highlightthickness=1,
            highlightbackground=self.palette["border_focus"],
        )
        companion_banner.pack(fill="x", pady=(0, 12))

        tk.Label(
            companion_banner,
            text="Companion Mode",
            bg=self.palette["bg_elevated_soft"],
            fg=self.palette["accent"],
            font=("Avenir Next Demi Bold", 11),
        ).pack(anchor="w", padx=14, pady=(10, 0))
        tk.Label(
            companion_banner,
            text="Ask anything naturally. The assistant keeps context, persona, and voice behavior in sync.",
            bg=self.palette["bg_elevated_soft"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(anchor="w", padx=14, pady=(2, 10))

        prompt_card = self._create_card(content, "Prompt Input", "Use concise prompts for faster response")
        prompt_card.pack(fill="x", pady=(0, 16))

        self.prompt_input = self._styled_text(prompt_card, height=7)
        self.prompt_input.pack(fill="x", padx=16, pady=(8, 10))

        controls = tk.Frame(prompt_card, bg=self.palette["bg_elevated"])
        controls.pack(fill="x", padx=16, pady=(0, 14))

        self.use_persona_var = tk.BooleanVar(value=True)
        self.persona_toggle = tk.Checkbutton(
            controls,
            text="Inject persona system instruction",
            variable=self.use_persona_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            selectcolor=self.palette["bg_surface"],
            activebackground=self.palette["bg_elevated"],
            activeforeground=self.palette["text_primary"],
            font=("Avenir Next", 10),
            highlightthickness=0,
            bd=0,
        )
        self.persona_toggle.pack(side="left")

        self.assistant_status_var = tk.StringVar(value="Idle")
        tk.Label(
            controls,
            textvariable=self.assistant_status_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(side="right")

        self.ask_button = self._create_button(
            controls,
            "Send",
            self.ask_secretary,
            variant="primary",
            width=10,
        )
        self.ask_button.pack(side="right", padx=(0, 10))

        self.assistant_latency_var = tk.StringVar(value="Latency: -")
        tk.Label(
            controls,
            textvariable=self.assistant_latency_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(side="right", padx=(0, 12))

        self.response_card = self._create_card(content, "Streaming Output", "Assistant response appears in real time")
        self.response_card.pack(fill="both", expand=True, pady=(0, 16))

        self.response_output = self._styled_scrolled_output(self.response_card, mono=False)
        self.response_output.configure(height=12)
        self.response_output.pack(fill="both", expand=True, padx=16, pady=(8, 8))

        footer = tk.Frame(self.response_card, bg=self.palette["bg_elevated"])
        footer.pack(fill="x", padx=16, pady=(0, 14))
        self.stream_cursor_var = tk.StringVar(value="")
        tk.Label(
            footer,
            textvariable=self.stream_cursor_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["accent"],
            font=("Menlo", 10),
        ).pack(side="left")

        self.response_chars_var = tk.StringVar(value="Reply chars: 0")
        tk.Label(
            footer,
            textvariable=self.response_chars_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(side="right")

        self._build_voice_card(content)

    def _build_voice_card(self, parent: tk.Widget) -> None:
        self.voice_card = self._create_card(
            parent,
            "Dragonic Voice Control",
            "Wake-word transcription with animated listening and optional spoken replies",
        )
        self.voice_card.pack(fill="x", pady=(0, 16))

        top_controls = tk.Frame(self.voice_card, bg=self.palette["bg_elevated"])
        top_controls.pack(fill="x", padx=16, pady=(8, 8))
        top_controls.columnconfigure(1, weight=1)
        top_controls.columnconfigure(3, weight=1)
        top_controls.columnconfigure(5, weight=1)

        self.voice_wake_word_var = tk.StringVar(value="porcupine")
        self.voice_model_var = tk.StringVar(value="large-v3")
        self.voice_device_var = tk.StringVar(value="")
        self.voice_porcupine_key_var = tk.StringVar(value=os.getenv("PORCUPINE_KEY", ""))
        self.voice_show_key_var = tk.BooleanVar(value=False)

        tk.Label(
            top_controls,
            text="Wake Word",
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).grid(row=0, column=0, sticky="w", padx=(0, 8))

        self.voice_wake_word_entry = self._styled_entry(top_controls, self.voice_wake_word_var)
        self.voice_wake_word_entry.grid(row=0, column=1, sticky="ew", padx=(0, 12))

        tk.Label(
            top_controls,
            text="Whisper Model",
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).grid(row=0, column=2, sticky="w", padx=(0, 8))

        self.voice_model_combo = ttk.Combobox(
            top_controls,
            textvariable=self.voice_model_var,
            values=("base.en", "small.en", "medium.en", "large-v3"),
            state="readonly",
            font=("Avenir Next", 10),
        )
        self.voice_model_combo.grid(row=0, column=3, sticky="ew", padx=(0, 12))

        tk.Label(
            top_controls,
            text="Device Index",
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).grid(row=0, column=4, sticky="w", padx=(0, 8))

        self.voice_device_entry = self._styled_entry(top_controls, self.voice_device_var)
        self.voice_device_entry.grid(row=0, column=5, sticky="ew")

        tk.Label(
            top_controls,
            text="Picovoice Key",
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(10, 0))

        self.voice_porcupine_key_entry = self._styled_entry(top_controls, self.voice_porcupine_key_var)
        self.voice_porcupine_key_entry.configure(show="*")
        self.voice_porcupine_key_entry.grid(row=1, column=1, columnspan=4, sticky="ew", padx=(0, 12), pady=(10, 0))

        def _toggle_voice_key_visibility(*_: object) -> None:
            self.voice_porcupine_key_entry.configure(show="" if self.voice_show_key_var.get() else "*")

        self.voice_show_key_var.trace_add("write", _toggle_voice_key_visibility)

        self.voice_show_key_toggle = tk.Checkbutton(
            top_controls,
            text="Show key",
            variable=self.voice_show_key_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            selectcolor=self.palette["bg_surface"],
            activebackground=self.palette["bg_elevated"],
            activeforeground=self.palette["text_primary"],
            font=("Avenir Next", 10),
            highlightthickness=0,
            bd=0,
        )
        self.voice_show_key_toggle.grid(row=1, column=5, sticky="e", pady=(10, 0))

        button_row = tk.Frame(self.voice_card, bg=self.palette["bg_elevated"])
        button_row.pack(fill="x", padx=16, pady=(0, 8))

        self.voice_start_button = self._create_button(
            button_row,
            "Start Voice",
            self.start_voice_interaction,
            variant="primary",
            width=11,
        )
        self.voice_start_button.pack(side="left")

        self.voice_stop_button = self._create_button(
            button_row,
            "Stop Voice",
            self.stop_voice_interaction,
            variant="secondary",
            width=10,
        )
        self.voice_stop_button.pack(side="left", padx=(8, 0))
        self.voice_stop_button.configure(state="disabled")

        self.voice_list_devices_button = self._create_button(
            button_row,
            "List Devices",
            self.list_audio_devices,
            variant="secondary",
            width=11,
        )
        self.voice_list_devices_button.pack(side="left", padx=(8, 0))

        self.voice_auto_send_var = tk.BooleanVar(value=True)
        self.voice_auto_send_toggle = tk.Checkbutton(
            button_row,
            text="Auto-send transcript",
            variable=self.voice_auto_send_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            selectcolor=self.palette["bg_surface"],
            activebackground=self.palette["bg_elevated"],
            activeforeground=self.palette["text_primary"],
            font=("Avenir Next", 10),
            highlightthickness=0,
            bd=0,
        )
        self.voice_auto_send_toggle.pack(side="left", padx=(14, 0))

        self.voice_speak_reply_var = tk.BooleanVar(value=False)
        self.voice_speak_reply_toggle = tk.Checkbutton(
            button_row,
            text="Speak replies",
            variable=self.voice_speak_reply_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            selectcolor=self.palette["bg_surface"],
            activebackground=self.palette["bg_elevated"],
            activeforeground=self.palette["text_primary"],
            font=("Avenir Next", 10),
            highlightthickness=0,
            bd=0,
        )
        self.voice_speak_reply_toggle.pack(side="left", padx=(10, 0))

        self.voice_status_var = tk.StringVar(value="Voice idle")
        self.voice_pending_var = tk.StringVar(value="Queued transcripts: 0")

        status_row = tk.Frame(self.voice_card, bg=self.palette["bg_elevated"])
        status_row.pack(fill="x", padx=16, pady=(0, 8))

        tk.Label(
            status_row,
            textvariable=self.voice_status_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["accent"],
            font=("Avenir Next Demi Bold", 10),
        ).pack(side="left")

        tk.Label(
            status_row,
            textvariable=self.voice_pending_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(side="right")

        self.voice_wave_canvas = tk.Canvas(
            self.voice_card,
            height=48,
            bg=self.palette["input_bg"],
            highlightthickness=1,
            highlightbackground=self.palette["input_border"],
            bd=0,
        )
        self.voice_wave_canvas.pack(fill="x", padx=16, pady=(0, 8))
        self.voice_wave_bars: List[int] = []
        for idx in range(24):
            x0 = 10 + idx * 14
            bar = self.voice_wave_canvas.create_rectangle(
                x0,
                38,
                x0 + 8,
                40,
                fill=self.palette["accent"],
                outline="",
            )
            self.voice_wave_bars.append(bar)

        transcript_wrap = tk.Frame(self.voice_card, bg=self.palette["bg_elevated"])
        transcript_wrap.pack(fill="x", padx=16, pady=(0, 16))

        tk.Label(
            transcript_wrap,
            text="Live Transcript",
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(anchor="w", pady=(0, 4))

        self.voice_transcript_output = ScrolledText(
            transcript_wrap,
            height=5,
            wrap="word",
            state="disabled",
            bg=self.palette["log_bg"],
            fg=self.palette["text_primary"],
            insertbackground=self.palette["text_primary"],
            font=("Menlo", 10),
            relief="flat",
            padx=8,
            pady=8,
            highlightthickness=1,
            highlightbackground=self.palette["input_border"],
            highlightcolor=self.palette["accent"],
        )
        self.voice_transcript_output.pack(fill="x")
        self.voice_transcript_output.tag_config("stamp", foreground=self.palette["text_secondary"])
        self.voice_transcript_output.tag_config("voice", foreground=self.palette["accent"])
        self.voice_transcript_output.tag_config("system", foreground=self.palette["success"])
        self.voice_transcript_output.tag_config("error", foreground=self.palette["danger"])

    # ------------------------------------------------------------------
    # Domain: Automation
    # ------------------------------------------------------------------
    def _build_automation_domain(self) -> None:
        frame, content = self._create_domain_container(
            "Automation",
            "Action execution center for app launch, browser control, and search",
        )
        self.domain_frames["automation"] = frame

        grid = tk.Frame(content, bg=self.palette["bg_surface"])
        grid.pack(fill="x", pady=(0, 16))
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)
        grid.columnconfigure(2, weight=1)

        self.app_name_var = tk.StringVar(value="Google Chrome")
        self.page_url_var = tk.StringVar(value="https://www.google.com")
        self.search_query_var = tk.StringVar(value="latest AI secretary tooling")

        self.auto_open_status_var = tk.StringVar(value="Idle")
        self.auto_page_status_var = tk.StringVar(value="Idle")
        self.auto_search_status_var = tk.StringVar(value="Idle")

        self._build_action_card(
            grid,
            column=0,
            title="Open App",
            description="Launch a desktop application by name",
            var=self.app_name_var,
            status_var=self.auto_open_status_var,
            command=self.open_application_action,
        )
        self._build_action_card(
            grid,
            column=1,
            title="Open Web",
            description="Navigate the browser to a full URL",
            var=self.page_url_var,
            status_var=self.auto_page_status_var,
            command=self.open_page_action,
        )
        self._build_action_card(
            grid,
            column=2,
            title="Google Search",
            description="Search and return top visible results",
            var=self.search_query_var,
            status_var=self.auto_search_status_var,
            command=self.search_action,
        )

        self.automation_status_var = tk.StringVar(value="Idle")
        status_row = tk.Frame(content, bg=self.palette["bg_surface"])
        status_row.pack(fill="x", pady=(0, 10))
        tk.Label(
            status_row,
            textvariable=self.automation_status_var,
            bg=self.palette["bg_surface"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(anchor="w")

        output_card = self._create_card(content, "Execution Console", "Terminal-style action output")
        output_card.pack(fill="both", expand=True)

        self.automation_output = self._styled_scrolled_output(output_card, mono=True)
        self.automation_output.pack(fill="both", expand=True, padx=16, pady=(8, 16))
        self.automation_output.tag_config("INFO", foreground=self.palette["text_secondary"])
        self.automation_output.tag_config("SUCCESS", foreground=self.palette["success"])
        self.automation_output.tag_config("ERROR", foreground=self.palette["danger"])

    # ------------------------------------------------------------------
    # Domain: Agents
    # ------------------------------------------------------------------
    def _build_agents_domain(self) -> None:
        frame, content = self._create_domain_container(
            "Agents",
            "Visual workflow builder to compose triggers → agents → conditions → actions",
        )
        self.domain_frames["agents"] = frame

        builder_card = self._create_card(content, "Workflow Builder", "Compose a simple pipeline and run it")
        builder_card.pack(fill="x", pady=(0, 16))

        # Coordinator agent and goal
        row_top = tk.Frame(builder_card, bg=self.palette["bg_elevated"])
        row_top.pack(fill="x", padx=16, pady=(10, 6))

        tk.Label(
            row_top, text="Coordinator Agent", bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"], font=("Avenir Next", 10)
        ).pack(side="left")
        self.coordinator_var = tk.StringVar(value="")
        self.coordinator_select = ttk.Combobox(row_top, textvariable=self.coordinator_var, width=40)
        self.coordinator_select.pack(side="left", padx=(8, 16))

        tk.Label(
            row_top, text="Goal", bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"], font=("Avenir Next", 10)
        ).pack(side="left")
        self.pipeline_goal_var = tk.StringVar(value="Research AI news and summarize")
        self.pipeline_goal_entry = ttk.Entry(row_top, textvariable=self.pipeline_goal_var, width=50)
        self.pipeline_goal_entry.pack(side="left", padx=(8, 0))

        # Agents list and sequencing
        row_mid = tk.Frame(builder_card, bg=self.palette["bg_elevated"])
        row_mid.pack(fill="x", padx=16, pady=(6, 10))

        left_col = tk.Frame(row_mid, bg=self.palette["bg_elevated"])
        left_col.pack(side="left", fill="both", expand=True, padx=(0, 10))
        tk.Label(left_col, text="Available Agents", bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"], font=("Avenir Next", 10)).pack(anchor="w")
        self.agents_listbox = tk.Listbox(left_col, height=8)
        self.agents_listbox.pack(fill="both", expand=True)

        right_col = tk.Frame(row_mid, bg=self.palette["bg_elevated"])
        right_col.pack(side="left", fill="both", expand=True, padx=(10, 0))
        tk.Label(right_col, text="Pipeline Sequence", bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"], font=("Avenir Next", 10)).pack(anchor="w")
        self.sequence_listbox = tk.Listbox(right_col, height=8)
        self.sequence_listbox.pack(fill="both", expand=True)

        controls = tk.Frame(builder_card, bg=self.palette["bg_elevated"])
        controls.pack(fill="x", padx=16, pady=(0, 12))
        add_btn = self._create_button(controls, "Add →", lambda: self._add_agent_to_sequence(), variant="primary")
        add_btn.pack(side="left")
        up_btn = self._create_button(controls, "Move Up", lambda: self._move_sequence_item(-1))
        up_btn.pack(side="left", padx=(10, 0))
        down_btn = self._create_button(controls, "Move Down", lambda: self._move_sequence_item(1))
        down_btn.pack(side="left", padx=(10, 0))
        remove_btn = self._create_button(controls, "Remove", lambda: self._remove_sequence_item(), variant="danger")
        remove_btn.pack(side="left", padx=(10, 0))
        run_btn = self._create_button(controls, "Run Pipeline", self.run_pipeline_action, variant="primary")
        run_btn.pack(side="right")

        # Load agents
        self._refresh_agents_ui()

        perms_card = self._create_card(content, "Agent Permissions", "Grant tools once and persist")
        perms_card.pack(fill="x", pady=(0, 16))
        row_perm = tk.Frame(perms_card, bg=self.palette["bg_elevated"])
        row_perm.pack(fill="x", padx=16, pady=(8, 10))
        tk.Label(row_perm, text="Agent", bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"], font=("Avenir Next", 10)).pack(side="left")
        self.perm_agent_var = tk.StringVar(value="")
        self.perm_agent_select = ttk.Combobox(row_perm, textvariable=self.perm_agent_var, width=36)
        self.perm_agent_select.pack(side="left", padx=(8, 16))
        self.perm_browser = tk.BooleanVar(value=False)
        self.perm_files = tk.BooleanVar(value=False)
        self.perm_terminal = tk.BooleanVar(value=False)
        self.perm_messages = tk.BooleanVar(value=False)
        tk.Checkbutton(row_perm, text="browser", variable=self.perm_browser, bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"], selectcolor=self.palette["bg_surface"], activebackground=self.palette["bg_elevated"], activeforeground=self.palette["text_primary"]).pack(side="left", padx=(8, 0))
        tk.Checkbutton(row_perm, text="files", variable=self.perm_files, bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"], selectcolor=self.palette["bg_surface"], activebackground=self.palette["bg_elevated"], activeforeground=self.palette["text_primary"]).pack(side="left", padx=(8, 0))
        tk.Checkbutton(row_perm, text="terminal", variable=self.perm_terminal, bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"], selectcolor=self.palette["bg_surface"], activebackground=self.palette["bg_elevated"], activeforeground=self.palette["text_primary"]).pack(side="left", padx=(8, 0))
        tk.Checkbutton(row_perm, text="messages", variable=self.perm_messages, bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"], selectcolor=self.palette["bg_surface"], activebackground=self.palette["bg_elevated"], activeforeground=self.palette["text_primary"]).pack(side="left", padx=(8, 0))
        save_perm_btn = self._create_button(row_perm, "Save Permissions", self.save_agent_permissions, "primary")
        save_perm_btn.pack(side="right")

        cache_card = self._create_card(content, "Cache Controls", "Inspect and clear caches")
        cache_card.pack(fill="x", pady=(0, 16))
        cache_row = tk.Frame(cache_card, bg=self.palette["bg_elevated"])
        cache_row.pack(fill="x", padx=16, pady=(8, 10))
        self.cache_stats_text = tk.StringVar(value="Plan: 0 | Skill: 0")
        tk.Label(cache_row, textvariable=self.cache_stats_text, bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"], font=("Avenir Next", 10)).pack(side="left")
        refresh_cache_btn = self._create_button(cache_row, "Refresh", self.refresh_cache_stats, "secondary")
        refresh_cache_btn.pack(side="right", padx=(8, 0))
        clear_plan_btn = self._create_button(cache_row, "Clear Plan Cache", self.clear_plan_cache, "secondary")
        clear_plan_btn.pack(side="right", padx=(8, 0))
        clear_skill_btn = self._create_button(cache_row, "Clear Skill Cache", self.clear_skill_cache, "secondary")
        clear_skill_btn.pack(side="right")
        self.refresh_cache_stats()

        graph_card = self._create_card(content, "Workflow Graph", "Compose nodes with branching and run")
        graph_card.pack(fill="x", pady=(0, 16))
        graph_top = tk.Frame(graph_card, bg=self.palette["bg_elevated"])
        graph_top.pack(fill="x", padx=16, pady=(8, 10))
        add_trig_btn = self._create_button(graph_top, "Add Trigger", lambda: self.add_graph_node("trigger"), "secondary")
        add_trig_btn.pack(side="left")
        add_agent_btn = self._create_button(graph_top, "Add Agent", lambda: self.add_graph_node("agent"), "secondary")
        add_agent_btn.pack(side="left", padx=(8, 0))
        add_cond_btn = self._create_button(graph_top, "Add Condition", lambda: self.add_graph_node("condition"), "secondary")
        add_cond_btn.pack(side="left", padx=(8, 0))
        add_action_btn = self._create_button(graph_top, "Add Action", lambda: self.add_graph_node("action"), "secondary")
        add_action_btn.pack(side="left", padx=(8, 0))
        save_graph_btn = self._create_button(graph_top, "Save Graph", self.save_graph_to_agent, "primary")
        save_graph_btn.pack(side="right")
        run_graph_btn = self._create_button(graph_top, "Run Graph", self.run_graph_workflow, "primary")
        run_graph_btn.pack(side="right", padx=(8, 0))

        graph_mid = tk.Frame(graph_card, bg=self.palette["bg_elevated"])
        graph_mid.pack(fill="x", padx=16, pady=(0, 10))
        left_g = tk.Frame(graph_mid, bg=self.palette["bg_elevated"])
        left_g.pack(side="left", fill="both", expand=True)
        right_g = tk.Frame(graph_mid, bg=self.palette["bg_elevated"])
        right_g.pack(side="left", fill="both", expand=True)
        tk.Label(left_g, text="Nodes", bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"], font=("Avenir Next", 10)).pack(anchor="w")
        self.graph_nodes_list = tk.Listbox(left_g, height=8)
        self.graph_nodes_list.pack(fill="both", expand=True)
        tk.Label(right_g, text="Edges", bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"], font=("Avenir Next", 10)).pack(anchor="w")
        self.graph_edges_list = tk.Listbox(right_g, height=8)
        self.graph_edges_list.pack(fill="both", expand=True)
        self.graph_canvas = tk.Canvas(graph_card, bg=self.palette["bg_surface"], height=280, highlightthickness=1, highlightbackground=self.palette["border"])
        self.graph_canvas.pack(fill="x", padx=16, pady=(0, 12))
        self.graph_ui_nodes: Dict[str, Dict[str, int]] = {}
        self.graph_ui_edges: List[int] = []
        self._drag_node_id: Optional[str] = None
        self._drag_offset: Tuple[int, int] = (0, 0)
        graph_bottom = tk.Frame(graph_card, bg=self.palette["bg_elevated"])
        graph_bottom.pack(fill="x", padx=16, pady=(8, 12))
        tk.Label(graph_bottom, text="From", bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"]).pack(side="left")
        self.graph_from_var = tk.StringVar(value="")
        self.graph_from_select = ttk.Combobox(graph_bottom, textvariable=self.graph_from_var, width=26)
        self.graph_from_select.pack(side="left", padx=(8, 16))
        tk.Label(graph_bottom, text="To", bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"]).pack(side="left")
        self.graph_to_var = tk.StringVar(value="")
        self.graph_to_select = ttk.Combobox(graph_bottom, textvariable=self.graph_to_var, width=26)
        self.graph_to_select.pack(side="left", padx=(8, 16))
        tk.Label(graph_bottom, text="Cond", bg=self.palette["bg_elevated"], fg=self.palette["text_secondary"]).pack(side="left")
        self.graph_cond_type_var = tk.StringVar(value="always")
        self.graph_cond_select = ttk.Combobox(graph_bottom, textvariable=self.graph_cond_type_var, values=["always", "contains", "not_contains"], width=14)
        self.graph_cond_select.pack(side="left", padx=(8, 8))
        self.graph_cond_value_var = tk.StringVar(value="")
        self.graph_cond_value_entry = ttk.Entry(graph_bottom, textvariable=self.graph_cond_value_var, width=24)
        self.graph_cond_value_entry.pack(side="left")
        connect_btn = self._create_button(graph_bottom, "Connect", self.connect_graph_nodes, "secondary")
        connect_btn.pack(side="right")

        self.graph_nodes: list[dict] = []
        self.graph_edges: list[dict] = []

    def _refresh_agents_ui(self) -> None:
        try:
            agents_payload = self.service.list_agents()
            items = agents_payload.get("items") or agents_payload.get("agents") or []
            self.agents_listbox.delete(0, tk.END)
            names = []
            ids = []
            for a in items:
                name = a.get("name") or a.get("id")
                aid = a.get("id")
                names.append(name)
                ids.append(aid)
                self.agents_listbox.insert(tk.END, f"{name} ({aid})")
            self._agent_ids_cache = ids
            self.coordinator_select["values"] = ids
            if ids and not self.coordinator_var.get():
                self.coordinator_var.set(ids[0])
        except Exception:
            pass

    def _add_agent_to_sequence(self) -> None:
        try:
            sel = self.agents_listbox.curselection()
            if not sel:
                return
            idx = int(sel[0])
            label = self.agents_listbox.get(idx)
            self.sequence_listbox.insert(tk.END, label)
        except Exception:
            pass

    def _move_sequence_item(self, delta: int) -> None:
        try:
            sel = self.sequence_listbox.curselection()
            if not sel:
                return
            idx = int(sel[0])
            new_idx = max(0, min(self.sequence_listbox.size() - 1, idx + delta))
            if new_idx == idx:
                return
            text = self.sequence_listbox.get(idx)
            self.sequence_listbox.delete(idx)
            self.sequence_listbox.insert(new_idx, text)
            self.sequence_listbox.select_set(new_idx)
        except Exception:
            pass

    def _remove_sequence_item(self) -> None:
        try:
            sel = self.sequence_listbox.curselection()
            if not sel:
                return
            idx = int(sel[0])
            self.sequence_listbox.delete(idx)
        except Exception:
            pass

    def run_pipeline_action(self) -> None:
        coord = self.coordinator_var.get().strip()
        goal = self.pipeline_goal_var.get().strip()
        if not coord or not goal:
            messagebox.showwarning("Pipeline", "Select a coordinator and enter a goal.")
            return
        # Extract agent IDs from sequence list entries "(name) (id)"
        ids: List[str] = []
        try:
            for i in range(self.sequence_listbox.size()):
                text = self.sequence_listbox.get(i)
                if "(" in text and ")" in text:
                    inside = text[text.rfind("(") + 1 : text.rfind(")")]
                    if inside:
                        ids.append(inside.strip())
        except Exception:
            pass
        if not ids:
            messagebox.showwarning("Pipeline", "Add at least one agent to the sequence.")
            return
        payload = self.service.run_pipeline(coord, ids, goal)
        msg = str(payload.get("result") or payload.get("error") or "")
        ok = bool(payload.get("success"))
        self._append_console_output("Agents", msg, "SUCCESS" if ok else "ERROR")

    def save_agent_permissions(self) -> None:
        try:
            agent_id = self.perm_agent_var.get().strip()
            if not agent_id:
                messagebox.showwarning("Permissions", "Select an agent.")
                return
            agents_payload = self.service.list_agents()
            items = agents_payload.get("items") or agents_payload.get("agents") or []
            target = None
            for a in items:
                if str(a.get("id")) == agent_id:
                    target = a
                    break
            if target is None:
                messagebox.showwarning("Permissions", "Agent not found.")
                return
            perms = []
            if self.perm_browser.get():
                perms.append("browser")
            if self.perm_files.get():
                perms.append("files")
            if self.perm_terminal.get():
                perms.append("terminal")
            if self.perm_messages.get():
                perms.append("messages")
            target["permissions"] = perms
            payload = self.service.save_agent(target)
            ok = bool(payload.get("success", True))
            msg = "Permissions saved." if ok else str(payload.get("error") or "Error")
            self._append_console_output("Agents", msg, "SUCCESS" if ok else "ERROR")
            self._refresh_agents_ui()
        except Exception as exc:
            self._append_console_output("Agents", f"Error: {exc}", "ERROR")

    def refresh_cache_stats(self) -> None:
        try:
            stats = self.service.get_cache_stats()
            pc = int((stats.get("plan_cache") or {}).get("count") or 0)
            sc = int((stats.get("skill_cache") or {}).get("count") or 0)
            self.cache_stats_text.set(f"Plan: {pc} | Skill: {sc}")
        except Exception:
            self.cache_stats_text.set("Plan: - | Skill: -")

    def clear_plan_cache(self) -> None:
        try:
            payload = self.service.clear_plan_cache()
            ok = bool(payload.get("success"))
            self.refresh_cache_stats()
            self._append_console_output("Agents", "Plan cache cleared." if ok else str(payload.get("error") or "Error"), "SUCCESS" if ok else "ERROR")
        except Exception as exc:
            self._append_console_output("Agents", f"Error: {exc}", "ERROR")

    def clear_skill_cache(self) -> None:
        try:
            payload = self.service.clear_skill_cache()
            ok = bool(payload.get("success"))
            self.refresh_cache_stats()
            self._append_console_output("Agents", "Skill cache cleared." if ok else str(payload.get("error") or "Error"), "SUCCESS" if ok else "ERROR")
        except Exception as exc:
            self._append_console_output("Agents", f"Error: {exc}", "ERROR")

    def add_graph_node(self, kind: str) -> None:
        try:
            nid = f"n{int(time.time()*1000)}"
            label = kind.title()
            data = {}
            if kind == "agent":
                agent_ids = getattr(self, "_agent_ids_cache", []) or []
                aid = agent_ids[0] if agent_ids else ""
                data["agent_id"] = aid
                label = f"Agent:{aid}"
            if kind == "condition":
                data["type"] = "always"
                data["value"] = ""
            node = {"id": nid, "type": kind, "label": label, "data": data, "pos": {"x": 60 + 40 * (len(self.graph_nodes) % 12), "y": 40 + 40 * (len(self.graph_nodes) // 12)}}
            self.graph_nodes.append(node)
            self.graph_nodes_list.insert(tk.END, f"{nid} [{kind}] {label}")
            # draw node on canvas
            x = int(node["pos"]["x"])
            y = int(node["pos"]["y"])
            w, h = 120, 38
            rect = self.graph_canvas.create_rectangle(x, y, x + w, y + h, fill=self.palette["bg_elevated"], outline=self.palette["border"], width=1, tags=(nid, "node"))
            text = self.graph_canvas.create_text(x + w / 2, y + h / 2, text=label, fill=self.palette["text_primary"], font=("Avenir Next", 10), tags=(nid, "node"))
            self.graph_ui_nodes[nid] = {"rect": rect, "text": text}
            self.graph_canvas.tag_bind(nid, "<Button-1>", lambda e, node_id=nid: self._on_node_press(e, node_id))
            self.graph_canvas.tag_bind(nid, "<B1-Motion>", lambda e, node_id=nid: self._on_node_drag(e, node_id))
            self.graph_canvas.tag_bind(nid, "<ButtonRelease-1>", lambda e, node_id=nid: self._on_node_release(e, node_id))
            self._refresh_graph_selects()
        except Exception as exc:
            self._append_console_output("Agents", f"Error: {exc}", "ERROR")

    def _refresh_graph_selects(self) -> None:
        try:
            ids = [n["id"] for n in self.graph_nodes]
            self.graph_from_select["values"] = ids
            self.graph_to_select["values"] = ids
        except Exception:
            pass

    def connect_graph_nodes(self) -> None:
        try:
            frm = self.graph_from_var.get().strip()
            to = self.graph_to_var.get().strip()
            if not frm or not to or frm == to:
                return
            cond = self.graph_cond_type_var.get().strip() or "always"
            val = self.graph_cond_value_var.get().strip()
            edge = {"from": frm, "to": to, "cond": cond, "value": val}
            self.graph_edges.append(edge)
            self.graph_edges_list.insert(tk.END, f"{frm} -> {to} [{cond}:{val}]")
            self._redraw_edges()
        except Exception as exc:
            self._append_console_output("Agents", f"Error: {exc}", "ERROR")

    def save_graph_to_agent(self) -> None:
        try:
            coord = self.coordinator_var.get().strip()
            if not coord:
                messagebox.showwarning("Workflow", "Select a coordinator.")
                return
            agents_payload = self.service.list_agents()
            items = agents_payload.get("items") or agents_payload.get("agents") or []
            target = None
            for a in items:
                if str(a.get("id")) == coord:
                    target = a
                    break
            if target is None:
                messagebox.showwarning("Workflow", "Coordinator not found.")
                return
            bs = dict(target.get("builder_state") or {})
            bs["graph"] = {"nodes": self.graph_nodes, "edges": self.graph_edges}
            target["builder_state"] = bs
            payload = self.service.save_agent(target)
            ok = bool(payload.get("success", True))
            msg = "Graph saved." if ok else str(payload.get("error") or "Error")
            self._append_console_output("Agents", msg, "SUCCESS" if ok else "ERROR")
        except Exception as exc:
            self._append_console_output("Agents", f"Error: {exc}", "ERROR")

    def run_graph_workflow(self) -> None:
        try:
            coord = self.coordinator_var.get().strip()
            goal = self.pipeline_goal_var.get().strip()
            if not coord or not goal:
                messagebox.showwarning("Workflow", "Select a coordinator and enter a goal.")
                return
            path_ids: list[str] = []
            last_result: str = ""
            start_ids = [n["id"] for n in self.graph_nodes if n.get("type") == "trigger"]
            current = start_ids[0] if start_ids else (self.graph_nodes[0]["id"] if self.graph_nodes else "")
            visited = set()
            while current and current not in visited:
                visited.add(current)
                node = next((n for n in self.graph_nodes if n["id"] == current), None)
                if node is None:
                    break
                if node.get("type") == "agent":
                    aid = str((node.get("data") or {}).get("agent_id") or "")
                    if aid:
                        path_ids.append(aid)
                        payload = self.service.run_agent(aid, goal)
                        ok = bool(payload.get("success"))
                        res = str(payload.get("result") or payload.get("error") or "")
                        last_result = res
                        self._append_console_output("Agents", res, "SUCCESS" if ok else "ERROR")
                # choose next edge using live result
                next_edges = [e for e in self.graph_edges if e["from"] == current]
                if not next_edges:
                    break
                chosen = None
                rlow = (last_result or "").lower()
                for e in next_edges:
                    cond = str(e.get("cond", "always") or "always").lower()
                    val = str(e.get("value", "") or "")
                    vlow = val.lower()
                    if cond == "contains" and vlow and vlow in rlow:
                        chosen = e
                        break
                    if cond == "not_contains" and vlow and vlow not in rlow:
                        chosen = e
                        break
                if chosen is None:
                    chosen = next((e for e in next_edges if str(e.get("cond", "always")).lower() == "always"), None) or next_edges[0]
                current = chosen["to"]
                node = next((n for n in self.graph_nodes if n["id"] == current), None)
                if node and node.get("type") == "action":
                    break
            if not path_ids:
                messagebox.showwarning("Workflow", "No agent path found.")
                return
            ok = True
            msg = f"Executed {len(path_ids)} agents."
            self._append_console_output("Agents", msg, "SUCCESS" if ok else "ERROR")
        except Exception as exc:
            self._append_console_output("Agents", f"Error: {exc}", "ERROR")

    def _on_node_press(self, event: tk.Event, node_id: str) -> None:
        try:
            items = self.graph_ui_nodes.get(node_id) or {}
            rect = items.get("rect")
            if rect:
                x1, y1, x2, y2 = self.graph_canvas.coords(rect)
                self._drag_offset = (int(event.x - x1), int(event.y - y1))
            self._drag_node_id = node_id
        except Exception:
            pass

    def _on_node_drag(self, event: tk.Event, node_id: str) -> None:
        try:
            if self._drag_node_id != node_id:
                return
            items = self.graph_ui_nodes.get(node_id) or {}
            rect = items.get("rect")
            text = items.get("text")
            dx, dy = self._drag_offset
            w, h = 120, 38
            x1 = int(event.x - dx)
            y1 = int(event.y - dy)
            x2 = x1 + w
            y2 = y1 + h
            if rect:
                self.graph_canvas.coords(rect, x1, y1, x2, y2)
            if text:
                self.graph_canvas.coords(text, x1 + w / 2, y1 + h / 2)
            n = next((n for n in self.graph_nodes if n["id"] == node_id), None)
            if n:
                n["pos"] = {"x": x1, "y": y1}
            self._redraw_edges()
        except Exception:
            pass

    def _on_node_release(self, _event: tk.Event, node_id: str) -> None:
        try:
            self._drag_node_id = None
        except Exception:
            pass

    def _redraw_edges(self) -> None:
        try:
            # remove existing lines
            for lid in list(self.graph_ui_edges):
                try:
                    self.graph_canvas.delete(lid)
                except Exception:
                    continue
            self.graph_ui_edges = []
            for e in self.graph_edges:
                frm = self.graph_ui_nodes.get(e["from"]) or {}
                to = self.graph_ui_nodes.get(e["to"]) or {}
                rf = frm.get("rect")
                rt = to.get("rect")
                if rf and rt:
                    x1, y1, x2, y2 = self.graph_canvas.coords(rf)
                    cx1, cy1 = (x1 + x2) / 2, (y1 + y2) / 2
                    x3, y3, x4, y4 = self.graph_canvas.coords(rt)
                    cx2, cy2 = (x3 + x4) / 2, (y3 + y4) / 2
                    line = self.graph_canvas.create_line(cx1, cy1, cx2, cy2, fill=self.palette["accent"], width=2, arrow="last")
                    self.graph_ui_edges.append(line)
        except Exception:
            pass

    def _build_action_card(
        self,
        parent: tk.Widget,
        column: int,
        title: str,
        description: str,
        var: tk.StringVar,
        status_var: tk.StringVar,
        command: Callable[[], None],
    ) -> None:
        card = self._create_card(parent, title, description)
        card.grid(row=0, column=column, sticky="nsew", padx=8)

        entry = self._styled_entry(card, var)
        entry.pack(fill="x", padx=16, pady=(8, 8))

        row = tk.Frame(card, bg=self.palette["bg_elevated"])
        row.pack(fill="x", padx=16, pady=(0, 16))

        button = self._create_button(row, "Execute", command, variant="primary", width=9)
        button.pack(side="left")

        tk.Label(
            row,
            textvariable=status_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(side="right")

    # ------------------------------------------------------------------
    # Domain: Event Bus
    # ------------------------------------------------------------------
    def _build_event_bus_domain(self) -> None:
        frame, content = self._create_domain_container(
            "Event Bus",
            "Publish, inspect, and monitor structured event flow",
        )
        self.domain_frames["event_bus"] = frame

        split = tk.Frame(content, bg=self.palette["bg_surface"])
        split.pack(fill="both", expand=True)
        split.columnconfigure(0, weight=3)
        split.columnconfigure(1, weight=4)
        split.rowconfigure(0, weight=1)

        left = self._create_card(split, "Event Publisher", "Compose and publish JSON events")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        tk.Label(
            left,
            text="Event Type",
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(anchor="w", padx=16, pady=(8, 4))

        self.event_type_var = tk.StringVar(value="USER_SPOKE")
        self.event_type_input = ttk.Combobox(
            left,
            textvariable=self.event_type_var,
            values=self.DEFAULT_EVENT_TYPES,
            font=("Avenir Next", 11),
        )
        self.event_type_input.pack(fill="x", padx=16, pady=(0, 10))

        tk.Label(
            left,
            text="Payload (JSON)",
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(anchor="w", padx=16)

        self.event_payload_input = self._styled_text(left, height=12, mono=True)
        self.event_payload_input.insert(
            "1.0",
            json.dumps({"source": "gui", "timestamp": datetime.now().isoformat()}, indent=2),
        )
        self.event_payload_input.pack(fill="both", expand=True, padx=16, pady=(4, 10))

        controls = tk.Frame(left, bg=self.palette["bg_elevated"])
        controls.pack(fill="x", padx=16, pady=(0, 16))

        self.event_start_button = self._create_button(controls, "Start Bus", self.start_event_bus, "secondary")
        self.event_start_button.pack(side="left")

        self.event_publish_button = self._create_button(controls, "Publish", self.publish_event_from_form, "primary")
        self.event_publish_button.pack(side="left", padx=(8, 0))

        right = self._create_card(split, "Event Stream Monitor", "Realtime event inspector")
        right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))

        monitor_controls = tk.Frame(right, bg=self.palette["bg_elevated"])
        monitor_controls.pack(fill="x", padx=16, pady=(8, 8))

        self.event_autoscroll_var = tk.BooleanVar(value=True)
        self.event_autoscroll_toggle = tk.Checkbutton(
            monitor_controls,
            text="Auto-scroll",
            variable=self.event_autoscroll_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            selectcolor=self.palette["bg_surface"],
            activebackground=self.palette["bg_elevated"],
            activeforeground=self.palette["text_primary"],
            font=("Avenir Next", 10),
            highlightthickness=0,
            bd=0,
        )
        self.event_autoscroll_toggle.pack(side="left")

        self.event_count_var = tk.StringVar(value="Events: 0")
        tk.Label(
            monitor_controls,
            textvariable=self.event_count_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(side="right")

        self.event_clear_button = self._create_button(
            monitor_controls,
            "Clear",
            self.clear_event_monitor,
            variant="secondary",
            width=8,
        )
        self.event_clear_button.pack(side="right", padx=(0, 8))

        self.event_monitor = self._styled_scrolled_output(right, mono=True)
        self.event_monitor.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.event_monitor.tag_config("new", background="#11383A")
        self.event_monitor.tag_config("ts", foreground=self.palette["text_secondary"])
        self.event_monitor.tag_config("type", foreground=self.palette["accent"])

    # ------------------------------------------------------------------
    # Domain: Persona
    # ------------------------------------------------------------------
    def _build_persona_domain(self) -> None:
        frame, content = self._create_domain_container(
            "Persona Engine",
            "Shape communication style and behavioral profile in real time",
        )
        self.domain_frames["persona"] = frame

        top_controls = self._create_card(content, "Profile Controls", "Load, tune, preview, and persist persona state")
        top_controls.pack(fill="x", pady=(0, 16))

        row = tk.Frame(top_controls, bg=self.palette["bg_elevated"])
        row.pack(fill="x", padx=16, pady=(8, 10))

        self.persona_username_var = tk.StringVar(value="default")
        tk.Label(
            row,
            text="Username",
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(side="left")

        self.persona_username_entry = self._styled_entry(row, self.persona_username_var)
        self.persona_username_entry.pack(side="left", fill="x", expand=True, padx=(10, 10))

        self.persona_load_button = self._create_button(row, "Load", self.load_persona, "secondary", width=8)
        self.persona_load_button.pack(side="left")

        self.persona_save_button = self._create_button(row, "Save", self.save_persona, "primary", width=8)
        self.persona_save_button.pack(side="left", padx=(8, 0))

        self.persona_preview_button = self._create_button(
            row,
            "Preview",
            self.preview_persona_prompt,
            "secondary",
            width=9,
        )
        self.persona_preview_button.pack(side="left", padx=(8, 0))

        self.persona_reset_button = self._create_button(
            row,
            "Reset",
            self.reset_persona_defaults,
            "secondary",
            width=8,
        )
        self.persona_reset_button.pack(side="left", padx=(8, 0))

        status_row = tk.Frame(top_controls, bg=self.palette["bg_elevated"])
        status_row.pack(fill="x", padx=16, pady=(0, 14))
        self.persona_status_var = tk.StringVar(value="Not loaded")
        tk.Label(
            status_row,
            textvariable=self.persona_status_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(side="left")

        self.persona_dirty_var = tk.StringVar(value="Saved")
        self.persona_dirty_label = tk.Label(
            status_row,
            textvariable=self.persona_dirty_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["success"],
            font=("Avenir Next Demi Bold", 10),
        )
        self.persona_dirty_label.pack(side="right")

        body = tk.Frame(content, bg=self.palette["bg_surface"])
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=4)
        body.rowconfigure(0, weight=1)

        left = tk.Frame(body, bg=self.palette["bg_surface"])
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        right = self._create_card(body, "Generated System Instruction", "Live preview of active guidance")
        right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))

        self.trait_vars: Dict[str, tk.DoubleVar] = {}
        self.trait_value_vars: Dict[str, tk.StringVar] = {}

        for group_name, traits in self.TRAIT_GROUPS.items():
            card = self._create_card(left, group_name)
            card.pack(fill="x", pady=(0, 12))
            for trait in traits:
                self._build_trait_row(card, trait)

        self.persona_preview = self._styled_scrolled_output(right, mono=False)
        self.persona_preview.pack(fill="both", expand=True, padx=16, pady=(8, 16))

    def _build_trait_row(self, parent: tk.Widget, trait: str) -> None:
        row = tk.Frame(parent, bg=self.palette["bg_elevated"])
        row.pack(fill="x", padx=16, pady=6)

        title = trait.replace("_", " ").title()
        tk.Label(
            row,
            text=title,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_primary"],
            width=18,
            anchor="w",
            font=("Avenir Next", 10),
        ).pack(side="left")

        value_var = tk.StringVar(value="0.50")
        slider_var = tk.DoubleVar(value=0.5)

        scale = ttk.Scale(row, from_=0.0, to=1.0, variable=slider_var)
        scale.pack(side="left", fill="x", expand=True, padx=(10, 8))

        tk.Label(
            row,
            textvariable=value_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            width=6,
            anchor="e",
            font=("Avenir Next", 10),
        ).pack(side="left")

        self.trait_vars[trait] = slider_var
        self.trait_value_vars[trait] = value_var

        slider_var.trace_add("write", self._make_trait_trace(trait))

    # ------------------------------------------------------------------
    # Domain: Logs
    # ------------------------------------------------------------------
    def _build_logs_domain(self) -> None:
        frame, content = self._create_domain_container(
            "Logs",
            "Production-style log viewer with metadata inspection",
        )
        self.domain_frames["logs"] = frame

        query = self._create_card(content, "Log Query", "Choose result size and refresh")
        query.pack(fill="x", pady=(0, 12))

        controls = tk.Frame(query, bg=self.palette["bg_elevated"])
        controls.pack(fill="x", padx=16, pady=(8, 14))

        self.log_limit_var = tk.IntVar(value=50)

        tk.Label(
            controls,
            text="Rows",
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(side="left")

        self.log_limit_spinbox = tk.Spinbox(
            controls,
            from_=10,
            to=500,
            increment=10,
            textvariable=self.log_limit_var,
            width=7,
            bg=self.palette["input_bg"],
            fg=self.palette["text_primary"],
            buttonbackground=self.palette["bg_surface"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=self.palette["input_border"],
        )
        self.log_limit_spinbox.pack(side="left", padx=(8, 10))

        self.log_refresh_button = self._create_button(controls, "Refresh", self.refresh_logs, "primary")
        self.log_refresh_button.pack(side="left")

        self.log_status_var = tk.StringVar(value="Idle")
        tk.Label(
            controls,
            textvariable=self.log_status_var,
            bg=self.palette["bg_elevated"],
            fg=self.palette["text_secondary"],
            font=("Avenir Next", 10),
        ).pack(side="left", padx=(12, 0))

        split = tk.Frame(content, bg=self.palette["bg_surface"])
        split.pack(fill="both", expand=True)
        split.columnconfigure(0, weight=3)
        split.columnconfigure(1, weight=2)
        split.rowconfigure(0, weight=1)

        table_card = self._create_card(split, "Recent Logs")
        table_card.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        table_wrap = tk.Frame(table_card, bg=self.palette["bg_elevated"])
        table_wrap.pack(fill="both", expand=True, padx=16, pady=(8, 16))
        table_wrap.columnconfigure(0, weight=1)
        table_wrap.rowconfigure(0, weight=1)

        self.log_tree = ttk.Treeview(
            table_wrap,
            style="Dark.Treeview",
            columns=("time", "level", "message"),
            show="headings",
            selectmode="browse",
        )
        self.log_tree.heading("time", text="Time")
        self.log_tree.heading("level", text="Level")
        self.log_tree.heading("message", text="Message")
        self.log_tree.column("time", width=220, anchor="w")
        self.log_tree.column("level", width=110, anchor="w")
        self.log_tree.column("message", width=600, anchor="w")
        self.log_tree.grid(row=0, column=0, sticky="nsew")
        self.log_tree.bind("<<TreeviewSelect>>", self.on_log_select)

        yscroll = ttk.Scrollbar(table_wrap, orient="vertical", command=self.log_tree.yview)
        yscroll.grid(row=0, column=1, sticky="ns")
        self.log_tree.configure(yscrollcommand=yscroll.set)

        self.log_tree.tag_configure("INFO", foreground=self.palette["text_secondary"])
        self.log_tree.tag_configure("WARNING", foreground=self.palette["warning"])
        self.log_tree.tag_configure("ERROR", foreground=self.palette["danger"])

        detail_card = self._create_card(split, "Metadata Inspector")
        detail_card.grid(row=0, column=1, sticky="nsew", padx=(10, 0))

        self.log_detail = self._styled_scrolled_output(detail_card, mono=True)
        self.log_detail.pack(fill="both", expand=True, padx=16, pady=(8, 16))

        self.log_metadata_by_item: Dict[str, Any] = {}

    # ------------------------------------------------------------------
    # Async/UI core
    # ------------------------------------------------------------------
    def _run_async(
        self,
        name: str,
        task: Callable[[], Any],
        on_success: Optional[Callable[[Any], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
        auto_complete_status: bool = True,
    ) -> None:
        self.set_status("running", f"{name} running")

        def worker() -> None:
            try:
                result = task()
            except Exception as exc:
                if on_error:
                    self._ui(on_error, exc)
                else:
                    self._ui(self._default_error_handler, name, exc)
                self._ui(self.set_status, "error", f"{name} failed")
                return

            if on_success:
                self._ui(on_success, result)
            if auto_complete_status:
                self._ui(self.set_status, "healthy", f"{name} complete")

        threading.Thread(target=worker, daemon=True).start()

    def _ui(self, callback: Callable[..., None], *args: Any, **kwargs: Any) -> None:
        self.ui_queue.put((callback, args, kwargs))

    def _drain_ui_queue(self) -> None:
        while True:
            try:
                callback, args, kwargs = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback(*args, **kwargs)
            except Exception as exc:
                print(f"[GUI] UI callback failed: {exc}")
        if not self._closing:
            self.after(self.POLL_INTERVAL_MS, self._drain_ui_queue)

    def _refresh_runtime_stats(self) -> None:
        if self.event_bus is not None:
            self.event_bus_status_var.set("Running")
            self.event_queue_size_var.set(str(self.event_bus.event_queue.qsize()))
        else:
            self.event_bus_status_var.set("Stopped")
            self.event_queue_size_var.set("0")

        if not self._closing:
            self.after(self.STATS_INTERVAL_MS, self._refresh_runtime_stats)

    def set_status(self, state: str, message: str) -> None:
        self._status_state = state
        label = state.upper().ljust(7)
        self.status_pill.configure(text=f"{label} {message}")

        if state == "running":
            self._start_status_pulse()
        else:
            self._stop_status_pulse()

        if state in ("idle", "healthy"):
            color = self.palette["success"] if state == "healthy" else self.palette["text_secondary"]
            fg = "#03241E" if state == "healthy" else "#0A1320"
            self.status_pill.configure(bg=color, fg=fg)
            if state == "healthy":
                self._set_presence_state("healthy", "Companion synchronized")
            else:
                self._set_presence_state("idle", "Companion standing by")
        elif state == "error":
            self.status_pill.configure(bg=self.palette["danger"], fg="#FEE2E2")
            self._set_presence_state("error", "Companion needs attention")
            self._animate_error_shake()
        elif state == "running":
            self.status_pill.configure(bg=self.palette["warning"], fg="#261808")
            self._set_presence_state("running", "Companion thinking")

    def _start_status_pulse(self) -> None:
        if self._status_pulse_job:
            return

        def pulse() -> None:
            if self._status_state != "running" or self._closing:
                self._status_pulse_job = None
                return
            self._status_pulse_flag = not self._status_pulse_flag
            bg = self.palette["warning"] if self._status_pulse_flag else "#FBBF24"
            self.status_pill.configure(bg=bg)
            self._status_pulse_job = self.after(500, pulse)

        pulse()

    def _stop_status_pulse(self) -> None:
        if self._status_pulse_job:
            self.after_cancel(self._status_pulse_job)
            self._status_pulse_job = None

    def _animate_error_shake(self) -> None:
        offsets = (0, 8, 0, 6, 0, 4, 0)

        def shake(i: int = 0) -> None:
            if i >= len(offsets):
                self.status_pill.pack_configure(padx=(0, 0))
                return
            self.status_pill.pack_configure(padx=(offsets[i], 0))
            self.after(35, lambda: shake(i + 1))

        shake()

    def _default_error_handler(self, task_name: str, exc: Exception) -> None:
        message = f"{task_name} failed: {exc}"
        self._append_activity(message, level="error")
        messagebox.showerror("Task Failed", message)

    def _append_text(self, widget: ScrolledText, text: str, reset: bool = False) -> None:
        widget.configure(state="normal")
        if reset:
            widget.delete("1.0", "end")
        widget.insert("end", text)
        widget.see("end")
        widget.configure(state="disabled")

    def _append_activity(self, message: str, level: str = "info") -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.activity_feed.configure(state="normal")
        line_start = self.activity_feed.index("end-1c")
        self.activity_feed.insert("end", f"[{stamp}] ", "ts")

        if level == "error":
            tag = "error"
        elif level == "success":
            tag = "success"
        else:
            tag = "event"

        self.activity_feed.insert("end", message + "\n", tag)
        line_end = self.activity_feed.index("end-1c")
        flash_tag = f"flash_{self._activity_flash_counter}"
        self._activity_flash_counter += 1
        self.activity_feed.tag_add(flash_tag, line_start, line_end)
        self.activity_feed.tag_config(flash_tag, background=self.palette["activity_flash"])
        self.activity_feed.see("end")
        self.activity_feed.configure(state="disabled")
        self.after(520, lambda t=flash_tag: self._clear_activity_flash(t))

    def _clear_activity_flash(self, tag: str) -> None:
        try:
            self.activity_feed.configure(state="normal")
            self.activity_feed.tag_delete(tag)
            self.activity_feed.configure(state="disabled")
        except Exception:
            pass

    def _console_trace(self, label: str, text: str, max_chars: int = 1600) -> None:
        sanitized = text.replace("\r", " ").replace("\n", "\\n")
        if len(sanitized) > max_chars:
            sanitized = f"{sanitized[:max_chars]}...(truncated)"
        stamp = datetime.now().strftime("%H:%M:%S")
        print(f"[{stamp}] [GUI] [{label}] {sanitized}", flush=True)

    def _append_automation_console(self, level: str, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        tag = "INFO"
        if level.upper() == "SUCCESS":
            tag = "SUCCESS"
        elif level.upper() == "ERROR":
            tag = "ERROR"

        self.automation_output.configure(state="normal")
        self.automation_output.insert("end", f"[{stamp}] ")
        self.automation_output.insert("end", f"{level.upper():<7}", tag)
        self.automation_output.insert("end", f" {message}\n")
        self.automation_output.see("end")
        self.automation_output.configure(state="disabled")

    def _start_stream_cursor(self) -> None:
        if self._stream_cursor_job:
            return
        self._stream_cursor_visible = True
        self._stream_cursor_phase = 0
        self.stream_cursor_var.set("Companion thinking...")

        def blink() -> None:
            if self._closing or self.ask_button["state"] == "normal":
                self._stream_cursor_job = None
                self.stream_cursor_var.set("")
                return
            self._stream_cursor_visible = not self._stream_cursor_visible
            self._stream_cursor_phase = (self._stream_cursor_phase + 1) % 4
            dots = "." * self._stream_cursor_phase + " " * (3 - self._stream_cursor_phase)
            suffix = "|" if self._stream_cursor_visible else " "
            self.stream_cursor_var.set(f"Companion thinking{dots} {suffix}")
            self._stream_cursor_job = self.after(450, blink)

        blink()

    def _stop_stream_cursor(self) -> None:
        if self._stream_cursor_job:
            self.after_cancel(self._stream_cursor_job)
            self._stream_cursor_job = None
        self.stream_cursor_var.set("")

    def _start_response_glow(self) -> None:
        if self._response_glow_job is not None:
            return

        def pulse() -> None:
            if self._closing or self.ask_button["state"] == "normal":
                self._response_glow_job = None
                try:
                    self.response_card.configure(highlightbackground=self.palette["border"])
                except Exception:
                    pass
                return

            self._response_glow_phase += 0.32
            glow = (math.sin(self._response_glow_phase) + 1.0) / 2.0
            border_color = self._mix_color(self.palette["border_focus"], self.palette["accent"], 0.2 + glow * 0.5)
            self.response_card.configure(highlightbackground=border_color)
            self._response_glow_job = self.after(110, pulse)

        pulse()

    def _stop_response_glow(self) -> None:
        if self._response_glow_job is not None:
            self.after_cancel(self._response_glow_job)
            self._response_glow_job = None
        try:
            self.response_card.configure(highlightbackground=self.palette["border"])
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Voice interaction
    # ------------------------------------------------------------------
    def start_voice_interaction(self) -> None:
        if self._voice_running:
            self._append_activity("Voice engine is already running.")
            return
        if DragonEar is None:
            err = DRAGONEAR_IMPORT_ERROR or "DragonEar dependencies are unavailable."
            messagebox.showerror("Voice Engine Unavailable", str(err))
            return

        wake_word = self.voice_wake_word_var.get().strip() or "porcupine"
        model_size = self.voice_model_var.get().strip() or "small.en"
        device_text = self.voice_device_var.get().strip()
        raw_porcupine_key = self.voice_porcupine_key_var.get()
        porcupine_key = "".join(raw_porcupine_key.split())
        if porcupine_key != raw_porcupine_key:
            self.voice_porcupine_key_var.set(porcupine_key)

        if not porcupine_key:
            self.voice_status_var.set("Picovoice key required")
            self.set_status("error", "Voice key missing")
            self._append_voice_transcript_line(
                "Picovoice access key is required. Paste it in the Voice card and retry.",
                kind="error",
            )
            messagebox.showwarning(
                "Picovoice Key Required",
                "Provide your Picovoice access key in the Voice card before starting the voice engine.",
            )
            return
        if not re.fullmatch(r"[A-Za-z0-9_\-+=/.]{20,}", porcupine_key):
            self.voice_status_var.set("Invalid Picovoice key format")
            self.set_status("error", "Voice key invalid")
            self._append_voice_transcript_line(
                "Picovoice key looks malformed. Paste only the raw key string from Picovoice Console.",
                kind="error",
            )
            messagebox.showerror(
                "Invalid Picovoice Key",
                "The key format is invalid. Remove extra text/newlines and paste only the raw access key.",
            )
            return

        device_index = None
        if device_text:
            try:
                device_index = int(device_text)
            except ValueError:
                self.voice_status_var.set("Invalid device index")
                self._append_voice_transcript_line("Device index must be an integer.", kind="error")
                messagebox.showerror("Invalid Device Index", "Device index must be an integer.")
                return

        self.voice_start_button.configure(state="disabled")
        self.voice_stop_button.configure(state="disabled")
        self.voice_status_var.set("Starting DragonEar...")
        self.set_status("running", "Voice engine starting")

        def task() -> Dict[str, Any]:
            ear = DragonEar(
                wake_word=wake_word,
                callback=self._on_voice_transcript_from_thread,
                device_index=device_index,
                model_size=model_size,
                porcupine_key=porcupine_key,
                status_callback=lambda msg: self._ui(self.voice_status_var.set, msg),
            )
            ear.validate_input_device()
            ear.start()
            return {
                "agent": ear,
                "wake_word": wake_word,
                "model_size": model_size,
                "device_index": device_index,
            }

        def on_success(result: Dict[str, Any]) -> None:
            self.voice_agent = result["agent"]
            self._voice_running = True
            self.voice_stop_button.configure(state="normal")
            self.voice_start_button.configure(state="disabled")
            self.voice_status_var.set(
                f"Listening for '{result['wake_word']}' [{result['model_size']}]"
            )
            self._start_voice_wave_animation()
            self.set_status("healthy", "Voice engine ready")
            self._append_voice_transcript_line(
                f"Voice engine started (wake word: {result['wake_word']}, model: {result['model_size']})",
                kind="system",
            )
            self._append_activity("Voice engine started.", level="success")

        def on_error(exc: Exception) -> None:
            self._voice_running = False
            self.voice_agent = None
            self.voice_start_button.configure(state="normal")
            self.voice_stop_button.configure(state="disabled")
            self.voice_status_var.set("Voice failed to start")
            self._stop_voice_wave_animation()
            self.set_status("error", "Voice engine failed")
            self._append_voice_transcript_line(f"Start failed: {exc}", kind="error")
            self._append_activity(f"Voice engine start failed: {exc}", level="error")
            error_text = str(exc)
            if "Failed to parse AccessKey" in error_text:
                error_text = (
                    "Picovoice rejected the key. Paste only the raw access key from Picovoice Console "
                    "(no logs, quotes, or extra characters)."
                )
            messagebox.showerror("Voice Start Failed", error_text)

        self._run_async(
            "Voice engine",
            task,
            on_success=on_success,
            on_error=on_error,
            auto_complete_status=False,
        )

    def stop_voice_interaction(self) -> None:
        if not self._voice_running or self.voice_agent is None:
            self.voice_status_var.set("Voice idle")
            return

        agent = self.voice_agent
        self.voice_agent = None
        self._voice_running = False
        self.voice_start_button.configure(state="normal")
        self.voice_stop_button.configure(state="disabled")
        self.voice_status_var.set("Stopping voice engine...")
        self._stop_voice_wave_animation()
        self.set_status("running", "Stopping voice engine")

        def stopper() -> None:
            try:
                agent.stop()
                agent.join(timeout=2.0)
            except Exception as exc:
                self._ui(self.set_status, "error", "Voice stop failed")
                self._ui(
                    self._append_voice_transcript_line,
                    f"Stop failed: {exc}",
                    "error",
                )
                self._ui(self._append_activity, f"Voice stop failed: {exc}", "error")
                return
            self._ui(self.voice_status_var.set, "Voice idle")
            self._ui(self.set_status, "healthy", "Voice engine stopped")
            self._ui(self._append_voice_transcript_line, "Voice engine stopped.", "system")
            self._ui(self._append_activity, "Voice engine stopped.", "success")

        threading.Thread(target=stopper, daemon=True).start()

    def _start_voice_wave_animation(self) -> None:
        if self._voice_wave_job is not None:
            return

        def animate() -> None:
            self._voice_wave_phase += 0.32
            for i, bar in enumerate(self.voice_wave_bars):
                if self._voice_running:
                    wave = (math.sin(self._voice_wave_phase + i * 0.45) + 1.0) / 2.0
                    jitter = random.uniform(0.0, 0.35)
                    height = 6 + int((wave + jitter) * 28)
                    color = self.palette["accent"] if wave > 0.4 else self.palette["accent_soft"]
                else:
                    height = 3
                    color = self.palette["text_secondary"]
                x0 = 10 + i * 14
                x1 = x0 + 8
                y1 = 40
                y0 = y1 - height
                self.voice_wave_canvas.coords(bar, x0, y0, x1, y1)
                self.voice_wave_canvas.itemconfig(bar, fill=color)

            if self._voice_running:
                pulse = (math.sin(self._voice_wave_phase) + 1.0) / 2.0
                border = self._mix_color(self.palette["border_focus"], self.palette["accent"], 0.22 + pulse * 0.42)
                self.voice_card.configure(highlightbackground=border)

            if not self._closing:
                self._voice_wave_job = self.after(90, animate)
            else:
                self._voice_wave_job = None

        animate()

    def _stop_voice_wave_animation(self) -> None:
        if self._voice_wave_job is not None:
            self.after_cancel(self._voice_wave_job)
            self._voice_wave_job = None
        for i, bar in enumerate(self.voice_wave_bars):
            x0 = 10 + i * 14
            self.voice_wave_canvas.coords(bar, x0, 38, x0 + 8, 40)
            self.voice_wave_canvas.itemconfig(bar, fill=self.palette["text_secondary"])
        self.voice_card.configure(highlightbackground=self.palette["border"])

    def _on_voice_transcript_from_thread(self, transcript: str) -> None:
        self._ui(self._handle_voice_transcript, transcript)

    def _append_voice_transcript_line(self, text: str, kind: str = "voice") -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.voice_transcript_output.configure(state="normal")
        self.voice_transcript_output.insert("end", f"[{stamp}] ", "stamp")
        tag = "voice"
        if kind == "system":
            tag = "system"
        elif kind == "error":
            tag = "error"
        self.voice_transcript_output.insert("end", text + "\n", tag)
        self.voice_transcript_output.see("end")
        self.voice_transcript_output.configure(state="disabled")

    def _handle_voice_transcript(self, transcript: str) -> None:
        text = (transcript or "").strip()
        if not text:
            return

        self.voice_status_var.set("Transcript received")
        self._append_voice_transcript_line(text, kind="voice")
        self._append_activity("Voice transcript captured.", level="success")

        if self.event_bus is not None:
            self.event_bus.publish("USER_SPOKE", {"text": text, "source": "voice"})

        self.prompt_input.delete("1.0", "end")
        self.prompt_input.insert("1.0", text)

        if self.voice_auto_send_var.get():
            if self.ask_button["state"] == "normal":
                self.ask_secretary(prompt_override=text, from_voice=True)
            else:
                self._pending_voice_prompts.append(text)
                self.voice_pending_var.set(f"Queued transcripts: {len(self._pending_voice_prompts)}")
                self._append_voice_transcript_line("Assistant busy. Transcript queued.", kind="system")

    def _drain_pending_voice_prompts(self) -> None:
        self.voice_pending_var.set(f"Queued transcripts: {len(self._pending_voice_prompts)}")
        if not self._pending_voice_prompts:
            return
        if self.ask_button["state"] != "normal":
            return
        next_prompt = self._pending_voice_prompts.pop(0)
        self.voice_pending_var.set(f"Queued transcripts: {len(self._pending_voice_prompts)}")
        self.after(60, lambda: self.ask_secretary(prompt_override=next_prompt, from_voice=True))

    def list_audio_devices(self) -> None:
        def task() -> List[str]:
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
                return devices
            finally:
                pa.terminate()

        def on_success(devices: List[str]) -> None:
            self.set_status("healthy", "Audio devices loaded")
            if not devices:
                self._append_voice_transcript_line("No input devices found.", kind="error")
                return
            self._append_voice_transcript_line("Available input devices:", kind="system")
            for line in devices:
                self._append_voice_transcript_line(line, kind="system")

        def on_error(exc: Exception) -> None:
            self._append_voice_transcript_line(f"Device scan failed: {exc}", kind="error")
            messagebox.showerror("Audio Device Scan Failed", str(exc))

        self._run_async(
            "Audio device scan",
            task,
            on_success=on_success,
            on_error=on_error,
            auto_complete_status=False,
        )

    def _speak_text_async(self, text: str) -> None:
        payload = (text or "").strip()
        if not payload:
            return
        payload = payload[:800]

        def worker() -> None:
            try:
                subprocess.run(["say", payload], check=False)
            except Exception as exc:
                self._ui(self._append_activity, f"TTS failed: {exc}", "error")

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Integrations/helpers
    # ------------------------------------------------------------------
    def _get_dispatcher(self) -> ActionDispatcher:
        if self.dispatcher is None:
            self.dispatcher = ActionDispatcher()
        return self.dispatcher

    def _get_persona_manager(self) -> PersonaManager:
        username = self.persona_username_var.get().strip() or "default"
        if self.persona_manager is None or self.persona_manager.username != username:
            self.persona_manager = PersonaManager(username=username)
        return self.persona_manager

    def _get_persona_values(self) -> Dict[str, float]:
        values: Dict[str, float] = {}
        for group_traits in self.TRAIT_GROUPS.values():
            for trait in group_traits:
                values[trait] = float(self.trait_vars[trait].get())
        return values

    def _mark_persona_dirty(self, dirty: bool) -> None:
        self.persona_dirty_var.set("Unsaved changes" if dirty else "Saved")
        self.persona_dirty_label.configure(fg=self.palette["warning"] if dirty else self.palette["success"])

    def _compose_instruction_from_values(self, values: Dict[str, float]) -> str:
        if hasattr(PersonaManager, "compose_instruction_from_values"):
            try:
                return str(PersonaManager.compose_instruction_from_values(values))
            except Exception:
                pass
        return "You are neutral, helpful, and adaptive."

    def _update_persona_preview_from_sliders(self) -> None:
        values = self._get_persona_values()
        instruction = self._compose_instruction_from_values(values)
        self._append_text(self.persona_preview, instruction, reset=True)

    def _make_trait_trace(self, trait: str) -> Callable[..., None]:
        def _trace(*_: object) -> None:
            value = float(self.trait_vars[trait].get())
            self.trait_value_vars[trait].set(f"{value:.2f}")
            self._mark_persona_dirty(True)
            self._update_persona_preview_from_sliders()

        return _trace

    # ------------------------------------------------------------------
    # Event bus actions
    # ------------------------------------------------------------------
    def start_event_bus(self) -> None:
        if self.event_bus is not None:
            self._append_activity("Event bus already running.")
            return
        self.event_bus = EventBus()
        self.event_callbacks = {}
        for event_type in self.DEFAULT_EVENT_TYPES:
            self._ensure_event_subscription(event_type)
        if self.service is not None:
            self.service.event_bus = self.event_bus
        self.event_bus_status_var.set("Running")
        self._append_activity("Event bus started.", level="success")

    def stop_event_bus(self) -> None:
        if self.event_bus is None:
            self._append_activity("Event bus is not running.")
            return
        try:
            self.event_bus.stop()
        except Exception as exc:
            self._append_activity(f"Event bus stop error: {exc}", level="error")
        self.event_bus = None
        self.event_callbacks = {}
        if self.service is not None:
            self.service.event_bus = None
        self.event_bus_status_var.set("Stopped")
        self.last_event_var.set("-")
        self._append_activity("Event bus stopped.")

    def _ensure_event_subscription(self, event_type: str) -> None:
        if self.event_bus is None or event_type in self.event_callbacks:
            return

        def _callback(data: dict, event_type: str = event_type) -> None:
            self._ui(self._on_event_received, event_type, data)

        self.event_bus.subscribe(event_type, _callback)
        self.event_callbacks[event_type] = _callback

    def _handle_service_event(self, event_type: str, payload: Dict[str, Any]) -> None:
        if event_type == "assistant_chunk":
            chunk = str(payload.get("chunk", "") or "")
            if chunk:
                self._ui(self._append_text, self.response_output, chunk)

    def _on_event_received(self, event_type: str, payload: dict) -> None:
        self.last_event_var.set(event_type)
        rendered = json.dumps(payload, ensure_ascii=True, default=str)
        stamp = datetime.now().strftime("%H:%M:%S")

        self.event_monitor.configure(state="normal")
        start = self.event_monitor.index("end")
        self.event_monitor.insert("end", f"[{stamp}] ", "ts")
        self.event_monitor.insert("end", f"{event_type}", "type")
        self.event_monitor.insert("end", f"  {rendered}\n")
        end = self.event_monitor.index("end")
        self.event_monitor.tag_add("new", start, end)
        if self.event_autoscroll_var.get():
            self.event_monitor.see("end")
        self.event_monitor.configure(state="disabled")

        self._new_event_counter += 1
        self.event_count_var.set(f"Events: {self._new_event_counter}")
        self._append_activity(f"Event observed: {event_type}")

        self.after(1000, lambda s=start, e=end: self._clear_event_highlight(s, e))

    def _clear_event_highlight(self, start: str, end: str) -> None:
        try:
            self.event_monitor.configure(state="normal")
            self.event_monitor.tag_remove("new", start, end)
            self.event_monitor.configure(state="disabled")
        except Exception:
            pass

    def publish_event_from_form(self) -> None:
        event_type = self.event_type_var.get().strip()
        if not event_type:
            messagebox.showwarning("Event Type Required", "Enter an event type before publishing.")
            return

        payload_text = self.event_payload_input.get("1.0", "end").strip() or "{}"
        try:
            payload = json.loads(payload_text)
        except json.JSONDecodeError as exc:
            messagebox.showerror("Invalid JSON", f"Payload must be valid JSON.\n{exc}")
            return

        if not isinstance(payload, dict):
            messagebox.showerror("Invalid Payload", "Payload must be a JSON object.")
            return

        if self.event_bus is None:
            self.start_event_bus()
        if self.event_bus is None:
            return

        self._ensure_event_subscription(event_type)
        self.event_bus.publish(event_type, payload)
        self._append_activity(f"Published event: {event_type}", level="success")

    def clear_event_monitor(self) -> None:
        self._append_text(self.event_monitor, "", reset=True)
        self._new_event_counter = 0
        self.event_count_var.set("Events: 0")

    # ------------------------------------------------------------------
    # Health, assistant, automation
    # ------------------------------------------------------------------
    def run_health_check(self) -> None:
        self.overview_health_button.configure(state="disabled")
        self.quick_health_button.configure(state="disabled")

        def task() -> Dict[str, Tuple[bool, str]]:
            checks = {
                "LLM": check_llm,
                "PostgreSQL": check_database,
                "Qdrant": check_vector_store,
            }
            results: Dict[str, Tuple[bool, str]] = {}
            for name, fn in checks.items():
                try:
                    ok = bool(fn())
                    results[name] = (ok, "")
                except Exception as exc:
                    results[name] = (False, str(exc))
            return results

        def on_success(results: Dict[str, Tuple[bool, str]]) -> None:
            self.overview_health_button.configure(state="normal")
            self.quick_health_button.configure(state="normal")

            all_ok = True
            for service, (ok, err) in results.items():
                self._last_health_results[service] = ok
                row = self.health_rows[service]
                row["dot"].configure(fg=self.palette["success"] if ok else self.palette["danger"])
                row["status"].configure(
                    text="Connected" if ok else "Unavailable",
                    fg=self.palette["text_secondary"] if ok else self.palette["danger"],
                )
                if err:
                    self._append_activity(f"{service} error: {err}", level="error")
                all_ok = all_ok and ok

            if all_ok:
                self.set_status("healthy", "All services healthy")
                self._append_activity("Bedrock health check completed.", level="success")
            else:
                self.set_status("error", "Health check found issues")
                self._append_activity("Bedrock health check found failures.", level="error")

        def on_error(exc: Exception) -> None:
            self.overview_health_button.configure(state="normal")
            self.quick_health_button.configure(state="normal")
            self._append_activity(f"Health check failed: {exc}", level="error")
            messagebox.showerror("Health Check Error", str(exc))

        self._run_async(
            "Health check",
            task,
            on_success=on_success,
            on_error=on_error,
            auto_complete_status=False,
        )

    def ask_secretary(self, prompt_override: Optional[str] = None, from_voice: bool = False) -> None:
        prompt = (prompt_override if prompt_override is not None else self.prompt_input.get("1.0", "end")).strip()
        if not prompt:
            messagebox.showwarning("Prompt Required", "Please enter a prompt first.")
            return

        if prompt_override is not None:
            self.prompt_input.delete("1.0", "end")
            self.prompt_input.insert("1.0", prompt)

        self.ask_button.configure(state="disabled")
        self.assistant_status_var.set("Running")
        self.assistant_latency_var.set("Latency: running...")
        self.response_chars_var.set("Reply chars: 0")
        self._append_text(self.response_output, "", reset=True)
        self._start_stream_cursor()
        self._start_response_glow()

        use_persona = self.use_persona_var.get()
        request_source = "voice" if from_voice else "gui"
        self._console_trace(
            "ASSISTANT_INPUT",
            f"source={request_source} mode=service use_persona={use_persona} prompt={prompt}",
        )

        def task() -> Dict[str, Any]:
            start = datetime.now()
            self._console_trace(
                "LLM_REQUEST",
                "base_url=service model=policy-driven system_chars=managed",
            )
            result = self.service.ask_secretary(
                prompt=prompt,
                use_persona=use_persona,
                persona_mode=None,
                source=request_source,
                request_id=None,
                publish_user_event=True,
            )
            elapsed_ms = int((datetime.now() - start).total_seconds() * 1000)
            response_text = str(result.get("response", "") or "")
            self._console_trace(
                "ASSISTANT_OUTPUT",
                f"chars={len(response_text)} text={response_text}",
            )
            return {"response": response_text, "elapsed_ms": elapsed_ms}

        def on_success(result: Dict[str, Any]) -> None:
            self.ask_button.configure(state="normal")
            self.assistant_status_var.set("Done")
            self.assistant_latency_var.set(f"Latency: {result['elapsed_ms']} ms")
            self._stop_stream_cursor()
            self._stop_response_glow()
            self._last_assistant_response = result["response"]
            self.response_chars_var.set(f"Reply chars: {len(result['response'])}")
            rendered = self.response_output.get("1.0", "end").strip()
            if result["response"] and not rendered:
                self._append_text(self.response_output, result["response"], reset=True)
                rendered = self.response_output.get("1.0", "end").strip()
            self._console_trace(
                "ASSISTANT_RENDER",
                f"rendered_chars={len(rendered)} response_chars={len(result['response'])}",
            )
            if self.voice_speak_reply_var.get() and result["response"]:
                self._speak_text_async(result["response"])
            self._drain_pending_voice_prompts()
            if from_voice:
                self.voice_status_var.set("Voice prompt handled")
            self._append_activity("Assistant generated a response.", level="success")

        def on_error(exc: Exception) -> None:
            self.ask_button.configure(state="normal")
            self.assistant_status_var.set("Failed")
            self.assistant_latency_var.set("Latency: failed")
            self._stop_stream_cursor()
            self._stop_response_glow()
            self.response_chars_var.set("Reply chars: 0")
            self._append_text(self.response_output, f"\n[LLM ERROR] {exc}\n")
            self._console_trace("ASSISTANT_ERROR", str(exc))
            self._drain_pending_voice_prompts()
            if from_voice:
                self.voice_status_var.set("Voice prompt failed")
            self._append_activity(f"Assistant request failed: {exc}", level="error")
            messagebox.showerror("Assistant Error", str(exc))

        self._run_async("Assistant response", task, on_success=on_success, on_error=on_error)

    def open_application_action(self) -> None:
        app_name = self.app_name_var.get().strip()
        if not app_name:
            messagebox.showwarning("Application Required", "Enter an application name first.")
            return
        self.auto_open_status_var.set("Running")
        command = {"tool": "open_app", "arguments": {"application": app_name}}
        self._run_automation("Open application", command, self.auto_open_status_var)

    def open_page_action(self) -> None:
        url = self.page_url_var.get().strip()
        if not url:
            messagebox.showwarning("URL Required", "Enter a URL first.")
            return
        self.auto_page_status_var.set("Running")
        command = {"tool": "browser", "action": "open_page", "params": {"url": url}}
        self._run_automation("Open page", command, self.auto_page_status_var)

    def search_action(self) -> None:
        query = self.search_query_var.get().strip()
        if not query:
            messagebox.showwarning("Query Required", "Enter a search query first.")
            return
        self.auto_search_status_var.set("Running")
        command = {"tool": "browser", "action": "search", "params": {"query": query}}
        self._run_automation("Search web", command, self.auto_search_status_var)

    def _run_automation(self, action_name: str, command: Dict[str, Any], card_status_var: tk.StringVar) -> None:
        self.automation_status_var.set(f"{action_name} running...")
        self._append_automation_console("INFO", f"{action_name} requested")

        def task() -> str:
            dispatcher = self._get_dispatcher()
            result = dispatcher.dispatch(command)
            if self.event_bus is not None:
                self.event_bus.publish(
                    "ACTION_EXECUTED",
                    {"command": command, "result": result, "source": "gui"},
                )
            return result

        def on_success(result: str) -> None:
            self.automation_status_var.set("Completed")
            text = str(result or "")
            is_failure = (
                bool(re.search(r"(?im)^\s*error\s*:", text))
                or bool(re.search(r"(?im)^\s*denied\b", text))
                or bool(re.search(r"(?im)^\s*unknown\s*[:\-]", text))
                or bool(re.search(r"(?im)^\s*failed\s*[:\-]", text))
                or bool(re.search(r"(?im)^\s*\[\s*action error\b", text))
            )
            if is_failure:
                card_status_var.set("Failed")
                self._append_automation_console("ERROR", f"{action_name}: {result}")
                self._append_activity(f"Automation action failed: {action_name}", level="error")
            else:
                card_status_var.set("Done")
                self._append_automation_console("SUCCESS", f"{action_name}: {result}")
                self._append_activity(f"Automation action finished: {action_name}", level="success")

        def on_error(exc: Exception) -> None:
            self.automation_status_var.set("Failed")
            card_status_var.set("Failed")
            self._append_automation_console("ERROR", f"{action_name}: {exc}")
            self._append_activity(f"Automation action failed: {exc}", level="error")
            messagebox.showerror("Automation Error", str(exc))

        self._run_async(action_name, task, on_success=on_success, on_error=on_error)

    # ------------------------------------------------------------------
    # Persona actions
    # ------------------------------------------------------------------
    def load_persona(self) -> None:
        self.persona_status_var.set("Loading...")

        def task() -> Dict[str, Any]:
            manager = self._get_persona_manager()
            values: Dict[str, float] = {}
            for group_traits in self.TRAIT_GROUPS.values():
                for trait in group_traits:
                    values[trait] = float(getattr(manager.profile, trait))
            instruction = manager.get_system_instruction()
            return {"values": values, "instruction": instruction}

        def on_success(result: Dict[str, Any]) -> None:
            for trait, value in result["values"].items():
                self.trait_vars[trait].set(value)
            self._append_text(self.persona_preview, result["instruction"], reset=True)
            self.persona_status_var.set("Loaded")
            self._mark_persona_dirty(False)
            self._append_activity("Persona profile loaded.", level="success")

        def on_error(exc: Exception) -> None:
            self.persona_status_var.set("Failed")
            self._append_activity(f"Persona load failed: {exc}", level="error")
            messagebox.showerror("Persona Error", str(exc))

        self._run_async("Load persona", task, on_success=on_success, on_error=on_error)

    def save_persona(self) -> None:
        self.persona_status_var.set("Saving...")
        target = self._get_persona_values()

        def task() -> str:
            manager = self._get_persona_manager()
            for trait, target_value in target.items():
                current_value = float(getattr(manager.profile, trait))
                delta = target_value - current_value
                if abs(delta) > 1e-6:
                    manager.update_trait(trait, delta)
            return manager.get_system_instruction()

        def on_success(instruction: str) -> None:
            self._append_text(self.persona_preview, instruction, reset=True)
            self.persona_status_var.set("Saved")
            self._mark_persona_dirty(False)
            self._append_activity("Persona profile saved.", level="success")

        def on_error(exc: Exception) -> None:
            self.persona_status_var.set("Failed")
            self._append_activity(f"Persona save failed: {exc}", level="error")
            messagebox.showerror("Persona Error", str(exc))

        self._run_async("Save persona", task, on_success=on_success, on_error=on_error)

    def preview_persona_prompt(self) -> None:
        self.persona_status_var.set("Generating preview...")
        self._update_persona_preview_from_sliders()
        self.persona_status_var.set("Preview updated")

    def reset_persona_defaults(self) -> None:
        for group_traits in self.TRAIT_GROUPS.values():
            for trait in group_traits:
                self.trait_vars[trait].set(0.5)
        self._update_persona_preview_from_sliders()
        self._mark_persona_dirty(True)
        self.persona_status_var.set("Reset to default values")

    # ------------------------------------------------------------------
    # Log actions
    # ------------------------------------------------------------------
    def refresh_logs(self) -> None:
        self.log_status_var.set("Loading...")
        try:
            limit = int(self.log_limit_var.get())
        except Exception:
            messagebox.showerror("Invalid Value", "Log row count must be a number.")
            return

        def task() -> List[Dict[str, Any]]:
            session = get_sync_session()
            try:
                rows = session.query(Log).order_by(Log.created_at.desc()).limit(limit).all()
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
                return rendered
            finally:
                session.close()

        def on_success(rows: List[Dict[str, Any]]) -> None:
            self.log_tree.delete(*self.log_tree.get_children())
            self.log_metadata_by_item = {}
            for idx, row in enumerate(rows):
                level = row["level"]
                tag = "INFO"
                if level in ("WARN", "WARNING"):
                    tag = "WARNING"
                elif level == "ERROR":
                    tag = "ERROR"

                item_id = self.log_tree.insert(
                    "",
                    "end",
                    iid=f"log_{idx}",
                    values=(row["time"], level, row["message"]),
                    tags=(tag,),
                )
                self.log_metadata_by_item[item_id] = row["metadata"]
            self.log_status_var.set(f"{len(rows)} rows")
            self._append_text(self.log_detail, "", reset=True)
            self._append_activity("Log refresh complete.")

        def on_error(exc: Exception) -> None:
            self.log_status_var.set("Failed")
            self._append_activity(f"Log refresh failed: {exc}", level="error")
            messagebox.showerror("Log Query Error", str(exc))

        self._run_async("Refresh logs", task, on_success=on_success, on_error=on_error)

    def on_log_select(self, _: tk.Event) -> None:
        selection = self.log_tree.selection()
        if not selection:
            return
        item_id = selection[0]
        metadata = self.log_metadata_by_item.get(item_id)
        rendered = json.dumps(metadata, indent=2, ensure_ascii=True, default=str)
        self._append_text(self.log_detail, rendered, reset=True)

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------
    def _on_close(self) -> None:
        self._closing = True
        self._stop_status_pulse()
        self._stop_stream_cursor()
        self._stop_response_glow()
        self._stop_top_ambient_animation()
        self._stop_presence_animation()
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

        self.destroy()


def main() -> int:
    app = SecretaryControlPanel()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
