"""
Tool executor — dispatches tool_calls from LLM responses to existing handlers.

Bridges the gap between the model's native tool calling output and the
secretary's existing automation, memory, and utility subsystems.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

from app.tools.registry import ToolRegistry, tool_registry


class ToolCallResult:
    """Result of executing a tool call."""

    def __init__(
        self,
        tool_name: str,
        success: bool,
        result: str,
        arguments: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.tool_name = tool_name
        self.success = success
        self.result = result
        self.arguments = arguments or {}

    def to_ollama_message(self) -> Dict[str, Any]:
        """Format as an Ollama tool response message."""
        return {
            "role": "tool",
            "content": self.result,
            "tool_name": self.tool_name,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tool_name": self.tool_name,
            "success": self.success,
            "result": self.result,
            "arguments": self.arguments,
        }


class ToolExecutor:
    """
    Dispatches tool_calls from LLM responses to existing secretary handlers.

    The executor holds a reference to the SecretaryService so it can call
    `run_automation`, `run_automation_from_prompt`, and other high-level
    methods without duplicating logic.
    """

    def __init__(self, service: Any, registry: Optional[ToolRegistry] = None) -> None:
        self._service = service
        self._registry = registry or tool_registry
        self._handlers: Dict[str, Callable[..., ToolCallResult]] = {
            "desktop_automation": self._handle_desktop_automation,
            "browser_action": self._handle_browser_action,
            "complex_task": self._handle_complex_task,
            "web_search": self._handle_web_search,
            "memory_search": self._handle_memory_search,
            "get_weather": self._handle_get_weather,
            "set_volume": self._handle_set_volume,
            "take_screenshot": self._handle_take_screenshot,
            "create_reminder": self._handle_create_reminder,
        }

    def execute_tool_calls(
        self,
        tool_calls: List[Dict[str, Any]],
    ) -> List[ToolCallResult]:
        """
        Execute a list of tool_calls from the model response.

        Args:
            tool_calls: list of tool call objects from the LLM,
                        e.g. [{"function": {"name": "...", "arguments": {...}}}]

        Returns:
            List of ToolCallResult objects
        """
        results: List[ToolCallResult] = []
        for call in tool_calls:
            func = call.get("function", {})
            name = str(func.get("name", "")).strip()
            arguments = func.get("arguments", {})

            # Ensure arguments is a dict (might be a JSON string)
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except Exception:
                    arguments = {}

            result = self.execute_single(name, arguments)
            results.append(result)
        return results

    def execute_single(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
    ) -> ToolCallResult:
        """Execute a single tool call."""
        tool_def = self._registry.get(tool_name)
        if tool_def is None:
            return ToolCallResult(
                tool_name=tool_name,
                success=False,
                result=f"Unknown tool: {tool_name}",
                arguments=arguments,
            )

        handler_name = tool_def.handler_name
        handler = self._handlers.get(handler_name)
        if handler is None:
            return ToolCallResult(
                tool_name=tool_name,
                success=False,
                result=f"No handler registered for: {handler_name}",
                arguments=arguments,
            )

        try:
            return handler(tool_name, arguments)
        except Exception as exc:
            return ToolCallResult(
                tool_name=tool_name,
                success=False,
                result=f"Tool execution failed: {exc}",
                arguments=arguments,
            )

    # ------------------------------------------------------------------
    # Handlers — each maps to existing SecretaryService methods
    # ------------------------------------------------------------------

    def _handle_desktop_automation(
        self, tool_name: str, args: Dict[str, Any]
    ) -> ToolCallResult:
        action = str(args.get("action", "")).strip()
        if not action:
            return ToolCallResult(tool_name, False, "No action specified", args)

        # Build the command dict that ActionDispatcher expects
        params: Dict[str, Any] = {}
        for key in ("application", "text", "keys", "key", "x", "y",
                     "amount", "level", "location", "path"):
            if key in args and args[key] is not None:
                params[key] = args[key]

        command = {"tool": "desktop", "action": action, "params": params}
        result = self._service.run_automation(
            action_name=f"Tool: {action}", command=command
        )
        success = bool(result.get("success"))
        text = str(result.get("result", "") or result.get("error", ""))
        return ToolCallResult(tool_name, success, text or f"Executed: {action}", args)

    def _handle_browser_action(
        self, tool_name: str, args: Dict[str, Any]
    ) -> ToolCallResult:
        action = str(args.get("action", "")).strip()
        if not action:
            return ToolCallResult(tool_name, False, "No browser action specified", args)

        params: Dict[str, Any] = {}
        for key in ("url", "text", "selector", "field", "value", "query", "key"):
            if key in args and args[key] is not None:
                params[key] = args[key]

        command = {"tool": "browser", "action": action, "params": params}
        result = self._service.run_automation(
            action_name=f"Browser: {action}", command=command
        )
        success = bool(result.get("success"))
        text = str(result.get("result", "") or result.get("error", ""))
        return ToolCallResult(tool_name, success, text or f"Browser: {action}", args)

    def _handle_complex_task(
        self, tool_name: str, args: Dict[str, Any]
    ) -> ToolCallResult:
        goal = str(args.get("goal", "")).strip()
        if not goal:
            return ToolCallResult(tool_name, False, "No goal specified", args)

        result = self._service.run_automation_from_prompt(goal)
        success = bool(result.get("success"))
        text = str(result.get("result", "") or result.get("error", ""))
        steps = result.get("steps", [])
        if steps:
            step_lines = []
            for s in steps:
                status = "✓" if s.get("success") else "✗"
                act = s.get("action", s.get("command", "?"))
                res = (s.get("result", "") or "")[:100]
                step_lines.append(f"[{status}] {act}: {res}")
            text = (text or goal) + "\n" + "\n".join(step_lines)
        return ToolCallResult(tool_name, success, text or f"Task: {goal}", args)

    def _handle_web_search(
        self, tool_name: str, args: Dict[str, Any]
    ) -> ToolCallResult:
        query = str(args.get("query", "")).strip()
        if not query:
            return ToolCallResult(tool_name, False, "No search query specified", args)

        command = {"tool": "browser", "action": "search", "params": {"query": query}}
        result = self._service.run_automation(
            action_name=f"Web search: {query}", command=command
        )
        success = bool(result.get("success"))
        text = str(result.get("result", "") or result.get("error", ""))
        return ToolCallResult(tool_name, success, text or f"Searched for: {query}", args)

    def _handle_memory_search(
        self, tool_name: str, args: Dict[str, Any]
    ) -> ToolCallResult:
        query = str(args.get("query", "")).strip()
        if not query:
            return ToolCallResult(tool_name, False, "No memory query specified", args)

        # Use the existing memory retrieval system
        try:
            memories = self._service._search_memory_for_prompt(query)
            if memories:
                return ToolCallResult(tool_name, True, memories, args)
            return ToolCallResult(
                tool_name, True,
                "No relevant memories found for this query.", args
            )
        except Exception as exc:
            return ToolCallResult(
                tool_name, False,
                f"Memory search failed: {exc}", args
            )

    def _handle_get_weather(
        self, tool_name: str, args: Dict[str, Any]
    ) -> ToolCallResult:
        location = str(args.get("location", "")).strip()
        command = {
            "tool": "desktop",
            "action": "get_weather",
            "params": {"location": location or "current location"},
        }
        result = self._service.run_automation(
            action_name="Get weather", command=command
        )
        success = bool(result.get("success"))
        text = str(result.get("result", "") or result.get("error", ""))
        return ToolCallResult(tool_name, success, text or "Weather info unavailable", args)

    def _handle_set_volume(
        self, tool_name: str, args: Dict[str, Any]
    ) -> ToolCallResult:
        level = args.get("level", 50)
        try:
            level = int(level)
        except (ValueError, TypeError):
            level = 50
        level = max(0, min(100, level))

        command = {
            "tool": "desktop",
            "action": "set_volume",
            "params": {"level": level},
        }
        result = self._service.run_automation(
            action_name="Set volume", command=command
        )
        success = bool(result.get("success"))
        text = str(result.get("result", "") or result.get("error", ""))
        return ToolCallResult(tool_name, success, text or f"Volume set to {level}", args)

    def _handle_take_screenshot(
        self, tool_name: str, args: Dict[str, Any]
    ) -> ToolCallResult:
        command = {
            "tool": "desktop",
            "action": "take_screenshot",
            "params": {},
        }
        result = self._service.run_automation(
            action_name="Take screenshot", command=command
        )
        success = bool(result.get("success"))
        text = str(result.get("result", "") or result.get("error", ""))
        return ToolCallResult(tool_name, success, text or "Screenshot taken", args)

    def _handle_create_reminder(
        self, tool_name: str, args: Dict[str, Any]
    ) -> ToolCallResult:
        title = str(args.get("title", "")).strip()
        time_str = str(args.get("time", "")).strip()
        if not title:
            return ToolCallResult(tool_name, False, "No reminder title specified", args)

        command = {
            "tool": "desktop",
            "action": "create_reminder",
            "params": {"title": title, "time": time_str},
        }
        result = self._service.run_automation(
            action_name="Create reminder", command=command
        )
        success = bool(result.get("success"))
        text = str(result.get("result", "") or result.get("error", ""))
        return ToolCallResult(
            tool_name, success,
            text or f"Reminder created: {title}", args
        )
