"""Voyage AI reranking. One request, so it is called directly without their library."""

from collections.abc import Sequence

import httpx2
from pydantic import BaseModel, ValidationError

from app.providers.base import ProviderRateLimited, ProviderUnavailable, RerankHit
from app.providers.pacing import Pacer
from app.settings import Settings

URL = "https://api.voyageai.com/v1/rerank"


class _Score(BaseModel):
    index: int
    relevance_score: float


class _Reply(BaseModel):
    data: list[_Score]


class VoyageReranker:
    # Their terms for private data have not been confirmed (design, section 4).
    safe_for_private_data = False

    def __init__(self, settings: Settings, http: httpx2.Client | None = None) -> None:
        self.model_id = settings.rerank_model
        self._key = settings.voyage_api_key
        self._http = http or httpx2.Client(timeout=15)
        self._pacer = Pacer(settings.voyage_rpm, settings.pacing_max_wait_seconds)

    def rerank(self, query: str, passages: Sequence[str], top_k: int) -> list[RerankHit]:
        if not passages:
            return []
        if self._key is None:
            raise ProviderUnavailable("No Voyage key is set")
        self._pacer.wait()
        try:
            reply = self._http.post(
                URL,
                headers={"Authorization": f"Bearer {self._key.get_secret_value()}"},
                json={
                    "query": query,
                    "documents": list(passages),
                    "model": self.model_id,
                    "top_k": top_k,
                },
            )
        except httpx2.HTTPError as error:
            raise ProviderUnavailable(f"Voyage: {type(error).__name__}") from None
        if reply.status_code == 429:
            delay = reply.headers.get("retry-after", "")
            raise ProviderRateLimited(float(delay) if delay.isdigit() else None)
        if reply.status_code != 200:
            raise ProviderUnavailable(f"Voyage replied {reply.status_code}")
        try:
            scores = _Reply.model_validate_json(reply.content).data
        except ValidationError:
            raise ProviderUnavailable("Voyage sent an unexpected reply") from None
        if any(not 0 <= score.index < len(passages) for score in scores):
            raise ProviderUnavailable("Voyage sent an unexpected reply")
        hits = [RerankHit(score.index, score.relevance_score) for score in scores]
        return sorted(hits, key=lambda hit: -hit.score)
