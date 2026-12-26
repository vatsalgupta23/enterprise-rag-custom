"""One of each real call. Run by hand with keys set: uv run pytest -m live"""

import io
import os

import pytest
from PIL import Image, ImageDraw
from pydantic import BaseModel

from app.providers.base import Usage
from app.providers.gemini import GeminiEmbedder, GeminiLanguageModel
from app.providers.voyage import VoyageReranker
from app.settings import Settings

pytestmark = pytest.mark.live
gemini = pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="needs GEMINI_API_KEY")
voyage = pytest.mark.skipif(not os.environ.get("VOYAGE_API_KEY"), reason="needs VOYAGE_API_KEY")


@pytest.fixture(scope="module")
def settings():
    return Settings(ai_mode="live", pacing_max_wait_seconds=90)


class City(BaseModel):
    city: str


@gemini
def test_read_page(settings):
    image = Image.new("RGB", (600, 200), "white")
    ImageDraw.Draw(image).text((40, 80), "Batch 114 purity 99.2", fill="black", font_size=36)
    data = io.BytesIO()
    image.save(data, "PNG")
    page, _ = GeminiLanguageModel(settings).read_page(data.getvalue(), "image/png")
    assert "114" in page.markdown and "99.2" in page.markdown


@gemini
def test_generate_json(settings):
    reply, usage = GeminiLanguageModel(settings).generate_json(
        "Answer in JSON.", "What is the capital of Maharashtra?", City
    )
    assert "Mumbai" in reply.city and usage.input_tokens > 0


@gemini
def test_stream(settings):
    *pieces, usage = GeminiLanguageModel(settings).stream_text("Be brief.", "Say hello.")
    assert "".join(pieces) and isinstance(usage, Usage)


@gemini
def test_hindi_is_closer_to_its_translation(settings):
    hindi, english, other = GeminiEmbedder(settings).embed(
        [
            "रसायन संभालते समय दस्ताने पहनें",
            "Wear gloves when handling chemicals",
            "The invoice is due in thirty days",
        ],
        "document",
    )

    def cosine(a, b):
        return sum(x * y for x, y in zip(a, b, strict=True))

    assert cosine(hindi, english) > cosine(hindi, other)


@voyage
def test_rerank(settings):
    hits = VoyageReranker(settings).rerank(
        "purity of batch 114", ["Payment terms", "Batch 114 purity 99.2%"], 2
    )
    assert hits[0].index == 1
