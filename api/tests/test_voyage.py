import json

import httpx2
import pytest

from app.providers.base import ProviderRateLimited, ProviderUnavailable, RerankHit
from app.providers.pacing import Pacer
from app.providers.voyage import VoyageReranker
from app.settings import Settings

KEY = "secret-voyage-key"


def reranker(reply):
    sent = []

    def handle(request):
        sent.append(request)
        if isinstance(reply, Exception):
            raise reply
        return reply

    settings = Settings(_env_file=None, voyage_api_key=KEY)
    return VoyageReranker(
        settings, http=httpx2.Client(transport=httpx2.MockTransport(handle))
    ), sent


def test_scores_come_back_best_first():
    data = [{"index": 0, "relevance_score": 0.2}, {"index": 1, "relevance_score": 0.9}]
    model, sent = reranker(httpx2.Response(200, json={"data": data}))
    assert model.rerank("q", ["a", "b"], 2) == [RerankHit(1, 0.9), RerankHit(0, 0.2)]
    assert str(sent[0].url) == "https://api.voyageai.com/v1/rerank"
    assert json.loads(sent[0].content) == {
        "query": "q",
        "documents": ["a", "b"],
        "model": "rerank-3",
        "top_k": 2,
    }


def test_limit_carries_retry_time():
    model, _ = reranker(httpx2.Response(429, headers={"retry-after": "20"}, json={}))
    with pytest.raises(ProviderRateLimited) as caught:
        model.rerank("q", ["a"], 1)
    assert caught.value.retry_after == 20


@pytest.mark.parametrize(
    "reply",
    [
        httpx2.Response(500),
        httpx2.Response(401, json={"detail": f"bad {KEY}"}),
        httpx2.Response(200, json={"unexpected": True}),
        httpx2.Response(200, json={"data": [{"index": 9, "relevance_score": 1}]}),
        httpx2.ReadTimeout("slow"),
    ],
)
def test_failures_become_unavailable_without_the_key(reply):
    model, _ = reranker(reply)
    with pytest.raises(ProviderUnavailable) as caught:
        model.rerank("q", ["a"], 1)
    assert KEY not in str(caught.value) + repr(caught.value.__cause__)


def test_nothing_to_rank_needs_no_request():
    model, sent = reranker(httpx2.Response(500))
    assert model.rerank("q", [], 8) == [] and sent == []


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def test_pacer_allows_a_burst_then_waits_for_the_minute():
    clock = Clock()
    pacer = Pacer(3, max_wait=100, clock=clock, sleep=clock.sleep)
    for _ in range(3):
        pacer.wait()
    assert clock.now == 0
    pacer.wait()
    assert clock.now == pytest.approx(60)


def test_pacer_refuses_a_wait_longer_than_allowed():
    clock = Clock()
    pacer = Pacer(1, max_wait=4, clock=clock, sleep=clock.sleep)
    pacer.wait()
    clock.now = 10
    with pytest.raises(ProviderRateLimited) as caught:
        pacer.wait()
    assert caught.value.retry_after == pytest.approx(50)
    assert clock.now == 10
