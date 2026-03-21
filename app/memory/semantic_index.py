"""
app.memory.semantic_index — lightweight semantic index stub.

Provides a minimal ``SemanticIndex`` class backed by an in-memory
dictionary.  The search logic uses basic token overlap (Jaccard-like)
so the module works without any external vector database or embedding
service installed.

This is designed to be a drop-in stub that can be replaced by a full
Qdrant / FAISS / Chroma implementation later without changing the
consumer API.

Usage::

    idx = SemanticIndex(namespace="user_facts")
    idx.upsert("fact_001", "I am based in Dubai", {"kind": "identity"})
    results = idx.search("where do I live", top_k=3)
    for item in results:
        print(item["id"], item["score"], item["text"])
"""
from __future__ import annotations

import re
import threading
from typing import Any, Dict, Iterator, List, Optional


def _tokenise(text: str) -> set[str]:
    """Lowercase word-split tokeniser (no dependencies required)."""
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _jaccard_similarity(a: set[str], b: set[str]) -> float:
    """Return Jaccard similarity between two token sets."""
    if not a or not b:
        return 0.0
    intersection = len(a & b)
    union = len(a | b)
    return float(intersection / union) if union else 0.0


class IndexEntry:
    """One record stored in the index."""

    __slots__ = ("id", "text", "tokens", "metadata")

    def __init__(self, id: str, text: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        self.id = id
        self.text = text
        self.tokens: set[str] = _tokenise(text)
        self.metadata: Dict[str, Any] = metadata or {}


class SemanticIndex:
    """
    Thread-safe in-memory semantic index with token-overlap scoring.

    Parameters
    ----------
    namespace : str
        Logical partition name (used for logging; multiple instances
        with different namespaces can coexist).
    max_entries : int
        Maximum number of entries to keep.  When the limit is reached,
        the oldest entry is evicted on each new ``upsert``.
    """

    def __init__(self, namespace: str = "default", max_entries: int = 5000) -> None:
        self._namespace = namespace
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._store: Dict[str, IndexEntry] = {}
        self._insertion_order: List[str] = []  # for FIFO eviction

    # ------------------------------------------------------------------
    # Write API
    # ------------------------------------------------------------------

    def upsert(
        self,
        id: str,
        text: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Insert or update a record.

        Parameters
        ----------
        id : str
            Unique identifier for the record.
        text : str
            Plain-text content to index.
        metadata : dict, optional
            Arbitrary key-value pairs stored alongside the text.
        """
        entry = IndexEntry(id=id, text=text, metadata=metadata or {})
        with self._lock:
            if id not in self._store:
                # Evict oldest if full
                if len(self._store) >= self._max_entries:
                    oldest_id = self._insertion_order.pop(0)
                    self._store.pop(oldest_id, None)
                self._insertion_order.append(id)
            self._store[id] = entry

    def delete(self, id: str) -> bool:
        """
        Remove a record by ID.

        Returns ``True`` if the record existed and was removed.
        """
        with self._lock:
            if id in self._store:
                del self._store[id]
                try:
                    self._insertion_order.remove(id)
                except ValueError:
                    pass
                return True
        return False

    def clear(self) -> None:
        """Remove all records from the index."""
        with self._lock:
            self._store.clear()
            self._insertion_order.clear()

    # ------------------------------------------------------------------
    # Read API
    # ------------------------------------------------------------------

    def search(
        self,
        query: str,
        top_k: int = 5,
        min_score: float = 0.0,
        filter_metadata: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Search for the most semantically similar records.

        Parameters
        ----------
        query : str
            Free-text search query.
        top_k : int
            Maximum number of results to return.
        min_score : float
            Minimum similarity score (0–1) for a result to be included.
        filter_metadata : dict, optional
            If provided, only records whose metadata contains ALL of
            these key-value pairs are considered.

        Returns
        -------
        list of dicts
            Each dict has keys: ``id``, ``text``, ``score``, ``metadata``.
        """
        query_tokens = _tokenise(query)
        if not query_tokens:
            return []

        results: List[Dict[str, Any]] = []
        with self._lock:
            entries = list(self._store.values())

        for entry in entries:
            # Metadata filter
            if filter_metadata:
                if not all(entry.metadata.get(k) == v for k, v in filter_metadata.items()):
                    continue
            score = _jaccard_similarity(query_tokens, entry.tokens)
            if score >= min_score:
                results.append({
                    "id": entry.id,
                    "text": entry.text,
                    "score": score,
                    "metadata": entry.metadata,
                })

        # Sort descending by score, take top_k
        results.sort(key=lambda r: r["score"], reverse=True)
        return results[:top_k]

    def get(self, id: str) -> Optional[Dict[str, Any]]:
        """Retrieve a single record by ID, or None if not found."""
        with self._lock:
            entry = self._store.get(id)
        if entry is None:
            return None
        return {
            "id": entry.id,
            "text": entry.text,
            "score": 1.0,
            "metadata": entry.metadata,
        }

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)

    def __iter__(self) -> Iterator[str]:
        with self._lock:
            ids = list(self._store.keys())
        return iter(ids)

    def __repr__(self) -> str:
        return f"<SemanticIndex namespace={self._namespace!r} size={len(self)}>"
