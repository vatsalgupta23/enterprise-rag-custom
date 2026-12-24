"""Reciprocal rank fusion: merges ranked lists whose scores cannot be compared."""

from collections import defaultdict
from collections.abc import Sequence
from uuid import UUID


def fuse(rankings: Sequence[Sequence[UUID]], k: int = 60) -> list[tuple[UUID, float]]:
    """Each list gives 1 / (k + place) to its items. Best first, ties in a steady order."""
    scores: dict[UUID, float] = defaultdict(float)
    for ranking in rankings:
        for place, item in enumerate(ranking, 1):
            scores[item] += 1 / (k + place)
    return sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))
