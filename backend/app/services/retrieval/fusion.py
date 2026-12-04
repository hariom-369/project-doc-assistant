"""Reciprocal Rank Fusion (RRF) for hybrid vector + keyword + exact clause search."""
from __future__ import annotations


def rrf_fuse(
    ranked_lists: list[list[int]],
    weights: list[float] | None = None,
    k: int = 60,
) -> list[tuple[int, float]]:
    """Fuse multiple ordered chunk-id lists into [(chunk_id, score)] sorted descending."""
    if weights is None:
        weights = [1.0] * len(ranked_lists)

    scores: dict[int, float] = {}
    for lst, weight in zip(ranked_lists, weights):
        for rank, item_id in enumerate(lst, start=1):
            scores[item_id] = scores.get(item_id, 0.0) + weight / (k + rank)

    return sorted(scores.items(), key=lambda x: x[1], reverse=True)
