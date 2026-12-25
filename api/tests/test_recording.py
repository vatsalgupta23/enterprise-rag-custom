import pytest
from pydantic import BaseModel

from app.providers.base import PageText, RecordingMissing, Usage
from app.providers.fakes import FakeEmbedder, FakeLanguageModel, FakeReranker
from app.providers.pacing import Pacer
from app.providers.recording import (
    RecordedEmbedder,
    RecordedLanguageModel,
    RecordedReranker,
    call_time,
)


class Reply(BaseModel):
    text: str


class Counting(FakeLanguageModel):
    calls = 0

    def read_page(self, image, mime):
        self.calls += 1
        return PageText(markdown="Purity 99.2"), Usage("fake", 1, 2)

    def generate_json(self, system, user, schema):
        self.calls += 1
        return schema(text="yes"), Usage("fake", 1, 2)


CALLS = {
    "read_page": lambda m: m.read_page(b"image", "image/png"),
    "generate_json": lambda m: m.generate_json("system", "user", Reply),
    "stream_text": lambda m: list(m.stream_text("system", "user")),
}


@pytest.mark.parametrize("call", CALLS.values(), ids=CALLS.keys())
def test_replay_returns_recorded_result(tmp_path, call):
    recorded = call(RecordedLanguageModel(Counting(), tmp_path, replay=False))
    assert call(RecordedLanguageModel(Counting(), tmp_path, replay=True)) == recorded


def test_vectors_and_scores_survive_recording(tmp_path):
    def results(replay):
        embedder = RecordedEmbedder(FakeEmbedder(), tmp_path, replay=replay)
        reranker = RecordedReranker(FakeReranker(), tmp_path, replay=replay)
        return embedder.embed(["one", "two"], "document"), reranker.rerank("one", ["one"], 1)

    (vectors, hits), (again, hits_again) = results(False), results(True)
    assert again[0] == pytest.approx(vectors[0], abs=1e-6)
    assert again[1] == pytest.approx(vectors[1], abs=1e-6)
    assert hits_again == hits


def test_recorded_result_is_not_asked_for_again(tmp_path):
    model = Counting()
    for _ in range(2):
        RecordedLanguageModel(model, tmp_path, replay=False).read_page(b"image", "image/png")
    assert model.calls == 1


def test_only_missing_texts_are_embedded(tmp_path):
    asked = []

    class Spy(FakeEmbedder):
        def embed(self, texts, kind):
            asked.extend(texts)
            return super().embed(texts, kind)

    embedder = RecordedEmbedder(Spy(), tmp_path, replay=False)
    embedder.embed(["one"], "document")
    embedder.embed(["one", "two"], "document")
    assert asked == ["one", "two"]


@pytest.mark.parametrize("call", CALLS.values(), ids=CALLS.keys())
def test_replay_miss_names_the_refresh_command(tmp_path, call):
    model = Counting()
    with pytest.raises(RecordingMissing, match=r"python -m evals\.run --record"):
        call(RecordedLanguageModel(model, tmp_path, replay=True))
    assert model.calls == 0


def test_changing_model_changes_key(tmp_path):
    other = Counting()
    other.model_id = "another-model"
    RecordedLanguageModel(Counting(), tmp_path, replay=False).read_page(b"image", "image/png")
    with pytest.raises(RecordingMissing):
        RecordedLanguageModel(other, tmp_path, replay=True).read_page(b"image", "image/png")


def test_document_and_query_embeddings_are_recorded_apart(tmp_path):
    RecordedEmbedder(FakeEmbedder(), tmp_path, replay=False).embed(["one"], "document")
    with pytest.raises(RecordingMissing):
        RecordedEmbedder(FakeEmbedder(), tmp_path, replay=True).embed(["one"], "query")


def test_cut_off_stream_is_not_recorded(tmp_path):
    stream = RecordedLanguageModel(Counting(), tmp_path, replay=False).stream_text("s", "u")
    next(stream)
    stream.close()
    assert not list(tmp_path.rglob("*.json"))


def test_replay_reports_the_time_the_real_call_took(tmp_path, monkeypatch):
    ticks = iter([10.0, 12.5])
    monkeypatch.setattr("app.providers.recording.perf_counter", lambda: next(ticks))
    first = RecordedEmbedder(FakeEmbedder(), tmp_path, replay=False)
    before = call_time.seconds
    first.embed(["purity"], "query")
    assert call_time.seconds - before == pytest.approx(2.5)
    RecordedEmbedder(FakeEmbedder(), tmp_path, replay=True).embed(["purity"], "query")
    assert call_time.seconds - before == pytest.approx(5.0)


def test_time_spent_waiting_for_a_limit_is_not_counted(tmp_path, monkeypatch):
    ticks = iter([0.0, 61.0])
    monkeypatch.setattr("app.providers.recording.perf_counter", lambda: next(ticks))

    class Paced(FakeEmbedder):
        def embed(self, texts, kind):
            pacer = Pacer(1, 90, clock=lambda: 0.0, sleep=lambda _: None)
            pacer.wait()
            pacer.wait()  # has to wait a minute
            return super().embed(texts, kind)

    before = call_time.seconds
    RecordedEmbedder(Paced(), tmp_path, replay=False).embed(["purity"], "query")
    assert call_time.seconds - before == pytest.approx(1.0)


def test_changing_the_words_put_before_a_text_makes_its_vector_stale(tmp_path):
    class Prefixed(FakeEmbedder):
        prefix = "old: "

        def prepared(self, text, kind):
            return self.prefix + text

    RecordedEmbedder(Prefixed(), tmp_path, replay=False).embed(["purity"], "query")
    changed = Prefixed()
    changed.prefix = "new: "
    with pytest.raises(RecordingMissing):
        RecordedEmbedder(changed, tmp_path, replay=True).embed(["purity"], "query")
