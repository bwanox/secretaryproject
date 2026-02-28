import time
from typing import Dict

_stats: Dict[str, Dict[str, float]] = {}

def _key(tool: str, action: str) -> str:
    return f"{tool}:{action}"

def record(tool: str, action: str, success: bool, latency_ms: float) -> None:
    k = _key(tool, action)
    s = _stats.get(k) or {"count": 0.0, "success": 0.0, "error": 0.0, "p50_ms": 0.0, "p95_ms": 0.0}
    s["count"] = s["count"] + 1.0
    if success:
        s["success"] = s["success"] + 1.0
    else:
        s["error"] = s["error"] + 1.0
    # Exponentially weighted moving percentiles (approximation)
    lam = 0.2
    s["p50_ms"] = (s["p50_ms"] * (1 - lam)) + (latency_ms * lam)
    s["p95_ms"] = (s["p95_ms"] * (1 - lam)) + (latency_ms * lam * 1.5)
    _stats[k] = s

def get_stats() -> Dict[str, Dict[str, float]]:
    return dict(_stats)
