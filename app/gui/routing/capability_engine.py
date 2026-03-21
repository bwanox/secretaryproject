import os
import subprocess
from typing import Any, Dict, Optional

def _cpu_usage() -> float:
    try:
        load1 = os.getloadavg()[0]
        cores = os.cpu_count() or 1
        return min(1.0, float(load1 / max(1, cores)))
    except Exception:
        return 0.5

def _free_ram_gb() -> float:
    try:
        if os.name == "posix" and subprocess.call(["sysctl", "-n", "hw.memsize"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
            vm = subprocess.check_output(["vm_stat"], text=True)
            pages_free = 0
            pages_inactive = 0
            for line in vm.splitlines():
                if "Pages free" in line:
                    pages_free = int("".join([c for c in line if c.isdigit()]))
                if "Pages inactive" in line:
                    pages_inactive = int("".join([c for c in line if c.isdigit()]))
            page_size = 4096
            return float((pages_free + pages_inactive) * page_size) / (1024 ** 3)
    except Exception:
        pass
    try:
        if os.path.exists("/proc/meminfo"):
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                total = 0
                available = 0
                for line in f:
                    if line.startswith("MemTotal:"):
                        total = int(line.split()[1])
                    if line.startswith("MemAvailable:"):
                        available = int(line.split()[1])
                if available > 0:
                    return float(available) / (1024 ** 2)
                if total > 0:
                    return float(total) / (1024 ** 2) * 0.2
    except Exception:
        pass
    return 4.0

def _model_required_ram_gb(model_b: int) -> float:
    if model_b <= 4:
        return 5.0
    if model_b <= 8:
        return 9.0
    if model_b <= 13:
        return 14.0
    return 20.0

def _queue_pressure(service: Any) -> float:
    pressure = 0.0
    try:
        if getattr(service, "_assistant_running", False):
            pressure += 0.3
        pending = len(getattr(service, "_pending_voice_prompts", []))
        pressure += min(0.7, float(pending) / 5.0)
    except Exception:
        pass
    return min(1.0, pressure)

# ---------------------------------------------------------------------------
# Factual / reasoning cloud boost
# ---------------------------------------------------------------------------

# Intents that benefit most from cloud LLM reasoning (larger models handle
# factual lookups, logical analysis, and code critique better).
_FACTUAL_INTENTS = frozenset({"reasoning", "analysis", "coding"})

# Extra cloud_benefit added for these intents when sensitivity is low.
# Kept small enough not to override explicit privacy preferences.
_FACTUAL_CLOUD_BOOST = 0.15


def compute_capability_scores(service: Any, router: Dict[str, Any], prompt: str = "") -> Dict[str, float]:
    user_priv = float(os.getenv("USER_PRIVACY_PREFERENCE", "1.0") or "1.0")
    sensitivity = float(router.get("sensitivity", 0.0))
    privacy_score = float(min(1.0, max(0.0, sensitivity * user_priv)))
    profile = getattr(service, "_system_profile", {}) or {}
    model_b = int(profile.get("model_size_b", 0) or 0)
    free_ram = _free_ram_gb()
    required = _model_required_ram_gb(model_b)
    cpu = _cpu_usage()
    queue = _queue_pressure(service)
    if free_ram < required + 1.5:
        local_feasible = 0.0
    else:
        local_feasible = float(min(1.0, max(0.0, (free_ram / max(1.0, required)) * (1.0 - cpu) * (1.0 - queue))))
    complexity = float(router.get("complexity", 0.0))
    requires_long_context = bool(router.get("requires_long_context", False))
    router_confidence = float(router.get("confidence", 0.5))
    cloud_benefit = float(min(1.0, max(0.0, complexity + (1.0 if requires_long_context else 0.0) + (1.0 - router_confidence))))
    local_tps = float(profile.get("tokens_per_sec") or float(os.getenv("OLLAMA_TOKENS_PER_SEC", "20") or "20"))
    cloud_tps = float(os.getenv("CLOUD_TOKENS_PER_SEC", "40") or "40")
    prompt_tokens = float(max(1.0, len(prompt or "") / 4.0))
    expected_local_time = float(prompt_tokens / max(1.0, local_tps))
    expected_cloud_time = float(prompt_tokens / max(1.0, cloud_tps))
    budget = float(os.getenv("USER_CLOUD_TOKEN_BUDGET", "0") or "0")
    used = float(getattr(service, "_cloud_tokens_today", 0.0))
    if budget > 0 and used > budget:
        cloud_benefit = max(0.0, cloud_benefit * 0.7)
    tool_required = bool(router.get("tool_required", False))

    # ------------------------------------------------------------------
    # Factual boost — raise cloud_benefit for reasoning/analysis intents
    # with low privacy risk.  These queries (time, factual questions,
    # code analysis) benefit disproportionately from larger cloud models.
    # ------------------------------------------------------------------
    intent = str(router.get("intent", "")).strip().lower()
    factual_boost = 0.0
    if intent in _FACTUAL_INTENTS and sensitivity < 0.3:
        factual_boost = _FACTUAL_CLOUD_BOOST
        cloud_benefit = float(min(1.0, cloud_benefit + factual_boost))

    return {
        "privacy_score": privacy_score,
        "local_feasibility": local_feasible,
        "cloud_benefit": cloud_benefit,
        "complexity": float(min(1.0, max(0.0, complexity))),
        "tool_required": 1.0 if tool_required else 0.0,
        "expected_local_time": expected_local_time,
        "expected_cloud_time": expected_cloud_time,
        # New key — existing callers that don't read it will safely ignore it
        "factual_boost": factual_boost,
    }
