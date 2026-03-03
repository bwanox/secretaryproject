import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
f = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '_cr2.txt'), 'w')
try:
    from app.automation.task_agent import is_complex_task
    tests = [
        ('play piano playlist on spotify', True),
        ('play the piano playlist on spotify', True),
        ('play mind over matter playlist on spotify', True),
        ('open spotify and play piano playlist', True),
        ('open photo booth and take a picture', True),
        ('open chrome and search for python docs', True),
        ('open spotify', False),
        ('set volume to 50', False),
        ('type hello', False),
        ('open terminal and run a command', True),
    ]
    passed = 0
    for prompt, expected in tests:
        got = is_complex_task(prompt)
        status = 'OK' if got == expected else 'FAIL'
        f.write(f'{status}: is_complex_task({prompt!r}) = {got}, expected {expected}\n')
        if got == expected:
            passed += 1
    f.write(f'\n{passed}/{len(tests)} passed\n')
except Exception as e:
    import traceback
    f.write(f'ERR: {e}\n')
    traceback.print_exc(file=f)
f.close()
