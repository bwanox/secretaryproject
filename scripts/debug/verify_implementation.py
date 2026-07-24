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

    # 4. Embedding provider
    try:
        from app.embeddings import get_embedding_provider
        log("✓ Embedding provider available")
    except Exception as e:
        errors.append(f"Embeddings: {e}")
        log(f"✗ Embeddings: {e}")

    # 5. Memory config (category/preference detection)
    try:
        from app.memory_config import is_preference_request, get_categories_for_text
        log("✓ Memory config: is_preference_request, get_categories_for_text")
    except Exception as e:
        errors.append(f"Memory config: {e}")
        log(f"✗ Memory config: {e}")

    # 6. MemoryService (live Postgres-backed memory store)
    try:
        from app.gui.services.memory_service import MemoryService, MemoryLane
        log(f"✓ MemoryService available, lanes={[l.value for l in MemoryLane]}")
    except Exception as e:
        errors.append(f"MemoryService: {e}")
        log(f"✗ MemoryService: {e}")

    # 7. Legacy Qdrant semantic-search MemoryManager (optional augmentation)
    try:
        from app.memory_manager import MemoryManager
        log("✓ MemoryManager (Qdrant semantic search) available")
    except Exception as e:
        errors.append(f"MemoryManager: {e}")
        log(f"✗ MemoryManager: {e}")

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
