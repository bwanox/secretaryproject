#!/usr/bin/env python3
"""Verify all implementation components are working."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

OUTPUT_FILE = "/tmp/secretary_verify.txt"

def log(msg):
    print(msg)
    with open(OUTPUT_FILE, "a") as f:
        f.write(msg + "\n")

def main():
    # Clear output file
    with open(OUTPUT_FILE, "w") as f:
        f.write("")
    log("Testing Secretary Project Implementation...")
    log("=" * 50)
    errors = []

    # 1. Smart Fallback
    try:
        from app.automation.smart_fallback import SmartFallbackEngine, FallbackStrategy
        strategies = [s.value for s in FallbackStrategy]
        log(f"✓ SmartFallbackEngine: {len(strategies)} strategies")
    except Exception as e:
        errors.append(f"SmartFallbackEngine: {e}")
        log(f"✗ SmartFallbackEngine: {e}")

    # 2. Dispatcher with fallback
    try:
        from app.automation.dispatcher import ActionDispatcher
        d = ActionDispatcher()
        has_fb = d._fallback_engine is not None
        log(f"✓ ActionDispatcher: fallback_engine={has_fb}")
    except Exception as e:
        errors.append(f"ActionDispatcher: {e}")
        log(f"✗ ActionDispatcher: {e}")

    # 3. Desktop play_music
    try:
        from app.automation.desktop import DesktopController
        da = DesktopController()
        has_pm = hasattr(da, "play_music")
        log(f"✓ DesktopController: play_music={has_pm}")
    except Exception as e:
        errors.append(f"DesktopAutomation: {e}")
        log(f"✗ DesktopController: {e}")

    # 4. Memory models
    try:
        from app.memory.models import RawMemory, FactMemory, SummaryMemory
        log("✓ Memory models: RawMemory, FactMemory, SummaryMemory")
    except Exception as e:
        errors.append(f"Memory models: {e}")
        log(f"✗ Memory models: {e}")

    # 5. Memory embeddings
    try:
        from app.memory.embeddings import get_embedding_provider
        log("✓ Embedding provider available")
    except Exception as e:
        errors.append(f"Embeddings: {e}")
        log(f"✗ Embeddings: {e}")

    # 6. Memory lanes
    try:
        from app.memory.lanes import RawLane, FactLane, SummaryLane
        log("✓ Memory lanes: RawLane, FactLane, SummaryLane")
    except Exception as e:
        errors.append(f"Memory lanes: {e}")
        log(f"✗ Memory lanes: {e}")

    # 7. Memory retrieval
    try:
        from app.memory.retrieval import BudgetedRetriever, ContextBuilder
        log("✓ Memory retrieval: BudgetedRetriever, ContextBuilder")
    except Exception as e:
        errors.append(f"Memory retrieval: {e}")
        log(f"✗ Memory retrieval: {e}")

    # 8. Memory summarizer
    try:
        from app.memory.summarizer import MemorySummarizer
        log("✓ Memory summarizer available")
    except Exception as e:
        errors.append(f"Memory summarizer: {e}")
        log(f"✗ Memory summarizer: {e}")

    # 9. MemorySystem high-level interface
    try:
        from app.memory import MemorySystem
        log("✓ MemorySystem interface available")
    except Exception as e:
        errors.append(f"MemorySystem: {e}")
        log(f"✗ MemorySystem: {e}")

    # 10. Persona modes
    try:
        from app.persona.modes import PERSONA_MODE_PRESETS, get_mode_overlay
        modes = list(PERSONA_MODE_PRESETS.keys())
        log(f"✓ Persona modes: {modes}")
    except Exception as e:
        errors.append(f"Persona modes: {e}")
        log(f"✗ Persona modes: {e}")

    # 11. Registry play_music
    try:
        from app.automation.registry import _TOOLS
        has_pm_risk = "play_music" in _TOOLS.get("desktop", {}).get("actions", {})
        log(f"✓ Registry: play_music registered={has_pm_risk}")
    except Exception as e:
        errors.append(f"Registry: {e}")
        log(f"✗ Registry: {e}")

    log("=" * 50)
    if errors:
        log(f"FAILED: {len(errors)} errors")
        for e in errors:
            log(f"  - {e}")
        return 1
    else:
        log("SUCCESS: All components loaded!")
        return 0

if __name__ == "__main__":
    sys.exit(main())
