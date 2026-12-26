"""AI access for a long unattended run.

The app answers as best it can when a provider is limited. An eval must not count such an answer,
so here a short limit is waited out, and a daily one pauses the run.
"""

import logging
from collections.abc import Callable, Iterator, Sequence
from time import sleep

from app.providers.base import (
    Embedder,
    EmbedKind,
    LanguageModel,
    PageText,
    ProviderRateLimited,
    ProviderUnavailable,
    Reranker,
    RerankHit,
    Usage,
)
from pydantic import BaseModel

log = logging.getLogger("evals")

TRIES = 6
LONGEST_WAIT = 120


class Paused(Exception):
    """A limit will not clear soon. Finished work is kept."""


def _patiently[T](call: Callable[[], T]) -> T:
    reason = ""
    for attempt in range(1, TRIES + 1):
        try:
            return call()
        except ProviderRateLimited as limit:
            wait = limit.retry_after or 20 * attempt
            if limit.daily or wait > LONGEST_WAIT:
                raise Paused("the AI service's usage limit was reached") from limit
            reason = "the AI service kept asking to wait"
        except ProviderUnavailable:
            wait = 5 * attempt
            reason = "the AI service kept failing"
        log.info("waiting %.0f seconds", wait)
        sleep(wait)
    raise Paused(reason)


class PatientLanguageModel:
    def __init__(self, inner: LanguageModel) -> None:
        self._inner = inner
        self.model_id = inner.model_id
        self.safe_for_private_data = inner.safe_for_private_data

    def read_page(self, image: bytes, mime: str) -> tuple[PageText, Usage]:
        return _patiently(lambda: self._inner.read_page(image, mime))

    def generate_json[T: BaseModel](
        self, system: str, user: str, schema: type[T]
    ) -> tuple[T, Usage]:
        return _patiently(lambda: self._inner.generate_json(system, user, schema))

    def stream_text(self, system: str, user: str) -> Iterator[str | Usage]:
        # Collected first, so that a stream that breaks halfway is asked for again from the start.
        yield from _patiently(lambda: list(self._inner.stream_text(system, user)))


class PatientEmbedder:
    def __init__(self, inner: Embedder) -> None:
        self._inner = inner
        self.model_id = inner.model_id
        self.dimensions = inner.dimensions
        self.safe_for_private_data = inner.safe_for_private_data

    def embed(self, texts: Sequence[str], kind: EmbedKind) -> list[list[float]]:
        return _patiently(lambda: self._inner.embed(texts, kind))


class PatientReranker:
    def __init__(self, inner: Reranker) -> None:
        self._inner = inner
        self.model_id = inner.model_id
        self.safe_for_private_data = inner.safe_for_private_data

    def rerank(self, query: str, passages: Sequence[str], top_k: int) -> list[RerankHit]:
        return _patiently(lambda: self._inner.rerank(query, passages, top_k))
