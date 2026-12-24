"""The one door to every AI provider. Checks the private-data rule on every call."""

from collections.abc import Iterator, Sequence
from functools import lru_cache

from pydantic import BaseModel

from app.providers.base import (
    Embedder,
    EmbedKind,
    LanguageModel,
    PageText,
    PrivateDataNotAllowed,
    Reranker,
    RerankHit,
    Usage,
)
from app.providers.fakes import FakeEmbedder, FakeLanguageModel, FakeReranker
from app.providers.gemini import GeminiEmbedder, GeminiLanguageModel
from app.providers.recording import RecordedEmbedder, RecordedLanguageModel, RecordedReranker
from app.providers.voyage import VoyageReranker
from app.settings import get_settings


class _Guard:
    def __init__(self, data_class: str) -> None:
        # Anything not clearly fictional is treated as private.
        self._private = data_class != "fictional"

    def _check(self, provider: LanguageModel | Embedder | Reranker) -> None:
        if self._private and not provider.safe_for_private_data:
            raise PrivateDataNotAllowed(f"{provider.model_id} is not cleared for private data")


class _GuardedLanguageModel(_Guard):
    def __init__(self, data_class: str, inner: LanguageModel) -> None:
        super().__init__(data_class)
        self._inner = inner
        self.model_id = inner.model_id
        self.safe_for_private_data = inner.safe_for_private_data

    def read_page(self, image: bytes, mime: str) -> tuple[PageText, Usage]:
        self._check(self._inner)
        return self._inner.read_page(image, mime)

    def generate_json[T: BaseModel](
        self, system: str, user: str, schema: type[T]
    ) -> tuple[T, Usage]:
        self._check(self._inner)
        return self._inner.generate_json(system, user, schema)

    def stream_text(self, system: str, user: str) -> Iterator[str | Usage]:
        # Not a generator itself, so the check runs now and not when reading starts.
        self._check(self._inner)
        return self._inner.stream_text(system, user)


class _GuardedEmbedder(_Guard):
    def __init__(self, data_class: str, inner: Embedder) -> None:
        super().__init__(data_class)
        self._inner = inner
        self.model_id = inner.model_id
        self.dimensions = inner.dimensions
        self.safe_for_private_data = inner.safe_for_private_data

    def embed(self, texts: Sequence[str], kind: EmbedKind) -> list[list[float]]:
        self._check(self._inner)
        return self._inner.embed(texts, kind)


class _GuardedReranker(_Guard):
    def __init__(self, data_class: str, inner: Reranker) -> None:
        super().__init__(data_class)
        self._inner = inner
        self.model_id = inner.model_id
        self.safe_for_private_data = inner.safe_for_private_data

    def rerank(self, query: str, passages: Sequence[str], top_k: int) -> list[RerankHit]:
        self._check(self._inner)
        return self._inner.rerank(query, passages, top_k)


class AiGateway:
    """AI access on behalf of one company. `reranker` is None when no key is set."""

    language: LanguageModel
    embedder: Embedder
    reranker: Reranker | None

    def __init__(
        self,
        data_class: str,
        language: LanguageModel,
        embedder: Embedder,
        reranker: Reranker | None,
    ) -> None:
        self.language = _GuardedLanguageModel(data_class, language)
        self.embedder = _GuardedEmbedder(data_class, embedder)
        self.reranker = _GuardedReranker(data_class, reranker) if reranker else None


@lru_cache
def _providers() -> tuple[LanguageModel, Embedder, Reranker | None]:
    """Made once per process, so that request pacing is shared."""
    settings = get_settings()
    if settings.ai_mode == "fake":
        return FakeLanguageModel(), FakeEmbedder(), FakeReranker()
    language: LanguageModel = GeminiLanguageModel(settings)
    embedder: Embedder = GeminiEmbedder(settings)
    replay = settings.ai_mode == "replay"
    # Replay needs no key, and saved results decide whether reranking is possible.
    reranker: Reranker | None = (
        VoyageReranker(settings) if settings.voyage_api_key or replay else None
    )
    if settings.ai_mode in ("record", "replay"):
        folder = settings.recordings_dir
        language = RecordedLanguageModel(language, folder, replay)
        embedder = RecordedEmbedder(embedder, folder, replay)
        reranker = RecordedReranker(reranker, folder, replay) if reranker else None
    return language, embedder, reranker


def gateway_for(data_class: str) -> AiGateway:
    return AiGateway(data_class, *_providers())


def embedder_for(data_class: str, model: str) -> Embedder:
    """An embedder for a model other than the one in use, to prepare for changing to it."""
    settings = get_settings()
    if settings.ai_mode == "fake":
        return _GuardedEmbedder(data_class, FakeEmbedder())
    changed = settings.model_copy(update={"embedding_model": model})
    return _GuardedEmbedder(data_class, GeminiEmbedder(changed))
