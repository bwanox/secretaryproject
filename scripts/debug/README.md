# Debug Scripts

Manual, interactive dev tools — not part of the automated test suite and not run in CI.

- `debug_memory.py` — inspects why a specific memory/fact wasn't extracted or categorized.
- `verify_implementation.py` — manual smoke check that core subsystems import and wire up.
- `live_senses_monitor.py` — runs the perception manager live and prints screen/audio context (requires a display/mic; loops until Ctrl+C).
- `browser_reliability_baseline.py` — runs a small fixed set of real browser/desktop automation requests (open app, open URL, web search, search+click+summarize) against a live bridge process and reports pass/fail. Each task is a genuine multi-minute LLM-driven run, not a simulation; re-run this (ideally with `--runs N` for N>1) after future changes to see whether the actual success rate is moving, rather than judging reliability off ad hoc manual checks. Requires Docker services up and real Safari on macOS.

Run any of them directly with `python3 scripts/debug/<script>.py` from anywhere in the repo.

Automated tests live in `tests/` (unit) and `tests/integration/` (integration, run with `pytest`).
