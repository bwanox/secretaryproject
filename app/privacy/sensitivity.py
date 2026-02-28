import re
from typing import Dict, List, Tuple

_REGISTRY: List[Tuple[str, float, str]] = [
    (r"\b\d{3}-\d{2}-\d{4}\b", 0.95, "ssn"),
    (r"\b\d{16}\b", 0.9, "credit_card"),
    (r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", 0.7, "email"),
    (r"\b\+?\d{1,3}[-\s]?\(?\d{2,4}\)?[-\s]?\d{3,4}[-\s]?\d{3,4}\b", 0.6, "phone"),
    (r"\b(?:street|ave|road|rd|blvd|boulevard|drive|dr)\b", 0.5, "address"),
    (r"\bpassword\b", 0.9, "password"),
    (r"\biban\b", 0.8, "iban"),
    (r"\bmedical\b|\ballergy\b|\bmedication\b", 0.75, "medical"),
    (r"\bsalary\b|\bincome\b|\bpay\b|\bbudget\b", 0.6, "finance"),
    (r"\bproject\s+[A-Za-z0-9_-]+\b", 0.4, "project_name"),
    (r"\bhabit\b|\balways\b|\boften\b|\broutine\b", 0.3, "habit"),
]

def compute_privacy(prompt: str) -> Dict[str, any]:
    text = (prompt or "")
    total = 0.0
    matched: List[Dict[str, any]] = []
    seen = set()
    for pattern, score, label in _REGISTRY:
        try:
            found = re.findall(pattern, text, flags=re.IGNORECASE)
        except Exception:
            found = []
        for m in found:
            key = f"{label}:{m}"
            if key in seen:
                continue
            seen.add(key)
            matched.append({"label": label, "value": m, "score": float(score)})
            total = max(total, float(score))
    return {"score": float(min(max(total, 0.0), 1.0)), "matched": matched}
