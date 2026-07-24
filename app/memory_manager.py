"""
MemoryManager: Qdrant-backed semantic-search index, used as an optional
augmentation on top of the primary Postgres-backed memory store
(AssistantMemory, via app.gui.services.memory_service.MemoryService).
"""
import hashlib
import os
import re
from typing import Any, Dict, Iterable, List, Optional

from qdrant_client.http import models as qmodels

from app.vector_store import DEFAULT_COLLECTION_NAME, DEFAULT_VECTOR_SIZE, ensure_user_memory_collection, get_qdrant_client

# Try to use the real embedding provider, fall back to hash-based
try:
    from app.embeddings import get_embedding_provider
    _EMBEDDING_PROVIDER = get_embedding_provider()
    _USE_REAL_EMBEDDINGS = True
except Exception:
    _EMBEDDING_PROVIDER = None
    _USE_REAL_EMBEDDINGS = False


class MemoryManager:
    def __init__(
        self,
        collection_name: Optional[str] = None,
        vector_size: Optional[int] = None,
    ) -> None:
        self.collection_name = collection_name or os.getenv("QDRANT_COLLECTION", DEFAULT_COLLECTION_NAME)
        self.vector_size = int(vector_size or os.getenv("QDRANT_VECTOR_SIZE", DEFAULT_VECTOR_SIZE))
        self.client = get_qdrant_client()
        ensure_user_memory_collection(
            client=self.client,
            collection_name=self.collection_name,
            vector_size=self.vector_size,
        )

    def upsert_memory_point(self, memory_id: int, user_key: str, text: str, metadata: Dict[str, Any]) -> None:
        clean_text = str(text or "").strip()
        vector = self._embed(clean_text)
        payload = dict(metadata or {})
        payload["user_key"] = str(user_key or "").strip()
        payload["memory_id"] = int(memory_id)
        payload["text"] = clean_text
        point_id = self._point_id(payload["user_key"], payload["memory_id"])
        point = qmodels.PointStruct(id=point_id, vector=vector, payload=payload)
        self.client.upsert(collection_name=self.collection_name, points=[point])

    def delete_memory_point(self, memory_id: int, user_key: str) -> None:
        selector = qmodels.Filter(
            must=[
                qmodels.FieldCondition(key="user_key", match=qmodels.MatchValue(value=str(user_key or "").strip())),
                qmodels.FieldCondition(key="memory_id", match=qmodels.MatchValue(value=int(memory_id))),
            ]
        )
        self.client.delete(collection_name=self.collection_name, points_selector=selector)

    def clear_user_points(self, user_key: str, memory_kinds: Optional[Iterable[str]] = None) -> None:
        conditions = [
            qmodels.FieldCondition(key="user_key", match=qmodels.MatchValue(value=str(user_key or "").strip()))
        ]
        kinds = [str(kind).strip().lower() for kind in (memory_kinds or []) if str(kind).strip()]
        if kinds:
            conditions.append(
                qmodels.FieldCondition(key="memory_kind", match=qmodels.MatchAny(any=kinds))
            )
        selector = qmodels.Filter(must=conditions)
        self.client.delete(collection_name=self.collection_name, points_selector=selector)

    def search_memory_points(
        self,
        query: str,
        user_key: str,
        limit: int = 6,
        memory_kinds: Optional[Iterable[str]] = None,
    ) -> List[Dict[str, Any]]:
        clean_query = str(query or "").strip()
        if not clean_query:
            return []
        vector = self._embed(clean_query)
        conditions = [
            qmodels.FieldCondition(key="user_key", match=qmodels.MatchValue(value=str(user_key or "").strip()))
        ]
        kinds = [str(kind).strip().lower() for kind in (memory_kinds or []) if str(kind).strip()]
        if kinds:
            conditions.append(
                qmodels.FieldCondition(key="memory_kind", match=qmodels.MatchAny(any=kinds))
            )
        selector = qmodels.Filter(must=conditions)
        if not hasattr(self.client, "search"):
            # Try falling back to query_points if using a very new version
            if hasattr(self.client, "query_points"):
                results = self.client.query_points(
                    collection_name=self.collection_name,
                    query=vector,
                    query_filter=selector,
                    limit=max(1, min(int(limit), 30)),
                    with_payload=True,
                ).points
            else:
                raise AttributeError("'QdrantClient' instance has no 'search' or 'query_points' attribute.")
        else:
            results = self.client.search(
                collection_name=self.collection_name,
                query_vector=vector,
                query_filter=selector,
                limit=max(1, min(int(limit), 30)),
                with_payload=True,
            )
        hits: List[Dict[str, Any]] = []
        for point in results:
            payload = dict(point.payload or {})
            text = str(payload.pop("text", "") or "")
            hits.append(
                {
                    "id": point.id,
                    "score": float(point.score or 0.0),
                    "metadata": payload,
                    "text": text,
                }
            )
        return hits

    def _embed(self, text: str) -> List[float]:
        """
        Generate embedding for text.
        Uses Ollama embeddings if available, falls back to hash-based.
        """
        # Try real embeddings first
        if _USE_REAL_EMBEDDINGS and _EMBEDDING_PROVIDER is not None:
            try:
                return _EMBEDDING_PROVIDER.embed(text)
            except Exception:
                pass  # Fall through to hash-based
        
        # Hash-based fallback
        tokens = re.findall(r"[a-zA-Z0-9_]+", text.lower())
        vector = [0.0 for _ in range(self.vector_size)]
        if not tokens:
            return vector
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            idx_a = int.from_bytes(digest[0:4], "big") % self.vector_size
            idx_b = int.from_bytes(digest[4:8], "big") % self.vector_size
            sign = 1.0 if digest[8] % 2 == 0 else -1.0
            vector[idx_a] += sign
            vector[idx_b] += sign * 0.5
        norm = sum(v * v for v in vector) ** 0.5
        if norm <= 0:
            return vector
        return [v / norm for v in vector]

    @staticmethod
    def _point_id(user_key: str, memory_id: int) -> int:
        seed = f"{user_key}:{memory_id}".encode("utf-8")
        value = int.from_bytes(hashlib.sha256(seed).digest()[0:8], "big")
        return value % (2**63 - 1)
