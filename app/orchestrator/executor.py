from __future__ import annotations

from typing import Any, Dict, List

from app.tools.executor import ToolCallResult, ToolExecutor


class OrchestratorExecutor(ToolExecutor):
    """Compatibility alias for the active tool executor."""


def execute_tool_calls(service: Any, tool_calls: List[Dict[str, Any]]) -> List[ToolCallResult]:
    """Convenience helper mirroring the expected legacy utility shape."""
    return OrchestratorExecutor(service).execute_tool_calls(tool_calls)

