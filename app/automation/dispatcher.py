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
from app.automation.safety import is_dangerous_text, path_allowed
from app.automation.telemetry import record
import time

try:
    from app.automation.wait_conditions import (
        wait_for_text,
        wait_for_app,
        wait_for_change,
        wait_for_element,
        assert_text_visible,
        assert_app_active,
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
        self._host: Optional[Any] = None
        self._init_fallback_engine()

    def set_host(self, host: Any) -> None:
        """Set host reference for skills that need context (e.g. chat history)."""
        self._host = host

    def _init_fallback_engine(self) -> None:
        """Initialize the smart fallback engine if available."""
        if SMART_FALLBACK_AVAILABLE and SMART_FALLBACK_ENABLED:
            try:
                self._fallback_engine = get_fallback_engine()
                self._fallback_engine.set_desktop_controller(self.desktop)
                self._fallback_engine.set_governor(self.governor)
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
        if suffix == ".pdf":
            return "pdf"
        if suffix in (".rtf", ".doc", ".docx"):
            return "rtf"
        fmt = str(raw_format or "").strip().lower()
        if fmt in ("md", "markdown"):
            return "md"
        if fmt in ("txt", "text", "plain", "plain_text"):
            return "txt"
        if fmt == "pdf":
            return "pdf"
        if fmt in ("rtf", "doc", "docx", "word", "document"):
            return "rtf"
        return "rtf"

    @staticmethod
    def _report_extension(format_name: str) -> str:
        if format_name == "md":
            return ".md"
        if format_name == "txt":
            return ".txt"
        if format_name == "pdf":
            return ".pdf"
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
        if fmt == "pdf":
            # On macOS, we can use cupsfilter to convert text/markdown to PDF if needed,
            # but for now we'll render as RTF and let the OS handle it if possible,
            # or better: we'll use a placeholder that will be handled in _handle_skill.
            return cls._markdown_to_rtf(markdown_text)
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
                    "click_first_href_containing",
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
                skill_actions = {
            "web_search",
            "summarize",
            "research_ai_news",
            "research_web",
            "write_report",
            "export_chat_to_pdf",
            "search_files",
            "ocr_image",
        }
                if a in browser_actions:
                    # Prefer desktop native browser control if Safari is mentioned
                    query_hint = str(params.get("query") or params.get("url") or "").lower()
                    if "safari" in query_hint or "safari" in str(action).lower():
                        tool = "desktop"
                    else:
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
            intent = command.get("intent")
            if tool == "browser":
                result = self._handle_browser(action, params)
            elif tool in ("desktop", "open_app"):
                result = self._handle_desktop(action, params, intent)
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

        if t in ("desktop", "open_app"):
            if a == "open_application":
                return "moderate", "open application"
            if a == "open_file":
                if not path_allowed(str(params.get("path", "")).strip()):
                    return "severe", "file path outside allowed home directories"
            if a == "type_text":
                if is_dangerous_text(str(params.get("text", "")).strip()):
                    return "severe", "dangerous command text detected"
            if a == "close_application":
                app = str(params.get("application", "")).strip()
                return "moderate", f"closing application '{app}'"
            if a == "focus_application":
                return "none", ""
            if a == "send_email":
                to = str(params.get("to", "")).strip()
                return "severe", f"sending an email to '{to}' (irreversible, externally visible)"
            if a == "send_imessage":
                to = str(params.get("to", "")).strip()
                return "severe", f"sending an iMessage to '{to}' (irreversible, externally visible)"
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
        elif action == "click_first_href_containing":
            return self.browser.click_first_href_containing(
                params.get("substring") or params.get("needle") or "",
                timeout_ms=int(params.get("timeout_ms", 25000) or 25000),
            )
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

    @staticmethod
    def _resolve_skill_query(params: Dict[str, Any]) -> str:
        """
        Resolve the search/topic text for any skill.* handler that expects a
        "query" param, accepting the same set of alias keys observed live
        across multiple skills -- the model carries a param name over from
        the immediately preceding step (e.g. "url" right after an open_url
        call) instead of using "query". Centralized here so every skill that
        needs a query gets the same alias coverage instead of each handler
        growing its own list one bug at a time (web_search had this fixed
        first; research_web hit the exact same "url" mistake in a later run
        and had no fallback at all).
        """
        p = params or {}
        url_param = str(p.get("url", "")).strip()
        if re.match(r"^(https?://|www\.)", url_param, re.IGNORECASE):
            # A real URL string is never a sensible literal search query --
            # only use it as a fallback when it's plain text under the
            # wrong key, not when it's an actual link.
            url_param = ""
        return str(
            p.get("query", "") or
            p.get("q", "") or
            p.get("text", "") or
            p.get("topic", "") or
            p.get("goal", "") or
            url_param
        ).strip()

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
            query = self._resolve_skill_query(params)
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
            query = self._resolve_skill_query(params)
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
            if not self._research_briefing_is_valid(query, result, source_urls):
                retry_prompt = (
                    "Rewrite the briefing to be strictly about the query topic and follow the required structure exactly.\n\n"
                    "Format requirements:\n"
                    "- Use markdown headings that include: Overview, Key Findings, Sources\n"
                    "- Do not include APA templates, sample papers, author/course placeholders, or unrelated topics.\n"
                    "- In Sources, list only the exact source URLs provided.\n"
                    "- Do not add any sources that are not in the provided URL list.\n\n"
                    f"Query: {query}\n\n"
                    f"Allowed source URLs:\n" + "\n".join(source_urls) + "\n\n"
                    f"Source material:\n{corpus}"
                )
                try:
                    retry = str(self._llm_generator(retry_prompt, None) or "").strip()
                except Exception:
                    retry = ""
                if retry:
                    retry = self._ensure_markdown_sources(retry, source_urls)
                    if any(url in retry for url in source_urls) and self._research_briefing_is_valid(query, retry, source_urls):
                        result = retry
                    else:
                        return "Error: live source synthesis failed (off-topic)"
                else:
                    return "Error: live source synthesis failed"
            self._skill_cache[key] = (time.time(), result)
            return result
        if a == "generate_outline":
            topic = str((params or {}).get("topic", "") or (params or {}).get("query", "") or (params or {}).get("goal", "")).strip()
            request = str((params or {}).get("request", "") or (params or {}).get("prompt", "") or "").strip()
            if not topic:
                topic = "the requested topic"
            try:
                min_sections = int((params or {}).get("min_sections", 3) or 3)
            except Exception:
                min_sections = 3
            try:
                max_sections = int((params or {}).get("max_sections", 5) or 5)
            except Exception:
                max_sections = 5
            min_sections = max(2, min(8, min_sections))
            max_sections = max(min_sections, min(10, max_sections))
            if not self._llm_generator:
                outline = self._fallback_outline(topic, min_sections=min_sections, max_sections=max_sections)
                return self._ensure_outline_structure(outline, topic=topic, min_sections=min_sections, max_sections=max_sections)
            prompt = (
                "Create a structured outline as markdown for the requested document.\n\n"
                "Hard requirements:\n"
                f"- Topic must be: {topic}\n"
                "- Do not include APA sample-paper templates or placeholders.\n"
                "- Output only an outline (no full paragraphs).\n"
                "- Do not repeat or reference the user instructions.\n"
                "- Do not include instruction-like phrases (e.g., Include:, Keep it concise, well-structured) or checklists of required headings.\n\n"
                "Output format requirements (markdown only):\n"
                f"- First line: # <title about {topic}>\n"
                "- Then use these exact headings (spelling/case):\n"
                "  - ## Abstract\n"
                "  - ## Introduction\n"
                f"  - ## <{min_sections}–{max_sections} body section headings>\n"
                "  - ## Conclusion\n"
                "  - ## Key takeaways\n"
                "- Under each heading, provide 3–6 bullet points (no paragraphs).\n"
                "- Bullet points must be content points, not meta-instructions.\n"
                "- Do not start bullets with imperative verbs like: Summarize, Introduce, Define, Describe, Discuss, Explain, Synthesize.\n\n"
                f"User request:\n{request or topic}\n"
            )
            try:
                outline = str(self._llm_generator(prompt, None) or "").strip()
            except Exception:
                outline = ""
            if not outline:
                outline = self._fallback_outline(topic, min_sections=min_sections, max_sections=max_sections)
            if self._report_has_placeholders(outline):
                outline = re.sub(r"(?i)\[[^\]]*name[^\]]*\]", "", outline).strip() or self._fallback_outline(topic, min_sections=min_sections, max_sections=max_sections)
            return self._ensure_outline_structure(outline, topic=topic, min_sections=min_sections, max_sections=max_sections)
        if a == "expand_outline":
            topic = str((params or {}).get("topic", "") or (params or {}).get("query", "") or (params or {}).get("goal", "")).strip()
            request = str((params or {}).get("request", "") or (params or {}).get("prompt", "") or "").strip()
            outline = str((params or {}).get("outline", "") or "").strip()
            if not topic:
                return "Error: topic is required"
            if not outline:
                return "Error: outline is required"
            if not self._llm_generator:
                return f"# {topic}\n\n{outline}"
            prompt = (
                "Expand the outline into a complete markdown document.\n\n"
                "Hard requirements:\n"
                f"- Topic must be: {topic}\n"
                "- Do not change the topic.\n"
                "- Do not include templates, sample papers, or placeholders.\n"
                "- Ensure each section has substantive content (avoid generic filler).\n"
                "- Do not repeat or reference the user instructions.\n"
                "- Do not include instruction-like phrases (e.g., Include:, Keep it concise, well-structured) or checklists of required headings.\n"
                "- Use the outline as the source of truth: keep the same headings in the same order.\n"
                "- For every heading in the outline: write one paragraph (2–5 sentences) under that heading.\n"
                "- For ## Key takeaways: write 4–6 bullet points.\n"
                "- Do not skip sections. Do not output only one section.\n"
                "- Do not rewrite from scratch.\n\n"
                "Required structure (use markdown headings with these exact labels):\n"
                "- # <Title>\n"
                "- ## Abstract\n"
                "- ## Introduction\n"
                "- ## <3–5 body section headings>\n"
                "- ## Conclusion\n"
                "- ## Key takeaways\n\n"
                "Self-check before you finish:\n"
                "- Confirm you included content under every heading from the outline.\n"
                "- If any heading is missing, add it with a paragraph.\n\n"
                f"User request:\n{request or topic}\n\n"
                f"Outline:\n{outline}"
            )
            try:
                md = str(self._llm_generator(prompt, None) or "").strip()
            except Exception as exc:
                return f"Error: expand_outline failed: {exc}"
            if not md:
                return "Error: expand_outline returned no content"
            md = self._normalize_draft_markdown(md)
            try:
                missing = []
                if not re.search(r"(?im)^\s{0,3}##[ \t\u00A0]*Conclusion\b", md):
                    missing.append("Conclusion")
                if not re.search(r"(?im)^\s{0,3}##[ \t\u00A0]*Key takeaways\b", md):
                    missing.append("Key takeaways")
                if missing:
                    append_prompt = (
                        "Write ONLY the missing sections in markdown so they can be appended to the document.\n\n"
                        f"Topic: {topic}\n"
                        f"Missing sections: {', '.join(missing)}\n\n"
                        "Rules:\n"
                        "- Output ONLY the missing sections (do not repeat the full document).\n"
                        "- Use headings exactly: ## Conclusion, ## Key takeaways\n"
                        "- Conclusion: 1 short paragraph.\n"
                        "- Key takeaways: 4–6 bullet points.\n"
                    )
                    patch = str(self._llm_generator(append_prompt, None) or "").strip()
                    if patch:
                        if re.search(r"(?im)^\s{0,3}#\s+.+$", patch) or re.search(r"(?im)^\s{0,3}##[ \t\u00A0]*Abstract\b", patch):
                            md = patch
                        else:
                            md = md.rstrip() + "\n\n" + patch.lstrip()
            except Exception:
                pass
            md = self._normalize_draft_markdown(md)
            try:
                coverage_ok = self._report_has_required_structure(md)
                if not coverage_ok and self._llm_generator:
                    missing2 = self._report_missing_sections(md)
                    if missing2:
                        repair_prompt = (
                            "Fix the document by adding the missing sections. Do not remove any content.\n\n"
                            f"Topic: {topic}\n"
                            f"Missing sections: {', '.join(missing2)}\n\n"
                            "Rules:\n"
                            "- Return the FULL document.\n"
                            "- Preserve existing headings/content and add what is missing.\n"
                            "- Do not add new headings beyond the outline.\n\n"
                            f"Outline:\n{outline}\n\n"
                            f"Document:\n{md}"
                        )
                        repaired = str(self._llm_generator(repair_prompt, None) or "").strip()
                        if repaired:
                            md = self._normalize_draft_markdown(repaired)
            except Exception:
                pass
            return md
        if a == "clean_draft":
            topic = str((params or {}).get("topic", "") or (params or {}).get("query", "") or "").strip()
            request = str((params or {}).get("request", "") or (params or {}).get("prompt", "") or "").strip()
            draft = str((params or {}).get("draft", "") or (params or {}).get("markdown", "") or (params or {}).get("md", "") or "").strip()
            if not topic:
                return "Error: topic is required"
            if not draft:
                return "Error: draft is required"
            cleaned = self._normalize_draft_markdown(draft)
            cleaned = self._strip_instruction_leakage(cleaned)
            if not self._llm_generator:
                return cleaned
            prompt = (
                "Clean and lightly edit the markdown document.\n\n"
                f"Topic: {topic}\n\n"
                "Goals:\n"
                "- Remove instruction leakage and any echoed prompt text.\n"
                "- Remove repeated lines/phrases and tighten wording.\n"
                "- Keep the same headings and the same meaning.\n\n"
                "Rules:\n"
                "- Do not add or remove headings.\n"
                "- Do not rewrite from scratch.\n"
                "- Do not mention the user prompt or these rules.\n"
                "- Do not include phrases like: Include:, Keep it concise, well-structured.\n\n"
                f"User request (do not quote it):\n{request or topic}\n\n"
                f"Document:\n{cleaned}"
            )
            try:
                out = str(self._llm_generator(prompt, None) or "").strip()
            except Exception:
                out = ""
            out = self._normalize_draft_markdown(out or cleaned)
            out = self._strip_instruction_leakage(out)
            try:
                before_missing = self._report_missing_sections(cleaned)
                after_missing = self._report_missing_sections(out)
                if (not before_missing) and after_missing:
                    return cleaned
            except Exception:
                pass
            return out
        if a == "validate_draft":
            topic = str((params or {}).get("topic", "") or (params or {}).get("query", "") or "").strip()
            request = str((params or {}).get("request", "") or (params or {}).get("prompt", "") or "").strip()
            draft = str((params or {}).get("draft", "") or (params or {}).get("markdown", "") or (params or {}).get("md", "") or "").strip()
            if not topic:
                return "Error: topic is required"
            if not draft:
                return "Error: draft is required"
            candidate = self._normalize_draft_markdown(draft)
            for _ in range(3):
                candidate = self._normalize_draft_markdown(candidate)
                failures = self._draft_validation_failures(candidate, topic_hint=topic)
                ok = not failures
                if ok:
                    return candidate
                if not self._llm_generator:
                    break
                missing_sections = []
                if "missing sections:" in ", ".join(failures).lower():
                    if not re.search(r"(?im)^\s{0,3}##[ \t\u00A0]*Conclusion\b", candidate):
                        missing_sections.append("Conclusion")
                    if not re.search(r"(?im)^\s{0,3}##[ \t\u00A0]*Key takeaways\b", candidate):
                        missing_sections.append("Key takeaways")
                if missing_sections:
                    add_prompt = (
                        "Write ONLY the missing sections in markdown so they can be appended to the document.\n\n"
                        f"Topic: {topic}\n"
                        f"User request:\n{request or topic}\n\n"
                        f"Missing sections: {', '.join(missing_sections)}\n\n"
                        "Rules:\n"
                        "- Output ONLY the missing sections (do not repeat the full document).\n"
                        "- Use headings exactly: ## Conclusion, ## Key takeaways\n"
                        "- Conclusion: 1 short paragraph summarizing the essay.\n"
                        "- Key takeaways: 4–6 bullet points.\n"
                    )
                    try:
                        updated = str(self._llm_generator(add_prompt, None) or "").strip()
                    except Exception:
                        updated = ""
                    if updated:
                        if re.search(r"(?im)^\s{0,3}#\s+.+$", updated) or re.search(r"(?im)^\s{0,3}##[ \t\u00A0]*Abstract\b", updated):
                            candidate = self._normalize_draft_markdown(updated)
                        else:
                            candidate = self._normalize_draft_markdown(candidate.rstrip() + "\n\n" + updated.lstrip())
                        continue
                incomplete = self._report_incomplete_sections(candidate)
                if incomplete and self._llm_generator:
                    expand_prompt = (
                        "Improve the document by expanding the listed sections that are incomplete.\n\n"
                        f"Topic: {topic}\n"
                        f"User request:\n{request or topic}\n\n"
                        f"Incomplete sections: {', '.join(incomplete)}\n\n"
                        "Rules:\n"
                        "- Return the FULL document.\n"
                        "- Preserve all headings and existing content; only expand the incomplete sections.\n"
                        "- Do not skip sections. Do not output only one section.\n"
                        "- Key takeaways must be 4–6 bullet points.\n\n"
                        f"Document:\n{candidate}"
                    )
                    try:
                        expanded = str(self._llm_generator(expand_prompt, None) or "").strip()
                    except Exception:
                        expanded = ""
                    if expanded:
                        candidate = self._normalize_draft_markdown(expanded)
                        candidate = self._strip_instruction_leakage(candidate)
                        continue
                problems = failures or ["failed validation"]
                fix_prompt = (
                    "Revise the document to pass validation.\n\n"
                    f"Topic: {topic}\n"
                    f"User request:\n{request or topic}\n\n"
                    f"Validation failures: {', '.join(problems) if problems else 'unknown'}\n\n"
                    "Hard requirements:\n"
                    "- Must be about the topic throughout.\n"
                    "- Must include headings: Title, Abstract, Introduction, 3–5 body sections, Conclusion, Key takeaways.\n"
                    "- Each section must contain substantive content (no one-line stubs).\n"
                    "- No placeholders or sample-paper metadata.\n"
                    "- Do not repeat or reference the user instructions.\n"
                    "- Remove instruction leakage (e.g., Include:, Keep it concise, well-structured, lists of required headings).\n"
                    "- Remove repeated lines/phrases and tighten wording.\n"
                    "- Make content specific (use concrete examples, mechanisms, or comparisons appropriate to the topic).\n"
                    "- Preserve all sections; do not drop headings.\n"
                    "- Do not rewrite from scratch; improve the current draft.\n\n"
                    f"Current draft:\n{candidate}"
                )
                try:
                    candidate = self._normalize_draft_markdown(str(self._llm_generator(fix_prompt, None) or "").strip())
                    candidate = self._strip_instruction_leakage(candidate)
                except Exception:
                    candidate = ""
                    break
            if candidate and self._llm_generator:
                rescue_prompt = (
                    "Write a complete markdown essay that satisfies the user request.\n\n"
                    f"Topic: {topic}\n"
                    f"User request:\n{request or topic}\n\n"
                    "Hard requirements:\n"
                    "- Use markdown headings: # Title, ## Abstract, ## Introduction, 3–5 body ## sections, ## Conclusion, ## Key takeaways.\n"
                    "- Use clear, concise prose with logical section flow.\n"
                    "- No placeholders or sample-paper metadata.\n"
                    "- Do not repeat or reference the user instructions.\n"
                    "- Do not include instruction-like phrases such as Include:.\n"
                    "- Do not output any validation messages.\n"
                )
                try:
                    rescue = self._normalize_draft_markdown(str(self._llm_generator(rescue_prompt, None) or "").strip())
                    rescue = self._strip_instruction_leakage(rescue)
                except Exception:
                    rescue = ""
                if rescue:
                    candidate = rescue
            return candidate or self._normalize_draft_markdown(draft)
        if a == "write_report":
            title = str((params or {}).get("title", "")).strip() or "Automation Report"
            provided_md = str((params or {}).get("markdown", "") or (params or {}).get("md", "") or "").strip()
            summary = str(
                (params or {}).get("summary", "") or
                (params or {}).get("text", "") or
                (params or {}).get("content", "") or
                (params or {}).get("body", "") or
                (params or {}).get("notes", "") or
                (params or {}).get("goal", "")
            ).strip()
            
            # Detect if the "summary" is just a referential command
            # (e.g. "make it into a pdf") rather than actual content.
            # These are short strings that contain document-action keywords
            # but no real substance to render.
            _referential_verbs = ("make", "turn", "convert", "export", "save", "create", "generate", "render", "output")
            _referential_targets = ("pdf", "document", "doc", "report", "file", "it", "this", "that")
            _summary_lower = summary.lower()
            if summary and len(summary) < 150:
                _has_verb = any(v in _summary_lower for v in _referential_verbs)
                _has_target = any(t in _summary_lower for t in _referential_targets)
                if _has_verb and _has_target:
                    # This looks like a command, not content — clear it so we
                    # fall through to the assistant-memory lookup below.
                    summary = ""

            # If still empty, try to pull from recent host history (referential context)
            if not summary and not provided_md and self._host and hasattr(self._host, "_assistant_memory_cache"):
                cache = getattr(self._host, "_assistant_memory_cache", [])
                if cache:
                    # Look for the last assistant message that has substance
                    for msg in reversed(cache):
                        role = str(msg.get("role", "")).lower()
                        if role == "assistant":
                            content = str(msg.get("content", "") or msg.get("text", "")).strip()
                            # Avoid picking up "Sure, I can do that" or similar short responses
                            if content and len(content) > 20:
                                summary = content
                                break
                    
                    # If we still don't have a summary, take the very last assistant message regardless of length
                    if not summary:
                        for msg in reversed(cache):
                            if str(msg.get("role", "")).lower() == "assistant":
                                summary = str(msg.get("content", "") or msg.get("text", "")).strip()
                                if summary:
                                    break

            # Fallback: check if context_hint was injected (e.g. from ContextManager)
            if not summary and not provided_md:
                context_hint = str((params or {}).get("context_hint", "")).strip()
                if context_hint:
                    # The context system may inject a [LAST ASSISTANT RESPONSE] block
                    marker = "[LAST ASSISTANT RESPONSE]"
                    if marker in context_hint:
                        summary = context_hint.split(marker, 1)[1].strip()
                    else:
                        # Or if it's in the ConversationContext format
                        # (this depends on how ContextSnapshot.to_prompt_text is implemented)
                        summary = context_hint

            if not provided_md and not summary:
                return "Error: content is required (no recent assistant history found)"

            # Auto-derive a better title from the content if the title is generic
            if summary and title in ("Automation Report", "Report", "Report Title", "Document", "Generated Document"):
                # Use the first meaningful line or first ~60 chars as a title hint
                first_line = summary.strip().split("\n")[0].strip()
                # Strip markdown heading markers
                first_line = first_line.lstrip("# ").strip()
                if first_line and len(first_line) > 5:
                    if not self._is_conversational_filler(first_line):
                        title = first_line[:80]
                    else:
                        # If conversational filler, use LLM to generate a better title
                        title = self._generate_report_title(summary, title)
            
            # Additional title improvement if we have an LLM
            if self._llm_generator and (title in ("Automation Report", "Report", "Report Title", "Document", "Generated Document") or self._is_conversational_filler(title)):
                title = self._generate_report_title(summary, title)

            if provided_md:
                md = provided_md
                if self._report_has_placeholders(md):
                    return "Error: report contains placeholders"
            if not self._llm_generator:
                if not provided_md:
                    md = f"# {title}\n\n{summary}"
            else:
                if not provided_md:
                    user_request = self._extract_report_user_request(summary) or summary
                    research_notes = self._extract_report_research_notes(summary)
                    topic_hint = self._infer_report_topic(title, user_request)
                    wants_structured_essay = self._looks_like_structured_essay_request(user_request)
                    if wants_structured_essay:
                        prompt = (
                            "Write the requested essay/report as markdown.\n\n"
                            "Hard requirements:\n"
                            f"- Topic must be: {topic_hint}\n"
                            "- Do not change the topic.\n"
                            "- Do not output templates or sample papers.\n"
                            "- Do not include placeholders (examples to avoid: [Your Name], [Author Name], Dr. Jane Doe, Course, Date).\n"
                            "- Use clear, concise prose with logical section flow.\n\n"
                            "Required structure (use headings):\n"
                            "- Title\n"
                            "- Abstract\n"
                            "- Introduction\n"
                            "- 3–5 body sections with headings\n"
                            "- Conclusion\n"
                            "- Key takeaways\n\n"
                            "Source rules:\n"
                            "- If research notes are relevant to the topic, you may use them.\n"
                            "- If you cite sources, cite only URLs that appear in the research notes, using [1], [2]… inline and list them under a References/Sources section.\n"
                            "- If research notes are irrelevant or empty, write without citations rather than fabricating.\n\n"
                            f"User request:\n{user_request}\n\n"
                            f"Research notes (may be irrelevant):\n{research_notes}"
                        )
                    else:
                        prompt = (
                            f"Generate a professional document titled '{title}' from the following content.\n\n"
                            "IMPORTANT RULES:\n"
                            "1. REMOVE ALL conversational filler (e.g., 'Hey there', 'Certainly', 'I hope this helps').\n"
                            "2. REMOVE all greetings, small talk, and direct addresses to the user.\n"
                            "3. ORGANIZE the core content into professional sections with markdown headings.\n"
                            "4. Output ONLY the markdown document, starting with a # H1 title.\n"
                            "5. Preserve the tone and key facts of the original content.\n\n"
                            f"Content to clean:\n{summary}"
                        )
                    try:
                        md = str(self._llm_generator(prompt, None) or "").strip()
                        # Final strip of any leftovers
                        if md.startswith("Certainly") or md.startswith("Sure"):
                            md = re.sub(r"^(Certainly|Sure|Okay|Here is|Here's)[^.\n]*[.!\n]*", "", md, flags=re.IGNORECASE).strip()
                    except Exception:
                        md = ""
                    if wants_structured_essay:
                        md = self._rewrite_report_until_valid(md, title=title, user_request=user_request, topic_hint=topic_hint, research_notes=research_notes)
                    if not md:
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
                # Report-writing is intentionally more permissive than path_allowed()
                # alone: cwd and /tmp are fine destinations for a freshly generated
                # report even though they're not under home. The blocked-system-root
                # check itself still goes through the shared path_allowed() so it
                # can't silently drift from the rest of the hazard checks.
                extra_roots = []
                try:
                    extra_roots.append(pathlib.Path.cwd().resolve())
                except Exception:
                    pass
                try:
                    extra_roots.append(pathlib.Path("/tmp").resolve())
                except Exception:
                    pass
                if not (path_allowed(str(p)) or any(str(p).startswith(str(root)) for root in extra_roots)):
                    p = home / "Documents" / p.name
                    if p.suffix.lower() != ext:
                        p = p.with_suffix(ext)
                p.parent.mkdir(parents=True, exist_ok=True)
                rendered = self._render_report_document(md, format_name)
                
                # Special handling for PDF conversion on macOS
                if format_name == "pdf" and platform.system() == "Darwin":
                    try:
                        # Use the dedicated _save_pdf method which is more robust
                        self._save_pdf(md, str(p))
                    except Exception:
                        # Fallback: if PDF conversion fails, write as plain text but keep .pdf extension 
                        # (still better than broken RTF, though not ideal)
                        # Better yet: write as .txt and notify
                        plain = self._markdown_to_plain_text(md)
                        with open(p, "w", encoding="utf-8") as f:
                            f.write(plain)
                else:
                    with open(p, "w", encoding="utf-8") as f:
                        f.write(rendered)
                should_open = bool((params or {}).get("open", True))
                preview = ""
                try:
                    flat = re.sub(r"\s+", " ", str(md or "")).strip()
                    preview = flat[:300]
                except Exception:
                    preview = ""
                preview_line = f"\n[PREVIEW] First 300 chars of report: {preview}" if preview else ""
                if should_open:
                    try:
                        if self.desktop is not None:
                            res = self.desktop.open_file(str(p))
                            return str(res or f"Report saved to {str(p)}") + preview_line
                    except Exception:
                        pass
                return f"Report saved to {str(p)}" + preview_line
            except Exception as exc:
                return f"Error: failed to save report: {exc}"
        if a == "export_chat_to_pdf":
            # export_chat_to_pdf is for a full transcript export
            if not self._host or not hasattr(self._host, "_assistant_memory_cache"):
                return "Error: chat history not available"
            title = str((params or {}).get("title", "Chat Export")).strip()
            history = list(getattr(self._host, "_assistant_memory_cache", []))
            if not history:
                return "Error: no messages to export"

            md_lines = [f"# {title}\n"]
            for msg in history:
                role = str(msg.get("role", "unknown")).upper()
                text = str(msg.get("content", msg.get("text", ""))).strip()
                if not text or role == "SYSTEM":
                    continue
                md_lines.append(f"### {role}\n{text}\n")
            md = "\n".join(md_lines)
            out = str((params or {}).get("path", "")).strip()
            if not out:
                home = pathlib.Path(os.path.expanduser("~")).resolve()
                ts = time.strftime("%Y%m%d-%H%M%S")
                out = str(home / "Documents" / f"Chat_Export_{ts}.pdf")
            try:
                self._save_pdf(md, out)
                if (params or {}).get("open", True) and self.desktop:
                    self.desktop.open_file(out)
                return f"Chat exported to {out}"
            except Exception as exc:
                return f"Error: PDF export failed: {exc}"
        if a == "search_files":
            query = str((params or {}).get("query", "")).strip()
            if not query:
                return "Error: query is required"
            # Use macOS mdfind for high-speed indexing
            try:
                cmd = ["mdfind", f"name:{query}"]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
                results = proc.stdout.strip().splitlines()
                if not results:
                    return f"No files found matching '{query}'"
                count = len(results)
                top = results[:15]
                res_str = "\n".join(f"- {r}" for r in top)
                return f"Found {count} matches. Top results:\n{res_str}"
            except Exception as exc:
                return f"Error: search failed: {exc}"
        if a == "ocr_image":
            path = str((params or {}).get("path", "")).strip()
            if not path:
                return "Error: image path is required"
            # On macOS, we can use 'sips' for info or 'tesseract' if installed.
            # As a fall-back/native approach, we can try to use AppleScript/Vision if possible,
            # but for now we'll assume tesseract or return a placeholder if missing.
            try:
                import shutil
                if not shutil.which("tesseract"):
                    return "Error: tesseract OCR not installed on this system. Please install it with 'brew install tesseract'."
                cmd = ["tesseract", path, "stdout"]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                text = proc.stdout.strip()
                if not text:
                    return "Error: no text detected in image"
                return f"Extracted text:\n{text}"
            except Exception as exc:
                return f"Error: OCR failed: {exc}"
        return f"Unknown skill action: {a}"

    def _generate_report_title(self, summary: str, current_title: str) -> str:
        """Use LLM to generate a concise, professional title for a report."""
        if not self._llm_generator:
            return current_title
        
        # If current title is already specific, keep it
        if current_title not in ("Automation Report", "Report", "Report Title", "Document", "Generated Document"):
            # Still check if it looks like conversational filler
            if len(current_title.split()) < 8 and not any(f in current_title.lower() for f in ("hey", "there", "hello", "hi ")):
                return current_title

        prompt = (
            "Generate a concise, professional title (max 6-8 words) for a document based on the following content. "
            "Return ONLY the title string, no quotes or labels.\n\n"
            f"Content:\n{summary[:1000]}"
        )
        try:
            new_title = str(self._llm_generator(prompt, None) or "").strip()
            # Clean up potential LLM noise
            new_title = new_title.strip("\"'# ").split("\n")[0].strip()
            if new_title and len(new_title) > 3 and len(new_title) < 100:
                return new_title
        except Exception:
            pass
        return current_title

    @staticmethod
    def _is_conversational_filler(text: str) -> bool:
        """Check if a string looks like conversational filler or a greeting."""
        filler_patterns = (
            r"^(hey|hello|hi|there|greetings|good morning|good afternoon|good evening)",
            r"^(sure|certainly|absolutely|okay|ok|i can help|i'll write|here's|here is)",
            r"^(i know|we've got|let's start|for starters)",
            r"^(the goal of this|this document|in this report)",
        )
        lower = text.lower().strip()
        return any(re.search(p, lower) for p in filler_patterns)

    def _save_pdf(self, markdown_text: str, output_path: str) -> None:
        """Helper to save markdown as PDF on macOS using cupsfilter."""
        p = pathlib.Path(output_path).expanduser().resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        # Convert MD to plain text briefly for cupsfilter or use textutil if better
        temp_txt = p.with_suffix(".temp.txt")
        try:
            with open(temp_txt, "w", encoding="utf-8") as f:
                f.write(markdown_text)
            # cupsfilter -D -o PDF -f input > output
            with open(p, "wb") as pdf_out:
                subprocess.run(["cupsfilter", "-D", "-o", "PDF", "-f", str(temp_txt)], stdout=pdf_out, check=True, stderr=subprocess.DEVNULL)
        finally:
            if temp_txt.exists():
                temp_txt.unlink()

    @staticmethod
    def _topic_to_title(topic: str) -> str:
        t = re.sub(r"\s+", " ", str(topic or "").strip())
        if not t:
            return "A Comprehensive Essay"
        words = t.split(" ")
        if len(words) <= 6:
            cap = " ".join([w[:1].upper() + w[1:] if w else "" for w in words])
            return f"A Comprehensive Essay on {cap}"
        cap = " ".join([w[:1].upper() + w[1:] if w else "" for w in words[:6]])
        return f"A Comprehensive Essay on {cap}"

    @classmethod
    def _outline_seed_bullets(cls, topic: str, heading: str, count: int) -> List[str]:
        h = str(heading or "").strip().lower()
        t = str(topic or "").strip()
        if count <= 0:
            return []
        if h == "abstract":
            seeds = [
                f"Summarize the scope and focus of the essay about {t}.",
                "Preview the main themes covered in the body sections.",
                "State the practical relevance of the topic.",
            ]
            return seeds[:count]
        if h == "introduction":
            seeds = [
                f"Introduce {t} and provide brief context.",
                "State the purpose of the essay and what will be covered.",
                "Set expectations for the sections that follow.",
            ]
            return seeds[:count]
        if h == "conclusion":
            seeds = [
                "Synthesize the main points into one cohesive takeaway.",
                "Reinforce the most important practical implications.",
                "Close with a next-step recommendation for the reader.",
            ]
            return seeds[:count]
        if h == "key takeaways":
            seeds = [
                "Prioritize fundamentals before advanced details.",
                "Use observable signals to guide decisions and adjustments.",
                "Prevent common problems early with routine and monitoring.",
                "Make responsible choices that improve long-term outcomes.",
                "When uncertainty is high, seek expert guidance.",
            ]
            return seeds[:count]
        seeds = [
            f"Define key concepts related to {t} for this section.",
            "Describe typical patterns, causes, or mechanisms.",
            "Give practical examples and common pitfalls.",
            "Explain how to apply the ideas in real situations.",
        ]
        return seeds[:count]

    @classmethod
    def _fallback_outline(cls, topic: str, min_sections: int = 3, max_sections: int = 5) -> str:
        title = cls._topic_to_title(topic)
        body = [
            "## Background and Core Traits",
            "## Behavior and Communication",
            "## Care and Best Practices",
            "## Common Problems and Solutions",
            "## Ethics and Responsible Ownership",
        ]
        need = max(3, min(5, min_sections))
        sections = body[:need]
        bullets = {
            "## Abstract": [
                f"- Define the scope of the essay about {topic}.",
                "- State the main themes covered in the body sections.",
                "- Preview why the topic matters in practice.",
            ],
            "## Introduction": [
                f"- Introduce {topic} and set context.",
                "- Explain the goal of the essay and what the reader will learn.",
                "- Provide a brief roadmap of the sections.",
            ],
            "## Background and Core Traits": [
                "- Define key terms and distinguishing characteristics.",
                "- Highlight major categories or types relevant to the topic.",
                "- Explain foundational concepts the rest depends on.",
            ],
            "## Behavior and Communication": [
                "- Describe typical behaviors and what drives them.",
                "- Explain common signals/cues and how to interpret them.",
                "- Discuss factors that shape behavior over time.",
            ],
            "## Care and Best Practices": [
                "- Cover daily/weekly routines and priorities.",
                "- Note practical guidelines and common mistakes to avoid.",
                "- Provide criteria for evaluating good outcomes.",
            ],
            "## Common Problems and Solutions": [
                "- List common issues and early warning signs.",
                "- Provide prevention strategies and first-response steps.",
                "- Explain when professional help is needed.",
            ],
            "## Ethics and Responsible Ownership": [
                "- Discuss welfare, safety, and long-term responsibility.",
                "- Cover sourcing/adoption and avoiding harmful practices.",
                "- Address impacts on others and the environment/community.",
            ],
            "## Conclusion": [
                "- Summarize the main points and connect them back to the goal.",
                "- Reinforce 1–2 key principles the reader should remember.",
                "- End with a practical next step for the reader.",
            ],
            "## Key takeaways": [
                f"- {topic}: define success criteria and prioritize basics first.",
                "- Use observable signals and routines to guide decisions.",
                "- Prevent problems early; escalate when risks increase.",
                "- Responsible choices improve outcomes for everyone involved.",
            ],
        }
        parts: List[str] = [f"# {title}", "", "## Abstract"]
        parts.extend(bullets["## Abstract"])
        parts.extend(["", "## Introduction"])
        parts.extend(bullets["## Introduction"])
        for h in sections:
            parts.extend(["", h])
            parts.extend(bullets.get(h, ["- Key point 1", "- Key point 2", "- Key point 3"]))
        parts.extend(["", "## Conclusion"])
        parts.extend(bullets["## Conclusion"])
        parts.extend(["", "## Key takeaways"])
        parts.extend(bullets["## Key takeaways"])
        return "\n".join(parts).strip()

    @classmethod
    def _ensure_outline_structure(cls, outline: str, topic: str, min_sections: int = 3, max_sections: int = 5) -> str:
        text = str(outline or "").strip()
        if not text:
            text = cls._fallback_outline(topic, min_sections=min_sections, max_sections=max_sections)
        text = cls._normalize_draft_markdown(text)
        ws = r"[ \t\u00A0]*"
        def ensure_heading(name: str) -> None:
            nonlocal text
            if re.search(rf"(?im)^\s{{0,3}}#{{2,6}}{ws}{re.escape(name)}\b", text):
                return
            bullets = cls._outline_seed_bullets(topic, name, 3)
            bullet_lines = "\n".join([f"- {b}" for b in bullets]) if bullets else f"- Key point about {topic}"
            text = text.rstrip() + f"\n\n## {name}\n{bullet_lines}\n"
        ensure_heading("Abstract")
        ensure_heading("Introduction")
        ensure_heading("Conclusion")
        ensure_heading("Key takeaways")
        lvl2 = re.findall(r"(?m)^\s{0,3}##\s+(.+)$", text)
        disallowed = {"abstract", "introduction", "conclusion", "key takeaways", "references", "sources", "title"}
        body = [t.strip() for t in lvl2 if t and t.strip().lower() not in disallowed]
        if len(set([b.lower() for b in body])) < 3:
            fallback = cls._fallback_outline(topic, min_sections=min_sections, max_sections=max_sections)
            fb2 = re.findall(r"(?m)^\s{0,3}##\s+(.+)$", fallback)
            fb_body = [t.strip() for t in fb2 if t and t.strip().lower() not in disallowed]
            for h in fb_body:
                if len(set([b.lower() for b in body])) >= 3:
                    break
                if h.lower() in set([b.lower() for b in body]):
                    continue
                bullets = cls._outline_seed_bullets(topic, h, 3)
                bullet_lines = "\n".join([f"- {b}" for b in bullets]) if bullets else f"- Key point about {topic}"
                text = text.rstrip() + f"\n\n## {h}\n{bullet_lines}\n"
                body.append(h)
        def ensure_bullets(heading: str, min_bullets: int = 3) -> None:
            nonlocal text
            m = re.search(rf"(?im)^\s{{0,3}}#{{2,6}}{ws}{re.escape(heading)}\b.*$", text)
            if not m:
                return
            start = m.end()
            nxt = re.search(r"(?m)^\s{0,3}#{1,6}\s+.+$", text[start:])
            end = start + (nxt.start() if nxt else len(text[start:]))
            chunk = text[start:end]
            lines = chunk.splitlines()
            bullet_lines = [ln.rstrip() for ln in lines if re.match(r"^\s*[-*]\s+.+$", ln)]
            other_lines = [ln.strip() for ln in lines if ln.strip() and not re.match(r"^\s*[-*]\s+.+$", ln)]
            extracted: List[str] = []
            if other_lines:
                blob = re.sub(r"\s+", " ", " ".join(other_lines)).strip()
                parts = [p.strip(" -–—:;,.") for p in re.split(r"(?<=[.!?])\s+", blob) if p.strip()]
                extracted = [p for p in parts if len(p.split()) >= 4][: max(0, min_bullets - len(bullet_lines))]
            if len(bullet_lines) < min_bullets:
                missing = min_bullets - len(bullet_lines) - len(extracted)
                extracted.extend(cls._outline_seed_bullets(topic, heading, max(0, missing)))
            rebuilt = ""
            kept = bullet_lines[:]
            kept.extend([f"- {e[:160].strip()}" for e in extracted if e.strip()])
            if kept:
                rebuilt = "\n" + "\n".join([ln if re.match(r"^\s*[-*]\s+", ln) else f"- {ln}" for ln in kept]) + "\n"
            text = text[:start] + rebuilt + text[end:]
        for h in ("Abstract", "Introduction", "Conclusion", "Key takeaways"):
            ensure_bullets(h, min_bullets=3 if h != "Key takeaways" else 4)
        seen_body = set()
        for h in body:
            key = str(h or "").strip().lower()
            if not key or key in seen_body:
                continue
            seen_body.add(key)
            ensure_bullets(str(h or "").strip(), min_bullets=3)
        return text.strip()

    @staticmethod
    def _extract_report_user_request(summary: str) -> str:
        text = str(summary or "").strip()
        if not text:
            return ""
        m = re.search(r"(?is)\buser request:\s*(.+?)(?:\n\s*\n|$)", text)
        if m:
            return str(m.group(1) or "").strip()
        return ""

    @staticmethod
    def _extract_report_research_notes(summary: str) -> str:
        text = str(summary or "").strip()
        if not text:
            return ""
        m = re.search(r"(?is)\blive web research notes:\s*(.+)$", text)
        if m:
            return str(m.group(1) or "").strip()
        return ""

    @staticmethod
    def _looks_like_structured_essay_request(user_request: str) -> bool:
        t = str(user_request or "").lower()
        if not t:
            return False
        if "include" in t and ("abstract" in t or "introduction" in t or "conclusion" in t):
            return True
        if "essay" in t and ("title" in t or "abstract" in t):
            return True
        return False

    @staticmethod
    def _infer_report_topic(title: str, user_request: str) -> str:
        t = str(user_request or "").strip()
        m = re.search(r"(?i)\b(?:about|on|regarding)\s+([^.\n]+)", t)
        if m:
            cand = str(m.group(1) or "").strip()
            cand = re.sub(r"(?i)\bwith\b.*$", "", cand).strip()
            cand = re.sub(r"(?i)\bincluding\b.*$", "", cand).strip()
            cand = re.sub(r"(?i)\binclude\b.*$", "", cand).strip()
            cand = cand.strip(" -:.,")
            if cand:
                return cand
        base = str(title or "").strip()
        base = re.sub(r"(?i)\b(report|essay|summary|document|brief)\b", " ", base)
        base = re.sub(r"\s+", " ", base).strip(" -:.,")
        return base or "the requested topic"

    @staticmethod
    def _report_has_placeholders(md: str) -> bool:
        text = str(md or "")
        if not text:
            return True
        lowered = text.lower()
        if "[your name]" in lowered or "[author name]" in lowered:
            return True
        if "dr. jane doe" in lowered:
            return True
        if re.search(r"\[[^\]]*name[^\]]*\]", text, flags=re.IGNORECASE):
            return True
        return False

    @staticmethod
    def _strip_instruction_leakage(md: str) -> str:
        text = str(md or "")
        if not text:
            return ""
        banned_substrings = (
            "include:",
            "user request:",
            "hard requirements",
            "output format requirements",
            "required structure",
            "do not include",
            "do not output",
            "keep it concise",
            "well-structured",
            "write a comprehensive",
            "write an essay",
            "create a structured outline",
        )
        out_lines: List[str] = []
        for ln in text.splitlines():
            low = ln.strip().lower()
            if not low:
                out_lines.append(ln)
                continue
            if any(s in low for s in banned_substrings):
                continue
            if re.match(r"^\s*[-*]\s*(title|abstract|introduction|conclusion|key takeaways)\s*[-:]*\s*$", low):
                continue
            if re.match(r"^\s*[-*]\s*(title|abstract|introduction|conclusion|key takeaways)\b\s*-+\s*.*$", low):
                continue
            out_lines.append(ln)
        cleaned = "\n".join(out_lines)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
        return cleaned

    @staticmethod
    def _report_has_instruction_leakage(md: str) -> bool:
        text = str(md or "")
        if not text:
            return True
        lowered = text.lower()
        banned_markers = (
            "include:",
            "user request:",
            "hard requirements",
            "output format requirements",
            "required structure",
            "keep it concise",
            "well-structured",
            "write a comprehensive",
            "write an essay",
            "create a structured outline",
        )
        if any(m in lowered for m in banned_markers):
            return True
        if re.search(r"(?im)^\s*[-*]\s*(title|abstract|introduction|conclusion|key takeaways)\s*[-:]*\s*$", text):
            return True
        if re.search(r"(?im)^\s*[-*]\s*(title|abstract|introduction|conclusion|key takeaways)\b\s*-+\s*.*$", text):
            return True
        return False

    @staticmethod
    def _report_has_excessive_repetition(md: str) -> bool:
        text = str(md or "")
        if not text:
            return True
        lines = []
        for ln in text.splitlines():
            stripped = re.sub(r"\s+", " ", ln.strip().lower())
            if not stripped:
                continue
            if stripped.startswith("#"):
                continue
            if len(stripped) < 18:
                continue
            lines.append(stripped)
        if not lines:
            return False
        freq: Dict[str, int] = {}
        for ln in lines:
            freq[ln] = freq.get(ln, 0) + 1
        if any(c >= 3 for c in freq.values()):
            return True
        if len(lines) >= 20:
            unique_ratio = len(freq) / float(len(lines))
            if unique_ratio < 0.65:
                return True
        tokens = [t for t in re.findall(r"[a-z0-9']+", text.lower()) if t]
        if len(tokens) >= 240:
            grams: Dict[str, int] = {}
            for i in range(0, len(tokens) - 5):
                g = " ".join(tokens[i : i + 5])
                grams[g] = grams.get(g, 0) + 1
            if grams and max(grams.values()) >= 6:
                return True
        return False

    @staticmethod
    def _draft_quality_scores(md: str, topic_hint: str) -> Dict[str, int]:
        text = str(md or "")
        structure = 0
        relevance = 0
        clarity = 10
        if re.search(r"(?m)^\s{0,3}#\s+.+$", text):
            structure += 2
        ws = r"[ \t\u00A0]*"
        for sec in ("Abstract", "Introduction", "Conclusion", "Key takeaways"):
            if re.search(rf"(?im)^\s{{0,3}}#{{2,6}}{ws}{re.escape(sec)}\b", text):
                structure += 2
        structure = min(10, structure)
        if ActionDispatcher._report_mentions_topic(text, topic_hint):
            relevance = 8
        if not ActionDispatcher._report_is_too_generic(text, topic_hint):
            relevance = min(10, relevance + 2)
        if ActionDispatcher._report_has_instruction_leakage(text):
            clarity -= 4
        if ActionDispatcher._report_has_excessive_repetition(text):
            clarity -= 3
        if ActionDispatcher._report_has_placeholders(text):
            clarity -= 5
        clarity = max(0, min(10, clarity))
        return {"structure": structure, "relevance": relevance, "clarity": clarity}

    @staticmethod
    def _report_has_required_structure(md: str) -> bool:
        text = str(md or "")
        if not text:
            return False
        lowered = text.lower()
        if not re.search(r"(?m)^\s{0,3}#\s+.+$", text):
            return False
        ws = r"[ \t\u00A0]*"
        def has_heading(name: str) -> bool:
            return bool(re.search(rf"(?im)^\s{{0,3}}#{{2,6}}{ws}{re.escape(name)}\b", text))
        needed = ["Abstract", "Introduction", "Conclusion", "Key takeaways"]
        if not all(has_heading(n) for n in needed):
            return False
        words = re.findall(r"[A-Za-z0-9']+", text)
        if len(words) < 350:
            return False
        def section_text(name: str) -> str:
            m = re.search(rf"(?im)^\s{{0,3}}#{{2,6}}{ws}{re.escape(name)}\b.*$", text)
            if not m:
                return ""
            start = m.end()
            nxt = re.search(r"(?m)^\s{0,3}#{1,6}\s+.+$", text[start:])
            end = start + (nxt.start() if nxt else len(text[start:]))
            return text[start:end].strip()
        abstract_words = len(re.findall(r"[A-Za-z0-9']+", section_text("Abstract")))
        intro_words = len(re.findall(r"[A-Za-z0-9']+", section_text("Introduction")))
        concl_words = len(re.findall(r"[A-Za-z0-9']+", section_text("Conclusion")))
        if abstract_words < 35 or intro_words < 35 or concl_words < 25:
            return False
        kt = section_text("Key takeaways")
        kt_bullets = len(re.findall(r"(?m)^\s*[-*]\s+.+$", kt))
        kt_words = len(re.findall(r"[A-Za-z0-9']+", kt))
        if kt_bullets < 4 and kt_words < 25:
            return False
        lvl2 = re.findall(r"(?m)^\s{0,3}##\s+(.+)$", text)
        if len(lvl2) < 5:
            return False
        disallowed = {"abstract", "introduction", "conclusion", "key takeaways", "references", "sources", "title"}
        lvl2_titles = [t.strip().lower() for t in lvl2]
        body_lvl2 = [t for t in lvl2_titles if t and t not in disallowed]
        if len(set(body_lvl2)) < 3:
            lvl3 = re.findall(r"(?m)^\s{0,3}###\s+(.+)$", text)
            lvl3_titles = [t.strip().lower() for t in lvl3]
            body_lvl3 = [t for t in lvl3_titles if t and t not in disallowed]
            if len(set(body_lvl3)) < 3:
                return False
        if "key takeaways" not in lowered:
            return False
        return True

    @staticmethod
    def _report_missing_sections(md: str) -> List[str]:
        text = str(md or "")
        if not text:
            return ["Title", "Abstract", "Introduction", "Conclusion", "Key takeaways"]
        missing: List[str] = []
        if not re.search(r"(?m)^\s{0,3}#\s+.+$", text):
            missing.append("Title")
        ws = r"[ \t\u00A0]*"
        for sec in ("Abstract", "Introduction", "Conclusion", "Key takeaways"):
            if not re.search(rf"(?im)^\s{{0,3}}#{{2,6}}{ws}{re.escape(sec)}\b", text):
                missing.append(sec)
        return missing

    @staticmethod
    def _report_incomplete_sections(md: str) -> List[str]:
        text = str(md or "")
        if not text:
            return []
        ws = r"[ \t\u00A0]*"
        matches = list(re.finditer(rf"(?m)^\s{{0,3}}(#{{1,6}}){ws}(.+?)\s*$", text))
        if not matches:
            return []

        def norm(name: str) -> str:
            return re.sub(r"[^a-z0-9]+", " ", str(name or "").lower()).strip()

        def count_sentences(block: str) -> int:
            cleaned = re.sub(r"(?m)^\s*[-*]\s+", "", str(block or "")).strip()
            return len(re.findall(r"[.!?](?:\s|$)", cleaned))

        def words(block: str) -> int:
            return len(re.findall(r"[A-Za-z0-9']+", str(block or "")))

        disallowed = {"abstract", "introduction", "conclusion", "key takeaways", "references", "sources", "title"}
        sections: List[Tuple[str, str, int]] = []
        for i, m in enumerate(matches):
            level = len(m.group(1) or "")
            name = str(m.group(2) or "").strip()
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[start:end].strip()
            sections.append((name, body, level))

        incomplete: List[str] = []
        for name, body, level in sections:
            n = norm(name)
            if level == 1:
                continue
            if n in ("key takeaways",):
                bullets = re.findall(r"(?m)^\s*[-*]\s+.+$", body)
                if len(bullets) < 4:
                    incomplete.append("Key takeaways")
                continue
            if n in ("abstract", "introduction", "conclusion") or (level == 2 and n not in disallowed):
                s = count_sentences(body)
                w = words(body)
                if s < 2 and w < 35:
                    incomplete.append(name)
        seen: List[str] = []
        out: List[str] = []
        for sec in incomplete:
            key = norm(sec)
            if key and key not in seen:
                seen.append(key)
                out.append(sec if sec[0].isupper() else sec.title())
        return out

    @staticmethod
    def _report_is_too_generic(md: str, topic_hint: str) -> bool:
        text = str(md or "")
        if not text:
            return True
        lowered = text.lower()
        words = re.findall(r"[A-Za-z0-9']+", text)
        if len(words) < 250:
            return True
        generic_phrases = (
            "in today's world",
            "this essay will",
            "various aspects",
            "it is important to note",
            "many people believe",
            "throughout history",
        )
        hits = sum(1 for p in generic_phrases if p in lowered)
        if hits >= 2:
            return True
        topic = str(topic_hint or "").strip().lower()
        if topic:
            topic_words = [w for w in re.findall(r"[a-z0-9]+", topic) if w not in ("a", "an", "the", "of", "and", "or")]
            if topic_words and sum(1 for w in topic_words if w in lowered) < max(1, min(3, len(topic_words))):
                return True
        return False

    @staticmethod
    def _normalize_draft_markdown(md: str) -> str:
        text = str(md or "").strip()
        if not text:
            return ""
        ws = r"[ \t\u00A0]*"
        if not re.search(r"(?m)^\s{0,3}#\s+.+$", text):
            m = re.search(rf"(?m)^\s{{0,3}}##{ws}Title{ws}[:\\-]?{ws}(.+)$", text)
            if m:
                title = str(m.group(1) or "").strip()
                text = re.sub(rf"(?m)^\s{{0,3}}##{ws}Title{ws}[:\\-]?{ws}.+$", f"# {title}", text, count=1)
            else:
                m2 = re.search(r"(?m)^\s{0,3}##\s+(.+)$", text)
                if m2:
                    title2 = str(m2.group(1) or "").strip()
                    text = re.sub(r"(?m)^\s{0,3}##\s+.+$", f"# {title2}", text, count=1)
        return text

    @staticmethod
    def _draft_validation_failures(md: str, topic_hint: str) -> List[str]:
        failures: List[str] = []
        if not str(md or "").strip():
            return ["missing output"]
        if ActionDispatcher._report_has_placeholders(md):
            failures.append("contains placeholders/template leakage")
        if ActionDispatcher._report_has_instruction_leakage(md):
            failures.append("instruction leakage (echoed prompt/instructions)")
        if ActionDispatcher._report_has_excessive_repetition(md):
            failures.append("excessive repetition")
        if not ActionDispatcher._report_mentions_topic(md, topic_hint):
            failures.append("off-topic or weak topic anchoring")
        missing = ActionDispatcher._report_missing_sections(md)
        if missing:
            failures.append("missing sections: " + ", ".join(missing))
        incomplete = ActionDispatcher._report_incomplete_sections(md)
        if incomplete:
            failures.append("incomplete sections: " + ", ".join(incomplete))
        if not ActionDispatcher._report_has_required_structure(md):
            failures.append("structure/length requirements not met")
        if ActionDispatcher._report_is_too_generic(md, topic_hint):
            failures.append("too generic or too short")
        scores = ActionDispatcher._draft_quality_scores(md, topic_hint)
        if scores.get("structure", 0) < 8 or scores.get("relevance", 0) < 7 or scores.get("clarity", 0) < 7:
            failures.append("quality score below threshold")
        return failures

    @staticmethod
    def _report_mentions_topic(md: str, topic_hint: str) -> bool:
        text = str(md or "").lower()
        topic = str(topic_hint or "").strip().lower()
        if not text or not topic:
            return False
        token = re.sub(r"[^a-z0-9]+", " ", topic).strip().split(" ")[0:2]
        key = " ".join([w for w in token if w and w not in ("a", "an", "the", "of", "and", "or")]).strip()
        if not key:
            key = topic.split(" ")[0]
        if not key:
            return False
        return key in text

    def _rewrite_report_until_valid(self, md: str, title: str, user_request: str, topic_hint: str, research_notes: str) -> str:
        candidate = str(md or "").strip()
        if not candidate:
            candidate = ""
        for _ in range(2):
            if (
                candidate
                and self._report_has_required_structure(candidate)
                and self._report_mentions_topic(candidate, topic_hint)
                and not self._report_has_placeholders(candidate)
                and not self._report_is_too_generic(candidate, topic_hint)
            ):
                return candidate
            if not self._llm_generator:
                break
            problems = []
            if not candidate:
                problems.append("missing output")
            if not self._report_has_required_structure(candidate):
                problems.append("missing required section headings/structure")
            if not self._report_mentions_topic(candidate, topic_hint):
                problems.append("off-topic content")
            if self._report_has_placeholders(candidate):
                problems.append("contains placeholders or template leakage")
            if candidate and self._report_is_too_generic(candidate, topic_hint):
                problems.append("too generic or too short; needs more specific detail")
            fix_prompt = (
                "Rewrite the document to strictly satisfy the user request.\n\n"
                f"Topic: {topic_hint}\n"
                f"Problems to fix: {', '.join(problems) if problems else 'unknown'}\n\n"
                "Hard requirements:\n"
                "- Must be about the topic.\n"
                "- Must include headings: Title, Abstract, Introduction, 3–5 body sections, Conclusion, Key takeaways.\n"
                "- No placeholders or sample-paper metadata.\n"
                "- Make the content specific (use concrete mechanisms, examples, and distinctions that fit the topic, not generic filler).\n"
                "- Ensure each required section has substantive length (not one-line stubs).\n"
                "- Keep it concise.\n\n"
                f"User request:\n{user_request}\n\n"
                f"Research notes (may be irrelevant):\n{research_notes}\n\n"
                "Current draft:\n"
                f"{candidate}"
            )
            try:
                candidate = str(self._llm_generator(fix_prompt, None) or "").strip()
            except Exception:
                candidate = ""
        if candidate and self._report_has_required_structure(candidate) and self._report_mentions_topic(candidate, topic_hint) and not self._report_has_placeholders(candidate):
            return candidate
        return candidate

    # Words that are common in search-style queries ("latest SpaceX news",
    # "recent updates on X") but describe freshness/framing rather than the
    # actual topic -- requiring one of these specific words to appear
    # verbatim in a correct, on-topic briefing is nonsensical (a briefing
    # about a launch doesn't need to literally say "latest" to be about the
    # launch). Confirmed live: a fully correct, on-topic briefing about
    # "SpaceX Starship" was rejected as invalid because the query "latest
    # SpaceX Starship launch news" starts with "latest" and the old check
    # only ever looked at the query's first word.
    _TOPIC_CHECK_STOPWORDS = frozenset({
        "latest", "recent", "recently", "current", "currently", "new",
        "newest", "today", "now", "update", "updates", "news", "the", "a",
        "an", "of", "for", "on", "in", "to", "and", "or", "what", "is",
        "are", "about", "find", "search", "look", "tell", "me",
    })

    @classmethod
    def _research_briefing_is_valid(cls, query: str, result: str, source_urls: List[str]) -> bool:
        q = str(query or "").strip().lower()
        text = str(result or "").strip()
        if not q or not text:
            return False
        lowered = text.lower()
        if not ("overview" in lowered and "sources" in lowered and "key findings" in lowered):
            return False
        if not any(url in text for url in list(source_urls or [])):
            return False
        # Require at least one substantive (non-freshness-word) query term
        # to appear, instead of hard-requiring the query's literal first
        # word -- that word is very often a temporal/framing modifier like
        # "latest", not the actual subject.
        query_words = [
            w for w in re.findall(r"[a-z0-9]+", q)
            if len(w) > 2 and w not in cls._TOPIC_CHECK_STOPWORDS
        ]
        if query_words and not any(w in lowered for w in query_words):
            return False
        if "[your name]" in lowered or "[author name]" in lowered or "student style" in lowered:
            return False
        return True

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

    def _handle_desktop(self, action, params, intent: Optional[str] = None):
        """Handle desktop action with smart fallback support."""
        # Define primary action based on action type
        primary_result = self._execute_desktop_action(action, params)
        
        # Check if primary action failed and smart fallback is available
        if self._should_use_fallback(primary_result, action):
            fallback_result = self._try_smart_fallback("desktop", action, params, primary_result, intent)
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
        elif action == "open_url" or action == "open_page":
            url = params.get("url") or params.get("query")
            return self.desktop.open_url(url)
        elif action == "search":
            return self.desktop.search(params.get("query"), params.get("browser"))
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
        elif action == "create_note":
            return self.desktop.create_note(params.get("title"), params.get("body", ""))
        elif action == "create_email_draft":
            return self.desktop.create_email_draft(params.get("to"), params.get("subject"), params.get("body", ""))
        elif action == "send_email":
            return self.desktop.send_email(params.get("to"), params.get("subject"), params.get("body", ""))
        elif action == "send_imessage":
            return self.desktop.send_imessage(params.get("to"), params.get("message"))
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
            self._handle_browser("open_page", {"url": url})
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
        intent: Optional[str] = None,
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
                user_intent=intent,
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
                fmt = str(params.get("format", "") or "pdf").upper()
                return f"Skill: write_report '{params.get('title', '')}' as {fmt}"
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
