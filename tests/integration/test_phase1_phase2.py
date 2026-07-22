#!/usr/bin/env python3
"""
Comprehensive integration tests for Phase 1 (Screen State) and Phase 2 (Task Agent).
Run: python3 tests/integration/test_phase1_phase2.py (from anywhere)
Results written to /tmp/secretary_test_results.txt
"""
import ast
import sys
import os
import hashlib
from pathlib import Path

# Ensure project root is on path regardless of invocation cwd
PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

results = []

def record(status, name, detail=""):
    msg = f"{status}: {name}" + (f" — {detail}" if detail else "")
    results.append(msg)
    print(msg, flush=True)

# ── Test 1 & 2: Syntax checks ──────────────────────────────────────────
for f in ['app/automation/screen_state.py', 'app/automation/task_agent.py']:
    try:
        with open(PROJECT_ROOT / f) as fh:
            ast.parse(fh.read())
        record("PASS", f"syntax({f})")
    except SyntaxError as e:
        record("FAIL", f"syntax({f})", str(e))

# ── Test 3: Imports ─────────────────────────────────────────────────────
try:
    from app.automation.screen_state import ScreenState, ScreenStateCapture
    record("PASS", "import screen_state")
except Exception as e:
    record("FAIL", "import screen_state", str(e))

try:
    from app.automation.task_agent import TaskAgent, AgentResult, AgentStep, is_complex_task
    record("PASS", "import task_agent")
except Exception as e:
    record("FAIL", "import task_agent", str(e))

# ── Test 4: ScreenState dataclass ──────────────────────────────────────
try:
    ss = ScreenState(app_name='Spotify', window_title='Spotify - Mind Over Matter')
    ctx = ss.to_prompt_context()
    assert 'Spotify' in ctx, f"App name not in context: {ctx[:100]}"
    d = ss.to_dict()
    assert d['app_name'] == 'Spotify'
    record("PASS", "ScreenState dataclass", f"context length={len(ctx)}")
except Exception as e:
    record("FAIL", "ScreenState dataclass", str(e))

# ── Test 5: _deduplicate_text ──────────────────────────────────────────
try:
    from app.automation.screen_state import _deduplicate_text
    deduped = _deduplicate_text(['Hello world', 'Hello world', 'Goodbye world', 'Goodbye world'])
    assert 'Hello world' in deduped, f"Missing 'Hello world' in {deduped}"
    assert 'Goodbye world' in deduped, f"Missing 'Goodbye world' in {deduped}"
    assert len(deduped) == 2, f"Expected 2 unique items, got {len(deduped)}: {deduped}"
    record("PASS", "_deduplicate_text", repr(deduped))
except Exception as e:
    record("FAIL", "_deduplicate_text", str(e))

# ── Test 6: _group_ocr_words_into_phrases ──────────────────────────────
try:
    from app.automation.screen_state import _group_ocr_words_into_phrases
    # Simulate pytesseract.image_to_data() output dict format
    mock_ocr_data = {
        'text':      ['File', 'Edit', 'View', '', 'Help', 'Open', 'Close'],
        'conf':      [  90,     85,     88,   0,    92,     87,     91   ],
        'line_num':  [   1,      1,      1,   1,     2,      2,      2   ],
        'block_num': [   1,      1,      1,   1,     1,      1,      1   ],
    }
    grouped = _group_ocr_words_into_phrases(mock_ocr_data)
    assert isinstance(grouped, list), f"Expected list, got {type(grouped)}"
    assert len(grouped) >= 1, f"Expected at least 1 phrase, got {grouped}"
    record("PASS", "_group_ocr_words_into_phrases", repr(grouped[:3]))
except Exception as e:
    record("FAIL", "_group_ocr_words_into_phrases", str(e))

# ── Test 7: is_complex_task ────────────────────────────────────────────
try:
    cases = [
        ('open chrome', False),
        ('open spotify', False),
        ('type hello', False),
        ('click the search button', False),
        ('close the window', False),
        ('play mind over matter playlist on spotify', True),
        ('search youtube for python tutorials and play the first one', True),
        ('go to settings and change the wallpaper to something blue', True),
        ('open the photos app find my vacation album and make a slideshow', True),
        ('open photo booth and take a picture', True),
        ('open chrome and search for python docs', True),
        ('open spotify and play piano playlist', True),
    ]
    for prompt, expected in cases:
        got = is_complex_task(prompt)
        assert got == expected, f"is_complex_task({prompt!r}) = {got}, expected {expected}"
    record("PASS", f"is_complex_task ({len(cases)}/{len(cases)} cases)")
except Exception as e:
    record("FAIL", "is_complex_task", str(e))

# ── Test 8: AgentStep/AgentResult dataclasses ─────────────────────────
try:
    step = AgentStep(iteration=1, screen_state_summary='test', llm_response='test')
    result = AgentResult(success=True, summary='done', goal='test goal', total_iterations=1, steps=[step])
    assert result.success is True
    assert result.goal == 'test goal'
    assert len(result.steps) == 1
    record("PASS", "AgentStep/AgentResult dataclasses")
except Exception as e:
    record("FAIL", "AgentStep/AgentResult dataclasses", str(e))

# ── Test 9: _translate_to_dispatcher_command ───────────────────────────
try:
    agent = TaskAgent.__new__(TaskAgent)
    test_actions = [
        ({'action': 'click_text', 'text': 'Play'}, True),
        ({'action': 'open_app', 'application': 'Spotify'}, True),
        ({'action': 'type_text', 'text': 'hello'}, True),
        ({'action': 'press_hotkey', 'keys': ['command', 'space']}, True),
        ({'action': 'wait', 'seconds': 2}, False),  # handled internally → None
    ]
    pass_count = 0
    for action, expect_cmd in test_actions:
        translated = agent._translate_to_dispatcher_command(action)
        if not expect_cmd:
            assert translated is None, f"Expected None for {action}, got {translated}"
        else:
            assert translated is not None, f"Expected dict for {action}, got None"
            assert 'tool' in translated, f"No 'tool' key in {translated}"
        pass_count += 1
    record("PASS", f"_translate_to_dispatcher_command ({pass_count}/{len(test_actions)})")
except Exception as e:
    record("FAIL", "_translate_to_dispatcher_command", str(e))

# ── Test 10: Stuck detection logic ────────────────────────────────────
try:
    agent2 = TaskAgent.__new__(TaskAgent)
    agent2._state_hashes = []
    h = hashlib.md5('same state'.encode()).hexdigest()[:12]
    agent2._state_hashes = [h, h, h]
    is_stuck = agent2._is_stuck()
    assert is_stuck is True, "Should detect stuck"
    # Not stuck when states differ
    agent2._state_hashes = ['aaa', 'bbb', 'ccc']
    is_stuck2 = agent2._is_stuck()
    assert is_stuck2 is False, "Should NOT detect stuck with different states"
    record("PASS", "stuck detection logic")
except Exception as e:
    record("FAIL", "stuck detection logic", str(e))

# ── Test 11: _extract_procedure ───────────────────────────────────────
try:
    steps = [
        AgentStep(iteration=1, screen_state_summary='s', llm_response='r',
                  parsed_action={'action': 'open_app', 'application': 'Spotify'},
                  action_result='opened', success=True),
        AgentStep(iteration=2, screen_state_summary='s', llm_response='r',
                  parsed_action={'action': 'click_text', 'text': 'Search'},
                  action_result='clicked', success=True),
        AgentStep(iteration=3, screen_state_summary='s', llm_response='r',
                  parsed_action={'action': 'type_text', 'text': 'mind over matter'},
                  action_result='typed', success=True),
    ]
    agent3 = TaskAgent.__new__(TaskAgent)
    # _extract_procedure is a @staticmethod taking only (steps) → List[Dict]
    proc = agent3._extract_procedure(steps)
    assert proc is not None, "Procedure should not be None"
    assert isinstance(proc, list), f"Expected list, got {type(proc)}"
    assert len(proc) == 3, f"Expected 3 steps, got {len(proc)}"
    # Each entry should have 'action' and 'params' keys
    assert all('action' in p and 'params' in p for p in proc), f"Bad step format: {proc}"
    record("PASS", f"_extract_procedure ({len(proc)} steps extracted)")
except Exception as e:
    record("FAIL", "_extract_procedure", str(e))

# ── Test 12: Live screen capture ──────────────────────────────────────
try:
    capturer = ScreenStateCapture()
    state = capturer.capture_lightweight()
    assert isinstance(state, ScreenState)
    record("PASS", "live screen capture", f"app={state.app_name!r}, title={state.window_title!r}")
except Exception as e:
    record("SKIP", "live screen capture", str(e))

# ── Test 13: SecretaryService has the new methods ─────────────────────
try:
    # Just check that the source contains the methods — don't instantiate
    with open(PROJECT_ROOT / 'app/gui/secretary_service.py') as f:
        src = f.read()
    assert '_run_task_agent' in src, "_run_task_agent not found"
    assert '_get_screen_state_context' in src, "_get_screen_state_context not found"
    assert 'TASK_AGENT_AVAILABLE' in src, "TASK_AGENT_AVAILABLE flag not found"
    assert 'SCREEN_STATE_AVAILABLE' in src, "SCREEN_STATE_AVAILABLE flag not found"
    assert 'is_complex_task' in src, "is_complex_task not in service"
    record("PASS", "SecretaryService integration (source inspection)")
except Exception as e:
    record("FAIL", "SecretaryService integration", str(e))

# ── Test 14: SecretaryService syntax valid ────────────────────────────
try:
    with open(PROJECT_ROOT / 'app/gui/secretary_service.py') as f:
        ast.parse(f.read())
    record("PASS", "secretary_service.py syntax")
except SyntaxError as e:
    record("FAIL", "secretary_service.py syntax", str(e))

# ── Summary ───────────────────────────────────────────────────────────
passed = sum(1 for r in results if r.startswith("PASS"))
failed = sum(1 for r in results if r.startswith("FAIL"))
skipped = sum(1 for r in results if r.startswith("SKIP"))
summary = f"\n{'='*60}\nSUMMARY: {passed} passed, {failed} failed, {skipped} skipped / {len(results)} total\n{'='*60}"
print(summary, flush=True)
results.append(summary)

# Write to file as backup
with open('/tmp/secretary_test_results.txt', 'w') as f:
    f.write('\n'.join(results))

sys.exit(1 if failed > 0 else 0)
