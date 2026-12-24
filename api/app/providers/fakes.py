"""Stand-ins that need no network, key or money. The same input always gives the same output."""

import hashlib
import math
import re
from collections import Counter
from collections.abc import Iterator, Sequence

from pydantic import BaseModel

from app.providers.base import EmbedKind, PageText, RerankHit, Usage

# fmt: off
COMMON = frozenset([
    "a", "an", "and", "at", "by", "for", "from", "in", "is", "it", "of",
    "on", "or", "the", "to", "was", "were", "what", "which",
])
# fmt: on


# Enough to sort the sample documents, whose labels are known.
_GAP = r"[ \t:|]+"
FIELD_PATTERNS = {
    "batch_number": rf"batch no\.{_GAP}([^\s|]*\d[^\s|]*)",
    "document_number": (
        r"(?:(?:certificate|sheet|order|invoice|licence|agreement) no\.|\| No\. \|)"
        rf"{_GAP}([^\s|]+)"
    ),
    "party": rf"(?:customer|bill to|supplier){_GAP}([^\n|]+)",
    "product": rf"^\|? ?product{_GAP}([^\n|]+)",
    "issue_date": rf"(?:date of issue|(?:invoice|order) date|valid from|^\|? ?date){_GAP}([^\n|]+)",
    "expiry_date": rf"(?:retest date|valid until|ends on){_GAP}([^\n|]+)",
}
TYPE_PATTERNS = {
    "test_certificate": r"certificate of analysis|test certificate",
    "safety_data_sheet": r"safety data sheet",
    "technical_data_sheet": r"technical data sheet",
    "purchase_order": r"purchase order",
    "invoice": r"tax invoice",
    "licence": r"licence no\.",
    "contract": r"agreement no\.",
    "procedure": r"\bSOP\b|checklist|विधि",
}


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[^\W_]+", text.lower()) if w not in COMMON]


_PASSAGE = re.compile(r'<passage number="(\d+)"[^>]*>\n(.*?)\n</passage>', re.DOTALL)


def _answer_from_passages(prompt: str) -> str | None:
    """The line that shares the most words with the question, with its source, or NOT_FOUND."""
    passages = _PASSAGE.findall(prompt)
    if not passages:
        return None
    question = set(words(prompt.rpartition("Question: ")[2]))
    best = (0.0, "")
    for number, text in passages:
        # The first paragraph names the document, so its words do not point at any one line.
        start, _, body = text.partition("\n\n")
        if not body:
            start, body = "", text
        asked = (question - set(words(start))) or question
        shared = len(question & set(words(text)))
        counts = Counter(words(body))
        for line in filter(str.strip, body.splitlines()):
            # The passage counts first, then the line within it, where rare words count most.
            score = shared + sum(1 / counts[w] for w in asked & set(words(line))) / 100
            if score > best[0]:
                best = (score, f"{' '.join(re.sub(r'[|#]', ' ', line).split())} [{number}]")
    return best[1] if best[0] >= max(1, len(question) / 2) else "NOT_FOUND"


class FakeLanguageModel:
    model_id = "fake-language"
    safe_for_private_data = True

    def read_page(self, image: bytes, mime: str) -> tuple[PageText, Usage]:
        return PageText(markdown="Text read from a scanned page."), self._usage("", "")

    def generate_json[T: BaseModel](
        self, system: str, user: str, schema: type[T]
    ) -> tuple[T, Usage]:
        """Fills in the fields it knows how to find by simple rules, and leaves the rest."""
        found: dict[str, object] = {}
        for name, pattern in FIELD_PATTERNS.items():
            match = re.search(pattern, user, re.IGNORECASE | re.MULTILINE)
            if name in schema.model_fields and match:
                found[name] = match.group(1).strip()
        if "doc_type" in schema.model_fields:
            places = {
                kind: match.start()
                for kind, pattern in TYPE_PATTERNS.items()
                if (match := re.search(pattern, user, re.IGNORECASE))
            }
            if places:
                found["doc_type"] = min(places, key=lambda kind: places[kind])
                found["doc_type_certain"] = True
        return schema.model_validate(found), self._usage(system + user, "")

    def stream_text(self, system: str, user: str) -> Iterator[str | Usage]:
        reply = _answer_from_passages(user) or f"You wrote {len(words(user))} words."
        yield from re.findall(r"\S+\s*", reply)
        yield self._usage(system + user, reply)

    def _usage(self, sent: str, received: str) -> Usage:
        return Usage(self.model_id, len(sent) // 4, len(received) // 4)


class FakeEmbedder:
    """Hashes words into a vector, so texts that share words score as similar."""

    model_id = "fake-embedder"
    dimensions = 768
    safe_for_private_data = True

    def embed(self, texts: Sequence[str], kind: EmbedKind) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for word in words(text) or ["(empty)"]:
            slot = int.from_bytes(hashlib.sha256(word.encode()).digest()[:4])
            vector[slot % self.dimensions] += 1.0
        length = math.sqrt(sum(value * value for value in vector))
        return [value / length for value in vector]


class FakeReranker:
    """Scores a passage by the share of the query's words it contains."""

    model_id = "fake-reranker"
    safe_for_private_data = True

    def rerank(self, query: str, passages: Sequence[str], top_k: int) -> list[RerankHit]:
        wanted = set(words(query))
        hits = [
            RerankHit(index, len(wanted & set(words(passage))) / max(1, len(wanted)))
            for index, passage in enumerate(passages)
        ]
        return sorted(hits, key=lambda hit: (-hit.score, hit.index))[:top_k]
