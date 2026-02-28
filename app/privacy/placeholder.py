from typing import Dict, Tuple
import re
from app.privacy.identity_store import IdentityStore
from app.privacy.sensitivity import compute_privacy

_DEFAULT_ENTITIES = {
    "Bilal Sahili": "ENTITY_001",
    "Ensakje.com": "ENTITY_002",
}

def _normalize_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()

def build_placeholder_map(store: IdentityStore) -> Dict[str, str]:
    mapping = dict(_DEFAULT_ENTITIES)
    for k, v in store.all_placeholders().items():
        mapping[k] = v
    return mapping

def ensure_mappings(store: IdentityStore) -> Dict[str, str]:
    existing = store.all_placeholders()
    updated = dict(existing)
    for k, v in _DEFAULT_ENTITIES.items():
        if k not in existing:
            store.set_placeholder(k, v)
            updated[k] = v
    return updated

def map_placeholders(text: str, store: IdentityStore) -> Tuple[str, Dict[str, str]]:
    ensure_mappings(store)
    mapping = build_placeholder_map(store)
    redacted = text
    replacements: Dict[str, str] = {}
    for entity, code in mapping.items():
        pattern = re.escape(entity)
        if re.search(pattern, redacted, flags=re.IGNORECASE):
            redacted = re.sub(pattern, code, redacted, flags=re.IGNORECASE)
            replacements[entity] = code
    priv = compute_privacy(text)
    for m in priv.get("matched", []):
        label = m.get("label")
        value = str(m.get("value", "") or "")
        if not value:
            continue
        placeholder = f"{label.upper()}_X"
        pattern = re.escape(value)
        if re.search(pattern, redacted, flags=re.IGNORECASE):
            redacted = re.sub(pattern, placeholder, redacted, flags=re.IGNORECASE)
            replacements[value] = placeholder
    return _normalize_spaces(redacted), replacements
