import os
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from dotenv import load_dotenv
from app.perception.manager import PerceptionManager


def main():
    load_dotenv()
    manager = PerceptionManager()
    manager.start()
    try:
        while True:
            ctx = manager.current_context
            if ctx.get("screen"):
                print(f"[\U0001F441 EYE] Active: {ctx['screen'].get('app_name', 'Unknown')}")
            if ctx.get("last_heard"):
                print(f"[\U0001F4DD STT] {ctx['last_heard']}")
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[Perception] Stopping...")
        manager.stop()

if __name__ == "__main__":
    main()
