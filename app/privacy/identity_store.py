import json
import os
import threading
from typing import Any, Dict, Optional

_SERVICE_NAME = "secretary_identity"
_LOCK = threading.Lock()

try:
    import keyring  # type: ignore
except Exception:
    keyring = None  # type: ignore

def _file_path() -> str:
    home = os.path.expanduser("~")
    return os.path.join(home, ".secretary_identity.json")

def _read_file_store() -> Dict[str, Any]:
    path = _file_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def _write_file_store(data: Dict[str, Any]) -> None:
    path = _file_path()
    try:
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as f:
                json.dump({}, f)
            os.chmod(path, 0o600)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass

class IdentityStore:
    def __init__(self, username: str = "default") -> None:
        self.username = username or "default"

    def _get_all(self) -> Dict[str, Any]:
        if keyring is not None:
            raw = keyring.get_password(_SERVICE_NAME, self.username) or ""
            if not raw:
                return {}
            try:
                return json.loads(raw)
            except Exception:
                return {}
        return _read_file_store().get(self.username, {})

    def _set_all(self, data: Dict[str, Any]) -> None:
        if keyring is not None:
            try:
                keyring.set_password(_SERVICE_NAME, self.username, json.dumps(data))
                return
            except Exception:
                pass
        store = _read_file_store()
        store[self.username] = data
        _write_file_store(store)

    def set_fact(self, key: str, value: Any) -> None:
        with _LOCK:
            data = self._get_all()
            facts = data.get("facts", {})
            versions = data.get("fact_versions", {})
            v = int(versions.get(key, 0) or 0) + 1
            facts[key] = value
            versions[key] = v
            data["facts"] = facts
            data["fact_versions"] = versions
            self._set_all(data)

    def get_fact(self, key: str) -> Optional[Any]:
        data = self._get_all()
        facts = data.get("facts", {})
        return facts.get(key)

    def get_fact_version(self, key: str) -> int:
        data = self._get_all()
        versions = data.get("fact_versions", {})
        try:
            return int(versions.get(key, 0) or 0)
        except Exception:
            return 0

    def set_placeholder(self, entity: str, placeholder: str) -> None:
        with _LOCK:
            data = self._get_all()
            mapping = data.get("placeholders", {})
            mapping[str(entity)] = str(placeholder)
            data["placeholders"] = mapping
            self._set_all(data)

    def get_placeholder(self, entity: str) -> Optional[str]:
        data = self._get_all()
        mapping = data.get("placeholders", {})
        return mapping.get(str(entity))

    def all_placeholders(self) -> Dict[str, str]:
        data = self._get_all()
        mapping = data.get("placeholders", {})
        cast: Dict[str, str] = {}
        for k, v in mapping.items():
            cast[str(k)] = str(v)
        return cast
