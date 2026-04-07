"""Compatibility orchestrator package.

These adapters keep legacy import paths working while the active runtime
pipeline continues to live in:
- app.gui.secretary_service
- app.gui.routing.*
- app.tools.executor
"""

from .intent_detector import IntentDetector, detect_high_level_intent, detect_intent
from .executor import OrchestratorExecutor, ToolCallResult
from .orchestrator import AssistantOrchestrator

__all__ = [
    "AssistantOrchestrator",
    "IntentDetector",
    "OrchestratorExecutor",
    "ToolCallResult",
    "detect_intent",
    "detect_high_level_intent",
]

