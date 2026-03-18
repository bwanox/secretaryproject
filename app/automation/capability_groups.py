"""
Capability Groups for organizing actions into logical categories.

This module provides a structured way to organize the 40+ possible actions
into four main capability groups: chat, automation, browser, and memory.
Each group contains related actions and provides a two-step selection process.
"""

from typing import Dict, List, Optional, Set, Any
from enum import Enum
from dataclasses import dataclass


class CapabilityGroup(Enum):
    """Main capability groups for action organization."""
    CHAT = "chat"
    AUTOMATION = "automation" 
    BROWSER = "browser"
    MEMORY = "memory"


@dataclass
class ActionDefinition:
    """Definition of a single action within a capability group."""
    name: str
    description: str
    parameters: Dict[str, str]
    examples: List[str]
    category: str = ""


@dataclass
class CapabilityGroupDefinition:
    """Definition of a capability group containing related actions."""
    name: str
    description: str
    actions: Dict[str, ActionDefinition]
    icon: str = ""
    color: str = ""


class CapabilityGroupManager:
    """Manages capability groups and provides two-step action selection."""
    
    def __init__(self):
        self._groups = self._initialize_groups()
        self._action_to_group = self._build_action_mapping()
    
    def _initialize_groups(self) -> Dict[CapabilityGroup, CapabilityGroupDefinition]:
        """Initialize the four main capability groups with their actions."""
        
        # Chat Capability Group
        chat_group = CapabilityGroupDefinition(
            name="Chat",
            description="Communication and messaging actions",
            icon="💬",
            color="#4CAF50",
            actions={
                "send_email": ActionDefinition(
                    name="send_email",
                    description="Send an email message",
                    parameters={"to": "recipient email", "subject": "email subject", "body": "email content"},
                    examples=["Send email to john@example.com about meeting"],
                    category="email"
                ),
                "post_message": ActionDefinition(
                    name="post_message", 
                    description="Post a message to a chat application",
                    parameters={"app": "application name", "channel": "channel/person", "text": "message content"},
                    examples=["Post message to Slack #general channel"],
                    category="messaging"
                ),
                "teams.message": ActionDefinition(
                    name="teams.message",
                    description="Send a message via Microsoft Teams",
                    parameters={"to": "recipient", "text": "message content"},
                    examples=["Send Teams message to Alice about project"],
                    category="teams"
                ),
                "teams.search": ActionDefinition(
                    name="teams.search",
                    description="Search in Microsoft Teams",
                    parameters={"query": "search term"},
                    examples=["Search Teams for project discussions"],
                    category="teams"
                )
            }
        )
        
        # Automation Capability Group
        automation_group = CapabilityGroupDefinition(
            name="Automation",
            description="Desktop automation and application control",
            icon="🤖",
            color="#FF9800",
            actions={
                "open_app": ActionDefinition(
                    name="open_app",
                    description="Open an application",
                    parameters={"application": "app name"},
                    examples=["Open Spotify", "Open Calendar"],
                    category="app_control"
                ),
                "focus_app": ActionDefinition(
                    name="focus_app",
                    description="Bring application to foreground",
                    parameters={"application": "app name"},
                    examples=["Focus on Chrome"],
                    category="app_control"
                ),
                "click_text": ActionDefinition(
                    name="click_text",
                    description="Click on visible text",
                    parameters={"text": "text to click"},
                    examples=["Click on 'Sign In' button"],
                    category="ui_interaction"
                ),
                "click_icon": ActionDefinition(
                    name="click_icon",
                    description="Click on a UI element or icon",
                    parameters={"name": "icon description"},
                    examples=["Click on settings icon"],
                    category="ui_interaction"
                ),
                "click_at": ActionDefinition(
                    name="click_at",
                    description="Click at specific coordinates",
                    parameters={"x": "x coordinate", "y": "y coordinate"},
                    examples=["Click at position 100, 200"],
                    category="ui_interaction"
                ),
                "type_text": ActionDefinition(
                    name="type_text",
                    description="Type text into focused field",
                    parameters={"text": "text to type"},
                    examples=["Type username in login field"],
                    category="input"
                ),
                "press_key": ActionDefinition(
                    name="press_key",
                    description="Press a single key",
                    parameters={"key": "key name (return, space, escape, tab)"},
                    examples=["Press Enter to submit form"],
                    category="input"
                ),
                "press_hotkey": ActionDefinition(
                    name="press_hotkey",
                    description="Press keyboard shortcut",
                    parameters={"keys": "list of keys"},
                    examples=["Press Cmd+C to copy", "Press Cmd+V to paste"],
                    category="input"
                ),
                "scroll": ActionDefinition(
                    name="scroll",
                    description="Scroll the screen",
                    parameters={"amount": "scroll amount in pixels"},
                    examples=["Scroll down by 300 pixels"],
                    category="ui_interaction"
                ),
                "screenshot": ActionDefinition(
                    name="screenshot",
                    description="Take a screenshot",
                    parameters={},
                    examples=["Take screenshot for debugging"],
                    category="utility"
                ),
                "wait": ActionDefinition(
                    name="wait",
                    description="Wait for specified time",
                    parameters={"seconds": "wait time", "reason": "why waiting"},
                    examples=["Wait 2 seconds for page to load"],
                    category="utility"
                ),
                "wait_for_text": ActionDefinition(
                    name="wait_for_text",
                    description="Wait until specific text appears",
                    parameters={"text": "text to wait for", "timeout": "maximum wait time"},
                    examples=["Wait for 'Success' message"],
                    category="verification"
                ),
                "wait_for_app": ActionDefinition(
                    name="wait_for_app",
                    description="Wait until application is active",
                    parameters={"app": "app name", "timeout": "maximum wait time"},
                    examples=["Wait for Chrome to open"],
                    category="verification"
                ),
                "wait_for_change": ActionDefinition(
                    name="wait_for_change",
                    description="Wait until screen changes",
                    parameters={"timeout": "maximum wait time"},
                    examples=["Wait for page to update"],
                    category="verification"
                ),
                "assert_text": ActionDefinition(
                    name="assert_text",
                    description="Check if text is visible",
                    parameters={"text": "text to check"},
                    examples=["Verify 'Welcome' message appears"],
                    category="verification"
                ),
                "assert_app": ActionDefinition(
                    name="assert_app",
                    description="Check if application is active",
                    parameters={"app": "app name"},
                    examples=["Verify Spotify is running"],
                    category="verification"
                ),
                "fill_form": ActionDefinition(
                    name="fill_form",
                    description="Fill out a form",
                    parameters={"url": "form URL", "fields": "field values", "submit": "whether to submit"},
                    examples=["Fill contact form with name and email"],
                    category="form_handling"
                ),
                "upload_file": ActionDefinition(
                    name="upload_file",
                    description="Upload a file",
                    parameters={"url": "upload URL", "path": "file path", "field": "upload field name"},
                    examples=["Upload document to website"],
                    category="file_operations"
                ),
                "reset_password": ActionDefinition(
                    name="reset_password",
                    description="Reset password for an account",
                    parameters={"url": "website URL", "email": "account email"},
                    examples=["Reset password for user account"],
                    category="account_management"
                ),
                "done": ActionDefinition(
                    name="done",
                    description="Mark task as completed",
                    parameters={"summary": "what was accomplished"},
                    examples=["Mark task as complete"],
                    category="control_flow"
                ),
                "stuck": ActionDefinition(
                    name="stuck",
                    description="Indicate being stuck and need help",
                    parameters={"reason": "why stuck"},
                    examples=["Report being stuck on captcha"],
                    category="control_flow"
                ),
                "run_procedure": ActionDefinition(
                    name="run_procedure",
                    description="Run a saved procedure",
                    parameters={"name": "procedure name", "args": "procedure arguments"},
                    examples=["Run email composition procedure"],
                    category="procedures"
                )
            }
        )
        
        # Browser Capability Group
        browser_group = CapabilityGroupDefinition(
            name="Browser",
            description="Web browser specific actions",
            icon="🌐",
            color="#2196F3",
            actions={
                "open_url": ActionDefinition(
                    name="open_url",
                    description="Open a URL in default browser",
                    parameters={"url": "website URL"},
                    examples=["Open https://google.com"],
                    category="navigation"
                ),
                "browser.click_text": ActionDefinition(
                    name="browser.click_text",
                    description="Click text in browser",
                    parameters={"text": "text to click"},
                    examples=["Click 'Sign In' link"],
                    category="interaction"
                ),
                "browser.click_selector": ActionDefinition(
                    name="browser.click_selector",
                    description="Click element by CSS selector",
                    parameters={"selector": "CSS selector"},
                    examples=["Click button with selector 'button.submit'"],
                    category="interaction"
                ),
                "browser.fill_field": ActionDefinition(
                    name="browser.fill_field",
                    description="Fill form field in browser",
                    parameters={"field": "field name/label", "value": "value to enter"},
                    examples=["Fill email field with user@example.com"],
                    category="form_handling"
                ),
                "browser.press_key": ActionDefinition(
                    name="browser.press_key",
                    description="Press key in browser",
                    parameters={"key": "key to press"},
                    examples=["Press Enter to submit form"],
                    category="interaction"
                ),
                "safari.open_url": ActionDefinition(
                    name="safari.open_url",
                    description="Open URL in Safari",
                    parameters={"url": "website URL"},
                    examples=["Open website in Safari"],
                    category="browser_specific"
                ),
                "chrome.search": ActionDefinition(
                    name="chrome.search",
                    description="Search in Chrome",
                    parameters={"query": "search query"},
                    examples=["Search Google in Chrome"],
                    category="browser_specific"
                ),
                "login_to_website": ActionDefinition(
                    name="login_to_website",
                    description="Login to a website",
                    parameters={"url": "website URL", "username": "username", "password": "password"},
                    examples=["Login to Gmail account"],
                    category="authentication"
                ),
                "download_file": ActionDefinition(
                    name="download_file",
                    description="Download file from website",
                    parameters={"url": "file URL", "link_text": "link text to click"},
                    examples=["Download PDF from link"],
                    category="file_operations"
                )
            }
        )
        
        # Memory Capability Group
        memory_group = CapabilityGroupDefinition(
            name="Memory",
            description="Memory and learning actions",
            icon="🧠",
            color="#9C27B0",
            actions={
                "notes.create_note": ActionDefinition(
                    name="notes.create_note",
                    description="Create a note",
                    parameters={"text": "note content"},
                    examples=["Create note with meeting details"],
                    category="note_taking"
                ),
                "calendar.create_event": ActionDefinition(
                    name="calendar.create_event",
                    description="Create calendar event",
                    parameters={"title": "event title", "date": "event date", "time": "event time"},
                    examples=["Create meeting for tomorrow 3pm"],
                    category="scheduling"
                ),
                "contacts.search": ActionDefinition(
                    name="contacts.search",
                    description="Search contacts",
                    parameters={"query": "search query"},
                    examples=["Find John in contacts"],
                    category="contact_management"
                )
            }
        )
        
        return {
            CapabilityGroup.CHAT: chat_group,
            CapabilityGroup.AUTOMATION: automation_group,
            CapabilityGroup.BROWSER: browser_group,
            CapabilityGroup.MEMORY: memory_group
        }
    
    def _build_action_mapping(self) -> Dict[str, CapabilityGroup]:
        """Build mapping from action names to their capability groups."""
        mapping = {}
        for group_enum, group_def in self._groups.items():
            for action_name in group_def.actions.keys():
                mapping[action_name] = group_enum
        return mapping
    
    def get_group(self, group: CapabilityGroup) -> CapabilityGroupDefinition:
        """Get capability group definition."""
        return self._groups[group]
    
    def get_action_group(self, action_name: str) -> Optional[CapabilityGroup]:
        """Get the capability group for a specific action."""
        return self._action_to_group.get(action_name)
    
    def list_groups(self) -> List[CapabilityGroupDefinition]:
        """List all capability groups."""
        return list(self._groups.values())
    
    def list_actions_in_group(self, group: CapabilityGroup) -> List[ActionDefinition]:
        """List all actions in a specific group."""
        return list(self._groups[group].actions.values())
    
    def get_action_definition(self, action_name: str) -> Optional[ActionDefinition]:
        """Get definition for a specific action."""
        group = self.get_action_group(action_name)
        if group:
            return self._groups[group].actions.get(action_name)
        return None
    
    def search_actions(self, query: str) -> List[ActionDefinition]:
        """Search for actions matching a query across all groups."""
        query_lower = query.lower()
        matching_actions = []
        
        for group_def in self._groups.values():
            for action_def in group_def.actions.values():
                if (query_lower in action_def.name.lower() or 
                    query_lower in action_def.description.lower() or
                    any(query_lower in example.lower() for example in action_def.examples)):
                    matching_actions.append(action_def)
        
        return matching_actions
    
    def get_group_for_goal(self, goal: str) -> Optional[CapabilityGroup]:
        """Suggest the most appropriate capability group for a given goal."""
        goal_lower = goal.lower()
        
        # Simple keyword-based mapping
        if any(word in goal_lower for word in ["email", "message", "chat", "send", "contact"]):
            return CapabilityGroup.CHAT
        elif any(word in goal_lower for word in ["browser", "web", "website", "url", "online", "google", "search"]):
            return CapabilityGroup.BROWSER
        elif any(word in goal_lower for word in ["note", "remember", "save", "calendar", "schedule", "event"]):
            return CapabilityGroup.MEMORY
        else:
            return CapabilityGroup.AUTOMATION  # Default to automation


# Global capability group manager instance
capability_manager = CapabilityGroupManager()