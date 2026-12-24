"""Stand-ins that need no network, key or money. The same input always gives the same output."""

import hashlib
import math
import re
from collections.abc import Iterator, Sequence

from pydantic import BaseModel

from app.providers.base import EmbedKind, PageText, RerankHit, Usage

# fmt: off
COMMON = frozenset([
    "a", "an", "and", "at", "by", "for", "from", "in", "is", "it", "of",
    "on", "or", "the", "to", "was", "were", "what", "which",
])
# fmt: on


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[^\W_]+", text.lower()) if w not in COMMON]


class FakeLanguageModel:
    model_id = "fake-language"
    safe_for_private_data = True

    def read_page(self, image: bytes, mime: str) -> tuple[PageText, Usage]:
        return PageText(markdown="Text read from a scanned page."), self._usage("", "")

    def generate_json[T: BaseModel](
        self, system: str, user: str, schema: type[T]
    ) -> tuple[T, Usage]:
        return schema.model_validate({}), self._usage(system + user, "")

    def stream_text(self, system: str, user: str) -> Iterator[str | Usage]:
        reply = f"You wrote {len(words(user))} words."
        yield from re.findall(r"\S+\s*", reply)
        yield self._usage(system + user, reply)

    def _usage(self, sent: str, received: str) -> Usage:
        return Usage(self.model_id, len(sent) // 4, len(received) // 4)


class FakeEmbedder:
    """Hashes words into a vector, so texts that share words score as similar."""

    model_id = "fake-embedder"
    dimensions = 768
    safe_for_private_data = True

    def embed(self, texts: Sequence[str], kind: EmbedKind) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for word in words(text) or ["(empty)"]:
            slot = int.from_bytes(hashlib.sha256(word.encode()).digest()[:4])
            vector[slot % self.dimensions] += 1.0
        length = math.sqrt(sum(value * value for value in vector))
        return [value / length for value in vector]


class FakeReranker:
    """Scores a passage by the share of the query's words it contains."""

    model_id = "fake-reranker"
    safe_for_private_data = True

    def rerank(self, query: str, passages: Sequence[str], top_k: int) -> list[RerankHit]:
        wanted = set(words(query))
        hits = [
            RerankHit(index, len(wanted & set(words(passage))) / max(1, len(wanted)))
            for index, passage in enumerate(passages)
        ]
        return sorted(hits, key=lambda hit: (-hit.score, hit.index))[:top_k]
