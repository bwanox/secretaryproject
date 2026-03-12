from typing import Dict, Tuple
import re
from app.privacy.identity_store import IdentityStore
from app.privacy.sensitivity import compute_privacy

_DEFAULT_ENTITIES = {
    "Bilal Sahili": "PERSON_001",
    "Ensakje.com": "ORG_001",
}

def _normalize_placeholder(code: str) -> str:
    normalized = str(code or "").strip()
    if not normalized:
        return ""
    if normalized.startswith("<<") and normalized.endswith(">>"):
        return normalized
    return f"<<{normalized}>>"

def _normalize_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()

def build_placeholder_map(store: IdentityStore) -> Dict[str, str]:
    mapping = {k: _normalize_placeholder(v) for k, v in _DEFAULT_ENTITIES.items()}
    for k, v in store.all_placeholders().items():
        mapping[k] = _normalize_placeholder(v)
    return mapping

def ensure_mappings(store: IdentityStore) -> Dict[str, str]:
    existing = store.all_placeholders()
    updated = dict(existing)
    for k, v in _DEFAULT_ENTITIES.items():
        if k not in existing:
            store.set_placeholder(k, _normalize_placeholder(v))
            updated[k] = _normalize_placeholder(v)
    return updated

def map_placeholders(text: str, store: IdentityStore) -> Tuple[str, Dict[str, str]]:
    ensure_mappings(store)
    mapping = build_placeholder_map(store)
    redacted = text
    replacements: Dict[str, str] = {}
    for entity, code in mapping.items():
        pattern = re.escape(entity)
        if re.search(pattern, redacted, flags=re.IGNORECASE):
            placeholder = _normalize_placeholder(code)
            redacted = re.sub(pattern, placeholder, redacted, flags=re.IGNORECASE)
            replacements[entity] = placeholder
    priv = compute_privacy(text)
    label_counts: Dict[str, int] = {}
    for m in priv.get("matched", []):
        label = m.get("label")
        value = str(m.get("value", "") or "")
        if not value:
            continue
        if value in replacements:
            continue
        label_key = str(label or "data").upper()
        label_counts[label_key] = label_counts.get(label_key, 0) + 1
        placeholder = f"<<{label_key}_{label_counts[label_key]}>>"
        pattern = re.escape(value)
        if re.search(pattern, redacted, flags=re.IGNORECASE):
            redacted = re.sub(pattern, placeholder, redacted, flags=re.IGNORECASE)
            replacements[value] = placeholder
    return _normalize_spaces(redacted), replacements
