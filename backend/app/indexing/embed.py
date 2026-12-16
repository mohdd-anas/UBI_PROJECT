"""Embedding provider interface. Default: local FastEmbed ONNX model (no external API).

The model name comes from settings.embed_model; its dimension must match the chunks.embedding
column (384 for BAAI/bge-small-en-v1.5). Changing the model means re-indexing every document.
Queries and passages are embedded with the model's own query/passage instructions.
"""

from functools import lru_cache
from typing import Protocol

from app.config import get_settings

DIMENSIONS = 384


class Embedder(Protocol):
    model: str

    def passages(self, texts: list[str]) -> list[list[float]]: ...

    def query(self, text: str) -> list[float]: ...


class FastEmbedEmbedder:
    def __init__(self, model: str, cache_dir: str | None):
        from fastembed import TextEmbedding

        self.model = model
        self._m = TextEmbedding(model_name=model, cache_dir=cache_dir)

    def passages(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._m.passage_embed(texts, batch_size=64)]

    def query(self, text: str) -> list[float]:
        return next(iter(self._m.query_embed([text]))).tolist()


@lru_cache(maxsize=1)
def get_embedder() -> Embedder:
    s = get_settings()
    e = FastEmbedEmbedder(s.embed_model, s.embed_cache_dir)
    dim = len(e.query("dimension probe"))
    if dim != DIMENSIONS:
        raise RuntimeError(f"embedding model {s.embed_model} has {dim} dimensions; the index expects {DIMENSIONS}")
    return e


def vector_literal(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"
