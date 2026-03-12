from typing import Any, Dict, List, Literal, Optional, Union
from pydantic import BaseModel, Field

class BaseAction(BaseModel):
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

class ClickAt(BaseAction):
    action: Literal["click_at"]
    x: int = Field(..., description="X coordinate to click")
    y: int = Field(..., description="Y coordinate to click")

class Screenshot(BaseAction):
    action: Literal["screenshot"]
    filename: Optional[str] = Field(None, description="Optional filename for the screenshot")

class Done(BaseAction):
    action: Literal["done"]
    summary: str = Field(..., description="Summary of the completed task")

class Stuck(BaseAction):
    action: Literal["stuck"]
    reason: str = Field(..., description="Reason why the task cannot be completed")

class DriverAction(BaseModel):
    action: str
    class Config:
        extra = "allow"

AutomationAction = Union[
    OpenApp, FocusApp, CloseApp, ClickText, ClickIcon, TypeText,
    PressKey, PressHotkey, Scroll, OpenUrl, PlayMusic, StopMusic,
    SetVolume, Wait, WaitForText, WaitForApp, WaitForChange,
    AssertText, AssertApp, ClickAt, Screenshot, Done, Stuck, DriverAction
]
