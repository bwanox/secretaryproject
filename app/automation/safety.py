"""
Shared hazard-detection primitives.

Single source of truth for the dangerous-keyword and path-allowlist checks
used both by ActionDispatcher._hazard_check (the primary action path) and
SmartFallbackEngine (the LLM-driven recovery path) -- previously each had
its own copy, and the fallback path had none at all.
"""
from __future__ import annotations

import os
import pathlib
from typing import Optional

DANGEROUS_KEYWORDS = [
    "rm -rf", "sudo", "killall", "shutdown", "reboot", "diskutil", "mkfs", "chmod -R /", "chown -R /",
    "defaults write com.apple.finder", "csrutil", "launchctl remove", "launchctl unload",
    "dd if=", ":(){",  # dd disk-overwrite and shell fork-bomb patterns
]

_BLOCKED_PATH_PREFIXES = [
    pathlib.Path("/System"), pathlib.Path("/Library"), pathlib.Path("/usr"),
    pathlib.Path("/etc"), pathlib.Path("/var"), pathlib.Path("/bin"),
    pathlib.Path("/sbin"), pathlib.Path("/opt"),
]


def is_dangerous_text(text: Optional[str]) -> bool:
    """True if the text contains a known dangerous command pattern."""
    lowered = (text or "").lower()
    # Compare case-insensitively: keywords like "chmod -R /" contain a
    # deliberately-capitalized shell flag (chmod's recursive flag is -R,
    # not -r) that would otherwise never match the lowercased input.
    return any(k.lower() in lowered for k in DANGEROUS_KEYWORDS)


def path_allowed(p: Optional[str]) -> bool:
    """True if the path is under the user's home directory and not a blocked system root."""
    if not p:
        return False
    try:
        home = pathlib.Path(os.path.expanduser("~")).resolve()
        path = pathlib.Path(p).expanduser().resolve()
        if any(str(path).startswith(str(b)) for b in _BLOCKED_PATH_PREFIXES):
            return False
        return str(path).startswith(str(home))
    except Exception:
        return False
