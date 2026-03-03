import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
outpath = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_cr.txt')
f = open(outpath, 'w')
f.write('start\n')
f.flush()
try:
    from app.automation.task_agent import is_complex_task
    f.write('import ok\n')
    f.flush()
    
    tests = [
        'play piano playlist on spotify',
        'play the piano playlist on spotify',
        'play mind over matter playlist on spotify',
        'open spotify and play piano playlist',
        'open photo booth and take a picture',
    ]
    for t in tests:
        r = is_complex_task(t)
        f.write(f'{r}: {t}\n')
        f.flush()
    f.write('ALL DONE\n')
except Exception as e:
    import traceback
    f.write(f'ERR: {e}\n')
    traceback.print_exc(file=f)
f.close()
