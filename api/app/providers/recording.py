"""Saves AI results to files and plays them back, so checks run with no key and no cost.

A result is found again only for the same kind of call, model, prompt and exact input.
"""

import base64
import hashlib
import json
from array import array
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter
from typing import Any

from pydantic import BaseModel

from app.providers.base import (
    READ_PROMPT,
    Embedder,
    EmbedKind,
    LanguageModel,
    PageText,
    RecordingMissing,
    Reranker,
    RerankHit,
    Usage,
)
from app.providers.pacing import waited


class _CallTime:
    seconds = 0.0


# How long the real calls took, also when a saved result is used in place of one.
call_time = _CallTime()


@contextmanager
def _timed() -> Iterator[dict[str, float]]:
    """Measures one real call, without any wait to stay under a limit."""
    result: dict[str, float] = {}
    start, waited_before = perf_counter(), waited.seconds
    yield result
    taken = perf_counter() - start - (waited.seconds - waited_before)
    result["seconds"] = round(taken, 4)


class _Store:
    def __init__(self, folder: Path, replay: bool) -> None:
        self.folder = folder
        self.replay = replay

    def _path(self, kind: str, parts: Sequence[str]) -> Path:
        key = hashlib.sha256(json.dumps([kind, *parts]).encode()).hexdigest()
        return self.folder / kind / f"{key}.json"

    def load(self, kind: str, model_id: str, *parts: str) -> Any | None:
        path = self._path(kind, [model_id, *parts])
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        if self.replay:
            raise RecordingMissing(kind, model_id)
        return None

    def save(self, value: Any, kind: str, model_id: str, *parts: str) -> None:
        path = self._path(kind, [model_id, *parts])
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".part")
        temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)


def _usage(saved: dict[str, Any]) -> Usage:
    return Usage(**saved)


class RecordedLanguageModel:
    def __init__(self, inner: LanguageModel, folder: Path, replay: bool) -> None:
        self._inner = inner
        self._store = _Store(folder, replay)

    @property
    def model_id(self) -> str:
        return self._inner.model_id

    @property
    def safe_for_private_data(self) -> bool:
        return self._inner.safe_for_private_data

    def read_page(self, image: bytes, mime: str) -> tuple[PageText, Usage]:
        key = ("read_page", self.model_id, READ_PROMPT, mime, hashlib.sha256(image).hexdigest())
        saved = self._store.load(*key)
        if saved is None:
            with _timed() as time:
                page, usage = self._inner.read_page(image, mime)
            saved = {"markdown": page.markdown, "usage": vars(usage), **time}
            self._store.save(saved, *key)
        call_time.seconds += saved["seconds"]
        return PageText(markdown=saved["markdown"]), _usage(saved["usage"])

    def generate_json[T: BaseModel](
        self, system: str, user: str, schema: type[T]
    ) -> tuple[T, Usage]:
        shape = json.dumps(schema.model_json_schema(), sort_keys=True)
        key = ("generate_json", self.model_id, system, user, shape)
        saved = self._store.load(*key)
        if saved is None:
            with _timed() as time:
                value, usage = self._inner.generate_json(system, user, schema)
            saved = {"value": value.model_dump(mode="json"), "usage": vars(usage), **time}
            self._store.save(saved, *key)
        call_time.seconds += saved["seconds"]
        return schema.model_validate(saved["value"]), _usage(saved["usage"])

    def stream_text(self, system: str, user: str) -> Iterator[str | Usage]:
        key = ("stream_text", self.model_id, system, user)
        saved = self._store.load(*key)
        if saved is not None:
            call_time.seconds += saved["seconds"]
            yield from saved["pieces"]
            yield _usage(saved["usage"])
            return
        pieces: list[str] = []
        usage: Usage | None = None
        with _timed() as time:
            for item in self._inner.stream_text(system, user):
                if isinstance(item, Usage):
                    usage = item
                else:
                    pieces.append(item)
                    yield item
        call_time.seconds += time["seconds"]
        if usage is not None:
            self._store.save({"pieces": pieces, "usage": vars(usage), **time}, *key)
            yield usage


class RecordedEmbedder:
    def __init__(self, inner: Embedder, folder: Path, replay: bool) -> None:
        self._inner = inner
        self._store = _Store(folder, replay)

    @property
    def model_id(self) -> str:
        return self._inner.model_id

    @property
    def dimensions(self) -> int:
        return self._inner.dimensions

    @property
    def safe_for_private_data(self) -> bool:
        return self._inner.safe_for_private_data

    def embed(self, texts: Sequence[str], kind: EmbedKind) -> list[list[float]]:
        found: dict[str, list[float]] = {}
        missing: list[str] = []
        for text in dict.fromkeys(texts):
            saved = self._store.load(*self._key(text, kind))
            if saved is None:
                missing.append(text)
            else:
                call_time.seconds += saved["seconds"]
                found[text] = array("f", base64.b64decode(saved["vector"])).tolist()
        if missing:
            with _timed() as time:
                vectors = self._inner.embed(missing, kind)
            call_time.seconds += time["seconds"]
            each = round(time["seconds"] / len(missing), 4)
            for text, vector in zip(missing, vectors, strict=True):
                packed = base64.b64encode(array("f", vector).tobytes()).decode()
                self._store.save({"vector": packed, "seconds": each}, *self._key(text, kind))
                found[text] = vector
        return [found[text] for text in texts]

    def _key(self, text: str, kind: EmbedKind) -> tuple[str, str, str, str, str]:
        # Some models are sent a few words before the text. Changing those changes the vector.
        prepared = getattr(self._inner, "prepared", None)
        sent = prepared(text, kind) if prepared else text
        return ("embed", self.model_id, str(self.dimensions), kind, sent)


class RecordedReranker:
    def __init__(self, inner: Reranker, folder: Path, replay: bool) -> None:
        self._inner = inner
        self._store = _Store(folder, replay)

    @property
    def model_id(self) -> str:
        return self._inner.model_id

    @property
    def safe_for_private_data(self) -> bool:
        return self._inner.safe_for_private_data

    def rerank(self, query: str, passages: Sequence[str], top_k: int) -> list[RerankHit]:
        key = ("rerank", self.model_id, query, str(top_k), *passages)
        saved = self._store.load(*key)
        if saved is None:
            with _timed() as time:
                hits = self._inner.rerank(query, passages, top_k)
            saved = {"hits": [vars(hit) for hit in hits], **time}
            self._store.save(saved, *key)
        call_time.seconds += saved["seconds"]
        return [RerankHit(**hit) for hit in saved["hits"]]
