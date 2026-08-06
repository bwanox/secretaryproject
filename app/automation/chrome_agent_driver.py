"""
Real Chrome automation backed by browser-use (https://github.com/browser-use/browser-use),
a mature, actively-maintained agent framework built on Playwright.

Unlike Safari, Playwright *can* drive the real, installed Google Chrome
(via channel="chrome", not a bundled test browser), which is what makes a
library-based approach viable here in a way it never was for Safari/WebKit.

browser-use's Agent is a fully autonomous sub-agent -- it runs its own LLM
loop, its own indexed-element interaction, and its own retry/self-healing
behavior internally. It is not a set of granular primitives meant to be
driven one call at a time by an external ReAct loop, so this module exposes
one self-contained entry point (run_chrome_browser_task) that hands a whole
task to it and returns a complete result -- the same shape as the existing
skill.research_web/skill.web_search actions elsewhere in this codebase.

Uses a dedicated, separate automation Chrome profile (not the user's real,
everyday Chrome profile) -- simpler and lower-risk than attaching to a real
profile, consistent with how the existing BrowserManager (app/automation/
browser.py) already uses its own separate persistent profile directory
rather than the user's real one.
"""
from __future__ import annotations

import asyncio
import os
import threading
from concurrent.futures import TimeoutError as _FuturesTimeoutError
from typing import Optional

CHROME_PROFILE_DIR = os.path.expanduser("~/.secretary_browser_use_chrome_profile")
DEFAULT_TASK_TIMEOUT = 240.0

LLM_PROVIDER_VALUES = ("gemini", "openai", "ollama")

# Default is Gemini: verified live end-to-end (real Chrome, real navigation,
# correct extracted result, no hallucination) against Gemini's free tier via
# browser-use's native ChatGoogle client, at zero cost -- OpenAI requires a
# paid key/quota. Settable at runtime via set_chrome_llm_provider(), called
# by the settings layer (SecretaryService) on load and whenever the user
# changes the "Chrome LLM Provider" setting, so this module doesn't need to
# import any settings/DB machinery itself.
_llm_provider_lock = threading.Lock()
_llm_provider = "gemini"


def set_chrome_llm_provider(provider: str) -> None:
    global _llm_provider
    clean = str(provider or "").strip().lower()
    if clean in LLM_PROVIDER_VALUES:
        with _llm_provider_lock:
            _llm_provider = clean


def _get_llm_provider() -> str:
    with _llm_provider_lock:
        return _llm_provider


def _build_llm():
    provider = _get_llm_provider()
    if provider == "openai":
        from browser_use import ChatOpenAI

        return ChatOpenAI(
            model=os.getenv("OPENAI_MODEL", "gpt-4o") or "gpt-4o",
            api_key=os.getenv("OPENAI_API_KEY"),
        )
    if provider == "ollama":
        from browser_use import ChatOllama

        # Hardcoded to a vision-capable model rather than reading the
        # general-purpose OLLAMA_MODEL_NAME used elsewhere in the app --
        # that model is typically text-only, which would silently waste
        # every screenshot use_vision sends (see run_chrome_browser_task).
        #
        # num_ctx must be raised explicitly -- Ollama's default context
        # window (4096) is smaller than a single browser-use prompt once a
        # screenshot and DOM state are included (~7800 tokens observed live),
        # so every call fails with exceed_context_size_error before ever
        # producing a usable action.
        return ChatOllama(
            model=os.getenv("CHROME_VISION_MODEL", "qwen2.5vl:7b") or "qwen2.5vl:7b",
            ollama_options={"num_ctx": int(os.getenv("CHROME_VISION_NUM_CTX", "16384"))},
        )
    from browser_use import ChatGoogle

    return ChatGoogle(
        model=os.getenv("GEMINI_MODEL", "gemini-flash-latest") or "gemini-flash-latest",
        api_key=os.getenv("GEMINI_API_KEY"),
    )


class ChromeAgentSession:
    """
    Owns a single, persistent event loop running on a dedicated background
    thread, plus a single lazily-created browser-use Browser (BrowserSession)
    launched on that loop.

    Playwright's async objects are bound to the event loop that created
    them and can't be reused from a different loop -- calling asyncio.run()
    fresh for every task would mean either relaunching Chrome every call
    (slow, pops a new window each time) or crashing when a reused Browser
    object is handed to a new loop. Owning one long-lived loop on a
    dedicated thread lets the Chrome window and profile persist across
    many calls for the lifetime of the process, while callers still see a
    plain blocking sync function.
    """

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._browser = None  # created lazily on first task, on the loop thread

    def _submit(self, coro, timeout: float):
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result(timeout=timeout)

    async def _ensure_browser(self):
        if self._browser is None:
            from browser_use import Browser

            # keep_alive=True is required -- Browser defaults to closing
            # itself when the owning Agent.run() completes naturally, which
            # would silently kill this supposedly-persistent session after
            # the very first successful task (breaking every subsequent
            # call, including replay, which depends on reusing this same
            # browser across calls).
            self._browser = Browser(
                user_data_dir=CHROME_PROFILE_DIR,
                channel="chrome",
                headless=False,
                keep_alive=True,
            )
        return self._browser

    async def _run_task(self, task: str):
        from browser_use import Agent

        browser = await self._ensure_browser()
        llm = _build_llm()
        # Explicit rather than relying on the library default -- now that a
        # real vision-dependent provider (ollama/qwen2.5vl) exists, this
        # flag actually matters and shouldn't silently change behind us.
        agent = Agent(task=task, llm=llm, browser=browser, use_vision=True)
        history = await agent.run()
        try:
            result = history.final_result()
        except Exception:
            result = None
        return (str(result) if result else str(history)), history

    async def _replay_history(self, history_path: str) -> Optional[str]:
        from browser_use import Agent
        from browser_use.agent.views import AgentHistoryList

        browser = await self._ensure_browser()
        llm = _build_llm()
        agent = Agent(task="(replay)", llm=llm, browser=browser, use_vision=True)
        # Must use this Agent instance's own dynamically-built AgentOutput
        # (agent.AgentOutput = AgentOutput.type_with_custom_actions(...) in
        # browser-use's own __init__), not the generic imported AgentOutput
        # class -- the stored history's per-step action shape only validates
        # against the tool-specific model an Agent actually built it with.
        history = AgentHistoryList.load_from_file(history_path, output_model=agent.AgentOutput)
        # skip_failures deliberately left at its default (False): if a step's
        # element can't be re-located, this should fail cleanly so the
        # caller falls back to a full fresh run, rather than silently
        # continuing past a broken step and returning a wrong cached answer.
        results = await agent.rerun_history(history)
        for r in reversed(results):
            if getattr(r, "extracted_content", None):
                return str(r.extracted_content)
        return None

    def run_task(self, task: str, timeout: float = DEFAULT_TASK_TIMEOUT):
        return self._submit(self._run_task(task), timeout=timeout)

    def replay_task(self, history_path: str, timeout: float = DEFAULT_TASK_TIMEOUT) -> Optional[str]:
        return self._submit(self._replay_history(history_path), timeout=timeout)

    def close(self) -> None:
        async def _stop() -> None:
            if self._browser is not None:
                await self._browser.stop()

        try:
            self._submit(_stop(), timeout=15.0)
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5.0)


_lock = threading.Lock()
_session: Optional[ChromeAgentSession] = None


def _get_session() -> ChromeAgentSession:
    global _session
    with _lock:
        if _session is None:
            _session = ChromeAgentSession()
        return _session


def run_chrome_browser_task(task: str, timeout: float = DEFAULT_TASK_TIMEOUT) -> str:
    """
    Sync entrypoint for driver code: run a browser-use Agent against the
    persistent, dedicated-profile Chrome session. Never raises -- returns
    an "Error: ..." string on failure, matching the convention every other
    driver action in this codebase uses, so a browser-use failure degrades
    into the existing loop-protection machinery instead of crashing the run.
    """
    clean_task = str(task or "").strip()
    if not clean_task:
        return "Error: chrome.browser_agent requires a task describing what to do."

    from app.automation import chrome_procedure_memory

    session = _get_session()

    history_path = chrome_procedure_memory.recall(clean_task)
    if history_path is not None:
        try:
            replayed = session.replay_task(history_path, timeout=timeout)
            if replayed and replayed.strip():
                return replayed.strip()
        except Exception:
            pass  # fall through to a fresh run below

    try:
        result, history = session.run_task(clean_task, timeout=timeout)
        try:
            if history.is_successful():
                chrome_procedure_memory.store(clean_task, history)
        except Exception:
            pass  # storing a procedure should never fail the actual task
        return result.strip() if result and result.strip() else "(no result returned)"
    except _FuturesTimeoutError:
        return f"Error: chrome browser-use task timed out after {timeout:.0f}s."
    except Exception as exc:
        return f"Error: chrome browser-use task failed: {exc}"


def shutdown_chrome_agent_session() -> None:
    """Call on app shutdown to cleanly close the persistent Chrome session."""
    global _session
    with _lock:
        if _session is not None:
            _session.close()
            _session = None
