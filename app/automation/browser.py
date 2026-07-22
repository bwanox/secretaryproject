from typing import Any, List, Optional
import os
import subprocess
import sys
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

try:
    from playwright.sync_api import sync_playwright

    _PLAYWRIGHT_IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:
    sync_playwright = None  # type: ignore
    _PLAYWRIGHT_IMPORT_ERROR = exc

_PLAYWRIGHT_INSTALL_ATTEMPTED = False

class BrowserManager:
    """
    Controls a headed browser using Playwright. All actions are visible to the user.
    """
    def __init__(self, user_data_dir: str = "./browser_profile"):
        if sync_playwright is None:
            raise RuntimeError(f"Playwright is not installed: {_PLAYWRIGHT_IMPORT_ERROR}")
        self.user_data_dir = user_data_dir
        self.playwright = sync_playwright().start()
        self.browser: Optional[Any] = None
        self.page: Optional[Any] = None
        self._launch_browser()

    def _launch_browser(self):
        global _PLAYWRIGHT_INSTALL_ATTEMPTED
        launch_kwargs = {
            "user_data_dir": self.user_data_dir,
            "headless": False,
        }
        try:
            self.browser = self.playwright.chromium.launch_persistent_context(**launch_kwargs)
        except Exception as exc:
            text = str(exc)
            if "Executable doesn't exist" not in text:
                raise
            # Fallback for environments without downloaded Playwright Chromium:
            # try system-installed Chrome before failing hard.
            try:
                self.browser = self.playwright.chromium.launch_persistent_context(
                    **launch_kwargs,
                    channel="chrome",
                )
            except Exception as fallback_exc:
                if not _PLAYWRIGHT_INSTALL_ATTEMPTED:
                    _PLAYWRIGHT_INSTALL_ATTEMPTED = True
                    try:
                        subprocess.run(
                            [sys.executable, "-m", "playwright", "install", "chromium"],
                            check=False,
                            capture_output=True,
                            timeout=240,
                        )
                        self.browser = self.playwright.chromium.launch_persistent_context(**launch_kwargs)
                    except Exception:
                        self.browser = None
                if self.browser is None:
                    raise RuntimeError(
                        "Playwright browser is unavailable. Install Chromium with "
                        "'python -m playwright install chromium' (or 'playwright install'). "
                        f"Original error: {text}. Fallback error: {fallback_exc}"
                    ) from fallback_exc
        self.page = self.browser.new_page()

    def open_page(self, url: str):
        if self.page is None:
            return "Error opening page: browser page is not initialized."
        try:
            self.page.goto(url)
            return f"Opened page: {url}"
        except Exception as e:
            return f"Error opening page: {e}"

    def scrape(
        self,
        url: Optional[str] = None,
        fields: Optional[dict] = None,
        item_selector: Optional[str] = None,
        max_items: int = 50,
        follow_links_selector: Optional[str] = None,
        max_pages: int = 1,
    ) -> str:
        if self.page is None:
            return "Error scraping: browser page is not initialized."
        try:
            if url:
                self.page.goto(url)
            items: list = []
            def _extract_on_page():
                return self.page.evaluate(
                    """({fields, itemSelector, maxItems}) => {
  const norm = (s) => (s ?? '').toString().trim();
  const takeText = (el) => norm(el?.innerText || el?.textContent || el?.value || '');
  const takeFirst = (root, sel) => {
    try { return takeText(root.querySelector(sel)); } catch (_) { return ''; }
  };
  const out = [];
  if (itemSelector) {
    const nodes = Array.from(document.querySelectorAll(itemSelector)).slice(0, Math.max(1, maxItems));
    for (const n of nodes) {
      if (fields && typeof fields === 'object') {
        const rec = {};
        for (const [key, sel] of Object.entries(fields)) {
          rec[key] = takeFirst(n, sel);
        }
        out.push(rec);
      } else {
        out.push({ text: takeText(n) });
      }
      if (out.length >= maxItems) break;
    }
  } else {
    if (fields && typeof fields === 'object') {
      const rec = {};
      for (const [key, sel] of Object.entries(fields)) {
        rec[key] = takeFirst(document, sel);
      }
      out.push(rec);
    } else {
      const body = document.querySelector('body');
      out.push({ text: takeText(body) });
    }
  }
  return out;
}""",
                    {"fields": fields or {}, "itemSelector": item_selector or "", "maxItems": int(max_items or 50)},
                )
            first_page_items = _extract_on_page()
            if isinstance(first_page_items, list):
                items.extend(first_page_items)
            visited = set()
            if follow_links_selector and int(max_pages or 1) > 1:
                try:
                    links = self.page.eval_on_selector_all(
                        follow_links_selector,
                        "els => els.map(e => e.href || e.getAttribute('href') || '').filter(Boolean)",
                    )
                except Exception:
                    links = []
                unique_links = []
                for href in links:
                    if not href:
                        continue
                    if href.startswith("/"):
                        try:
                            from urllib.parse import urljoin
                            href = urljoin(self.page.url, href)
                        except Exception:
                            pass
                    key = href.strip()
                    if key and key not in visited:
                        visited.add(key)
                        unique_links.append(key)
                for href in unique_links[: max(0, int(max_pages) - 1)]:
                    try:
                        self.page.goto(href)
                        page_items = _extract_on_page()
                        if isinstance(page_items, list):
                            items.extend(page_items)
                    except Exception:
                        continue
            result = {
                "url": self.page.url if self.page else (url or ""),
                "count": len(items),
                "items": items,
            }
            import json as _json
            return _json.dumps(result, ensure_ascii=False)
        except Exception as e:
            return f"Error scraping: {e}"

    def extract_content(self, selector: str = "body") -> str:
        if self.page is None:
            return "Error extracting content: browser page is not initialized."
        try:
            return self.page.inner_text(selector)
        except Exception as e:
            return f"Error extracting content: {e}"

    def click_selector(self, selector: str):
        if self.page is None:
            return "Error clicking selector: browser page is not initialized."
        try:
            self.page.click(selector)
            return "Clicked successfully."
        except Exception as e:
            return f"Error clicking selector: {e}"

    def click_first_href_containing(self, substring: str, timeout_ms: int = 25000) -> str:
        """
        Click the first <a href> whose URL (or Google /url?q= redirect target) contains *substring*.
        Prefer organic results (#rso / #search) so header/footer links are skipped when possible.
        """
        if self.page is None:
            return "Error: browser page is not initialized."
        needle = (substring or "").strip().lower()
        if not needle:
            return "Error: empty substring"
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=min(int(timeout_ms), 30000))
        except Exception:
            pass
        try:
            clicked = self.page.evaluate(
                """(needle) => {
                  const n = needle.toLowerCase();
                  function matches(href) {
                    if (!href) return false;
                    const h = href.toLowerCase();
                    if (h.includes(n)) return true;
                    if (h.includes('/url?') || (h.includes('google.') && h.includes('url?'))) {
                      try {
                        const abs = h.startsWith('http') ? h : (window.location.origin + (h.startsWith('/') ? h : '/' + h));
                        const u = new URL(abs);
                        const q = (u.searchParams.get('q') || u.searchParams.get('url') || '').toLowerCase();
                        if (q.includes(n)) return true;
                      } catch (e) {}
                    }
                    return false;
                  }
                  const roots = [];
                  const rso = document.querySelector('#rso');
                  const sr = document.querySelector('#search');
                  if (rso) roots.push(rso);
                  if (sr) roots.push(sr);
                  if (!roots.length) roots.push(document.body);
                  for (const root of roots) {
                    const anchors = root.querySelectorAll('a[href]');
                    for (let i = 0; i < anchors.length; i++) {
                      const href = anchors[i].getAttribute('href') || '';
                      if (matches(href)) {
                        anchors[i].click();
                        return true;
                      }
                    }
                  }
                  return false;
                }""",
                needle,
            )
        except Exception as e:
            return f"Error resolving link: {e}"
        if not clicked:
            return "Error: no anchor found whose href matches substring (including Google redirect URLs)"
        return "Clicked first matching link."

    def click_text(self, text: str):
        if self.page is None:
            return "Error clicking text: browser page is not initialized."
        try:
            text = str(text or "").strip()
            if not text:
                return "Error clicking text: empty text"
            try:
                locator = self.page.get_by_role("button", name=text)
                if locator.count() > 0:
                    locator.first.click()
                    return "Clicked button successfully."
            except Exception:
                pass
            try:
                locator = self.page.get_by_text(text, exact=True)
                if locator.count() > 0:
                    locator.first.click()
                    return "Clicked text successfully."
            except Exception:
                pass
            return f"Error clicking text: element '{text}' not found."
        except Exception as e:
            return f"Error clicking text: {e}"

    def fill_field(self, field: str, value: str):
        if self.page is None:
            return "Error filling field: browser page is not initialized."
        try:
            field = str(field or "").strip()
            if not field:
                return "Error filling field: empty field"
            val = str(value or "")

            candidates = []
            try:
                candidates.append(self.page.get_by_label(field))
            except Exception:
                pass
            try:
                candidates.append(self.page.get_by_placeholder(field))
            except Exception:
                pass
            try:
                candidates.append(self.page.get_by_role("textbox", name=field))
            except Exception:
                pass
            try:
                candidates.append(
                    self.page.locator(
                        f"input[name='{field}'], input[id='{field}'], textarea[name='{field}'], textarea[id='{field}']"
                    )
                )
            except Exception:
                pass

            for locator in candidates:
                try:
                    if locator and locator.count() > 0:
                        locator.first.fill(val)
                        return "Filled field successfully."
                except Exception:
                    continue
            return f"Error filling field: could not find field '{field}'."
        except Exception as e:
            return f"Error filling field: {e}"

    def press_key(self, key: str):
        if self.page is None:
            return "Error pressing key: browser page is not initialized."
        try:
            k = str(key or "").strip()
            if not k:
                return "Error pressing key: empty key"
            self.page.keyboard.press(k)
            return f"Pressed key: {k}"
        except Exception as e:
            return f"Error pressing key: {e}"

    def set_file_input(self, path: str, field: Optional[str] = None, selector: Optional[str] = None):
        if self.page is None:
            return "Error uploading file: browser page is not initialized."
        try:
            file_path = str(path or "").strip()
            if not file_path:
                return "Error uploading file: empty path"
            if not os.path.exists(file_path):
                return f"Error uploading file: file not found at {file_path}"

            target_selector = str(selector or "").strip()
            field_label = str(field or "").strip()

            locator = None
            if target_selector:
                locator = self.page.locator(target_selector)
            else:
                if field_label:
                    try:
                        locator = self.page.get_by_label(field_label)
                    except Exception:
                        locator = None
                if locator is None and field_label:
                    try:
                        locator = self.page.locator(
                            f"input[type='file'][name='{field_label}'], input[type='file'][id='{field_label}']"
                        )
                    except Exception:
                        locator = None
                if locator is None:
                    locator = self.page.locator("input[type='file']")

            if locator is None or locator.count() == 0:
                return "Error uploading file: file input not found."
            locator.first.set_input_files(file_path)
            return "File uploaded successfully."
        except Exception as e:
            return f"Error uploading file: {e}"

    def get_dom_summary(self, max_items: int = 30) -> dict:
        if self.page is None:
            return {}
        try:
            summary = self.page.evaluate(
                """(maxItems) => {
  const norm = (s) => (s || '').toString().trim();
  const uniq = (arr) => {
    const out = [];
    const seen = new Set();
    for (const v of arr) {
      const t = norm(v);
      const key = t.toLowerCase();
      if (!t || seen.has(key)) continue;
      seen.add(key);
      out.push(t);
      if (out.length >= maxItems) break;
    }
    return out;
  };

  const textOf = (el) => {
    if (!el) return '';
    return (
      el.innerText ||
      el.textContent ||
      el.value ||
      el.getAttribute('aria-label') ||
      el.getAttribute('name') ||
      el.getAttribute('id') ||
      ''
    );
  };

  const buttons = uniq([
    ...document.querySelectorAll('button, input[type=submit], input[type=button], [role="button"]')
  ].map(textOf));

  const inputs = uniq([
    ...document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]), textarea, [role="textbox"]')
  ].map((el) => el.placeholder || el.getAttribute('aria-label') || el.name || el.id || el.type || ''));

  const links = uniq([
    ...document.querySelectorAll('a[href], [role="link"]')
  ].map(textOf));

  const headings = uniq([
    ...document.querySelectorAll('h1, h2, h3')
  ].map(textOf));

  return {
    url: location.href,
    title: document.title || '',
    buttons,
    inputs,
    links,
    headings,
  };
}""",
                max(5, int(max_items or 30)),
            )
            if isinstance(summary, dict):
                return summary
            return {}
        except Exception:
            try:
                return {
                    "url": getattr(self.page, "url", ""),
                    "title": self.page.title() if self.page else "",
                }
            except Exception:
                return {}

    def get_accessibility_summary(self, max_items: int = 30, max_depth: int = 4) -> dict:
        if self.page is None:
            return {}
        try:
            snapshot = self.page.accessibility.snapshot()
        except Exception:
            snapshot = None
        if not snapshot:
            return {}

        buckets = {
            "buttons": [],
            "inputs": [],
            "links": [],
            "headings": [],
        }

        def _add(bucket: str, name: str) -> None:
            if not name:
                return
            key = name.strip().lower()
            if not key:
                return
            if key in [v.lower() for v in buckets[bucket]]:
                return
            buckets[bucket].append(name.strip())

        def _walk(node: dict, depth: int = 0) -> None:
            if depth > max_depth:
                return
            role = str(node.get("role") or "").lower()
            name = str(node.get("name") or node.get("value") or "").strip()
            if role in ("button", "switch"):
                _add("buttons", name)
            elif role in ("textbox", "combobox", "searchbox"):
                _add("inputs", name)
            elif role == "link":
                _add("links", name)
            elif role == "heading":
                _add("headings", name)

            for child in node.get("children", []) or []:
                if sum(len(v) for v in buckets.values()) >= max_items:
                    return
                _walk(child, depth + 1)

        _walk(snapshot, 0)
        return buckets

    @staticmethod
    def _normalize_search_result_href(href: Optional[str]) -> str:
        value = str(href or "").strip()
        if not value:
            return ""
        if value.startswith("//"):
            value = f"https:{value}"
        parsed = urlparse(value)
        if value.startswith("/url?") or (parsed.netloc and "google." in parsed.netloc.lower() and parsed.path == "/url"):
            query = parse_qs(parsed.query or "")
            target = query.get("q") or query.get("url") or []
            value = unquote(str(target[0] or "").strip()) if target else ""
            if not value:
                return ""
            parsed = urlparse(value)
        if not value.startswith(("http://", "https://")):
            return ""
        host = str(parsed.netloc or "").lower()
        if not host:
            return ""
        blocked_hosts = ("google.", "googleusercontent.com", "gstatic.com", "webcache.googleusercontent.com")
        if any(host == blocked or host.endswith(f".{blocked}") for blocked in blocked_hosts):
            return ""
        return value

    def _collect_search_result_urls(self, selectors: List[str], max_results: int = 5) -> List[str]:
        if self.page is None:
            return []
        urls: List[str] = []
        seen = set()
        for selector in selectors:
            try:
                links = self.page.query_selector_all(selector)
            except Exception:
                continue
            for link in links:
                href = ""
                try:
                    href = str(link.get_attribute("href") or "").strip()
                except Exception:
                    href = ""
                normalized = self._normalize_search_result_href(href)
                if not normalized or normalized in seen:
                    continue
                seen.add(normalized)
                urls.append(normalized)
                if len(urls) >= max(1, int(max_results or 5)):
                    return urls
        return urls

    def _try_search_provider(
        self,
        search_url: str,
        selectors: List[str],
        max_results: int = 5,
        consent_selectors: Optional[List[str]] = None,
    ) -> List[str]:
        if self.page is None:
            return []
        try:
            self.page.goto(search_url, wait_until="domcontentloaded", timeout=20000)
        except Exception:
            return []
        for selector in list(consent_selectors or []):
            try:
                locator = self.page.locator(selector)
                if locator.count() > 0:
                    locator.first.click(timeout=2000)
                    break
            except Exception:
                continue
        for selector in selectors:
            try:
                self.page.wait_for_selector(selector, timeout=8000)
                break
            except Exception:
                continue
        return self._collect_search_result_urls(selectors, max_results=max_results)

    def google_search(self, query: str) -> List[str]:
        if self.page is None:
            return ["Error during Google search: browser page is not initialized."]
        clean_query = str(query or "").strip()
        if not clean_query:
            return ["Error during Google search: query is required."]
        try:
            providers = [
                (
                    f"https://www.google.com/search?q={quote_plus(clean_query)}&hl=en",
                    ["#search a", "a h3", "div.yuRUbf a", "div.g a[href]"],
                    [
                        "button:has-text('Accept all')",
                        "button:has-text('I agree')",
                        "button:has-text('Accept')",
                        "form[action*='consent'] button",
                    ],
                ),
                (
                    f"https://duckduckgo.com/?q={quote_plus(clean_query)}&ia=web",
                    ["a[data-testid='result-title-a']", "article h2 a", "a.result__a", "ol li a[href]"],
                    [],
                ),
            ]
            for search_url, selectors, consent_selectors in providers:
                urls = self._try_search_provider(
                    search_url,
                    selectors=selectors,
                    max_results=5,
                    consent_selectors=consent_selectors,
                )
                if urls:
                    return urls
            return [f"Error during web search: no results found for '{clean_query}'."]
        except Exception as e:
            return [f"Error during web search: {e}"]

    def close(self):
        if self.browser:
            self.browser.close()
        if self.playwright:
            self.playwright.stop()
