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
from .context_builder import AssistantContextBuilder, AssistantRequestContext
from .analysis import AssistantPromptAnalyzer, PromptAnalysis
from .routing import AssistantRoutingEngine, RoutingPlan
from .tool_flow import AssistantToolFlow, ToolFlowOutcome
from .generation import AssistantGenerationFlow, GenerationPlan, GenerationState
from .post_generation import AssistantPostGenerationFlow, PostGenerationState
from .prompt_composer import AssistantPromptComposer, PromptComposerResult
from .planning import AssistantExecutionPlanner, ExecutionPlan, PlanProfile
from .reflection import AssistantReflectionEngine, ReflectionResult

__all__ = [
    "AssistantOrchestrator",
    "AssistantContextBuilder",
    "AssistantRequestContext",
    "AssistantPromptAnalyzer",
    "PromptAnalysis",
    "AssistantRoutingEngine",
    "RoutingPlan",
    "AssistantToolFlow",
    "ToolFlowOutcome",
    "AssistantGenerationFlow",
    "GenerationPlan",
    "GenerationState",
    "AssistantPostGenerationFlow",
    "PostGenerationState",
    "AssistantPromptComposer",
    "PromptComposerResult",
    "AssistantExecutionPlanner",
    "ExecutionPlan",
    "PlanProfile",
    "AssistantReflectionEngine",
    "ReflectionResult",
    "IntentDetector",
    "OrchestratorExecutor",
    "ToolCallResult",
    "detect_intent",
    "detect_high_level_intent",
]
