"""Finds the passages that best match a question, within what one person may see."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from time import perf_counter
from typing import Literal
from uuid import UUID

from app.access import Access
from app.db import Connection, company_tx
from app.providers.base import PrivateDataNotAllowed, ProviderRateLimited, ProviderUnavailable
from app.providers.gateway import AiGateway
from app.search.fuse import fuse
from app.search.keyword import by_keyword
from app.search.meaning import by_meaning
from app.search.query_plan import QueryPlan
from app.settings import get_settings

log = logging.getLogger("app.search")

SearchMode = Literal["keyword", "meaning", "hybrid", "hybrid_rerank"]

EACH_WAY = 40
KEEP = 8
DATE_BONUS = 0.01

KEYWORD_ONLY = "Only exact words are being searched right now, so some results may be missing."
SIMPLE_ORDER = "Results may not be in the best order right now."

PROVIDER_PROBLEMS = (ProviderRateLimited, ProviderUnavailable, PrivateDataNotAllowed)


@dataclass(frozen=True)
class Hit:
    chunk_id: UUID
    document_id: UUID
    title: str
    page_from: int
    page_to: int
    text: str
    score: float
    doc_type: str | None = None


@dataclass
class SearchResult:
    hits: list[Hit] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    # True when this person has no processed documents at all, so no search was made.
    nothing_to_search: bool = False

    @contextmanager
    def timed(self, step: str) -> Iterator[None]:
        start = perf_counter()
        try:
            yield
        finally:
            self.timings[step] = round(perf_counter() - start, 4)


@dataclass(frozen=True)
class _Scope:
    """The documents this question may draw on."""

    documents: list[UUID]
    exact: list[UUID]
    dated: set[UUID]


def has_documents(access: Access) -> bool:
    with company_tx(access.company_id) as conn:
        found = conn.execute(
            "SELECT 1 FROM document WHERE status = 'ready' AND folder_id = ANY(%s) LIMIT 1",
            [list(access.folder_ids)],
        ).fetchone()
    return found is not None


def search(access: Access, plan: QueryPlan, mode: SearchMode, gateway: AiGateway) -> SearchResult:
    result = SearchResult()
    with company_tx(access.company_id) as conn:
        scope = _scope(conn, access, plan)
    if not scope.documents:
        result.nothing_to_search = True
        return result

    # No database connection is held while an outside service is called.
    vector = None if mode == "keyword" else _embed(plan.text, gateway, result)
    rankings = []
    with company_tx(access.company_id) as conn:
        if mode != "meaning" or vector is None:
            with result.timed("keyword"):
                rankings.append(by_keyword(conn, plan.text, scope.documents, EACH_WAY))
        if vector is not None:
            with result.timed("meaning"):
                model = gateway.embedder.model_id
                rankings.append(by_meaning(conn, vector, model, scope.documents, EACH_WAY))
        candidates, pinned = _merge(conn, fuse(rankings), scope)

    if mode == "hybrid_rerank" and candidates:
        candidates = _rerank(plan.text, candidates, pinned, gateway, result)
    # The best passage of each document whose number was asked for comes first.
    candidates.sort(key=lambda hit: hit.chunk_id not in pinned)
    result.hits = candidates[:KEEP]
    return result


def _scope(conn: Connection, access: Access, plan: QueryPlan) -> _Scope:
    rows = conn.execute(
        """SELECT id, codes && %(codes)s::text[] AS exact,
                  %(type)s::text IS NOT NULL AND doc_type IS DISTINCT FROM %(type)s
                    AND fields #>> '{doc_type,confidence}' = 'high' AS other_type,
                  fields #>> '{issue_date,value}' AS issued,
                  fields #>> '{expiry_date,value}' AS expires
           FROM document WHERE status = 'ready' AND folder_id = ANY(%(folders)s)
           ORDER BY created_at DESC, id""",
        {"codes": list(plan.codes), "type": plan.doc_type, "folders": list(access.folder_ids)},
    ).fetchall()
    # If no document of the named type exists, the type is ignored rather than finding nothing.
    kept = [row for row in rows if row["exact"] or not row["other_type"]]
    if all(row["other_type"] for row in kept):
        kept = rows
    return _Scope(
        [row["id"] for row in kept],
        [row["id"] for row in kept if row["exact"]],
        {row["id"] for row in kept if _on(plan, row["issued"]) or _on(plan, row["expires"])},
    )


def _on(plan: QueryPlan, iso: str | None) -> bool:
    if not iso or (plan.month is None and plan.year is None):
        return False
    year, month = int(iso[:4]), int(iso[5:7])
    return plan.year in (None, year) and plan.month in (None, month)


def _embed(text: str, gateway: AiGateway, result: SearchResult) -> list[float] | None:
    try:
        with result.timed("embed"):
            return gateway.embedder.embed([text], "query")[0]
    except PROVIDER_PROBLEMS as error:
        log.warning("search without meaning: %s", type(error).__name__)
        result.notices.append(KEYWORD_ONLY)
        return None


def _merge(
    conn: Connection, fused: list[tuple[UUID, float]], scope: _Scope
) -> tuple[list[Hit], set[UUID]]:
    """Loads the passages, adds the date bonus, and makes sure exact matches are among them."""
    scores = dict(fused)
    rows = conn.execute(
        """SELECT c.id, c.document_id, c.page_from, c.page_to, c.text, d.title, d.doc_type
           FROM chunk c JOIN document d ON d.id = c.document_id
           WHERE c.id = ANY(%s) OR (c.document_id = ANY(%s) AND c.position = 0)""",
        [list(scores), scope.exact],
    ).fetchall()
    hits = [
        Hit(
            row["id"],
            row["document_id"],
            row["title"],
            row["page_from"],
            row["page_to"],
            row["text"],
            scores.get(row["id"], 0) + (DATE_BONUS if row["document_id"] in scope.dated else 0),
            row["doc_type"],
        )
        for row in rows
    ]
    hits.sort(key=lambda hit: (-hit.score, hit.chunk_id))
    exact = set(scope.exact)
    pinned: dict[UUID, UUID] = {}
    for hit in hits:
        if hit.document_id in exact:
            pinned.setdefault(hit.document_id, hit.chunk_id)
    # A first passage loaded only in case it was needed, and not needed, is dropped.
    chosen = set(pinned.values())
    return [h for h in hits if h.chunk_id in scores or h.chunk_id in chosen], chosen


def _rerank(
    text: str, hits: list[Hit], pinned: set[UUID], gateway: AiGateway, result: SearchResult
) -> list[Hit]:
    if gateway.reranker is None:
        result.notices.append(SIMPLE_ORDER)
        return hits
    first = sorted(hits, key=lambda hit: hit.chunk_id not in pinned)
    first = first[: get_settings().rerank_candidates]
    try:
        with result.timed("rerank"):
            ranked = gateway.reranker.rerank(text, [hit.text for hit in first], len(first))
    except PROVIDER_PROBLEMS as error:
        log.warning("search without reranking: %s", type(error).__name__)
        if SIMPLE_ORDER not in result.notices:
            result.notices.append(SIMPLE_ORDER)
        return hits
    return [replace(first[found.index], score=found.score) for found in ranked]
