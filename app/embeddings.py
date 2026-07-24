"""
Embedding provider used for memory/semantic-search features.
Uses Ollama's embedding API for real vector embeddings instead of hash-based fakes.
Falls back to hash-based embeddings if Ollama is unavailable.
"""
from __future__ import annotations

import hashlib
import os
import re
import threading
from typing import List, Optional

try:
    import requests
except Exception:
    requests = None  # type: ignore


class EmbeddingProvider:
    """
    Provides text embeddings using Ollama or fallback hash-based method.
    
    Default model: nomic-embed-text (768 dimensions, good quality/speed balance)
    Alternative models: mxbai-embed-large (1024d), all-minilm (384d)
    """
    
    DEFAULT_MODEL = "nomic-embed-text"
    DEFAULT_VECTOR_SIZE = 768
    FALLBACK_VECTOR_SIZE = 768
    
    def __init__(
        self,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        vector_size: Optional[int] = None,
        timeout: int = 30,
    ) -> None:
        self.model = model or os.getenv("OLLAMA_EMBED_MODEL", self.DEFAULT_MODEL)
        self.base_url = base_url or self._resolve_base_url()
        self.vector_size = vector_size or int(
            os.getenv("OLLAMA_EMBED_SIZE", str(self.DEFAULT_VECTOR_SIZE))
        )
        self.timeout = timeout
        self._lock = threading.Lock()
        self._ollama_available: Optional[bool] = None
        self._cached_dimension: Optional[int] = None
    
    @staticmethod
    def _resolve_base_url() -> str:
        """Resolve Ollama base URL from environment."""
        preferred = os.getenv("OLLAMA_BASE_URL", "").strip()
        if preferred:
            return preferred.rstrip("/")
        return "http://localhost:11434"
    
    def _check_ollama_available(self) -> bool:
        """Check if Ollama embedding endpoint is available."""
        if requests is None:
            return False
        try:
            url = f"{self.base_url}/api/embeddings"
            resp = requests.post(
                url,
                json={"model": self.model, "prompt": "test"},
                timeout=5,
            )
            if resp.status_code == 200:
                data = resp.json()
                embedding = data.get("embedding", [])
                if embedding:
                    self._cached_dimension = len(embedding)
                    return True
            return False
        except Exception:
            return False
    
    @property
    def is_ollama_available(self) -> bool:
        """Check Ollama availability (cached after first check)."""
        if self._ollama_available is None:
            with self._lock:
                if self._ollama_available is None:
                    self._ollama_available = self._check_ollama_available()
        return self._ollama_available
    
    @property
    def dimension(self) -> int:
        """Return the embedding dimension."""
        if self._cached_dimension is not None:
            return self._cached_dimension
        if self.is_ollama_available and self._cached_dimension is not None:
            return self._cached_dimension
        return self.vector_size
    
    def embed(self, text: str) -> List[float]:
        """
        Generate embedding for text.
        Uses Ollama if available, falls back to hash-based embedding.
        """
        clean_text = str(text or "").strip()
        if not clean_text:
            return [0.0] * self.dimension
        
        if self.is_ollama_available:
            try:
                return self._embed_ollama(clean_text)
            except Exception:
                # Fall back to hash-based on error
                pass
        
        return self._embed_hash(clean_text)
    
    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        """Generate embeddings for multiple texts."""
        return [self.embed(text) for text in texts]
    
    def _embed_ollama(self, text: str) -> List[float]:
        """Generate embedding using Ollama API."""
        if requests is None:
            raise RuntimeError("requests not available")
        
        url = f"{self.base_url}/api/embeddings"
        response = requests.post(
            url,
            json={"model": self.model, "prompt": text},
            timeout=self.timeout,
        )
        response.raise_for_status()
        data = response.json()
        embedding = data.get("embedding", [])
        
        if not embedding:
            raise ValueError("Empty embedding returned from Ollama")
        
        # Cache the actual dimension
        if self._cached_dimension is None:
            self._cached_dimension = len(embedding)
        
        return embedding
    
    def _embed_hash(self, text: str) -> List[float]:
        """
        Generate hash-based embedding as fallback.
        Uses token hashing to create sparse vectors, then normalizes.
        """
        tokens = re.findall(r"[a-zA-Z0-9_]+", text.lower())
        vector = [0.0] * self.vector_size
        
        if not tokens:
            return vector
        
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            idx_a = int.from_bytes(digest[0:4], "big") % self.vector_size
            idx_b = int.from_bytes(digest[4:8], "big") % self.vector_size
            sign = 1.0 if digest[8] % 2 == 0 else -1.0
            vector[idx_a] += sign
            vector[idx_b] += sign * 0.5
        
        # L2 normalize
        norm = sum(v * v for v in vector) ** 0.5
        if norm > 0:
            vector = [v / norm for v in vector]
        
        return vector


# Global singleton instance
_embedding_provider: Optional[EmbeddingProvider] = None
_provider_lock = threading.Lock()


def get_embedding_provider() -> EmbeddingProvider:
    """Get or create the global embedding provider instance."""
    global _embedding_provider
    if _embedding_provider is None:
        with _provider_lock:
            if _embedding_provider is None:
                _embedding_provider = EmbeddingProvider()
    return _embedding_provider


def embed_text(text: str) -> List[float]:
    """Convenience function to embed text using the global provider."""
    return get_embedding_provider().embed(text)


def embed_texts(texts: List[str]) -> List[List[float]]:
    """Convenience function to embed multiple texts."""
    return get_embedding_provider().embed_batch(texts)
