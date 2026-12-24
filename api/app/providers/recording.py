"""Saves AI results to files and plays them back, so checks run with no key and no cost.

A result is found again only for the same kind of call, model, prompt and exact input.
"""

import base64
import hashlib
import json
from array import array
from collections.abc import Iterator, Sequence
from pathlib import Path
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
            page, usage = self._inner.read_page(image, mime)
            saved = {"markdown": page.markdown, "usage": vars(usage)}
            self._store.save(saved, *key)
        return PageText(markdown=saved["markdown"]), _usage(saved["usage"])

    def generate_json[T: BaseModel](
        self, system: str, user: str, schema: type[T]
    ) -> tuple[T, Usage]:
        shape = json.dumps(schema.model_json_schema(), sort_keys=True)
        key = ("generate_json", self.model_id, system, user, shape)
        saved = self._store.load(*key)
        if saved is None:
            value, usage = self._inner.generate_json(system, user, schema)
            saved = {"value": value.model_dump(mode="json"), "usage": vars(usage)}
            self._store.save(saved, *key)
        return schema.model_validate(saved["value"]), _usage(saved["usage"])

    def stream_text(self, system: str, user: str) -> Iterator[str | Usage]:
        key = ("stream_text", self.model_id, system, user)
        saved = self._store.load(*key)
        if saved is not None:
            yield from saved["pieces"]
            yield _usage(saved["usage"])
            return
        pieces: list[str] = []
        for item in self._inner.stream_text(system, user):
            if isinstance(item, Usage):
                self._store.save({"pieces": pieces, "usage": vars(item)}, *key)
            else:
                pieces.append(item)
            yield item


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
                found[text] = array("f", base64.b64decode(saved)).tolist()
        if missing:
            for text, vector in zip(missing, self._inner.embed(missing, kind), strict=True):
                packed = base64.b64encode(array("f", vector).tobytes()).decode()
                self._store.save(packed, *self._key(text, kind))
                found[text] = vector
        return [found[text] for text in texts]

    def _key(self, text: str, kind: EmbedKind) -> tuple[str, str, str, str, str]:
        return ("embed", self.model_id, str(self.dimensions), kind, text)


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
            hits = self._inner.rerank(query, passages, top_k)
            saved = [vars(hit) for hit in hits]
            self._store.save(saved, *key)
        return [RerankHit(**hit) for hit in saved]
