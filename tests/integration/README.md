# Integration Scripts

Standalone scripts with real assertions, moved here from the repo root during cleanup. They are **not** run by `pytest` or CI — some call `sys.exit()` at import time, which crashes pytest's collector, and several exercise real subsystems (`SecretaryService`, live screen capture) that assume local services (Ollama, Postgres, Qdrant) or a display are available.

Run one directly when you need it:

```bash
python3 tests/integration/test_phase1_phase2.py
```

**Known status (as of this cleanup):** `test_improved_memory.py`, `test_memory_system.py`, and `test_phase1_phase2.py` each have pre-existing failing assertions unrelated to the reorg — they were already red before these files moved. Fixing the underlying logic is separate follow-up work; this pass only made the scripts importable from their new location.
