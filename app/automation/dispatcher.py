from typing import Any, Dict, List, Optional, Tuple
import os
import pathlib
import json
import platform
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

try:
    from app.automation.browser import BrowserManager
    BROWSER_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:  # pragma: no cover - runtime environment dependent
    BrowserManager = None
    BROWSER_IMPORT_ERROR = exc

from app.automation.desktop import DesktopController
from app.automation.governor import SafetyGovernor
from app.automation.registry import evaluate, get_threshold
from app.automation.telemetry import record
import time

try:
    from app.automation.wait_conditions import (
        wait_for_text,
        wait_for_any_text,
        wait_for_app,
        wait_for_change,
        wait_for_element,
        wait_for_regex,
        assert_text_visible,
        assert_app_active,
        assert_text_not_visible,
        check_screen,
    )
    WAIT_CONDITIONS_AVAILABLE = True
except Exception:
    WAIT_CONDITIONS_AVAILABLE = False
try:
    from app.database import log_event
    DB_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:  # pragma: no cover - runtime environment dependent
    log_event = None
    DB_IMPORT_ERROR = exc

try:
    from app.automation.smart_fallback import (
        SmartFallbackEngine,
        ActionContext,
        get_fallback_engine,
    )
    SMART_FALLBACK_AVAILABLE = True
except Exception:
    SMART_FALLBACK_AVAILABLE = False
    SmartFallbackEngine = None
    ActionContext = None
    get_fallback_engine = None

# Environment flag to enable/disable smart fallback
SMART_FALLBACK_ENABLED = os.getenv("SMART_FALLBACK_ENABLED", "true").lower() in ("true", "1", "yes", "on")


class ActionDispatcher:
    def __init__(self):
        self.browser = None
        self.desktop = DesktopController()
        self.governor = SafetyGovernor()
        self._llm_generator = None
        self._skill_cache: Dict[str, Tuple[float, Any]] = {}
        self._fallback_engine: Optional[Any] = None
        self._init_fallback_engine()

    def _init_fallback_engine(self) -> None:
        """Initialize the smart fallback engine if available."""
        if SMART_FALLBACK_AVAILABLE and SMART_FALLBACK_ENABLED:
            try:
                self._fallback_engine = get_fallback_engine()
                self._fallback_engine.set_desktop_controller(self.desktop)
            except Exception:
                self._fallback_engine = None

    def set_llm_generator(self, generator) -> None:
        """Set LLM generator for smart fallback reasoning."""
        self._llm_generator = generator
        if self._fallback_engine:
            self._fallback_engine.set_llm_generator(generator)

    @staticmethod
    def _normalize_report_format(raw_format: str, output_path: str = "") -> str:
        suffix = pathlib.Path(str(output_path or "")).suffix.lower()
        if suffix in (".md", ".markdown"):
            return "md"
        if suffix == ".txt":
            return "txt"
        if suffix in (".rtf", ".doc", ".docx", ".pdf"):
            return "rtf"
        fmt = str(raw_format or "").strip().lower()
        if fmt in ("md", "markdown"):
            return "md"
        if fmt in ("txt", "text", "plain", "plain_text"):
            return "txt"
        if fmt in ("rtf", "doc", "docx", "word", "document", "pdf"):
            return "rtf"
        return "rtf"

    @staticmethod
    def _report_extension(format_name: str) -> str:
        if format_name == "md":
            return ".md"
        if format_name == "txt":
            return ".txt"
        return ".rtf"

    @staticmethod
    def _rtf_escape(text: str) -> str:
        escaped = str(text or "")
        escaped = escaped.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")
        escaped = escaped.replace("\t", "    ")
        return escaped

    @classmethod
    def _markdown_to_plain_text(cls, markdown_text: str) -> str:
        lines: List[str] = []
        for raw_line in str(markdown_text or "").splitlines():
            line = raw_line.rstrip()
            stripped = line.strip()
            if not stripped:
                lines.append("")
                continue
            if re.match(r"^\s*#{1,6}\s+", stripped):
                stripped = re.sub(r"^\s*#{1,6}\s+", "", stripped)
            elif re.match(r"^\s*[-*+]\s+", stripped):
                stripped = re.sub(r"^\s*[-*+]\s+", "• ", stripped)
            elif re.match(r"^\s*\d+\.\s+", stripped):
                stripped = re.sub(r"^\s*(\d+)\.\s+", r"\1. ", stripped)
            stripped = re.sub(r"\*\*(.+?)\*\*", r"\1", stripped)
            stripped = re.sub(r"__(.+?)__", r"\1", stripped)
            stripped = re.sub(r"`(.+?)`", r"\1", stripped)
            stripped = re.sub(r"\[(.+?)\]\((.+?)\)", r"\1 (\2)", stripped)
            lines.append(stripped)
        return "\n".join(lines).strip()

    @classmethod
    def _markdown_to_rtf(cls, markdown_text: str) -> str:
        body: List[str] = [r"{\rtf1\ansi\deff0", r"{\fonttbl{\f0 Arial;}}", r"\viewkind4\uc1", r"\f0\fs24"]
        for raw_line in str(markdown_text or "").splitlines():
            stripped = raw_line.strip()
            if not stripped:
                body.append(r"\par")
                continue
            heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
            bullet = re.match(r"^[-*+]\s+(.*)$", stripped)
            numbered = re.match(r"^(\d+)\.\s+(.*)$", stripped)
            if heading:
                level = len(heading.group(1))
                text = cls._markdown_to_plain_text(heading.group(2))
                size = {1: 36, 2: 32, 3: 28, 4: 26, 5: 24, 6: 24}.get(level, 24)
                body.append(rf"\pard\sa180\b\fs{size} {cls._rtf_escape(text)}\b0\fs24\par")
                continue
            if bullet:
                text = cls._markdown_to_plain_text(bullet.group(1))
                body.append(rf"\pard\li720\fi-360\tx720 \bullet\tab {cls._rtf_escape(text)}\par")
                continue
            if numbered:
                text = cls._markdown_to_plain_text(numbered.group(2))
                num = cls._rtf_escape(numbered.group(1))
                body.append(rf"\pard\li720\fi-360\tx720 {num}.\tab {cls._rtf_escape(text)}\par")
                continue
            text = cls._markdown_to_plain_text(stripped)
            body.append(rf"\pard\sa120 {cls._rtf_escape(text)}\par")
        body.append("}")
        return "\n".join(body)

    @classmethod
    def _render_report_document(cls, markdown_text: str, format_name: str) -> str:
        fmt = cls._normalize_report_format(format_name)
        if fmt == "md":
            return str(markdown_text or "").strip()
        if fmt == "txt":
            return cls._markdown_to_plain_text(markdown_text)
        return cls._markdown_to_rtf(markdown_text)

    @staticmethod
    def _split_search_results(results: Any) -> Tuple[List[str], List[str]]:
        urls: List[str] = []
        errors: List[str] = []
        seen = set()
        for item in list(results or []):
            text = str(item or "").strip()
            if not text:
                continue
            if text.lower().startswith("error"):
                if text not in errors:
                    errors.append(text)
                continue
            if not text.startswith(("http://", "https://")) or text in seen:
                continue
            seen.add(text)
            urls.append(text)
        return urls, errors

    @staticmethod
    def _extract_scraped_source_text(raw_scrape: Any) -> str:
        raw_text = str(raw_scrape or "").strip()
        if not raw_text or raw_text.lower().startswith("error"):
            return ""
        try:
            payload = json.loads(raw_text)
        except Exception:
            return raw_text
        if not isinstance(payload, dict):
            return raw_text
        items = payload.get("items")
        if not isinstance(items, list):
            return raw_text
        parts: List[str] = []
        for item in items[:3]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            lead = str(item.get("lead") or "").strip()
            body = str(item.get("body") or item.get("text") or "").strip()
            if title:
                parts.append(f"Title: {title}")
            if lead and lead != body:
                parts.append(lead)
            if body:
                parts.append(body)
        return "\n\n".join(part for part in parts if part).strip() or raw_text

    @staticmethod
    def _is_usable_source_text(text: str) -> bool:
        clean = str(text or "").strip()
        if not clean:
            return False
        lower = clean.lower()
        blocked_markers = (
            "error opening page:",
            "error scraping:",
            "this site can’t be reached",
            "this site can't be reached",
            "access denied",
            "enable javascript",
            "please enable javascript",
            "security check",
            "captcha",
            "privacy error",
            "verify you are human",
            "unusual traffic",
            "detected unusual traffic",
            "press and hold",
            "checking if the site connection is secure",
        )
        if any(marker in lower for marker in blocked_markers):
            return False
        compact = re.sub(r"\s+", " ", clean)
        return len(compact) >= 140

    @staticmethod
    def _looks_like_live_research_failure(text: str) -> bool:
        lower = str(text or "").strip().lower()
        if not lower:
            return True
        failure_markers = (
            "source_fetch_failed",
            "no live web sources",
            "no live web source",
            "no live sources were accessible",
            "unable to provide the requested",
            "unable to access",
            "no source content could be collected",
            "due to the error encountered while attempting to retrieve",
            "as an alternative",
            "based on general knowledge",
            "hypothetical concise",
        )
        return any(marker in lower for marker in failure_markers)

    @staticmethod
    def _ensure_markdown_sources(markdown_text: str, source_urls: List[str]) -> str:
        body = str(markdown_text or "").strip()
        urls = [str(url or "").strip() for url in list(source_urls or []) if str(url or "").strip()]
        if not body or not urls or any(url in body for url in urls):
            return body
        sources_block = "\n".join(f"- {url}" for url in urls)
        heading_match = re.search(r"(?im)^#{1,6}\s+sources\s*:?\s*$", body)
        if not heading_match:
            return f"{body}\n\n## Sources\n{sources_block}".strip()
        start = heading_match.start()
        after_heading = heading_match.end()
        next_heading = re.search(r"(?im)^#{1,6}\s+\S", body[after_heading:])
        prefix = body[:start].rstrip()
        if next_heading:
            suffix_start = after_heading + next_heading.start()
            suffix = body[suffix_start:].lstrip("\n")
            parts = [prefix, "## Sources", sources_block, suffix]
            return "\n\n".join(part for part in parts if part)
        parts = [prefix, "## Sources", sources_block]
        return "\n\n".join(part for part in parts if part)

    @staticmethod
    def _is_freshness_query(query: str) -> bool:
        lower = str(query or "").strip().lower()
        freshness_terms = (
            "latest",
            "current",
            "recent",
            "today",
            "this week",
            "breaking",
            "news",
            "update",
            "2026",
            "2025",
        )
        return any(term in lower for term in freshness_terms)

    @staticmethod
    def _http_fetch_text(
        url: str,
        *,
        method: str = "GET",
        headers: Optional[Dict[str, str]] = None,
        body: Optional[bytes] = None,
        timeout: int = 15,
    ) -> str:
        req = urllib.request.Request(
            url,
            data=body,
            headers=headers or {"User-Agent": "SecretaryAgent/1.0 (+local research helper)"},
            method=method,
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", "ignore")

    def _search_with_google_news_rss(self, query: str, max_results: int = 5) -> Optional[Dict[str, Any]]:
        try:
            rss_url = (
                "https://news.google.com/rss/search?"
                f"q={urllib.parse.quote_plus(str(query or '').strip())}&hl=en-US&gl=US&ceid=US:en"
            )
            raw_xml = self._http_fetch_text(rss_url, timeout=15)
            root = ET.fromstring(raw_xml)
            items = root.findall(".//item")
            urls: List[str] = []
            source_blocks: List[str] = []
            for item in items[: max(1, int(max_results or 5))]:
                title = str(item.findtext("title") or "").strip()
                link = str(item.findtext("link") or "").strip()
                pub_date = str(item.findtext("pubDate") or "").strip()
                description = str(item.findtext("description") or "").strip()
                source_name = ""
                source_node = item.find("{*}source")
                if source_node is not None:
                    source_name = str(source_node.text or "").strip()
                if not link:
                    continue
                urls.append(link)
                parts = [f"URL: {link}"]
                if title:
                    parts.append(f"Title: {title}")
                if source_name:
                    parts.append(f"Source: {source_name}")
                if pub_date:
                    parts.append(f"Published: {pub_date}")
                if description:
                    parts.append(f"Summary: {re.sub(r'<[^>]+>', ' ', description).strip()}")
                source_blocks.append("\n".join(part for part in parts if part))
            if not urls:
                return None
            return {
                "provider": "google_news_rss",
                "urls": urls,
                "errors": [],
                "source_blocks": source_blocks,
            }
        except Exception as exc:
            return {"provider": "google_news_rss", "urls": [], "errors": [f"Google News RSS failed: {exc}"], "source_blocks": []}

    def _search_with_tavily(self, query: str, max_results: int = 5) -> Optional[Dict[str, Any]]:
        api_key = str(os.getenv("TAVILY_API_KEY", "") or "").strip()
        if not api_key:
            return None
        payload = {
            "api_key": api_key,
            "query": str(query or "").strip(),
            "max_results": max(1, int(max_results or 5)),
            "include_answer": False,
            "include_raw_content": False,
        }
        try:
            raw = self._http_fetch_text(
                "https://api.tavily.com/search",
                method="POST",
                headers={"Content-Type": "application/json", "User-Agent": "SecretaryAgent/1.0 (+local research helper)"},
                body=json.dumps(payload).encode("utf-8"),
                timeout=20,
            )
            data = json.loads(raw)
            urls: List[str] = []
            source_blocks: List[str] = []
            for item in list(data.get("results") or [])[: max(1, int(max_results or 5))]:
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or "").strip()
                title = str(item.get("title") or "").strip()
                content = str(item.get("content") or "").strip()
                if not url:
                    continue
                urls.append(url)
                parts = [f"URL: {url}"]
                if title:
                    parts.append(f"Title: {title}")
                if content:
                    parts.append(f"Summary: {content}")
                source_blocks.append("\n".join(part for part in parts if part))
            if not urls:
                return {"provider": "tavily", "urls": [], "errors": ["Tavily returned no results"], "source_blocks": []}
            return {"provider": "tavily", "urls": urls, "errors": [], "source_blocks": source_blocks}
        except Exception as exc:
            return {"provider": "tavily", "urls": [], "errors": [f"Tavily search failed: {exc}"], "source_blocks": []}

    def _search_with_serpapi(self, query: str, max_results: int = 5) -> Optional[Dict[str, Any]]:
        api_key = str(os.getenv("SERPAPI_API_KEY", "") or "").strip()
        if not api_key:
            return None
        params = {
            "engine": "google",
            "q": str(query or "").strip(),
            "api_key": api_key,
            "num": max(1, int(max_results or 5)),
            "hl": "en",
            "gl": "us",
        }
        try:
            raw = self._http_fetch_text(
                f"https://serpapi.com/search.json?{urllib.parse.urlencode(params)}",
                timeout=20,
            )
            data = json.loads(raw)
            urls: List[str] = []
            source_blocks: List[str] = []
            for item in list(data.get("organic_results") or [])[: max(1, int(max_results or 5))]:
                if not isinstance(item, dict):
                    continue
                url = str(item.get("link") or "").strip()
                title = str(item.get("title") or "").strip()
                snippet = str(item.get("snippet") or "").strip()
                if not url:
                    continue
                urls.append(url)
                parts = [f"URL: {url}"]
                if title:
                    parts.append(f"Title: {title}")
                if snippet:
                    parts.append(f"Summary: {snippet}")
                source_blocks.append("\n".join(part for part in parts if part))
            if not urls:
                return {"provider": "serpapi", "urls": [], "errors": ["SerpAPI returned no results"], "source_blocks": []}
            return {"provider": "serpapi", "urls": urls, "errors": [], "source_blocks": source_blocks}
        except Exception as exc:
            return {"provider": "serpapi", "urls": [], "errors": [f"SerpAPI search failed: {exc}"], "source_blocks": []}

    def _search_live_web(self, query: str, max_results: int = 5, prefer_fresh: bool = False) -> Dict[str, Any]:
        clean_query = str(query or "").strip()
        limit = max(1, min(5, int(max_results or 5)))
        providers: List[Dict[str, Any]] = []
        errors: List[str] = []

        for provider in (
            self._search_with_tavily(clean_query, limit),
            self._search_with_serpapi(clean_query, limit),
            self._search_with_google_news_rss(clean_query, limit) if prefer_fresh or self._is_freshness_query(clean_query) else None,
        ):
            if not provider:
                continue
            urls, provider_errors = self._split_search_results(provider.get("urls") or [])
            source_blocks = [str(block or "").strip() for block in list(provider.get("source_blocks") or []) if str(block or "").strip()]
            if urls:
                return {
                    "provider": str(provider.get("provider") or "api"),
                    "urls": urls[:limit],
                    "errors": list(provider.get("errors") or []),
                    "source_blocks": source_blocks[:limit],
                }
            errors.extend(list(provider.get("errors") or []))
            errors.extend(provider_errors)

        br = None
        try:
            br = self.browser
            if br is None and BrowserManager is not None:
                br = BrowserManager()
                self.browser = br
        except Exception as exc:
            errors.append(f"Browser search unavailable: {exc}")
            br = None
        if br is None:
            return {"provider": "none", "urls": [], "errors": errors or ["No search provider available"], "source_blocks": []}
        search_results = br.google_search(clean_query) or []
        urls, browser_errors = self._split_search_results(search_results)
        errors.extend(browser_errors)
        return {
            "provider": "browser",
            "urls": urls[:limit],
            "errors": errors,
            "source_blocks": [],
        }

    def dispatch(self, command: Dict[str, Any]) -> str:
        tool = command.get("tool")
        action = command.get("action")
        params = command.get("params")
        if params is None:
            params = command.get("arguments", {})

        # normalize legacy namespaced actions like "desktop.open_file"
        try:
            if isinstance(action, str) and "." in action:
                prefix, rest = action.split(".", 1)
                if prefix in ("desktop", "browser", "skill") and rest:
                    action = rest
                    command["action"] = action
            # normalize when tool is namespaced like "browser.open_page"
            if isinstance(tool, str) and "." in tool:
                tprefix, trest = tool.split(".", 1)
                if tprefix in ("desktop", "browser", "skill") and trest:
                    tool = tprefix
                    command["tool"] = tool
                    if not action or not isinstance(action, str) or not action.strip():
                        action = trest
                        command["action"] = action
        except Exception:
            pass
        # alias mapping for convenience (LLM quirks)
        try:
            alias = str(action or "").strip().lower()
            if alias in ("create_documentation", "create_doc", "write_documentation"):
                tool = "skill"
                command["tool"] = "skill"
                action = "write_report"
                command["action"] = "write_report"
                # map params to expected skill inputs
                p = params or {}
                if "summary" not in p:
                    text = p.get("text") or p.get("content") or p.get("body") or p.get("notes") or p.get("goal") or ""
                    p["summary"] = text
                if "title" not in p:
                    p["title"] = p.get("title") or "Documentation"
                params = p
                command["params"] = params
            if alias in ("create_content", "compose_content", "write_content", "generate_content", "create_essay", "write_essay"):
                tool = "skill"
                command["tool"] = "skill"
                action = "write_report"
                command["action"] = "write_report"
                p = params or {}
                text = p.get("summary") or p.get("text") or p.get("content") or p.get("body") or p.get("notes") or p.get("goal") or ""
                p["summary"] = text
                p["title"] = p.get("title") or ("Essay" if "essay" in alias else "Content")
                params = p
                command["params"] = params
            if alias in ("gather_user_instructions", "capture_user_instructions", "collect_user_instructions"):
                tool = "skill"
                command["tool"] = "skill"
                action = "write_report"
                command["action"] = "write_report"
                p = params or {}
                text = p.get("summary") or p.get("text") or p.get("content") or p.get("body") or p.get("notes") or p.get("goal") or ""
                p["summary"] = text
                p["title"] = p.get("title") or "User Instructions"
                params = p
                command["params"] = params
            # desktop action alias
            if alias == "launch":
                tool = "desktop"
                action = "open_application"
                command["tool"] = tool
                command["action"] = action
                params = params or {}
                command["params"] = params
        except Exception:
            pass
        if tool == "open_app" and not action:
            action = "open_application"

        # infer tool from action if missing
        try:
            if not tool or not str(tool).strip():
                a = str(action or "").strip().lower()
                browser_actions = {
                    "open_page", "extract_content", "scrape", "click_selector", "click_text",
                    "fill_field", "press_key", "set_file_input", "search"
                }
                desktop_actions = {
                    "type_text", "click_at", "press_hotkey", "open_application", "close_application",
                    "focus_application", "take_screenshot", "open_file", "set_volume", "create_directory",
                    "stop_music", "play_music", "take_picture", "move_to_color_target", "move_to_corner_color",
                    "move_to_text_target", "move_to_icon_target", "move_to_shape_hint", "move_mouse", "drag_mouse",
                    "right_click", "double_click", "scroll", "copy", "paste", "cut", "select_all",
                    "wait_for_text", "wait_for_app", "wait_for_change", "wait_for_element",
                    "assert_text_visible", "assert_app_active", "check_screen"
                }
                skill_actions = {"web_search", "summarize", "research_ai_news", "research_web", "write_report"}
                if a in browser_actions:
                    tool = "browser"
                elif a in desktop_actions:
                    tool = "desktop"
                elif a in skill_actions:
                    tool = "skill"
                if tool:
                    command["tool"] = tool
        except Exception:
            pass

        # sanitize string params to avoid accidental policy hits and malformed inputs
        try:
            clean_params = {}
            for k, v in (params or {}).items():
                if isinstance(v, str):
                    clean_params[k] = v.strip().strip("`")
                else:
                    clean_params[k] = v
            params = clean_params
        except Exception:
            pass

        # hazard checks: enforce allowlist/blocklist and strict approval for destructive operations
        severity, reason = self._hazard_check(tool, action, params)
        if severity == "severe":
            desc = f"{self._describe_action(tool, action, params)} [hazard: {reason}]"
            if not self.governor.ask_permission_strict(desc):
                self._log(tool, action, params, "DeniedByPolicy")
                return f"Denied by policy: {reason}"
        elif severity == "moderate":
            desc = f"{self._describe_action(tool, action, params)} [confirm: {reason}]"
            if not self.governor.ask_permission(desc):
                self._log(tool, action, params, "Denied")
                return "Denied by user."

        meta = evaluate(str(tool or ""), str(action or ""), params)
        threshold = get_threshold()
        description = self._describe_action(tool, action, params)
        # Policy gate only when risk is above configured threshold.
        # Equality should pass so baseline actions at threshold (e.g. type_text=0.6)
        # are still user-approvable instead of hard-denied.
        if meta.get("risk", 0.0) > threshold and meta.get("sensitive_hits"):
            self._log(tool, action, params, "DeniedByPolicy")
            return "Denied by policy."
        if not self.governor.ask_permission(description):
            self._log(tool, action, params, "Denied")
            return "Denied by user."
        try:
            started = time.monotonic()
            if tool == "browser":
                result = self._handle_browser(action, params)
            elif tool in ("desktop", "open_app"):
                result = self._handle_desktop(action, params)
            elif tool == "n8n":
                result = self._handle_n8n(action, params)
            elif tool == "skill":
                result = self._handle_skill(action, params)
            else:
                result = f"Unknown tool: {tool}"
            ok = "Error" not in str(result) and "Denied" not in str(result)
            latency_ms = (time.monotonic() - started) * 1000.0
            record(str(tool or ""), str(action or ""), ok, latency_ms)
            self._log(tool, action, params, "Success" if ok else "Failed")
            return result
        except Exception as e:
            self._log(tool, action, params, f"Failed: {e}")
            return f"Action failed: {e}"

    def _hazard_check(self, tool: Optional[str], action: Optional[str], params: Dict[str, Any]) -> "tuple[str, str]":
        """
        Returns (severity, reason)
        severity: 'none' | 'moderate' | 'severe'
        """
        t = (tool or "").strip()
        a = (action or "").strip()
        # path constraints
        def path_allowed(p: Optional[str]) -> bool:
            if not p:
                return False
            try:
                home = pathlib.Path(os.path.expanduser("~")).resolve()
                path = pathlib.Path(p).expanduser().resolve()
                # block system roots
                blocked_prefixes = [pathlib.Path("/System"), pathlib.Path("/Library"), pathlib.Path("/usr"),
                                    pathlib.Path("/etc"), pathlib.Path("/var"), pathlib.Path("/bin"),
                                    pathlib.Path("/sbin"), pathlib.Path("/opt")]
                if any(str(path).startswith(str(b)) for b in blocked_prefixes):
                    return False
                # allow only under home
                return str(path).startswith(str(home))
            except Exception:
                return False

        # dangerous text keywords
        def text_hazard(text: str) -> bool:
            lowered = (text or "").lower()
            keywords = [
                "rm -rf", "sudo", "killall", "shutdown", "reboot", "diskutil", "mkfs", "chmod -R /", "chown -R /",
                "defaults write com.apple.finder", "csrutil", "launchctl remove", "launchctl unload"
            ]
            return any(k in lowered for k in keywords)

        if t in ("desktop", "open_app"):
            if a == "open_application":
                return "moderate", "open application"
            if a == "open_file":
                if not path_allowed(str(params.get("path", "")).strip()):
                    return "severe", "file path outside allowed home directories"
            if a == "type_text":
                if text_hazard(str(params.get("text", "")).strip()):
                    return "severe", "dangerous command text detected"
            if a == "close_application":
                app = str(params.get("application", "")).strip()
                return "moderate", f"closing application '{app}'"
            if a == "focus_application":
                return "none", ""
        # browser generally safe
        return "none", ""

    def _handle_browser(self, action, params):
        if self.browser is None:
            if BrowserManager is None:
                error = BROWSER_IMPORT_ERROR or "playwright dependency unavailable"
                return f"Error initializing browser automation: {error}"
            self.browser = BrowserManager()

        if action == "open_page":
            return self.browser.open_page(params.get("url"))
        elif action == "extract_content":
            return self.browser.extract_content(params.get("selector", "body"))
        elif action == "scrape":
            return self.browser.scrape(
                url=params.get("url"),
                fields=params.get("fields") or params.get("selectors"),
                item_selector=params.get("item_selector"),
                max_items=int(params.get("max_items", 50) or 50),
                follow_links_selector=params.get("follow_links_selector"),
                max_pages=int(params.get("max_pages", 1) or 1),
            )
        elif action == "click_selector":
            return self.browser.click_selector(params.get("selector"))
        elif action == "click_text":
            return self.browser.click_text(params.get("text"))
        elif action == "fill_field":
            return self.browser.fill_field(params.get("field"), params.get("value"))
        elif action == "press_key":
            return self.browser.press_key(params.get("key"))
        elif action == "set_file_input":
            return self.browser.set_file_input(
                params.get("path"),
                field=params.get("field"),
                selector=params.get("selector"),
            )
        elif action == "search":
            return self.browser.google_search(params.get("query"))
        else:
            return f"Unknown browser action: {action}"

    def _handle_n8n(self, action: str, params: Dict[str, Any]) -> str:
        a = str(action or "").strip()
        if a != "run_workflow":
            return f"Unknown n8n action: {a}"
        workflow = str((params or {}).get("workflow", "")).strip()
        if not workflow:
            return "Error: workflow is required"
        url = str((params or {}).get("url", "")).strip()
        if not url:
            base = os.getenv("N8N_WEBHOOK_BASE_URL", "").strip() or os.getenv("N8N_BASE_URL", "").strip() or "http://localhost:5678"
            url = f"{base.rstrip('/')}/webhook/{workflow}"
        payload = (params or {}).get("input", None)
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            return "Error: input must be an object"
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        token = os.getenv("N8N_API_KEY", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8", "ignore")
            return raw.strip() or "n8n workflow executed"
        except urllib.error.HTTPError as exc:
            # If production webhook fails (e.g., not activated), try test webhook endpoint
            code = getattr(exc, "code", None)
            try:
                # Attempt fallback to /webhook-test
                if url.endswith(f"/webhook/{workflow}"):
                    test_url = url.replace("/webhook/", "/webhook-test/")
                    req2 = urllib.request.Request(test_url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
                    with urllib.request.urlopen(req2, timeout=30) as resp2:
                        raw2 = resp2.read().decode("utf-8", "ignore")
                    return raw2.strip() or "n8n test webhook executed"
            except Exception as exc2:
                try:
                    body2 = getattr(exc2, "read", lambda: b"")()
                    body2 = body2.decode("utf-8", "ignore") if isinstance(body2, (bytes, bytearray)) else str(body2 or "")
                except Exception:
                    body2 = ""
                return f"Error: n8n test webhook failed: {body2 or exc2}".strip()
            try:
                body = exc.read().decode("utf-8", "ignore")
            except Exception:
                body = ""
            return f"Error: n8n HTTP {code or ''} {body}".strip()
        except Exception as exc:
            return f"Error: n8n request failed: {exc}"

    def _handle_skill(self, action: str, params: Dict[str, Any]) -> str:
        a = str(action or "").strip().lower()
        if not a:
            return "Error: skill action required"
        # Ensure browser is available for web-oriented skills
        def ensure_browser() -> Optional[Any]:
            if self.browser is None:
                if BrowserManager is None:
                    return None
                self.browser = BrowserManager()
            return self.browser
        if a == "web_search":
            query = str((params or {}).get("query", "")).strip()
            if not query:
                return "Error: query is required"
            key = f"web_search:{query.lower()}"
            cached = self._skill_cache.get(key)
            if cached and (time.time() - float(cached[0])) < 900:
                try:
                    import json as _json
                    return _json.dumps({"query": query, "results": cached[1]}, ensure_ascii=False)
                except Exception:
                    return "; ".join([str(u) for u in (cached[1] or [])])
            search_data = self._search_live_web(query, max_results=5, prefer_fresh=self._is_freshness_query(query))
            urls = list(search_data.get("urls") or [])
            errors = list(search_data.get("errors") or [])
            payload: Dict[str, Any] = {
                "query": query,
                "results": urls,
                "provider": str(search_data.get("provider") or ""),
            }
            if errors:
                payload["errors"] = errors
            self._skill_cache[key] = (time.time(), list(urls or []))
            try:
                import json as _json
                return _json.dumps(payload, ensure_ascii=False)
            except Exception:
                return "; ".join([str(u) for u in urls])
        if a == "summarize":
            text = str((params or {}).get("text", "") or (params or {}).get("content", "") or (params or {}).get("body", "") or (params or {}).get("notes", "")).strip()
            if not text:
                return "Error: text is required"
            if not self._llm_generator:
                return "Error: no LLM available for summarize"
            prompt = f"Summarize the following content in 5-7 bullets with sources preserved if present:\n\n{text}"
            try:
                return str(self._llm_generator(prompt, None) or "").strip()
            except Exception as exc:
                return f"Error: summarize failed: {exc}"
        if a == "research_ai_news":
            query = str((params or {}).get("query", "")).strip() or "latest AI news"
            key = f"research_ai_news:{query.lower()}"
            cached = self._skill_cache.get(key)
            if cached and (time.time() - float(cached[0])) < 1800:
                if not self._llm_generator:
                    return str(cached[1] or "")
                prompt = (
                    "You are a news analyst. Given multiple scraped article bodies (possibly noisy), "
                    "produce a concise summary of the top AI news items in the last 24-48 hours. "
                    "Return 6-10 bullets with headlines, a one-sentence description, and source site names if detectable. "
                    "Focus on concrete announcements, releases, policy/regulation, notable research results."
                    "\n\nArticles:\n" + str(cached[1] or "")
                )
                try:
                    return str(self._llm_generator(prompt, None) or "").strip()
                except Exception as exc:
                    return f"Error: research_ai_news summary failed: {exc}"
            search_data = self._search_live_web(query, max_results=3, prefer_fresh=True)
            urls = list(search_data.get("urls") or [])
            search_errors = list(search_data.get("errors") or [])
            if not urls:
                detail = search_errors[0] if search_errors else f"no live search results found for '{query}'"
                return f"Error: live AI news search failed: {detail}"
            articles: list[str] = [str(block or "").strip() for block in list(search_data.get("source_blocks") or []) if str(block or "").strip()]
            if not articles:
                br = ensure_browser()
                if br is None:
                    return "Error: browser not available"
                for u in urls[:3]:
                    try:
                        time.sleep(0.6)
                        content = br.scrape(url=u, fields={"title": "h1", "lead": "p"}, item_selector=None, max_items=5)
                        articles.append(str(content or ""))
                    except Exception:
                        try:
                            txt = br.extract_content("body")
                            articles.append(str(txt or ""))
                        except Exception:
                            continue
            joined = "\n\n---\n\n".join(articles)[:6000]
            self._skill_cache[key] = (time.time(), joined)
            if not self._llm_generator:
                return joined or "No articles found."
            prompt = (
                "You are a news analyst. Given multiple scraped article bodies (possibly noisy), "
                "produce a concise summary of the top AI news items in the last 24-48 hours. "
                "Return 6-10 bullets with headlines, a one-sentence description, and source site names if detectable. "
                "Focus on concrete announcements, releases, policy/regulation, notable research results."
                "\n\nArticles:\n" + joined
            )
            try:
                return str(self._llm_generator(prompt, None) or "").strip()
            except Exception as exc:
                return f"Error: research_ai_news summary failed: {exc}"
        if a == "research_web":
            query = str(
                (params or {}).get("query", "") or
                (params or {}).get("topic", "") or
                (params or {}).get("goal", "")
            ).strip()
            if not query:
                return "Error: query is required"
            try:
                max_results = int((params or {}).get("max_results", 3) or 3)
            except Exception:
                max_results = 3
            max_results = max(1, min(5, max_results))
            key = f"research_web:{query.lower()}:{max_results}"
            cached = self._skill_cache.get(key)
            if cached and (time.time() - float(cached[0])) < 1800:
                return str(cached[1] or "")
            search_data = self._search_live_web(
                query,
                max_results=max_results,
                prefer_fresh=bool((params or {}).get("prefer_fresh")) or self._is_freshness_query(query),
            )
            urls = list(search_data.get("urls") or [])
            search_errors = list(search_data.get("errors") or [])
            if not urls:
                detail = search_errors[0] if search_errors else f"no live search results found for '{query}'"
                return f"Error: live web search failed: {detail}"
            initial_blocks = [str(block or "").strip() for block in list(search_data.get("source_blocks") or []) if str(block or "").strip()]
            blocks_by_url: dict[str, str] = {}
            for idx, url in enumerate(urls[:max_results]):
                if idx < len(initial_blocks):
                    blocks_by_url[url] = initial_blocks[idx][:3500]
            br = ensure_browser()
            if br is None and not blocks_by_url:
                return "Error: browser not available"
            if br is not None:
                for url in urls[:max_results]:
                    existing = blocks_by_url.get(url, "")
                    needs_deep = len(re.sub(r"\s+", " ", existing)) < 500
                    if not needs_deep:
                        continue
                    text = ""
                    try:
                        time.sleep(0.6)
                        scraped = br.scrape(
                            url=url,
                            fields={"title": "h1", "body": "body"},
                            item_selector=None,
                            max_items=1,
                        )
                        text = self._extract_scraped_source_text(scraped)
                    except Exception:
                        text = ""
                    if not text:
                        try:
                            br.open_page(url)
                            text = str(br.extract_content("body") or "").strip()
                        except Exception:
                            text = ""
                    if not self._is_usable_source_text(text):
                        continue
                    blocks_by_url[url] = f"URL: {url}\n{text[:3500]}"
            source_urls = [u for u in urls[:max_results] if u in blocks_by_url]
            source_blocks = [blocks_by_url[u] for u in source_urls]
            if not source_blocks:
                if search_errors:
                    return f"Error: no source content could be collected after live search: {search_errors[0]}"
                return "Error: no source content could be collected from live search results"
            corpus = "\n\n---\n\n".join(source_blocks)[:14000]
            if not self._llm_generator:
                result = (
                    f"Research query: {query}\n\n"
                    f"Collected sources:\n" + "\n".join(f"- {u}" for u in source_urls) + "\n\n"
                    + corpus
                )
                self._skill_cache[key] = (time.time(), result)
                return result
            prompt = (
                "You are a research agent. Use only the live web source material below to produce a concise factual briefing. "
                f"Today's date: {time.strftime('%Y-%m-%d')}. "
                "Return markdown with these sections:\n"
                "- Overview\n"
                "- Key Findings\n"
                "- Sources\n\n"
                "Rules:\n"
                "- Base claims only on the supplied source material.\n"
                "- Preserve concrete names, dates, and figures when present.\n"
                "- In Sources, list only the exact source URLs you were given.\n"
                "- If freshness matters, state that findings reflect the live search results collected during execution.\n\n"
                "- If the supplied source material is insufficient, return exactly SOURCE_FETCH_FAILED.\n"
                "- Do not use background knowledge, placeholders, or hypothetical fallback content.\n\n"
                f"Query: {query}\n\n"
                f"Source material:\n{corpus}"
            )
            try:
                result = str(self._llm_generator(prompt, None) or "").strip()
            except Exception as exc:
                return f"Error: research_web synthesis failed: {exc}"
            if not result:
                return "Error: research_web synthesis returned no content"
            if self._looks_like_live_research_failure(result):
                return "Error: live source synthesis failed"
            result = self._ensure_markdown_sources(result, source_urls)
            if not any(url in result for url in source_urls):
                return "Error: live source synthesis failed to preserve collected URLs"
            self._skill_cache[key] = (time.time(), result)
            return result
        if a == "write_report":
            title = str((params or {}).get("title", "")).strip() or "Automation Report"
            summary = str(
                (params or {}).get("summary", "") or
                (params or {}).get("text", "") or
                (params or {}).get("content", "") or
                (params or {}).get("body", "") or
                (params or {}).get("notes", "") or
                (params or {}).get("goal", "")
            ).strip()
            if not summary:
                return "Error: summary is required"
            if not self._llm_generator:
                md = f"# {title}\n\n{summary}"
            else:
                prompt = (
                    f"Write a brief markdown report titled '{title}'. "
                    "Include:\n- Executive Summary (120-180 words)\n- Key Findings (bulleted)\n- Sources (list)\n\n"
                    f"Content basis:\n{summary}"
                )
                try:
                    md = str(self._llm_generator(prompt, None) or "").strip()
                    if not md:
                        md = f"# {title}\n\n{summary}"
                except Exception:
                    md = f"# {title}\n\n{summary}"
            out = str((params or {}).get("output_path", "") or (params or {}).get("path", "") or "").strip()
            try:
                format_name = self._normalize_report_format(str((params or {}).get("format", "") or ""), out)
                ext = self._report_extension(format_name)
                if not out:
                    home = pathlib.Path(os.path.expanduser("~")).resolve()
                    ts = time.strftime("%Y%m%d-%H%M%S")
                    safe_name = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in title).strip("_") or "Report"
                    out_dir = home / "Documents" / "SecretaryReports"
                    out = str((out_dir / f"{safe_name}_{ts}{ext}").resolve())
                p = pathlib.Path(out).expanduser().resolve()
                if p.suffix.lower() != ext:
                    p = p.with_suffix(ext)
                home = pathlib.Path(os.path.expanduser("~")).resolve()
                allowed_roots = [home]
                try:
                    allowed_roots.append(pathlib.Path.cwd().resolve())
                except Exception:
                    pass
                try:
                    allowed_roots.append(pathlib.Path("/tmp").resolve())
                except Exception:
                    pass
                if not any(str(p).startswith(str(root)) for root in allowed_roots):
                    p = home / "Documents" / p.name
                    if p.suffix.lower() != ext:
                        p = p.with_suffix(ext)
                p.parent.mkdir(parents=True, exist_ok=True)
                rendered = self._render_report_document(md, format_name)
                with open(p, "w", encoding="utf-8") as f:
                    f.write(rendered)
                should_open = bool((params or {}).get("open", True))
                if should_open:
                    try:
                        if self.desktop is not None:
                            res = self.desktop.open_file(str(p))
                            return str(res or f"Report saved to {str(p)}")
                    except Exception:
                        pass
                return f"Report saved to {str(p)}"
            except Exception as exc:
                return f"Error: failed to save report: {exc}"
        return f"Unknown skill action: {a}"

    def get_skill_cache_stats(self) -> Dict[str, Any]:
        items = []
        try:
            for k, v in (self._skill_cache or {}).items():
                ts = float(v[0]) if isinstance(v, tuple) and len(v) >= 1 else 0.0
                age = max(0, time.time() - ts)
                items.append({"key": str(k), "age_sec": age})
        except Exception:
            items = []
        return {"count": len(items), "items": items[:50]}

    def clear_skill_cache(self) -> None:
        try:
            self._skill_cache = {}
        except Exception:
            pass
        return None

    def get_browser_state_summary(self) -> Dict[str, Any]:
        """Return a lightweight DOM + accessibility summary if the browser is active."""
        if self.browser is None:
            return {}
        summary: Dict[str, Any] = {}
        try:
            dom = self.browser.get_dom_summary()
            if dom:
                summary["dom"] = dom
        except Exception:
            pass
        try:
            ax = self.browser.get_accessibility_summary()
            if ax:
                summary["accessibility"] = ax
        except Exception:
            pass
        return summary

    def _handle_desktop(self, action, params):
        """Handle desktop action with smart fallback support."""
        # Define primary action based on action type
        primary_result = self._execute_desktop_action(action, params)
        
        # Check if primary action failed and smart fallback is available
        if self._should_use_fallback(primary_result, action):
            fallback_result = self._try_smart_fallback("desktop", action, params, primary_result)
            if fallback_result:
                return fallback_result
        
        return primary_result

    def _execute_desktop_action(self, action, params):
        """Execute the primary desktop action."""
        if action == "type_text":
            return self.desktop.type_text(params.get("text"), params.get("interval", 0.05))
        elif action == "click_at":
            return self.desktop.click_at(params.get("x"), params.get("y"))
        elif action == "press_hotkey":
            return self.desktop.press_hotkey(*params.get("keys", []))
        elif action == "open_application":
            return self.desktop.open_application(params.get("application"))
        elif action == "close_application":
            return self.desktop.close_application(params.get("application"))
        elif action == "focus_application":
            return self.desktop.focus_application(params.get("application"))
        elif action == "take_screenshot":
            return self.desktop.take_screenshot(params.get("open", True) is not False, params.get("path"))
        elif action == "open_file":
            return self.desktop.open_file(params.get("path"))
        elif action == "set_volume":
            return self.desktop.set_volume(params.get("level"), params.get("delta"))
        elif action == "create_directory":
            return self.desktop.create_directory(params.get("name"), params.get("path"))
        elif action == "stop_music":
            return self.desktop.stop_music(params.get("application"))
        elif action == "play_music":
            return self.desktop.play_music(
                application=params.get("application"),
                playlist=params.get("playlist"),
                query=params.get("query"),
            )
        elif action == "take_picture":
            return self.desktop.take_picture(
                application=params.get("application"),
                open_after=params.get("open", True) is not False,
            )
        elif action == "move_to_color_target":
            return self.desktop.move_to_color_target(params.get("color"), params.get("click", False), params.get("tolerance", 40), params.get("min_area", 300))
        elif action == "move_to_corner_color":
            return self.desktop.move_to_corner_color(params.get("color"), params.get("corner"), params.get("click", False), params.get("tolerance", 40), params.get("min_area", 200))
        elif action == "move_to_text_target":
            return self.desktop.move_to_text_target(params.get("text"), params.get("click", False), params.get("corner"), params.get("color"))
        elif action == "move_to_icon_target":
            return self.desktop.move_to_icon_target(params.get("name"), params.get("corner"), params.get("click", False))
        elif action == "move_to_shape_hint":
            return self.desktop.move_to_shape_hint(params.get("shape"), params.get("corner"), params.get("click", False))
        elif action == "move_mouse":
            return self.desktop.move_mouse(params.get("x"), params.get("y"))
        elif action == "drag_mouse":
            return self.desktop.drag_mouse(params.get("from_x"), params.get("from_y"), params.get("to_x"), params.get("to_y"))
        elif action == "right_click":
            return self.desktop.right_click(params.get("x"), params.get("y"))
        elif action == "double_click":
            return self.desktop.double_click(params.get("x"), params.get("y"))
        elif action == "scroll":
            return self.desktop.scroll(params.get("amount", 0))
        elif action == "copy":
            return self.desktop.copy()
        elif action == "paste":
            return self.desktop.paste()
        elif action == "cut":
            return self.desktop.cut()
        elif action == "select_all":
            return self.desktop.select_all()
        elif action == "create_reminder":
            return self.desktop.create_reminder(params.get("text"))
        elif action == "create_calendar_event":
            return self.desktop.create_calendar_event(params.get("text"))
        elif action == "start_timer":
            return self.desktop.start_timer(params.get("duration"))
        elif action == "get_weather":
            loc = params.get("location")
            result = self.desktop.get_weather(loc)
            rl = str(result or "").lower()
            if ("couldn't find shortcut" in rl) or ("couldn’t find shortcut" in rl) or ("shortcuts cli not found" in rl) or rl.startswith("error") or rl.startswith("not found"):
                try:
                    if hasattr(self.desktop, "get_weather_fallback"):
                        fb = self.desktop.get_weather_fallback(loc)
                        fbl = str(fb or "").lower()
                        if not (fbl.startswith("error") or "unknown" in fbl):
                            return fb
                except Exception:
                    pass
            rl2 = str(result or "").lower()
            if (not rl2) or ("error" in rl2) or ("not found" in rl2) or ("unknown" in rl2):
                via_browser = self._try_browser_weather(str(loc or ""))
                if via_browser:
                    return via_browser
            return result
        # --- Phase 3: Wait / Assert primitives ---
        elif action == "wait_for_text" and WAIT_CONDITIONS_AVAILABLE:
            result = wait_for_text(
                params.get("text", ""),
                timeout=float(params.get("timeout", 10)),
                interval=float(params.get("interval", 0.5)),
                desktop_controller=self.desktop,
            )
            return str(result)
        elif action == "wait_for_app" and WAIT_CONDITIONS_AVAILABLE:
            result = wait_for_app(
                params.get("app", "") or params.get("application", ""),
                timeout=float(params.get("timeout", 10)),
                interval=float(params.get("interval", 0.5)),
                desktop_controller=self.desktop,
            )
            return str(result)
        elif action == "wait_for_change" and WAIT_CONDITIONS_AVAILABLE:
            result = wait_for_change(
                timeout=float(params.get("timeout", 10)),
                interval=float(params.get("interval", 0.5)),
                desktop_controller=self.desktop,
            )
            return str(result)
        elif action == "wait_for_element" and WAIT_CONDITIONS_AVAILABLE:
            result = wait_for_element(
                params.get("label", ""),
                timeout=float(params.get("timeout", 10)),
                interval=float(params.get("interval", 0.5)),
                min_confidence=float(params.get("min_confidence", 0.3)),
                desktop_controller=self.desktop,
            )
            return str(result)
        elif action == "assert_text_visible" and WAIT_CONDITIONS_AVAILABLE:
            result = assert_text_visible(
                params.get("text", ""),
                desktop_controller=self.desktop,
            )
            return str(result)
        elif action == "assert_app_active" and WAIT_CONDITIONS_AVAILABLE:
            result = assert_app_active(
                params.get("app", "") or params.get("application", ""),
                desktop_controller=self.desktop,
            )
            return str(result)
        elif action == "check_screen" and WAIT_CONDITIONS_AVAILABLE:
            state = check_screen(desktop_controller=self.desktop)
            return state.to_prompt_context()
        else:
            return f"Unknown desktop action: {action}"

    def _try_browser_weather(self, location: str) -> Optional[str]:
        try:
            loc = str(location or "").strip()
            use_current = (not loc) or (loc.lower() in ("current location", "here", "my location", "current"))
            q = "weather"
            ip_disp = ""
            if use_current:
                try:
                    from urllib.request import Request, urlopen
                    req_ip = Request("https://ipapi.co/json", headers={"User-Agent": "curl/7.79.1"})
                    with urlopen(req_ip, timeout=5) as resp_ip:
                        raw_ip = resp_ip.read().decode("utf-8", "ignore")
                    j_ip = json.loads(raw_ip)
                    city = str(j_ip.get("city") or "").strip()
                    region = str(j_ip.get("region") or "").strip()
                    cc = str(j_ip.get("country_code") or "").strip()
                    disp_parts = [p for p in (city, region, cc) if p]
                    ip_disp = ", ".join(disp_parts)
                    if ip_disp:
                        q = f"weather {ip_disp}"
                except Exception:
                    # Fallback providers
                    try:
                        from urllib.request import urlopen as _urlopen
                        import json as _json
                        try:
                            raw2 = _urlopen("https://ipinfo.io/json", timeout=5).read().decode("utf-8", "ignore")
                            j2 = _json.loads(raw2)
                            city = str(j2.get("city") or "").strip()
                            region = str(j2.get("region") or "").strip()
                            cc = str(j2.get("country") or "").strip()
                            disp_parts = [p for p in (city, region, cc) if p]
                            ip_disp = ", ".join(disp_parts)
                        except Exception:
                            raw3 = _urlopen("http://ip-api.com/json", timeout=5).read().decode("utf-8", "ignore")
                            j3 = _json.loads(raw3)
                            city = str(j3.get("city") or "").strip()
                            region = str(j3.get("regionName") or "").strip()
                            cc = str(j3.get("countryCode") or "").strip()
                            disp_parts = [p for p in (city, region, cc) if p]
                            ip_disp = ", ".join(disp_parts)
                        if ip_disp:
                            q = f"weather {ip_disp}"
                        else:
                            q = "weather"
                    except Exception:
                        q = "weather"
            else:
                q = f"weather {loc}"
            from urllib.parse import quote_plus
            url = f"https://www.google.com/search?q={quote_plus(q)}&hl=en"
            # Prefer Safari UI on macOS
            if platform.system() == "Darwin":
                try:
                    self._execute_desktop_action("open_application", {"application": "Safari"})
                    self._execute_desktop_action("press_hotkey", {"keys": ["command", "l"]})
                    self._execute_desktop_action("type_text", {"text": url})
                    self._execute_desktop_action("press_hotkey", {"keys": ["enter"]})
                    try:
                        import time as _time
                        # Wait and retry JXA a few times for slow loads
                        attempts = 3
                        jxa_result_text = ""
                        for _ in range(attempts):
                            _time.sleep(1.5)
                            jxa = """
function run() {
  var app = Application('Safari');
  try {
    var win = app.windows[0];
    var tab = win.currentTab();
    var res = tab.doJavaScript(`(function() {
      const norm = (s) => (s || '').toString().trim();
      const pick = (sel) => {
        try {
          const el = document.querySelector(sel);
          return norm(el ? (el.innerText || el.textContent || el.value || '') : '');
        } catch (_) { return ''; }
      };
      const tm = pick('#wob_tm');
      const dc = pick('#wob_dc');
      const loc = pick('#wob_loc');
      const unit = pick('#wob_dts');
      return [tm, dc, loc, unit].join('||');
    })()`);
    return res || '';
  } catch (e) {
    return '';
  }
}
"""
                            r = subprocess.run(["osascript", "-l", "JavaScript", "-e", jxa], capture_output=True, text=True, timeout=6)
                            if r.returncode == 0:
                                out = (r.stdout or "").strip()
                                if out:
                                    jxa_result_text = out
                                    break
                    except Exception:
                        pass
                    if jxa_result_text:
                        try:
                            parts = jxa_result_text.split("||")
                            tm = (parts[0] if len(parts) > 0 else "").strip()
                            dc = (parts[1] if len(parts) > 1 else "").strip()
                            locn = (parts[2] if len(parts) > 2 else "").strip()
                            unit = (parts[3] if len(parts) > 3 else "").strip()
                            if tm:
                                deg = "°C" if "F" not in unit.upper() else "°F"
                                generic = {"weather", "météo", "wetter", "tiempo", "tempo", "pogoda"}
                                base_name = loc if not use_current else ip_disp
                                name = (locn if locn and (locn.strip().lower() not in generic) else (base_name or "")).strip()
                                if not name and ip_disp:
                                    name = ip_disp
                                parts_out = []
                                if name:
                                    parts_out.append(f"Weather now in {name}:")
                                else:
                                    parts_out.append("Weather now:")
                                desc_parts = []
                                if dc:
                                    desc_parts.append(dc)
                                desc_parts.append(f"{tm}{deg}")
                                parts_out.append(" ".join(desc_parts).strip())
                                text = " ".join(parts_out).strip()
                                if text:
                                    return text + " (via Safari)"
                        except Exception:
                            pass
                    # AppleScript fallback if JXA returned nothing
                    if not jxa_result_text:
                        try:
                            applescript = (
                                'tell application "Safari"\n'
                                '  tell front document\n'
                                '    set res to do JavaScript "(function() {\\n'
                                '      const norm = (s) => (s || \\"\\" ).toString().trim();\\n'
                                '      const pick = (sel) => {\\n'
                                '        try { const el = document.querySelector(sel); return norm(el ? (el.innerText || el.textContent || el.value || \\"\\" ) : \\"\\" ); } catch (e) { return \\"\\" ; }\\n'
                                '      };\\n'
                                '      const tm = pick(\\\"#wob_tm\\\");\\n'
                                '      const dc = pick(\\\"#wob_dc\\\");\\n'
                                '      const loc = pick(\\\"#wob_loc\\\");\\n'
                                '      const unit = pick(\\\"#wob_dts\\\");\\n'
                                '      return [tm, dc, loc, unit].join(\\\"||\\\");\\n'
                                '    })()"\n'
                                '    return res\n'
                                '  end tell\n'
                                'end tell'
                            )
                            r2 = subprocess.run(["osascript", "-e", applescript], capture_output=True, text=True, timeout=6)
                            if r2.returncode == 0:
                                out2 = (r2.stdout or "").strip()
                                if out2:
                                    parts = out2.split("||")
                                    tm = (parts[0] if len(parts) > 0 else "").strip()
                                    dc = (parts[1] if len(parts) > 1 else "").strip()
                                    locn = (parts[2] if len(parts) > 2 else "").strip()
                                    unit = (parts[3] if len(parts) > 3 else "").strip()
                                    if tm:
                                        deg = "°C" if "F" not in unit.upper() else "°F"
                                        generic = {"weather", "météo", "wetter", "tiempo", "tempo", "pogoda"}
                                        base_name = loc if not use_current else ip_disp
                                        name = (locn if locn and (locn.strip().lower() not in generic) else (base_name or "")).strip()
                                        if not name and ip_disp:
                                            name = ip_disp
                                        parts_out = []
                                        if name:
                                            parts_out.append(f"Weather now in {name}:")
                                        else:
                                            parts_out.append("Weather now:")
                                        desc_parts = []
                                        if dc:
                                            desc_parts.append(dc)
                                        desc_parts.append(f"{tm}{deg}")
                                        parts_out.append(" ".join(desc_parts).strip())
                                        text = " ".join(parts_out).strip()
                                        if text:
                                            return text + " (via Safari)"
                        except Exception:
                            pass
                    # Network parse fallback (no Playwright, no Chrome)
                    try:
                        from urllib.request import Request, urlopen
                        ua = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.4 Safari/605.1.15"
                        req = Request(url, headers={"User-Agent": ua})
                        with urlopen(req, timeout=6) as resp:
                            html = resp.read().decode("utf-8", "ignore")
                        import re as _re
                        def _pick(pattern: str) -> str:
                            m = _re.search(pattern, html, flags=_re.IGNORECASE | _re.DOTALL)
                            return (m.group(1).strip() if m else "")
                        tm = _pick(r'id=["\\\']wob_tm["\\\'][^>]*>(\\d+)')
                        dc = _pick(r'id=["\\\']wob_dc["\\\'][^>]*>([^<]+)')
                        locn = _pick(r'id=["\\\']wob_loc["\\\'][^>]*>([^<]+)')
                        deg = "°C" if "°F" not in html else "°F"
                        if tm:
                            generic = {"weather", "météo", "wetter", "tiempo", "tempo", "pogoda"}
                            base_name = loc if not use_current else ip_disp
                            name = (locn if locn and (locn.strip().lower() not in generic) else (base_name or "")).strip()
                            if not name and ip_disp:
                                name = ip_disp
                            parts_out = []
                            if name:
                                parts_out.append(f"Weather now in {name}:")
                            else:
                                parts_out.append("Weather now:")
                            desc_parts = []
                            if dc:
                                desc_parts.append(dc)
                            desc_parts.append(f"{tm}{deg}")
                            parts_out.append(" ".join(desc_parts).strip())
                            text = " ".join(parts_out).strip()
                            if text:
                                return text + " (via Safari)"
                    except Exception:
                        pass
                    name = loc if loc and loc.lower() not in ("current location", "here", "my location", "current") else ""
                    p1 = f"Opened Safari to weather for {name}" if name else "Opened Safari to current weather"
                    return f"Error scraping weather in Safari; {p1} (via Safari)"
                except Exception:
                    pass

            # Use scraper for accurate parsing if available (non-macOS)
            if self.browser is None:
                if BrowserManager is None:
                    # If no scraper available, at least opened Safari
                    return None
                self.browser = BrowserManager()
            r1 = self._handle_browser("open_page", {"url": url})
            data = self._handle_browser("scrape", {"fields": {"temp": "#wob_tm", "desc": "#wob_dc", "loc": "#wob_loc", "unit": "#wob_dts"}})
            if isinstance(data, str) and data.startswith("{"):
                j = json.loads(data)
                items = j.get("items") or []
                if items:
                    rec = items[0] or {}
                    temp = str(rec.get("temp") or "").strip()
                    desc = str(rec.get("desc") or "").strip()
                    locn = str(rec.get("loc") or "").strip()
                    unit = str(rec.get("unit") or "").strip()
                    if temp:
                        deg = "°C"
                        if "°F" in unit:
                            deg = "°F"
                        name = locn or (loc if loc and loc.lower() not in ("current location", "here", "my location", "current") else "")
                        parts = []
                        if name:
                            parts.append(f"Weather now in {name}:")
                        else:
                            parts.append("Weather now:")
                        d = []
                        if desc:
                            d.append(desc)
                        d.append(f"{temp}{deg}")
                        parts.append(" ".join(d).strip())
                        text = " ".join(parts).strip()
                        if text:
                            suffix = " (via Safari)" if platform.system() == "Darwin" else " (via browser)"
                            return text + suffix
            urls = self._handle_browser("search", {"query": q})
            if isinstance(urls, list) and urls:
                self._handle_browser("open_page", {"url": urls[0]})
                body = self._handle_browser("extract_content", {"selector": "body"})
                if isinstance(body, str) and body:
                    import re
                    m = re.search(r"(\\d{1,2})\\s*°\\s*([CF])", body)
                    if m:
                        t = m.group(1)
                        u = m.group(2)
                        name = loc if loc and loc.lower() not in ("current location", "here", "my location", "current") else ""
                        p1 = f"Weather now in {name}:" if name else "Weather now:"
                        suffix = " (via Safari)" if platform.system() == "Darwin" else " (via browser)"
                        return f"{p1} {t}°{u}{suffix}"
            return None
        except Exception:
            return None

    def _should_use_fallback(self, result: str, action: str) -> bool:
        """Check if we should try smart fallback based on result."""
        if not self._fallback_engine:
            return False
        if not result:
            return True
        
        result_lower = result.lower()
        failure_indicators = [
            "error", "failed", "denied", "not found", "unavailable",
            "couldn't", "could not", "unable", "no controllable",
            "unknown", "unsupported"
        ]
        return any(ind in result_lower for ind in failure_indicators)

    def _try_smart_fallback(
        self,
        tool: str,
        action: str,
        params: dict,
        original_error: str,
    ) -> Optional[str]:
        """Try smart fallback strategies for failed action."""
        if not self._fallback_engine or not SMART_FALLBACK_AVAILABLE:
            return None
        
        try:
            context = ActionContext(
                tool=tool,
                action=action,
                params=params or {},
                original_error=original_error,
            )
            
            # Define a no-op primary (since we already tried)
            def already_failed():
                return original_error
            
            result = self._fallback_engine.execute_with_fallback(context, already_failed)
            
            if result.success:
                strategy_name = result.strategy_used.value if result.strategy_used else "fallback"
                return f"{result.message} (via {strategy_name})"
            
            return None
        except Exception:
            return None

    def _describe_action(self, tool, action, params):
        if tool == "browser":
            if action == "search":
                return f"Search Google for '{params.get('query', '')}'"
            if action == "open_page":
                return f"Open page: {params.get('url', '')}"
            if action == "click_selector":
                return f"Click element: {params.get('selector', '')}"
            if action == "extract_content":
                return f"Extract content from selector: {params.get('selector', 'body')}"
        elif tool == "skill":
            a = str(action or "").strip()
            if a == "web_search":
                return f"Skill: web_search '{params.get('query', '')}'"
            if a == "summarize":
                return "Skill: summarize text"
            if a == "research_ai_news":
                return "Skill: research AI news and summarize"
            if a == "research_web":
                return f"Skill: research_web '{params.get('query', '')}'"
            if a == "write_report":
                return f"Skill: write_report '{params.get('title', '')}'"
        elif tool in ("desktop", "open_app"):
            if action == "type_text":
                return f"Type text: '{params.get('text', '')}'"
            if action == "click_at":
                return f"Click at ({params.get('x', '?')}, {params.get('y', '?')})"
            if action == "press_hotkey":
                return f"Press hotkey: {'+'.join(params.get('keys', []))}"
            if action == "open_application":
                return f"Open application: {params.get('application', '')}"
            if action == "close_application":
                return f"Close application: {params.get('application', '')}"
            if action == "focus_application":
                return f"Focus application: {params.get('application', '')}"
            if action == "take_screenshot":
                return f"Take a screenshot"
            if action == "open_file":
                return f"Open file: {params.get('path', '')}"
            if action == "create_directory":
                return f"Create directory '{params.get('name', '')}' at {params.get('path', '')}"
            if action == "stop_music":
                app = str(params.get("application", "") or "").strip()
                if app:
                    return f"Stop music in {app}"
                return "Stop active music playback"
            if action == "play_music":
                app = str(params.get("application", "") or "").strip()
                if app:
                    return f"Start music in {app}"
                return "Start/resume music playback"
            if action == "take_picture":
                app = str(params.get("application", "") or "").strip()
                if app:
                    return f"Take a picture using {app}"
                return "Take a picture using Photo Booth"
            if action == "move_to_color_target":
                return f"Move to color '{params.get('color', '')}' and {'click' if params.get('click') else 'hover'}"
            if action == "move_to_corner_color":
                return f"Move to color '{params.get('color', '')}' at corner {params.get('corner', '')}"
            if action == "move_to_text_target":
                return f"Move to text '{params.get('text', '')}' and {'click' if params.get('click') else 'hover'}"
            if action == "move_mouse":
                return f"Move mouse to ({params.get('x', '?')}, {params.get('y', '?')})"
            if action == "drag_mouse":
                return f"Drag mouse from ({params.get('from_x', '?')}, {params.get('from_y', '?')}) to ({params.get('to_x', '?')}, {params.get('to_y', '?')})"
            if action == "right_click":
                return f"Right-click at ({params.get('x', '?')}, {params.get('y', '?')})"
            if action == "double_click":
                return f"Double-click at ({params.get('x', '?')}, {params.get('y', '?')})"
            if action == "scroll":
                return f"Scroll by {params.get('amount', 0)}"
            if action == "copy":
                return "Copy to clipboard"
            if action == "paste":
                return "Paste from clipboard"
            if action == "cut":
                return "Cut to clipboard"
            if action == "select_all":
                return "Select all"
            if action == "wait_for_text":
                return f"Wait for text '{params.get('text', '')}' to appear on screen"
            if action == "wait_for_app":
                return f"Wait for app '{params.get('app', '') or params.get('application', '')}' to activate"
            if action == "wait_for_change":
                return f"Wait for screen to change (timeout={params.get('timeout', 10)}s)"
            if action == "wait_for_element":
                return f"Wait for UI element '{params.get('label', '')}' to appear"
            if action == "assert_text_visible":
                return f"Assert text '{params.get('text', '')}' is visible"
            if action == "assert_app_active":
                return f"Assert app '{params.get('app', '') or params.get('application', '')}' is active"
            if action == "check_screen":
                return "Check current screen state"
        elif tool == "n8n":
            if action == "run_workflow":
                wf = str((params or {}).get("workflow", "")).strip()
                return f"Run n8n workflow: {wf}"
        return f"{tool} {action} with params {params}"

    def _log(self, tool, action, params, outcome):
        if log_event is None:
            if DB_IMPORT_ERROR is not None:
                print(f"[ActionDispatcher] Log write skipped: {DB_IMPORT_ERROR}")
            return
        try:
            payload_params = params
            if str(tool or "").strip() == "n8n":
                safe = {}
                try:
                    if isinstance(params, dict):
                        safe = dict(params)
                except Exception:
                    safe = {}
                if "input" in safe:
                    safe["input"] = "<redacted>"
                if "headers" in safe:
                    safe["headers"] = "<redacted>"
                payload_params = safe
            log_event(
                "info",
                f"automation_{tool}_{action}",
                {"params": payload_params, "outcome": outcome},
            )
        except Exception as exc:
            print(f"[ActionDispatcher] Log write failed: {exc}")
