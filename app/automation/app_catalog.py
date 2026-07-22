from __future__ import annotations

import difflib
import os
import re
from functools import lru_cache
from typing import Dict, List, Optional, Tuple


def _normalize_key(value: str) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


@lru_cache(maxsize=1)
def installed_apps_map() -> Dict[str, str]:
    paths = [
        "/Applications",
        os.path.expanduser("~/Applications"),
    ]
    out: Dict[str, str] = {}
    for base in paths:
        try:
            entries = os.listdir(base)
        except Exception:
            continue
        for entry in entries:
            if not entry.endswith(".app"):
                continue
            name = entry[:-4].strip()
            if not name:
                continue
            key = _normalize_key(name)
            if not key:
                continue
            out.setdefault(key, name)
    return out


def resolve_app_name(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    key = _normalize_key(raw)
    if not key:
        return raw
    apps = installed_apps_map()
    if key in apps:
        return apps[key]
    for k, v in apps.items():
        if k and (k in key or key in k):
            return v
    close = difflib.get_close_matches(key, list(apps.keys()), n=1, cutoff=0.82)
    if close:
        return apps[close[0]]
    return raw


def extract_explicit_apps(text: str, limit: int = 2) -> List[str]:
    raw = str(text or "").strip()
    if not raw:
        return []
    lowered = raw.lower()
    apps = installed_apps_map()
    found: List[Tuple[int, str]] = []
    for key, name in apps.items():
        if not key:
            continue
        pattern = r"\b" + re.escape(key) + r"\b"
        m = re.search(pattern, _normalize_key(lowered))
        if m:
            found.append((m.start(), name))
    found.sort(key=lambda x: x[0])
    out: List[str] = []
    seen: set[str] = set()
    for _, name in found:
        if name in seen:
            continue
        seen.add(name)
        out.append(name)
        if len(out) >= max(1, int(limit)):
            break
    return out

