from typing import Any, Dict, List, Literal, Optional, Union
try:
    from pydantic import BaseModel, Field, ConfigDict

    _PYDANTIC_V2 = True
except Exception:
    from pydantic import BaseModel, Field

    ConfigDict = None
    _PYDANTIC_V2 = False

class BaseAction(BaseModel):
    if _PYDANTIC_V2:
        model_config = ConfigDict(extra="forbid")
    else:
        class Config:
            extra = "forbid"

class OpenApp(BaseAction):
    action: Literal["open_app"]
    application: str = Field(..., description="Name of the application to open")

class FocusApp(BaseAction):
    action: Literal["focus_app"]
    application: str = Field(..., description="Name of the application to focus")

class CloseApp(BaseAction):
    action: Literal["close_app"]
    application: str = Field(..., description="Name of the application to close")

class ClickText(BaseAction):
    action: Literal["click_text"]
    text: str = Field(..., description="Text on the screen to click")

class ClickIcon(BaseAction):
    action: Literal["click_icon"]
    name: str = Field(..., description="Name/description of the icon to click")

class TypeText(BaseAction):
    action: Literal["type_text"]
    text: str = Field(..., description="Text to type")

class PressKey(BaseAction):
    action: Literal["press_key"]
    key: str = Field(..., description="Key to press (e.g., 'enter', 'tab', 'esc')")

class PressHotkey(BaseAction):
    action: Literal["press_hotkey"]
    keys: List[str] = Field(..., description="List of keys to press simultaneously (e.g., ['command', 'c'])")

class Scroll(BaseAction):
    action: Literal["scroll"]
    amount: Union[int, str] = Field(..., description="Amount to scroll (positive for down, negative for up) or direction ('up', 'down')")

class OpenUrl(BaseAction):
    action: Literal["open_url"]
    url: str = Field(..., description="URL to open in the default browser")

class BrowserClickText(BaseAction):
    action: Literal["browser.click_text"]
    text: str = Field(..., description="Visible text to click in the browser")

class BrowserClickSelector(BaseAction):
    action: Literal["browser.click_selector"]
    selector: str = Field(..., description="CSS selector to click in the browser")

class BrowserClickFirstHrefContaining(BaseAction):
    action: Literal["browser.click_first_href_containing"]
    substring: str = Field(..., description="Substring that must appear in the link href (Google /url?q= redirects are decoded)")

class BrowserFillField(BaseAction):
    action: Literal["browser.fill_field"]
    field: str = Field(..., description="Label/placeholder/name of the field to fill")
    value: str = Field(..., description="Value to enter into the field")

class BrowserPressKey(BaseAction):
    action: Literal["browser.press_key"]
    key: str = Field(..., description="Key to press in the browser (e.g., 'Enter')")

class BrowserSetFileInput(BaseAction):
    action: Literal["browser.set_file_input"]
    path: str = Field(..., description="Path of the file to upload")
    field: Optional[str] = Field(None, description="Label/placeholder/name of the file input")
    selector: Optional[str] = Field(None, description="CSS selector for the file input")

class BrowserScrape(BaseAction):
    action: Literal["browser.scrape"]
    url: Optional[str] = Field(None, description="Page URL to open before scraping")
    fields: Optional[Dict[str, str]] = Field(None, description="Map of field name to CSS selector (scoped to item_selector if provided)")
    item_selector: Optional[str] = Field(None, description="CSS selector for repeating item blocks")
    max_items: Optional[int] = Field(50, description="Maximum number of items to extract")
    follow_links_selector: Optional[str] = Field(None, description="CSS selector for links to follow from the first page")
    max_pages: Optional[int] = Field(1, description="Maximum number of pages to visit (including the first)")

class N8nRunWorkflow(BaseAction):
    action: Literal["n8n.run_workflow"]
    workflow: str = Field(..., description="n8n workflow webhook name to execute")
    input: Dict[str, Any] = Field(default_factory=dict, description="Workflow input payload")
    url: Optional[str] = Field(None, description="Optional full webhook URL override")

class PlayMusic(BaseAction):
    action: Literal["play_music"]
    application: Optional[str] = Field(None, description="Music application to control")

class StopMusic(BaseAction):
    action: Literal["stop_music"]
    application: Optional[str] = Field(None, description="Music application to control")

class SetVolume(BaseAction):
    action: Literal["set_volume"]
    level: int = Field(..., description="Volume level (0-100)")

class Wait(BaseAction):
    action: Literal["wait"]
    seconds: float = Field(..., description="Seconds to wait")

class WaitForText(BaseAction):
    action: Literal["wait_for_text"]
    text: str = Field(..., description="Text to wait for visibility")
    timeout: float = Field(10.0, description="Timeout in seconds")

class WaitForApp(BaseAction):
    action: Literal["wait_for_app"]
    app: str = Field(..., description="Application name to wait for focus")
    timeout: float = Field(10.0, description="Timeout in seconds")

class WaitForChange(BaseAction):
    action: Literal["wait_for_change"]
    timeout: float = Field(10.0, description="Timeout in seconds")

class AssertText(BaseAction):
    action: Literal["assert_text"]
    text: str = Field(..., description="Text expected to be visible")

class AssertApp(BaseAction):
    action: Literal["assert_app"]
    app: str = Field(..., description="Application expected to be active")

class IsAppOpen(BaseAction):
    action: Literal["is_app_open"]
    app: str = Field(..., description="Application expected to be running")

class ClickAt(BaseAction):
    action: Literal["click_at"]
    x: int = Field(..., description="X coordinate to click")
    y: int = Field(..., description="Y coordinate to click")

class Screenshot(BaseAction):
    action: Literal["screenshot"]
    filename: Optional[str] = Field(None, description="Optional filename for the screenshot")

class LoginToWebsite(BaseAction):
    action: Literal["login_to_website"]
    url: Optional[str] = Field(None, description="Website URL to log into")
    username: Optional[str] = Field(None, description="Username to use")
    email: Optional[str] = Field(None, description="Email to use")
    password: Optional[str] = Field(None, description="Password to use")
    username_field: Optional[str] = Field(None, description="Label/placeholder for username field")
    password_field: Optional[str] = Field(None, description="Label/placeholder for password field")
    submit_text: Optional[str] = Field(None, description="Button text to submit login")

class DownloadFile(BaseAction):
    action: Literal["download_file"]
    url: Optional[str] = Field(None, description="Direct URL to download")
    link_text: Optional[str] = Field(None, description="Text of the download link/button")
    selector: Optional[str] = Field(None, description="CSS selector for the download link/button")

class SendEmail(BaseAction):
    action: Literal["send_email"]
    to: Optional[str] = Field(None, description="Recipient email address")
    subject: Optional[str] = Field(None, description="Email subject")
    body: Optional[str] = Field(None, description="Email body")
    send: Optional[bool] = Field(False, description="Whether to send immediately")

class PostMessage(BaseAction):
    action: Literal["post_message"]
    text: Optional[str] = Field(None, description="Message text")
    channel: Optional[str] = Field(None, description="Channel or recipient")
    to: Optional[str] = Field(None, description="Recipient (for DMs)")
    app: Optional[str] = Field(None, description="Target app (slack, teams, messages)")

class UploadFile(BaseAction):
    action: Literal["upload_file"]
    path: Optional[str] = Field(None, description="Path to file for upload")
    url: Optional[str] = Field(None, description="Page URL to open before uploading")
    field: Optional[str] = Field(None, description="Label/placeholder for the file input")
    selector: Optional[str] = Field(None, description="CSS selector for the file input")
    submit_text: Optional[str] = Field(None, description="Button text to submit upload")

class FillForm(BaseAction):
    action: Literal["fill_form"]
    url: Optional[str] = Field(None, description="Page URL to open before filling")
    fields: Optional[Dict[str, Any]] = Field(None, description="Field name → value map")
    submit_text: Optional[str] = Field(None, description="Button text to submit form")
    submit: Optional[bool] = Field(False, description="Whether to submit after filling")

class ResetPassword(BaseAction):
    action: Literal["reset_password"]
    url: Optional[str] = Field(None, description="Login page URL")
    email: Optional[str] = Field(None, description="Email to reset")
    username: Optional[str] = Field(None, description="Username to reset")
    link_text: Optional[str] = Field(None, description="Text for the reset/forgot password link")
    submit_text: Optional[str] = Field(None, description="Button text to submit reset")

class Done(BaseAction):
    action: Literal["done"]
    summary: str = Field(..., description="Summary of the completed task")

class Stuck(BaseAction):
    action: Literal["stuck"]
    reason: str = Field(..., description="Reason why the task cannot be completed")

class DriverAction(BaseModel):
    action: str
    if _PYDANTIC_V2:
        model_config = ConfigDict(extra="allow")
    else:
        class Config:
            extra = "allow"

AutomationAction = Union[
    OpenApp, FocusApp, CloseApp, ClickText, ClickIcon, TypeText,
    PressKey, PressHotkey, Scroll, OpenUrl, BrowserClickText, BrowserClickSelector,
    BrowserClickFirstHrefContaining,
    BrowserFillField, BrowserPressKey, BrowserSetFileInput, BrowserScrape, PlayMusic, StopMusic,
    N8nRunWorkflow,
    SetVolume, Wait, WaitForText, WaitForApp, WaitForChange,
    AssertText, AssertApp, IsAppOpen, ClickAt, Screenshot,
    LoginToWebsite, DownloadFile, SendEmail, PostMessage,
    UploadFile, FillForm, ResetPassword,
    Done, Stuck, DriverAction
]
