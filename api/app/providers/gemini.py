"""Google Gemini: reading pages, structured answers, streamed answers and embeddings."""

import math
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx2
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

from app.providers.base import (
    READ_PROMPT,
    EmbedKind,
    PageText,
    ProviderRateLimited,
    ProviderUnavailable,
    Usage,
)
from app.providers.pacing import Pacer
from app.settings import Settings
from app.text import estimate_tokens

MAX_EMBED_TOKENS = 8192
EMBED_BATCH = 100
TIMEOUT_MS = 90_000
QUOTA_ZONE = ZoneInfo("America/Los_Angeles")  # daily limits reset at midnight there

# This model has no task-type setting. The task goes in front of the text instead.
PREFIX: dict[EmbedKind, str] = {
    "document": "title: none | text: ",
    "query": "task: search result | query: ",
}


def _seconds_to_reset() -> float:
    now = datetime.now(QUOTA_ZONE)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
    return midnight.timestamp() - now.timestamp()


def _limit(error: errors.APIError) -> ProviderRateLimited:
    body: Any = error.details if isinstance(error.details, dict) else {}
    details = body.get("error", body).get("details") or []
    delay: float | None = None
    for detail in details:
        for violation in detail.get("violations") or []:
            if "PerDay" in violation.get("quotaId", ""):
                # The reply also suggests a wait of seconds, which does not help here.
                return ProviderRateLimited(_seconds_to_reset(), daily=True)
        text = str(detail.get("retryDelay", "")).removesuffix("s")
        if text.replace(".", "", 1).isdigit():
            delay = float(text)
    return ProviderRateLimited(delay)


@contextmanager
def _plain_errors() -> Iterator[None]:
    """Replaces library errors, whose text can repeat the request, with our own."""
    try:
        yield
    except errors.APIError as error:
        if error.code == 429:
            raise _limit(error) from None
        raise ProviderUnavailable(f"Gemini replied {error.code}") from None
    except httpx2.HTTPError as error:
        raise ProviderUnavailable(f"Gemini: {type(error).__name__}") from None


def _client(settings: Settings, http: httpx2.Client | None) -> genai.Client | None:
    if settings.gemini_api_key is None:
        return None
    options = types.HttpOptions(timeout=TIMEOUT_MS, httpx_client=http)
    return genai.Client(
        api_key=settings.gemini_api_key.get_secret_value(), vertexai=False, http_options=options
    )


def _ready(client: genai.Client | None) -> genai.Client:
    if client is None:
        raise ProviderUnavailable("No Gemini key is set")
    return client


class GeminiLanguageModel:
    # Free-tier content may be read by people at Google (design, section 11).
    safe_for_private_data = False

    def __init__(self, settings: Settings, http: httpx2.Client | None = None) -> None:
        self.model_id = settings.language_model
        self._client = _client(settings, http)
        self._pacer = Pacer(settings.gemini_rpm, settings.pacing_max_wait_seconds)

    def read_page(self, image: bytes, mime: str) -> tuple[PageText, Usage]:
        contents = [types.Part.from_bytes(data=image, mime_type=mime), READ_PROMPT]
        text, usage = self._generate(contents, types.GenerateContentConfig(temperature=0))
        return PageText(markdown=text), usage

    def generate_json[T: BaseModel](
        self, system: str, user: str, schema: type[T]
    ) -> tuple[T, Usage]:
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0,
            response_mime_type="application/json",
            response_json_schema=schema.model_json_schema(),
        )
        for _ in range(2):
            text, usage = self._generate(user, config)
            try:
                return schema.model_validate_json(text), usage
            except ValidationError:
                continue
        raise ProviderUnavailable("Gemini sent an answer in the wrong shape twice")

    def stream_text(self, system: str, user: str) -> Iterator[str | Usage]:
        client = _ready(self._client)
        config = types.GenerateContentConfig(system_instruction=system, temperature=0)
        self._pacer.wait()
        finish: types.FinishReason | None = None
        usage = Usage(self.model_id, 0, 0)
        with _plain_errors():
            for chunk in client.models.generate_content_stream(
                model=self.model_id, contents=user, config=config
            ):
                if chunk.usage_metadata:
                    usage = self._usage(chunk)
                if chunk.candidates and chunk.candidates[0].finish_reason:
                    finish = chunk.candidates[0].finish_reason
                if chunk.text:
                    yield chunk.text
        if finish != types.FinishReason.STOP:
            raise ProviderUnavailable("Gemini stopped before finishing")
        yield usage

    def _generate(self, contents: Any, config: types.GenerateContentConfig) -> tuple[str, Usage]:
        client = _ready(self._client)
        self._pacer.wait()
        with _plain_errors():
            reply = client.models.generate_content(
                model=self.model_id, contents=contents, config=config
            )
        finish = reply.candidates[0].finish_reason if reply.candidates else None
        if finish != types.FinishReason.STOP:
            raise ProviderUnavailable("Gemini blocked or cut off its answer")
        return reply.text or "", self._usage(reply)

    def _usage(self, reply: types.GenerateContentResponse) -> Usage:
        counts = reply.usage_metadata
        if counts is None:
            return Usage(self.model_id, 0, 0)
        output = (counts.candidates_token_count or 0) + (counts.thoughts_token_count or 0)
        return Usage(self.model_id, counts.prompt_token_count or 0, output)


class GeminiEmbedder:
    safe_for_private_data = False

    def __init__(self, settings: Settings, http: httpx2.Client | None = None) -> None:
        self.model_id = settings.embedding_model
        self.dimensions = settings.embedding_dimensions
        self._client = _client(settings, http)
        self._pacer = Pacer(settings.gemini_embedding_rpm, settings.pacing_max_wait_seconds)

    def prepared(self, text: str, kind: EmbedKind) -> str:
        """The text as it is sent. Saved results are found again by this."""
        return PREFIX[kind] + text

    def embed(self, texts: Sequence[str], kind: EmbedKind) -> list[list[float]]:
        prepared = [self.prepared(text, kind) for text in texts]
        if any(estimate_tokens(text) > MAX_EMBED_TOKENS for text in prepared):
            raise ValueError("Text is too long to embed whole")
        vectors: list[list[float]] = []
        for start in range(0, len(prepared), EMBED_BATCH):
            vectors += self._batch(prepared[start : start + EMBED_BATCH])
        return vectors

    def _batch(self, texts: list[str]) -> list[list[float]]:
        client = _ready(self._client)
        self._pacer.wait()
        # One Content per text. A plain list of strings would be merged into a single vector.
        contents: Any = [types.Content(parts=[types.Part(text=text)]) for text in texts]
        with _plain_errors():
            reply = client.models.embed_content(
                model=self.model_id,
                contents=contents,
                config=types.EmbedContentConfig(output_dimensionality=self.dimensions),
            )
        vectors = [embedding.values or [] for embedding in reply.embeddings or []]
        if len(vectors) != len(texts) or any(len(v) != self.dimensions for v in vectors):
            raise ProviderUnavailable("Gemini sent the wrong number or size of vectors")
        return [_unit(vector) for vector in vectors]


def _unit(vector: list[float]) -> list[float]:
    length = math.hypot(*vector)
    if length == 0:
        raise ProviderUnavailable("Gemini sent an empty vector")
    return [value / length for value in vector]
