"""
Tool registry for native tool calling.

Provides a central place to define tools that can be passed to LLM APIs
(Ollama, OpenAI, Gemini) in their native function-calling format.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple


@dataclass
class ToolDefinition:
    """A single tool that the LLM can call."""
    name: str
    description: str
    parameters: Dict[str, Any]  # JSON Schema object
    handler_name: str = ""  # Name used by ToolExecutor to dispatch
    requires_local: bool = False  # Must run on local LLM only
    is_sensitive: bool = False  # Contains/accesses PII
    category: str = "general"  # For grouping: automation, memory, utility, etc.

    def to_ollama_format(self) -> Dict[str, Any]:
        """Return tool definition in Ollama API format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def to_openai_format(self) -> Dict[str, Any]:
        """Return tool definition in OpenAI API format (identical to Ollama)."""
        return self.to_ollama_format()

    def to_gemini_format(self) -> Dict[str, Any]:
        """Return tool definition in Gemini API format."""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


class ToolRegistry:
    """
    Central registry of tool definitions.

    Tools are registered at module load time via `register()` or the
    `@register_tool` decorator and can be retrieved in the format
    required by each LLM provider.
    """

    def __init__(self) -> None:
        self._tools: Dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        """Register a tool definition."""
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[ToolDefinition]:
        """Get a tool by name."""
        return self._tools.get(name)

    def all_tools(self) -> List[ToolDefinition]:
        """Return all registered tools."""
        return list(self._tools.values())

    def get_tools_for_ollama(
        self,
        privacy_mode: str = "balanced",
        categories: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Get tool definitions formatted for Ollama's /api/chat `tools` param.

        Args:
            privacy_mode: 'strict' excludes non-local tools, 'balanced'/'cloud' includes all
            categories: optional filter to include only specific categories
        """
        tools = []
        for tool in self._tools.values():
            if privacy_mode == "strict" and not tool.requires_local:
                # In strict mode, only include tools that can run locally
                if tool.is_sensitive:
                    continue
            if categories and tool.category not in categories:
                continue
            tools.append(tool.to_ollama_format())
        return tools

    def get_tools_for_openai(
        self,
        privacy_mode: str = "balanced",
        categories: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Get tool definitions formatted for OpenAI's function calling."""
        tools = []
        for tool in self._tools.values():
            if privacy_mode == "strict" and tool.is_sensitive:
                continue
            if categories and tool.category not in categories:
                continue
            tools.append(tool.to_openai_format())
        return tools

    def get_tools_for_gemini(
        self,
        privacy_mode: str = "balanced",
        categories: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Get tool definitions formatted for Gemini's function calling."""
        tools = []
        for tool in self._tools.values():
            if privacy_mode == "strict" and tool.is_sensitive:
                continue
            if categories and tool.category not in categories:
                continue
            tools.append(tool.to_gemini_format())
        return tools

    def get_tools_for_provider(
        self,
        provider: str,
        privacy_mode: str = "balanced",
        categories: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Get tool definitions for a given provider name."""
        if provider == "openai":
            return self.get_tools_for_openai(privacy_mode, categories)
        if provider == "gemini":
            return self.get_tools_for_gemini(privacy_mode, categories)
        return self.get_tools_for_ollama(privacy_mode, categories)

    def tool_names(self) -> List[str]:
        """Return list of all registered tool names."""
        return list(self._tools.keys())


# ---------------------------------------------------------------------------
# Global singleton registry
# ---------------------------------------------------------------------------

tool_registry = ToolRegistry()


def register_tool(tool: ToolDefinition) -> ToolDefinition:
    """Register a tool with the global registry. Can be used as a function."""
    tool_registry.register(tool)
    return tool
