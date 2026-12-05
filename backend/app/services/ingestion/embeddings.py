"""Local sentence-transformer embeddings (BAAI/bge-small-en-v1.5, 384-dim)."""
from __future__ import annotations

import threading

from ...config import settings

BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
_EMBEDDER_LOCK = threading.Lock()
_ENCODE_LOCK = threading.Lock()
_EMBEDDER = None


def get_embedder():
    global _EMBEDDER
    if _EMBEDDER is not None:
        return _EMBEDDER
    with _EMBEDDER_LOCK:
        if _EMBEDDER is None:
            from sentence_transformers import SentenceTransformer

            _EMBEDDER = SentenceTransformer(settings.embedding_model)
    return _EMBEDDER


def to_pgvector(vec: list[float]) -> str:
    return "[" + ",".join(f"{float(v):.8f}" for v in vec) + "]"


def prefixes(model_name: str) -> tuple[str, str]:
    """(query prefix, passage prefix) expected by the embedding model family."""
    name = model_name.lower()
    if "e5" in name:
        return "query: ", "passage: "
    if "bge" in name and "-en" in name:
        return BGE_QUERY_PREFIX, ""
    return "", ""


def embed_texts(texts: list[str], batch_size: int | None = None) -> list[list[float]]:
    """Embed passages (indexing side)."""
    if not texts:
        return []
    _, passage_prefix = prefixes(settings.embedding_model)
    model = get_embedder()
    bs = batch_size or settings.embedding_batch_size
    with _ENCODE_LOCK:
        vectors = model.encode(
            [passage_prefix + t for t in texts], batch_size=bs, normalize_embeddings=True, show_progress_bar=False
        )
    return [v.tolist() for v in vectors]


def embed_query(query: str) -> list[float]:
    query_prefix, _ = prefixes(settings.embedding_model)
    model = get_embedder()
    with _ENCODE_LOCK:
        vec = model.encode([query_prefix + query], normalize_embeddings=True, show_progress_bar=False)[0]
    return vec.tolist()
