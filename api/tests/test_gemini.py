"""The Gemini adapter against made-up HTTP replies. No request leaves the computer."""

import json
import math

import httpx2
import pytest
from pydantic import BaseModel

from app.providers.base import ProviderRateLimited, ProviderUnavailable, Usage
from app.providers.gemini import GeminiEmbedder, GeminiLanguageModel
from app.settings import Settings

KEY = "secret-key-value"


class Reply(BaseModel):
    answer: str


def settings(**extra):
    return Settings(_env_file=None, gemini_api_key=KEY, gemini_rpm=1000, **extra)


def adapter(kind, *replies):
    """An adapter whose HTTP requests get the given replies in turn, and a log of requests."""
    sent, queue = [], list(replies)

    def handle(request):
        sent.append(json.loads(request.content))
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    http = httpx2.Client(transport=httpx2.MockTransport(handle))
    return kind(settings(), http=http), sent


def text_reply(text, finish="STOP"):
    return httpx2.Response(
        200,
        json={
            "candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": finish}],
            "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3},
        },
    )


def stream_reply(*chunks):
    body = "".join(f"data: {json.dumps(chunk)}\r\n\r\n" for chunk in chunks)
    return httpx2.Response(200, text=body, headers={"content-type": "text/event-stream"})


def piece(text, **extra):
    return {"candidates": [{"content": {"parts": [{"text": text}]}, **extra}]}


def limited(quota_id=None, delay=None):
    details = []
    if quota_id:
        details.append(
            {
                "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                "violations": [{"quotaId": quota_id}],
            }
        )
    if delay:
        details.append({"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay})
    error = {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "x", "details": details}
    return httpx2.Response(429, json={"error": error})


def test_minute_limit_gives_its_retry_time():
    reply = limited("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "31s")
    model, _ = adapter(GeminiLanguageModel, reply)
    with pytest.raises(ProviderRateLimited) as caught:
        model.generate_json("s", "u", Reply)
    assert (caught.value.retry_after, caught.value.daily) == (31, False)


def test_daily_limit_ignores_the_misleading_short_retry_time():
    reply = limited("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "31s")
    model, _ = adapter(GeminiLanguageModel, reply)
    with pytest.raises(ProviderRateLimited) as caught:
        model.generate_json("s", "u", Reply)
    assert caught.value.daily
    assert 31 < caught.value.retry_after <= 25 * 3600


def test_limit_without_details_is_still_a_limit():
    model, _ = adapter(GeminiLanguageModel, limited())
    with pytest.raises(ProviderRateLimited) as caught:
        model.read_page(b"img", "image/png")
    assert caught.value.retry_after is None


@pytest.mark.parametrize(
    "failure",
    [
        httpx2.Response(500, json={"error": {"code": 500}}),
        httpx2.Response(503, text="busy"),
        httpx2.Response(400, json={"error": {"code": 400, "message": f"bad key {KEY}"}}),
        httpx2.ReadTimeout("slow"),
        httpx2.ConnectError("down"),
    ],
    ids=["500", "503", "400", "timeout", "connect"],
)
def test_failure_becomes_unavailable_without_showing_the_key(failure, caplog):
    model, _ = adapter(GeminiLanguageModel, failure)
    with pytest.raises(ProviderUnavailable) as caught:
        model.generate_json("s", "u", Reply)
    assert KEY not in str(caught.value) + repr(caught.value.__cause__) + caplog.text


def test_json_answer_is_checked_against_the_schema():
    model, sent = adapter(GeminiLanguageModel, text_reply('{"answer": "yes"}'))
    assert model.generate_json("be brief", "hello", Reply) == (
        Reply(answer="yes"),
        Usage("gemini-3.5-flash-lite", 7, 3),
    )
    assert sent[0]["generationConfig"]["responseMimeType"] == "application/json"
    assert sent[0]["systemInstruction"]["parts"][0]["text"] == "be brief"


def test_broken_json_is_retried_once():
    model, sent = adapter(
        GeminiLanguageModel, text_reply('{"answer": '), text_reply('{"answer": "ok"}')
    )
    assert model.generate_json("s", "u", Reply)[0].answer == "ok"
    assert len(sent) == 2


def test_json_broken_twice_is_unavailable():
    model, sent = adapter(GeminiLanguageModel, text_reply("{}"), text_reply("{}"))
    with pytest.raises(ProviderUnavailable):
        model.generate_json("s", "u", Reply)
    assert len(sent) == 2


@pytest.mark.parametrize(
    "reply",
    [
        httpx2.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}}),
        text_reply("half an ans", finish="SAFETY"),
        text_reply("cut off by len", finish="MAX_TOKENS"),
    ],
    ids=["prompt blocked", "answer blocked", "cut off"],
)
def test_blocked_or_cut_off_reply_is_unavailable(reply):
    model, _ = adapter(GeminiLanguageModel, reply)
    with pytest.raises(ProviderUnavailable):
        model.read_page(b"img", "image/png")


def test_stream_gives_pieces_then_usage():
    model, _ = adapter(
        GeminiLanguageModel,
        stream_reply(
            piece("Purity "),
            piece("99.2% [1]", finishReason="STOP")
            | {"usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4}},
        ),
    )
    assert list(model.stream_text("s", "u")) == [
        "Purity ",
        "99.2% [1]",
        Usage("gemini-3.5-flash-lite", 9, 4),
    ]


@pytest.mark.parametrize("ending", [{"finishReason": "SAFETY"}, {}], ids=["blocked", "no ending"])
def test_stream_that_does_not_finish_properly_fails(ending):
    model, _ = adapter(GeminiLanguageModel, stream_reply(piece("Purity ", **ending)))
    with pytest.raises(ProviderUnavailable):
        list(model.stream_text("s", "u"))


def test_limit_while_streaming():
    model, _ = adapter(GeminiLanguageModel, limited(delay="5s"))
    with pytest.raises(ProviderRateLimited):
        list(model.stream_text("s", "u"))


def vectors(*values):
    return httpx2.Response(200, json={"embeddings": [{"values": v} for v in values]})


def test_two_texts_give_two_unit_vectors():
    model, sent = adapter(GeminiEmbedder, vectors([3.0] * 768, [0.5] * 768))
    result = model.embed(["one", "two"], "document")
    assert [len(v) for v in result] == [768, 768]
    assert [math.hypot(*v) for v in result] == pytest.approx([1, 1])
    texts = [r["content"]["parts"][0]["text"] for r in sent[0]["requests"]]
    assert texts == ["title: none | text: one", "title: none | text: two"]
    assert "taskType" not in json.dumps(sent[0])  # this model rejects it


def test_queries_get_their_own_prefix():
    model, sent = adapter(GeminiEmbedder, vectors([1.0] * 768))
    model.embed(["purity?"], "query")
    text = sent[0]["requests"][0]["content"]["parts"][0]["text"]
    assert text == "task: search result | query: purity?"


def test_wrong_number_or_size_of_vectors_is_refused():
    for reply in (vectors([1.0] * 768), vectors([1.0] * 3, [1.0] * 3)):
        model, _ = adapter(GeminiEmbedder, reply)
        with pytest.raises(ProviderUnavailable):
            model.embed(["one", "two"], "document")


def test_text_too_long_raises_instead_of_being_cut():
    model, sent = adapter(GeminiEmbedder)
    with pytest.raises(ValueError, match="too long"):
        model.embed(["word " * 8000], "document")
    assert sent == []


def test_large_batches_are_split():
    model, sent = adapter(
        GeminiEmbedder, vectors(*[[1.0] * 768] * 100), vectors(*[[1.0] * 768] * 20)
    )
    assert len(model.embed(["x"] * 120, "document")) == 120
    assert [len(s["requests"]) for s in sent] == [100, 20]


def test_no_texts_needs_no_request():
    model, sent = adapter(GeminiEmbedder)
    assert model.embed([], "document") == [] and sent == []
