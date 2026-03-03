import sys, os, traceback
OUTFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'test_results_output.txt')

try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    
    # Step 1: Syntax
    import ast
    results = []
    for f in ['app/automation/screen_state.py', 'app/automation/task_agent.py']:
        with open(f) as fh:
            ast.parse(fh.read())
        results.append(f"PASS: syntax {f}")
    
    with open('app/gui/secretary_service.py') as fh:
        ast.parse(fh.read())
    results.append("PASS: syntax secretary_service.py")
    
    # Step 2: Import screen_state
    from app.automation.screen_state import ScreenState, ScreenStateCapture
    results.append("PASS: import screen_state")
    
    # Step 3: Import task_agent
    from app.automation.task_agent import TaskAgent, AgentResult, AgentStep, is_complex_task
    results.append("PASS: import task_agent")
    
    # Step 4: ScreenState
    ss = ScreenState(app_name='Test', window_title='Win')
    ctx = ss.to_prompt_context()
    results.append(f"PASS: ScreenState (ctx len={len(ctx)})")
    
    # Step 5: is_complex_task
    assert not is_complex_task('open chrome')
    assert is_complex_task('play mind over matter playlist on spotify')
    results.append("PASS: is_complex_task")
    
    # Step 6: dispatcher translation
    a = TaskAgent.__new__(TaskAgent)
    t = a._translate_to_dispatcher_command({'action': 'click_text', 'target': 'Play'})
    results.append(f"PASS: dispatcher_translation => {t}")
    
    # Step 7: procedure extraction 
    steps = [AgentStep(i+1, 's', 'r', parsed_action={'action':'click','target':'x'}, action_result='ok', success=True) for i in range(3)]
    p = a._extract_procedure(steps, 'test')
    results.append(f"PASS: procedure_extraction => {len(p['steps'])} steps")

    # Step 8: service source check
    with open('app/gui/secretary_service.py') as f:
        src = f.read()
    for name in ['_run_task_agent', '_get_screen_state_context', 'TASK_AGENT_AVAILABLE', 'SCREEN_STATE_AVAILABLE']:
        assert name in src, f"{name} not found in secretary_service.py"
    results.append("PASS: secretary_service integration markers")
    
    # Summary
    passed = sum(1 for r in results if 'PASS' in r)
    results.append(f"\nALL {passed} TESTS PASSED")
    
    with open(OUTFILE, 'w') as f:
        f.write('\n'.join(results) + '\n')

except Exception:
    tb = traceback.format_exc()
    with open(OUTFILE, 'w') as f:
        f.write(f"CRASH:\n{tb}\n")
        if 'results' in dir():
            f.write('\nPartial results:\n')
            f.write('\n'.join(results) + '\n')
