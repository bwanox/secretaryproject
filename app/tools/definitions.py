"""
Concrete tool definitions for the Secretary's native tool calling.

Each tool maps to an existing capability in the secretary system.
Tools are registered with the global `tool_registry` at import time.
"""
from __future__ import annotations

from app.tools.registry import ToolDefinition, register_tool


# ---------------------------------------------------------------------------
# Desktop Automation
# ---------------------------------------------------------------------------

register_tool(ToolDefinition(
    name="run_desktop_automation",
    description=(
        "Execute a desktop automation action on the user's computer. "
        "Can open/close/focus apps, click on text or coordinates, type text, "
        "press keyboard shortcuts, scroll, take screenshots, and more. "
        "Use this when the user asks you to interact with their desktop, "
        "open applications, or control their computer."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "description": (
                    "The automation action to perform. One of: open_app, close_app, "
                    "focus_app, click_text, click_at, type_text, press_hotkey, "
                    "press_key, scroll, take_screenshot, play_music, stop_music, "
                    "set_volume, get_weather, create_reminder, create_calendar_event, "
                    "start_timer, open_file"
                ),
            },
            "application": {
                "type": "string",
                "description": "Application name (for open_app, close_app, focus_app, play_music, stop_music)",
            },
            "text": {
                "type": "string",
                "description": "Text to type or click on (for type_text, click_text)",
            },
            "keys": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Keys for keyboard shortcut (for press_hotkey), e.g. ['command', 'c']",
            },
            "key": {
                "type": "string",
                "description": "Single key to press (for press_key), e.g. 'return', 'escape'",
            },
            "x": {
                "type": "integer",
                "description": "X coordinate for click_at",
            },
            "y": {
                "type": "integer",
                "description": "Y coordinate for click_at",
            },
            "amount": {
                "type": "integer",
                "description": "Scroll amount in pixels (for scroll). Negative = up, positive = down",
            },
            "level": {
                "type": "integer",
                "description": "Volume level 0-100 (for set_volume)",
            },
            "location": {
                "type": "string",
                "description": "Location for get_weather",
            },
            "path": {
                "type": "string",
                "description": "File path (for open_file)",
            },
        },
        "required": ["action"],
    },
    handler_name="desktop_automation",
    category="automation",
))


# ---------------------------------------------------------------------------
# Browser Automation
# ---------------------------------------------------------------------------

register_tool(ToolDefinition(
    name="run_browser_action",
    description=(
        "Execute a browser automation action. Can navigate to URLs, "
        "click elements, fill forms, scrape pages, and search the web. "
        "Use this when the user needs web interaction."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "description": (
                    "The browser action: open_page, click_text, click_selector, "
                    "fill_field, press_key, scrape, google_search, set_file_input"
                ),
            },
            "url": {
                "type": "string",
                "description": "URL to navigate to (for open_page, scrape)",
            },
            "text": {
                "type": "string",
                "description": "Text to click on (for click_text)",
            },
            "selector": {
                "type": "string",
                "description": "CSS selector (for click_selector)",
            },
            "field": {
                "type": "string",
                "description": "Form field name or label (for fill_field)",
            },
            "value": {
                "type": "string",
                "description": "Value to fill (for fill_field)",
            },
            "query": {
                "type": "string",
                "description": "Search query (for google_search)",
            },
            "key": {
                "type": "string",
                "description": "Key to press (for press_key)",
            },
        },
        "required": ["action"],
    },
    handler_name="browser_action",
    category="automation",
))


# ---------------------------------------------------------------------------
# Complex Multi-step Automation (TaskAgent)
# ---------------------------------------------------------------------------

register_tool(ToolDefinition(
    name="run_complex_task",
    description=(
        "Execute a complex, multi-step desktop or browser task using the "
        "intelligent observe-act agent loop. Use this when the user's request "
        "involves multiple steps, navigating between apps, or requires visual "
        "understanding of the screen. Examples: 'open Spotify and play my "
        "playlist', 'search for flights and compare prices', 'fill out this "
        "form and submit it'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "goal": {
                "type": "string",
                "description": "The complete task goal in natural language",
            },
        },
        "required": ["goal"],
    },
    handler_name="complex_task",
    category="automation",
))


# ---------------------------------------------------------------------------
# Web Search / Research
# ---------------------------------------------------------------------------

register_tool(ToolDefinition(
    name="web_search",
    description=(
        "Search the web for current information. Returns summaries from "
        "top results with source URLs. Use this when the user asks about "
        "current events, prices, news, or anything that requires up-to-date "
        "information from the internet."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "The search query",
            },
        },
        "required": ["query"],
    },
    handler_name="web_search",
    category="utility",
))


# ---------------------------------------------------------------------------
# Memory
# ---------------------------------------------------------------------------

register_tool(ToolDefinition(
    name="search_memory",
    description=(
        "Search the user's memory system for stored facts, past conversations, "
        "and personal information. Use this when the user asks 'do you remember', "
        "'what did I say about', 'my preferences', or references past interactions."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "What to search for in memory",
            },
        },
        "required": ["query"],
    },
    handler_name="memory_search",
    requires_local=True,
    is_sensitive=True,
    category="memory",
))


# ---------------------------------------------------------------------------
# Weather
# ---------------------------------------------------------------------------

register_tool(ToolDefinition(
    name="get_weather",
    description=(
        "Get the current weather for a location. Use this when the user "
        "asks about weather or temperature."
    ),
    parameters={
        "type": "object",
        "properties": {
            "location": {
                "type": "string",
                "description": "The location to get weather for, e.g. 'London' or 'San Francisco, CA'",
            },
        },
        "required": ["location"],
    },
    handler_name="get_weather",
    category="utility",
))


# ---------------------------------------------------------------------------
# Volume Control
# ---------------------------------------------------------------------------

register_tool(ToolDefinition(
    name="set_volume",
    description=(
        "Set the system volume level. Use this when the user asks to "
        "change, mute, or unmute the volume."
    ),
    parameters={
        "type": "object",
        "properties": {
            "level": {
                "type": "integer",
                "description": "Volume level from 0 (mute) to 100 (max)",
            },
        },
        "required": ["level"],
    },
    handler_name="set_volume",
    category="utility",
))


# ---------------------------------------------------------------------------
# Screenshot
# ---------------------------------------------------------------------------

register_tool(ToolDefinition(
    name="take_screenshot",
    description=(
        "Take a screenshot of the current screen. Use this when the user "
        "asks to capture or save what's on screen."
    ),
    parameters={
        "type": "object",
        "properties": {},
    },
    handler_name="take_screenshot",
    category="utility",
))


# ---------------------------------------------------------------------------
# Timer / Reminder
# ---------------------------------------------------------------------------

register_tool(ToolDefinition(
    name="create_reminder",
    description=(
        "Create a reminder or calendar event. Use this when the user asks "
        "to remind them of something or schedule an event."
    ),
    parameters={
        "type": "object",
        "properties": {
            "title": {
                "type": "string",
                "description": "The reminder or event title",
            },
            "time": {
                "type": "string",
                "description": "When the reminder should fire, e.g. 'in 30 minutes', '3pm tomorrow'",
            },
        },
        "required": ["title"],
    },
    handler_name="create_reminder",
    category="utility",
))
