from typing import List, Optional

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
