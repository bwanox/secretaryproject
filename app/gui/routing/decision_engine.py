from typing import Any, Dict

def decide_route(router: Dict[str, Any], scores: Dict[str, float], user_fast_mode: bool = False) -> Dict[str, Any]:
    if scores.get("tool_required", 0.0) >= 0.5:
        return {"route": "tool", "needs_redaction": False, "local_score": 0.0, "cloud_score": 0.0}
    privacy = float(scores.get("privacy_score", 0.0))
    local_feas = float(scores.get("local_feasibility", 0.0))
    complexity = float(scores.get("complexity", 0.0))
    cloud_benefit = float(scores.get("cloud_benefit", 0.0))
    local_score = (privacy * 0.5) + (local_feas * 0.3) - (complexity * 0.2)
    cloud_score = (cloud_benefit * 0.6) + (complexity * 0.4) - (privacy * 0.5)
    needs_redaction = privacy >= 0.4
    if user_fast_mode:
        tl = float(scores.get("expected_local_time", 0.0))
        tc = float(scores.get("expected_cloud_time", 0.0))
        if tl <= tc and local_feas >= 0.5:
            return {"route": "local", "needs_redaction": False, "local_score": local_score, "cloud_score": cloud_score}
    return (
        {"route": "local", "needs_redaction": False, "local_score": local_score, "cloud_score": cloud_score}
        if local_score > cloud_score
        else {"route": "cloud", "needs_redaction": needs_redaction, "local_score": local_score, "cloud_score": cloud_score}
    )
