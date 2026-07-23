import os
from typing import Optional

try:
    from qdrant_client import QdrantClient  # type: ignore
    from qdrant_client.http import models as qmodels  # type: ignore
    _QDRANT_AVAILABLE = True
except Exception:
    QdrantClient = object  # type: ignore[assignment]
    qmodels = None  # type: ignore[assignment]
    _QDRANT_AVAILABLE = False


DEFAULT_COLLECTION_NAME = "User_Memory"
DEFAULT_VECTOR_SIZE = 768


def get_qdrant_client(
    host: Optional[str] = None,
    port: Optional[int] = None,
) -> QdrantClient:
    if not _QDRANT_AVAILABLE:
        raise RuntimeError("qdrant_client is not installed.")
    # Default to localhost for host-machine execution; Docker can override via env.
    qdrant_host = host or os.getenv("QDRANT_HOST", "localhost")
    qdrant_port = int(port or os.getenv("QDRANT_PORT", "6333"))
    qdrant_timeout = float(os.getenv("QDRANT_TIMEOUT_SECONDS", "5"))
    return QdrantClient(host=qdrant_host, port=qdrant_port, timeout=qdrant_timeout)


def ensure_user_memory_collection(
    client: Optional[QdrantClient] = None,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    vector_size: int = DEFAULT_VECTOR_SIZE,
) -> None:
    if not _QDRANT_AVAILABLE or qmodels is None:
        raise RuntimeError("qdrant_client is not installed.")
    qdrant = client or get_qdrant_client()

    collections = qdrant.get_collections().collections
    if any(c.name == collection_name for c in collections):
        return

    qdrant.create_collection(
        collection_name=collection_name,
        vectors_config=qmodels.VectorParams(
            size=vector_size,
            distance=qmodels.Distance.COSINE,
        ),
    )
