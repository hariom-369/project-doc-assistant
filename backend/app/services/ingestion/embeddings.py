"""Local embeddings (BAAI/bge-small-en-v1.5, 384-dim) via SentenceTransformer or ONNX Runtime."""
from __future__ import annotations

import threading

from ...config import settings

BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
_EMBEDDER_LOCK = threading.Lock()
_ENCODE_LOCK = threading.Lock()
_EMBEDDER = None


class _OnnxEmbedder:
    """Lightweight ONNX Runtime embedder matching SentenceTransformer.encode() without PyTorch."""

    def __init__(self, model_name: str):
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        tok_path = hf_hub_download(model_name, "tokenizer.json")
        onnx_path = hf_hub_download(model_name, "onnx/model.onnx")
        self.tokenizer = Tokenizer.from_file(tok_path)
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        self.session = ort.InferenceSession(onnx_path, sess_options=opts, providers=["CPUExecutionProvider"])
        self.input_names = {inp.name for inp in self.session.get_inputs()}

    def encode(
        self,
        sentences: list[str],
        batch_size: int = 32,
        normalize_embeddings: bool = True,
        show_progress_bar: bool = False,
    ):
        import numpy as np

        if not sentences:
            return np.empty((0, settings.embedding_dim), dtype=np.float32)

        chunks = []
        for start in range(0, len(sentences), batch_size):
            batch = sentences[start : start + batch_size]
            encoded = self.tokenizer.encode_batch(batch)
            feed = {
                "input_ids": np.array([e.ids for e in encoded], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in encoded], dtype=np.int64),
            }
            if "token_type_ids" in self.input_names:
                feed["token_type_ids"] = np.array([e.type_ids for e in encoded], dtype=np.int64)
            vecs = self.session.run(None, feed)[0][:, 0, :]
            if normalize_embeddings:
                norms = np.linalg.norm(vecs, axis=1, keepdims=True)
                vecs = vecs / np.maximum(norms, 1e-12)
            chunks.append(vecs)
        return np.vstack(chunks)


def _create_embedder():
    backend = (settings.embedder_backend or "auto").lower()
    if backend == "onnx":
        return _OnnxEmbedder(settings.embedding_model)
    if backend == "torch":
        from sentence_transformers import SentenceTransformer

        return SentenceTransformer(settings.embedding_model)
    try:
        from sentence_transformers import SentenceTransformer

        return SentenceTransformer(settings.embedding_model)
    except ImportError:
        return _OnnxEmbedder(settings.embedding_model)


def get_embedder():
    global _EMBEDDER
    if _EMBEDDER is not None:
        return _EMBEDDER
    with _EMBEDDER_LOCK:
        if _EMBEDDER is None:
            _EMBEDDER = _create_embedder()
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
