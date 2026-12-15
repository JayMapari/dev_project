"""Lazy local Sentence Transformers embedding adapter."""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=1)
def _model():
    """Load the CPU-friendly embedding model only when vector search is used."""
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Encode text batches into normalized embedding vectors."""
    if not texts:
        return []
    return _model().encode(texts, normalize_embeddings=True).tolist()
