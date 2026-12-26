import pytest
from pydantic import BaseModel

from app.providers.base import PrivateDataNotAllowed, Usage
from app.providers.fakes import FakeEmbedder, FakeLanguageModel, FakeReranker
from app.providers.gateway import AiGateway, gateway_for


class Answer(BaseModel):
    text: str


ALL_GATEWAY_CALLS = {
    "read_page": lambda g: g.language.read_page(b"image", "image/png"),
    "generate_json": lambda g: g.language.generate_json("system", "user", Answer),
    "stream_text": lambda g: list(g.language.stream_text("system", "user")),
    "embed": lambda g: g.embedder.embed(["text"], "document"),
    "rerank": lambda g: g.reranker.rerank("q", ["a"], 1),
}


class Spy:
    """Stands in for every provider and counts anything that reaches it."""

    model_id = "spy"
    dimensions = 768

    def __init__(self, safe):
        self.safe_for_private_data = safe
        self.calls = 0

    def _count(self, *_):
        self.calls += 1
        return []

    read_page = generate_json = embed = rerank = _count

    def stream_text(self, *_):
        self.calls += 1
        yield Usage("spy", 0, 0)


@pytest.mark.parametrize("call", ALL_GATEWAY_CALLS.values(), ids=ALL_GATEWAY_CALLS.keys())
def test_private_company_never_reaches_unsafe_provider(call):
    spy = Spy(safe=False)
    with pytest.raises(PrivateDataNotAllowed):
        call(AiGateway("private", spy, spy, spy))
    assert spy.calls == 0


@pytest.mark.parametrize("call", ALL_GATEWAY_CALLS.values(), ids=ALL_GATEWAY_CALLS.keys())
@pytest.mark.parametrize(("data_class", "safe"), [("fictional", False), ("private", True)])
def test_allowed_calls_go_through(call, data_class, safe):
    spy = Spy(safe=safe)
    call(AiGateway(data_class, spy, spy, spy))
    assert spy.calls == 1


def test_refusal_happens_before_streaming_starts():
    spy = Spy(safe=False)
    with pytest.raises(PrivateDataNotAllowed):
        AiGateway("private", spy, spy, spy).language.stream_text("s", "u")


def test_unknown_data_class_is_treated_as_private():
    spy = Spy(safe=False)
    with pytest.raises(PrivateDataNotAllowed):
        AiGateway("something else", spy, spy, spy).embedder.embed(["x"], "query")


def test_gateway_for_uses_fakes_in_fake_mode():
    gateway = gateway_for("fictional")
    assert gateway.embedder.model_id == "fake-embedder"
    assert gateway.reranker is not None


def test_no_reranker_without_a_key(monkeypatch):
    from app.providers import gateway
    from app.settings import Settings

    settings = Settings(_env_file=None, ai_mode="live", gemini_api_key="k", voyage_api_key=None)
    monkeypatch.setattr(gateway, "get_settings", lambda: settings)
    gateway._providers.cache_clear()
    try:
        assert gateway.gateway_for("fictional").reranker is None
    finally:
        gateway._providers.cache_clear()


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_fake_embedder_scores_shared_words_as_similar():
    a, b, c = FakeEmbedder().embed(
        ["toluene drum storage", "drum storage of toluene", "invoice payment due"], "document"
    )
    assert len(a) == 768
    assert cosine(a, a) == pytest.approx(1)
    assert cosine(a, b) > cosine(a, c)
    assert FakeEmbedder().embed(["toluene drum storage"], "query") == [a]


def test_fake_reranker_prefers_shared_words():
    hits = FakeReranker().rerank("purity of batch 114", ["invoice", "batch 114 purity 99.2"], 1)
    assert [hit.index for hit in hits] == [1]


def test_fake_language_model_streams_usage_last():
    *parts, usage = FakeLanguageModel().stream_text("system", "Question: hello")
    assert parts and all(isinstance(part, str) for part in parts)
    assert isinstance(usage, Usage)
