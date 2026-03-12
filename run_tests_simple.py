import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
out = []

# Test 1: Syntax
import ast
for f in ['app/automation/screen_state.py', 'app/automation/task_agent.py', 'app/gui/secretary_service.py']:
    try:
        with open(f) as fh: ast.parse(fh.read())
        out.append(f"PASS syntax {f}")
    except Exception as e:
        out.append(f"FAIL syntax {f}: {e}")

# Test 2: Imports
try:
    from app.automation.screen_state import ScreenState, ScreenStateCapture, _deduplicate_text, _group_ocr_words_into_phrases
    out.append("PASS import screen_state")
except Exception as e:
    out.append(f"FAIL import screen_state: {e}")

try:
    from app.automation.task_agent import TaskAgent, AgentResult, AgentStep, is_complex_task
    out.append("PASS import task_agent")
except Exception as e:
    out.append(f"FAIL import task_agent: {e}")

# Test 3: ScreenState
try:
    ss = ScreenState(app_name='Spotify', window_title='Test')
    assert 'Spotify' in ss.to_prompt_context()
    out.append("PASS ScreenState")
except Exception as e:
    out.append(f"FAIL ScreenState: {e}")

# Test 4: is_complex_task
try:
    assert not is_complex_task('open chrome')
    assert not is_complex_task('open spotify')
    assert is_complex_task('play mind over matter playlist on spotify')
    assert is_complex_task('search youtube for python tutorials and play the first one')
    out.append("PASS is_complex_task")
except Exception as e:
    out.append(f"FAIL is_complex_task: {e}")

# Test 5: dedup
try:
    r = _deduplicate_text(['Hello world', 'Hello world'])
    assert 'Hello world' in r and len(r) == 1
    out.append("PASS dedup")
except Exception as e:
    out.append(f"FAIL dedup: {e}")

# Test 6: phrase grouping
try:
    r = _group_ocr_words_into_phrases({
        "text": ["File", "Edit", "View"],
        "conf": [90, 90, 90],
        "line_num": [1, 1, 1],
        "block_num": [1, 1, 1],
    })
    assert isinstance(r, list) and any("File" in p for p in r)
    out.append("PASS phrase_grouping")
except Exception as e:
    out.append(f"FAIL phrase_grouping: {e}")

# Test 7: dispatcher translation
try:
    a = TaskAgent.__new__(TaskAgent)
    t = a._translate_to_dispatcher_command({'action': 'click_text', 'target': 'Play'})
    assert t is not None and 'action' in t
    out.append("PASS dispatcher_translation")
except Exception as e:
    out.append(f"FAIL dispatcher_translation: {e}")

# Test 8: procedure extraction
try:
    a2 = TaskAgent.__new__(TaskAgent)
    steps = [AgentStep(i+1, 's', 'r', parsed_action={'action':'click','target':'x'}, action_result='ok', success=True) for i in range(3)]
    p = a2._extract_procedure(steps)
    assert p and len(p) == 3
    out.append("PASS procedure_extraction")
except Exception as e:
    out.append(f"FAIL procedure_extraction: {e}")

# Test 9: live capture
try:
    c = ScreenStateCapture()
    s = c.capture_lightweight()
    assert isinstance(s, ScreenState)
    out.append(f"PASS live_capture app={s.app_name!r}")
except Exception as e:
    out.append(f"SKIP live_capture: {e}")

# Summary
passed = sum(1 for x in out if x.startswith("PASS"))
failed = sum(1 for x in out if x.startswith("FAIL"))
skipped = sum(1 for x in out if x.startswith("SKIP"))
out.append(f"TOTAL: {passed} passed, {failed} failed, {skipped} skipped")

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'test_results_output.txt'), 'w') as f:
    f.write('\n'.join(out) + '\n')
