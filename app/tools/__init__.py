"""
Native tool calling support for the Secretary Project.

Provides:
- ToolRegistry: central registry of tool definitions
- ToolExecutor: dispatches tool_calls to existing handlers
- Tool definitions for automation, memory, web search, etc.
"""

from app.tools.registry import ToolRegistry, ToolDefinition, tool_registry
from app.tools.executor import ToolExecutor

__all__ = [
    "ToolRegistry",
    "ToolDefinition",
    "ToolExecutor",
    "tool_registry",
]
