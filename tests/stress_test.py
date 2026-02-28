import time
import random
import psutil
import os
from multiprocessing import Process
from app.core.event_bus import EventBus

def simulate_voice_commands(event_bus, n=100):
    fake_commands = [
        "Open browser", "What time is it?", "Search for X", "Play music", "Send email"
    ]
    for i in range(n):
        cmd = random.choice(fake_commands)
        event_bus.publish("USER_SPOKE", {"transcript": cmd})
        time.sleep(0.05)  # Accelerated: 20x faster than real time

def monitor_resources():
    print("Cycle,CPU%,RAM_MB,Chrome_Zombies,DB_Timeouts,Mem_Leak")
    process = psutil.Process(os.getpid())
    for cycle in range(100):
        cpu = psutil.cpu_percent(interval=0.1)
        ram = process.memory_info().rss / 1024 / 1024
        # Check for zombie Chrome processes
        chrome_zombies = len([p for p in psutil.process_iter(['name', 'status']) if p.info['name'] and 'chrome' in p.info['name'].lower() and p.info['status'] == psutil.STATUS_ZOMBIE])
        # Simulate DB timeouts (placeholder: count >10 open files as a warning)
        db_timeouts = 1 if len(process.open_files()) > 10 else 0
        mem_leak = 1 if ram > 1024 else 0
        print(f"{cycle},{cpu},{ram:.1f},{chrome_zombies},{db_timeouts},{mem_leak}")
        time.sleep(0.05)

def main():
    event_bus = EventBus()
    p1 = Process(target=simulate_voice_commands, args=(event_bus,))
    p2 = Process(target=monitor_resources)
    p1.start()
    p2.start()
    p1.join()
    p2.join()
    event_bus.stop()

if __name__ == "__main__":
    main()
