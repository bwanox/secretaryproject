"""
app.memory.index — convenience re-export facade for the memory package.

Allows callers to do::

    from app.memory.index import MemoryLane, MemoryEntry
    # instead of
    from app.memory import MemoryLane, MemoryEntry

All public names are imported from the package's ``__init__.py`` so this
file never diverges from the canonical export surface.
"""
from __future__ import annotations

from app.memory import *  # noqa: F401, F403 — intentional re-export facade
from app.memory import __all__  # noqa: F401
