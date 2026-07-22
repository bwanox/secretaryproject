# Debug Scripts

Manual, interactive dev tools — not part of the automated test suite and not run in CI.

- `debug_memory.py` — inspects why a specific memory/fact wasn't extracted or categorized.
- `quick_memory_check.py` — quick manual smoke check of the memory subsystem's imports.
- `verify_implementation.py` — manual smoke check that core subsystems import and wire up.
- `live_senses_monitor.py` — runs the perception manager live and prints screen/audio context (requires a display/mic; loops until Ctrl+C).

Run any of them directly with `python3 scripts/debug/<script>.py` from anywhere in the repo.

Automated tests live in `tests/` (unit) and `tests/integration/` (integration, run with `pytest`).
