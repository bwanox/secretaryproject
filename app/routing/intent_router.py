"""
Intent Router and Translator Service

This module provides intelligent routing of user intents to appropriate tools
and translates between user language and system capabilities.
"""

import json
import re
from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass
from enum import Enum

from app.automation.capability_groups import CapabilityGroup, CapabilityGroupManager
from app.cloud import SecurityGuard


class IntentType(Enum):
    """Types of user intents."""
    AUTOMATION = "automation"
    BROWSER = "browser"
    CHAT = "chat"
    MEMORY = "memory"
    INFORMATION = "information"
    SYSTEM = "system"
    UNKNOWN = "unknown"


@dataclass
class IntentClassification:
    """Result of intent classification."""
    intent: IntentType
    confidence: float
    capability_group: CapabilityGroup
    tool: str
    sub_intent: Optional[str] = None
    entities: Dict[str, Any] = None
    requires_planning: bool = False
    sensitivity_level: str = "low"


class IntentRouter:
    """Routes user intents to appropriate tools and capabilities."""
    
    def __init__(self, capability_manager: Optional[CapabilityGroupManager] = None):
        self.capability_manager = capability_manager or CapabilityGroupManager()
        self.security_guard = SecurityGuard()
        self._intent_patterns = self._build_intent_patterns()
    
    def classify_intent(self, user_input: str, context: str = "") -> IntentClassification:
        """
        Classify user intent and determine appropriate tool/capability.
        
        Args:
            user_input: Raw user input text
            context: Additional context about current state
            
        Returns:
            IntentClassification with routing decision
        """
        
        # Check for sensitive content first
        if self.security_guard.is_sensitive_request(user_input):
            return IntentClassification(
                intent=IntentType.SYSTEM,
                confidence=1.0,
                capability_group=CapabilityGroup.AUTOMATION,
                tool="security",
                sub_intent="sensitive_data",
                sensitivity_level="high"
            )
        
        # Normalize input
        normalized_input = self._normalize_input(user_input)
        
        # Try pattern matching first
        pattern_match = self._match_patterns(normalized_input)
        if pattern_match:
            return pattern_match
        
        # Fallback to keyword-based classification
        return self._classify_by_keywords(normalized_input, context)
    
    def translate_to_system_actions(
        self,
        intent: IntentClassification,
        user_input: str,
        context: str = ""
    ) -> List[Dict[str, Any]]:
        """
        Translate classified intent into system actions.
        
        Args:
            intent: Classified intent from classify_intent()
            user_input: Original user input
            context: Additional context
            
        Returns:
            List of action dictionaries ready for execution
        """
        
        actions = []
        
        if intent.intent == IntentType.AUTOMATION:
            actions = self._translate_automation_intent(intent, user_input, context)
        elif intent.intent == IntentType.BROWSER:
            actions = self._translate_browser_intent(intent, user_input, context)
        elif intent.intent == IntentType.CHAT:
            actions = self._translate_chat_intent(intent, user_input, context)
        elif intent.intent == IntentType.MEMORY:
            actions = self._translate_memory_intent(intent, user_input, context)
        elif intent.intent == IntentType.INFORMATION:
            actions = self._translate_information_intent(intent, user_input, context)
        elif intent.intent == IntentType.SYSTEM:
            actions = self._translate_system_intent(intent, user_input, context)
        else:
            # Unknown intent - ask for clarification
            actions = [{
                "action": "clarify_intent",
                "params": {
                    "original_input": user_input,
                    "suggested_intents": ["automation", "browser", "chat", "memory"]
                }
            }]
        
        return actions
    
    def _build_intent_patterns(self) -> Dict[IntentType, List[Tuple[str, str, str]]]:
        """Build pattern matching rules for intent classification."""
        
        return {
            IntentType.AUTOMATION: [
                # File operations
                (r".*organize.*file.*", "file_organization", "desktop"),
                (r".*move.*file.*", "file_movement", "desktop"),
                (r".*copy.*file.*", "file_copy", "desktop"),
                (r".*delete.*file.*", "file_deletion", "desktop"),
                (r".*create.*folder.*", "folder_creation", "desktop"),
                
                # Application control
                (r".*open.*app.*", "app_launch", "desktop"),
                (r".*close.*app.*", "app_close", "desktop"),
                (r".*switch.*app.*", "app_switch", "desktop"),
                (r".*focus.*app.*", "app_focus", "desktop"),
                
                # UI automation
                (r".*click.*button.*", "ui_click", "desktop"),
                (r".*type.*text.*", "ui_type", "desktop"),
                (r".*press.*key.*", "ui_keyboard", "desktop"),
                (r".*wait.*for.*text.*", "ui_wait", "desktop"),
                
                # Document generation (bypass agent planning, use local skills)
                (r".*make.*pdf.*", "generate_pdf", "skill"),
                (r".*create.*pdf.*", "generate_pdf", "skill"),
                (r".*export.*pdf.*", "generate_pdf", "skill"),
                (r".*write.*report.*", "write_report", "skill"),
                (r".*create.*document.*", "write_report", "skill"),
            ],
            
            IntentType.BROWSER: [
                # Navigation
                (r".*open.*url.*", "browser_navigate", "browser"),
                (r".*go.*to.*website.*", "browser_navigate", "browser"),
                (r".*visit.*site.*", "browser_navigate", "browser"),
                
                # Form operations
                (r".*fill.*form.*", "browser_form", "browser"),
                (r".*submit.*form.*", "browser_form", "browser"),
                (r".*click.*link.*", "browser_click", "browser"),
                
                # Search
                (r".*search.*google.*", "browser_search", "browser"),
                (r".*search.*web.*", "browser_search", "browser"),
            ],
            
            IntentType.CHAT: [
                # Communication
                (r".*send.*email.*", "email_send", "chat"),
                (r".*message.*team.*", "teams_message", "chat"),
                (r".*post.*message.*", "message_post", "chat"),
                (r".*reply.*email.*", "email_reply", "chat"),
            ],
            
            IntentType.MEMORY: [
                # Notes
                (r".*create.*note.*", "note_create", "memory"),
                (r".*write.*note.*", "note_create", "memory"),
                (r".*save.*note.*", "note_create", "memory"),
                
                # Calendar
                (r".*create.*event.*", "calendar_create", "memory"),
                (r".*schedule.*meeting.*", "calendar_create", "memory"),
                (r".*add.*reminder.*", "calendar_create", "memory"),
                
                # Contacts
                (r".*search.*contact.*", "contact_search", "memory"),
                (r".*find.*person.*", "contact_search", "memory"),
            ],
            
            IntentType.INFORMATION: [
                # Queries
                (r".*what.*is.*", "info_query", "information"),
                (r".*how.*to.*", "info_howto", "information"),
                (r".*when.*did.*", "info_temporal", "information"),
                (r".*where.*is.*", "info_location", "information"),
            ]
        }
    
    def _match_patterns(self, normalized_input: str) -> Optional[IntentClassification]:
        """Match input against intent patterns."""
        
        for intent_type, patterns in self._intent_patterns.items():
            for pattern, sub_intent, tool in patterns:
                if re.search(pattern, normalized_input, re.IGNORECASE):
                    # Map intent types to capability groups
                    capability_group = self._intent_to_capability_group(intent_type)
                    
                    return IntentClassification(
                        intent=intent_type,
                        confidence=0.9,  # High confidence for pattern matches
                        capability_group=capability_group,
                        tool=tool,
                        sub_intent=sub_intent,
                        requires_planning=self._requires_planning(sub_intent),
                        sensitivity_level="low"
                    )
        
        return None
    
    def _classify_by_keywords(self, normalized_input: str, context: str) -> IntentClassification:
        """Classify intent using keyword analysis."""
        
        # Keyword weights for different intents
        keyword_weights = {
            IntentType.AUTOMATION: [
                ("organize", 3), ("move", 2), ("click", 2), ("type", 2), 
                ("open", 1), ("close", 1), ("app", 2), ("file", 2),
                ("desktop", 2), ("window", 1), ("button", 2),
                ("pdf", 4), ("report", 3), ("document", 2), ("export", 2)
            ],
            IntentType.BROWSER: [
                ("website", 3), ("url", 2), ("browser", 2), ("google", 2),
                ("search", 1), ("web", 2), ("site", 1), ("page", 1),
                ("link", 2), ("form", 2)
            ],
            IntentType.CHAT: [
                ("email", 3), ("message", 2), ("send", 2), ("team", 2),
                ("chat", 2), ("communicate", 2), ("reply", 2), ("contact", 1)
            ],
            IntentType.MEMORY: [
                ("note", 3), ("remember", 2), ("save", 2), ("calendar", 2),
                ("event", 2), ("reminder", 2), ("schedule", 2), ("contact", 2)
            ],
            IntentType.INFORMATION: [
                ("what", 2), ("how", 2), ("when", 2), ("where", 2),
                ("why", 2), ("who", 2), ("information", 3), ("explain", 2)
            ]
        }
        
        # Calculate scores for each intent
        scores = {}
        for intent_type, keywords in keyword_weights.items():
            score = 0
            for keyword, weight in keywords:
                if keyword in normalized_input:
                    score += weight
            scores[intent_type] = score
        
        # Find highest scoring intent
        best_intent = max(scores, key=scores.get)
        best_score = scores[best_intent]
        
        # If no clear winner, return unknown
        if best_score == 0:
            return IntentClassification(
                intent=IntentType.UNKNOWN,
                confidence=0.1,
                capability_group=CapabilityGroup.AUTOMATION,
                tool="unknown",
                sub_intent="unclear",
                sensitivity_level="low"
            )
        
        # Calculate confidence based on score
        total_score = sum(scores.values())
        confidence = best_score / total_score if total_score > 0 else 0.5
        
        capability_group = self._intent_to_capability_group(best_intent)
        
        return IntentClassification(
            intent=best_intent,
            confidence=confidence,
            capability_group=capability_group,
            tool=self._intent_to_tool(best_intent),
            sub_intent=self._generate_sub_intent(best_intent, normalized_input),
            requires_planning=best_score >= 4,  # Complex tasks need planning
            sensitivity_level="low"
        )
    
    def _normalize_input(self, user_input: str) -> str:
        """Normalize user input for processing."""
        # Convert to lowercase and remove extra whitespace
        normalized = re.sub(r'\s+', ' ', user_input.lower().strip())
        return normalized
    
    def _intent_to_capability_group(self, intent: IntentType) -> CapabilityGroup:
        """Map intent type to capability group."""
        mapping = {
            IntentType.AUTOMATION: CapabilityGroup.AUTOMATION,
            IntentType.BROWSER: CapabilityGroup.BROWSER,
            IntentType.CHAT: CapabilityGroup.CHAT,
            IntentType.MEMORY: CapabilityGroup.MEMORY,
            IntentType.INFORMATION: CapabilityGroup.CHAT,  # Use chat for info queries
            IntentType.SYSTEM: CapabilityGroup.AUTOMATION,
            IntentType.UNKNOWN: CapabilityGroup.AUTOMATION  # Default to automation
        }
        return mapping.get(intent, CapabilityGroup.AUTOMATION)
    
    def _intent_to_tool(self, intent: IntentType) -> str:
        """Map intent type to primary tool."""
        mapping = {
            IntentType.AUTOMATION: "desktop",
            IntentType.BROWSER: "browser",
            IntentType.CHAT: "communication",
            IntentType.MEMORY: "memory",
            IntentType.INFORMATION: "information",
            IntentType.SYSTEM: "system",
            IntentType.UNKNOWN: "unknown"
        }
        return mapping.get(intent, "unknown")
    
    def _requires_planning(self, sub_intent: str) -> bool:
        """Determine if sub-intent requires multi-step planning."""
        planning_intents = [
            "file_organization", "app_workflow", "browser_automation",
            "email_campaign", "calendar_setup", "contact_management"
        ]
        return sub_intent in planning_intents
    
    def _generate_sub_intent(self, intent: IntentType, normalized_input: str) -> str:
        """Generate a descriptive sub-intent based on input."""
        # Simple keyword extraction for sub-intent
        keywords = normalized_input.split()
        if len(keywords) >= 2:
            return f"{intent.value}_{keywords[0]}_{keywords[1]}"
        elif len(keywords) == 1:
            return f"{intent.value}_{keywords[0]}"
        else:
            return f"{intent.value}_general"
    
    def _translate_automation_intent(
        self, 
        intent: IntentClassification, 
        user_input: str, 
        context: str
    ) -> List[Dict[str, Any]]:
        """Translate automation intent to system actions."""
        
        actions = []
        
        if "organize" in user_input.lower() and "file" in user_input.lower():
            # File organization task
            actions.append({
                "action": "scan_directory",
                "params": {
                    "path": "~/Downloads",  # Default to Downloads
                    "recursive": True
                }
            })
            actions.append({
                "action": "categorize_files",
                "params": {
                    "strategy": "by_extension",
                    "categories": ["images", "documents", "archives", "other"]
                }
            })
            actions.append({
                "action": "move_files",
                "params": {
                    "destination": "organized",
                    "create_folders": True
                }
            })
        
        elif "open" in user_input.lower() and "app" in user_input.lower():
            # App opening task
            app_name = self._extract_app_name(user_input)
            actions.append({
                "action": "open_app",
                "params": {"app_name": app_name}
            })
        
        elif "click" in user_input.lower():
            # UI clicking task
            target_text = self._extract_target_text(user_input, "click")
            actions.append({
                "action": "click_text",
                "params": {"text": target_text}
            })
            
        elif any(kw in user_input.lower() for kw in ("pdf", "report", "document", "export")):
            # Document generation task - Route directly to Python skill to bypass browser/agent
            title = self._generate_sub_intent(intent, user_input).replace("_", " ").title()
            # If the user specifically said chat to pdf:
            if "chat" in user_input.lower() and "pdf" in user_input.lower():
                actions.append({
                    "action": "export_chat_to_pdf",
                    "params": {"title": title}
                })
            else:
                actions.append({
                    "action": "write_report",
                    "params": {"title": "Generated Document", "text": user_input, "format": "pdf" if "pdf" in user_input.lower() else "md"}
                })
        
        else:
            # Generic automation - use TaskAgent
            actions.append({
                "action": "start_task_agent",
                "params": {
                    "goal": user_input,
                    "context": context
                }
            })
        
        return actions
    
    def _translate_browser_intent(
        self, 
        intent: IntentClassification, 
        user_input: str, 
        context: str
    ) -> List[Dict[str, Any]]:
        """Translate browser intent to system actions."""
        
        actions = []
        
        if "open" in user_input.lower() and ("url" in user_input.lower() or "website" in user_input.lower()):
            url = self._extract_url(user_input)
            actions.append({
                "action": "open_url",
                "params": {"url": url}
            })
        
        elif "search" in user_input.lower():
            search_query = self._extract_search_query(user_input)
            actions.append({
                "action": "browser_search",
                "params": {"query": search_query}
            })
        
        elif "fill" in user_input.lower() and "form" in user_input.lower():
            form_data = self._extract_form_data(user_input)
            actions.append({
                "action": "browser_fill_form",
                "params": form_data
            })
        
        else:
            # Generic browser automation
            actions.append({
                "action": "start_browser_agent",
                "params": {
                    "goal": user_input,
                    "context": context
                }
            })
        
        return actions
    
    def _translate_chat_intent(
        self, 
        intent: IntentClassification, 
        user_input: str, 
        context: str
    ) -> List[Dict[str, Any]]:
        """Translate chat intent to system actions."""
        
        actions = []
        
        if "email" in user_input.lower():
            email_data = self._extract_email_data(user_input)
            actions.append({
                "action": "send_email",
                "params": email_data
            })
        
        elif "message" in user_input.lower():
            message_data = self._extract_message_data(user_input)
            actions.append({
                "action": "post_message",
                "params": message_data
            })
        
        else:
            # Generic communication
            actions.append({
                "action": "process_communication",
                "params": {
                    "message": user_input,
                    "context": context
                }
            })
        
        return actions
    
    def _translate_memory_intent(
        self, 
        intent: IntentClassification, 
        user_input: str, 
        context: str
    ) -> List[Dict[str, Any]]:
        """Translate memory intent to system actions."""
        
        actions = []
        
        if "note" in user_input.lower():
            note_content = self._extract_note_content(user_input)
            actions.append({
                "action": "notes.create_note",
                "params": {"text": note_content}
            })
        
        elif "event" in user_input.lower() or "meeting" in user_input.lower():
            event_data = self._extract_event_data(user_input)
            actions.append({
                "action": "calendar.create_event",
                "params": event_data
            })
        
        elif "contact" in user_input.lower():
            contact_query = self._extract_contact_query(user_input)
            actions.append({
                "action": "contacts.search",
                "params": {"query": contact_query}
            })
        
        else:
            # Generic memory operation
            actions.append({
                "action": "process_memory_request",
                "params": {
                    "request": user_input,
                    "context": context
                }
            })
        
        return actions
    
    def _translate_information_intent(
        self, 
        intent: IntentClassification, 
        user_input: str, 
        context: str
    ) -> List[Dict[str, Any]]:
        """Translate information intent to system actions."""
        
        return [{
            "action": "answer_question",
            "params": {
                "question": user_input,
                "context": context
            }
        }]
    
    def _translate_system_intent(
        self, 
        intent: IntentClassification, 
        user_input: str, 
        context: str
    ) -> List[Dict[str, Any]]:
        """Translate system intent to system actions."""
        
        if intent.sub_intent == "sensitive_data":
            return [{
                "action": "handle_sensitive_request",
                "params": {
                    "request": user_input,
                    "message": "This request contains sensitive information and will be processed locally for security."
                }
            }]
        
        return [{
            "action": "system_command",
            "params": {
                "command": user_input,
                "context": context
            }
        }]
    
    # Helper methods for extracting specific information
    
    def _extract_app_name(self, user_input: str) -> str:
        """Extract application name from user input."""
        # Simple extraction - in real implementation would use NLP
        words = user_input.split()
        for i, word in enumerate(words):
            if word.lower() in ["open", "start", "launch"] and i + 1 < len(words):
                return " ".join(words[i+1:i+3])  # Take next 1-2 words
        return "unknown"
    
    def _extract_target_text(self, user_input: str, action: str) -> str:
        """Extract target text for UI actions."""
        # Simple extraction
        words = user_input.split()
        for i, word in enumerate(words):
            if word.lower() == action and i + 1 < len(words):
                return " ".join(words[i+1:])
        return user_input
    
    def _extract_url(self, user_input: str) -> str:
        """Extract URL from user input."""
        # Look for URL patterns
        url_pattern = r'https?://[^\s]+'
        match = re.search(url_pattern, user_input)
        if match:
            return match.group()
        
        # Extract website name
        words = user_input.split()
        for i, word in enumerate(words):
            if word.lower() in ["open", "go", "visit"] and i + 1 < len(words):
                return f"https://{words[i+1]}"
        
        return "https://google.com"  # Default
    
    def _extract_search_query(self, user_input: str) -> str:
        """Extract search query from user input."""
        words = user_input.split()
        for i, word in enumerate(words):
            if word.lower() == "search" and i + 1 < len(words):
                return " ".join(words[i+1:])
        return user_input
    
    def _extract_form_data(self, user_input: str) -> Dict[str, Any]:
        """Extract form data from user input."""
        # Simplified extraction
        return {
            "form_type": "generic",
            "fields": {},
            "instructions": user_input
        }
    
    def _extract_email_data(self, user_input: str) -> Dict[str, Any]:
        """Extract email data from user input."""
        # Simplified extraction
        return {
            "to": "user@example.com",  # Would extract from input
            "subject": "Automated message",
            "body": user_input
        }
    
    def _extract_message_data(self, user_input: str) -> Dict[str, Any]:
        """Extract message data from user input."""
        return {
            "platform": "teams",  # Default
            "recipient": "team",  # Would extract
            "message": user_input
        }
    
    def _extract_note_content(self, user_input: str) -> str:
        """Extract note content from user input."""
        words = user_input.split()
        for i, word in enumerate(words):
            if word.lower() in ["note", "write", "save"] and i + 1 < len(words):
                return " ".join(words[i+1:])
        return user_input
    
    def _extract_event_data(self, user_input: str) -> Dict[str, Any]:
        """Extract event data from user input."""
        return {
            "title": "New Event",
            "date": "today",  # Would extract date
            "time": "now",    # Would extract time
            "description": user_input
        }
    
    def _extract_contact_query(self, user_input: str) -> str:
        """Extract contact search query from user input."""
        words = user_input.split()
        for i, word in enumerate(words):
            if word.lower() in ["contact", "find"] and i + 1 < len(words):
                return " ".join(words[i+1:])
        return user_input


# Global instance for easy access
_intent_router_instance: Optional[IntentRouter] = None


def get_intent_router() -> IntentRouter:
    """Get the global intent router instance."""
    global _intent_router_instance
    if _intent_router_instance is None:
        _intent_router_instance = IntentRouter()
    return _intent_router_instance