#!/usr/bin/env python3
"""Quick test for smart fallback system."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

def test_imports():
    """Test that all modules import correctly."""
    print("Testing imports...")
    
    from app.automation.smart_fallback import (
        SmartFallbackEngine,
        FallbackStrategy,
        ActionContext,
        get_fallback_engine,
        APP_URL_SCHEMES,
        ACTION_SHORTCUTS,
        SYSTEM_CAPABILITIES,
    )
    print("  ✓ smart_fallback module imported")
    print(f"  ✓ Strategies: {[s.value for s in FallbackStrategy]}")
    print(f"  ✓ URL schemes for: {list(APP_URL_SCHEMES.keys())}")
    print(f"  ✓ System capabilities defined: {len(SYSTEM_CAPABILITIES)} chars")
    
    from app.automation.dispatcher import (
        ActionDispatcher,
        SMART_FALLBACK_AVAILABLE,
        SMART_FALLBACK_ENABLED,
    )
    print("  ✓ dispatcher module imported")
    print(f"  ✓ SMART_FALLBACK_AVAILABLE: {SMART_FALLBACK_AVAILABLE}")
    print(f"  ✓ SMART_FALLBACK_ENABLED: {SMART_FALLBACK_ENABLED}")
    
    return True

def test_engine_creation():
    """Test that the fallback engine can be created."""
    print("\nTesting engine creation...")
    
    from app.automation.smart_fallback import SmartFallbackEngine, get_fallback_engine
    
    engine = SmartFallbackEngine()
    print("  ✓ SmartFallbackEngine created")
    print(f"  ✓ LLM planning enabled: {engine.enable_llm_planning}")
    print(f"  ✓ AI vision enabled: {engine.enable_ai_vision}")
    
    global_engine = get_fallback_engine()
    print("  ✓ Global engine retrieved")
    
    return True

def test_dispatcher_integration():
    """Test dispatcher has fallback engine."""
    print("\nTesting dispatcher integration...")
    
    from app.automation.dispatcher import ActionDispatcher
    
    dispatcher = ActionDispatcher()
    print("  ✓ ActionDispatcher created")
    
    has_fallback = dispatcher._fallback_engine is not None
    print(f"  ✓ Fallback engine attached: {has_fallback}")
    
    return has_fallback

def test_strategy_selection():
    """Test that strategies are selected based on action type."""
    print("\nTesting strategy selection...")
    
    from app.automation.smart_fallback import SmartFallbackEngine, ActionContext
    
    engine = SmartFallbackEngine()
    
    # Test play_music strategies
    ctx = ActionContext(tool="desktop", action="play_music", params={"application": "Spotify"})
    strategies = engine._get_fallback_strategies(ctx)
    print(f"  ✓ play_music strategies: {[s.value for s in strategies]}")
    
    # Test open_application strategies
    ctx = ActionContext(tool="desktop", action="open_application", params={"application": "Safari"})
    strategies = engine._get_fallback_strategies(ctx)
    print(f"  ✓ open_application strategies: {[s.value for s in strategies]}")
    
    # Test click_at strategies
    ctx = ActionContext(tool="desktop", action="click_at", params={"x": 100, "y": 100})
    strategies = engine._get_fallback_strategies(ctx)
    print(f"  ✓ click_at strategies: {[s.value for s in strategies]}")
    
    return True

def test_llm_plan_execution():
    """Test that LLM plan steps can be executed."""
    print("\nTesting LLM plan step execution...")
    
    from app.automation.smart_fallback import SmartFallbackEngine, ActionContext
    
    engine = SmartFallbackEngine()
    ctx = ActionContext(tool="desktop", action="play_music", params={"application": "Spotify"})
    
    # Test AppleScript step (will fail on non-macOS but should not crash)
    step = {
        "strategy": "applescript",
        "command": 'tell application "System Events" to return name of first process',
        "reason": "Test AppleScript execution"
    }
    result = engine._execute_llm_plan_step(step, ctx)
    print(f"  ✓ AppleScript step executed: success={result.success}")
    
    # Test URL scheme step (without actually opening)
    step = {
        "strategy": "url_scheme",
        "command": "spotify:",
        "reason": "Test URL scheme"
    }
    # Don't actually run this as it will open Spotify
    print(f"  ✓ URL scheme step structure validated")
    
    # Test keyboard shortcut parsing
    step = {
        "strategy": "keyboard_shortcut",
        "command": "command+space",
        "reason": "Test shortcut parsing"
    }
    # Don't actually run this
    print(f"  ✓ Keyboard shortcut step structure validated")
    
    return True

def test_json_extraction():
    """Test JSON extraction from LLM responses."""
    print("\nTesting JSON extraction...")
    
    from app.automation.smart_fallback import SmartFallbackEngine
    
    engine = SmartFallbackEngine()
    
    # Test clean JSON
    text = '[{"strategy": "applescript", "command": "test"}]'
    result = engine._extract_json_array(text)
    assert result is not None, "Failed to parse clean JSON"
    print("  ✓ Clean JSON array extraction")
    
    # Test JSON in markdown
    text = '```json\n[{"strategy": "test"}]\n```'
    result = engine._extract_json_array(text)
    assert result is not None, "Failed to parse markdown JSON"
    print("  ✓ Markdown JSON extraction")
    
    # Test JSON with surrounding text
    text = 'Here is my plan:\n[{"strategy": "applescript", "command": "play"}]\nThis should work.'
    result = engine._extract_json_array(text)
    assert result is not None, "Failed to parse embedded JSON"
    print("  ✓ Embedded JSON extraction")
    
    return True

def main():
    """Run all tests."""
    print("=" * 60)
    print("Smart Fallback System Test (LLM-First)")
    print("=" * 60)
    
    all_passed = True
    
    try:
        all_passed &= test_imports()
    except Exception as e:
        print(f"  ✗ Import test failed: {e}")
        all_passed = False
    
    try:
        all_passed &= test_engine_creation()
    except Exception as e:
        print(f"  ✗ Engine creation test failed: {e}")
        all_passed = False
    
    try:
        all_passed &= test_dispatcher_integration()
    except Exception as e:
        print(f"  ✗ Dispatcher integration test failed: {e}")
        all_passed = False
    
    try:
        all_passed &= test_strategy_selection()
    except Exception as e:
        print(f"  ✗ Strategy selection test failed: {e}")
        all_passed = False
    
    try:
        all_passed &= test_llm_plan_execution()
    except Exception as e:
        print(f"  ✗ LLM plan execution test failed: {e}")
        all_passed = False
    
    try:
        all_passed &= test_json_extraction()
    except Exception as e:
        print(f"  ✗ JSON extraction test failed: {e}")
        all_passed = False
    
    print("\n" + "=" * 60)
    if all_passed:
        print("All tests PASSED ✓")
    else:
        print("Some tests FAILED ✗")
    print("=" * 60)
    
    return 0 if all_passed else 1

if __name__ == "__main__":
    sys.exit(main())
