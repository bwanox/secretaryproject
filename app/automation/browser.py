from typing import List, Optional
import os

from playwright.sync_api import Browser, Page, sync_playwright

class BrowserManager:
    """
    Controls a headed browser using Playwright. All actions are visible to the user.
    """
    def __init__(self, user_data_dir: str = "./browser_profile"):
        self.user_data_dir = user_data_dir
        self.playwright = sync_playwright().start()
        self.browser: Optional[Browser] = None
        self.page: Optional[Page] = None
        self._launch_browser()

    def _launch_browser(self):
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

    def google_search(self, query: str) -> List[str]:
        if self.page is None:
            return ["Error during Google search: browser page is not initialized."]
        try:
            self.open_page("https://www.google.com")
            self.page.fill("input[name='q']", query)
            self.page.keyboard.press("Enter")
            self.page.wait_for_selector("#search")
            links = self.page.query_selector_all("#search a")
            urls = []
            for link in links:
                href = link.get_attribute("href")
                if href and href.startswith("http"):
                    urls.append(href)
                if len(urls) >= 3:
                    break
            return urls
        except Exception as e:
            return [f"Error during Google search: {e}"]

    def close(self):
        if self.browser:
            self.browser.close()
        if self.playwright:
            self.playwright.stop()
