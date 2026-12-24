"""Answers a question from the documents a person may see, and keeps a record of how."""

import logging
from collections.abc import Generator, Iterator, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from time import perf_counter
from typing import Any, Literal
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from app.access import Access
from app.answer.citations import CheckedAnswer, check_answer
from app.answer.prompt import NOT_FOUND, SYSTEM, build_prompt
from app.audit import record
from app.db import company_tx
from app.folders.service import NotFound
from app.providers.base import Usage
from app.providers.gateway import AiGateway
from app.search.query_plan import QueryPlan, Turn, plan_query
from app.search.routes import files_of
from app.search.service import PROVIDER_PROBLEMS, SearchMode, SearchResult, has_documents, search

log = logging.getLogger("app.answer")

HISTORY = 3
CLOSEST_FILES = 3

NO_DOCUMENTS = (
    "There are no documents for you to search yet. Upload one, or ask the owner for access to "
    "a folder."
)
UNAVAILABLE = "An answer can't be written right now. These files look closest to your question."
SOME_UNSUPPORTED = "Part of this answer has no source. Check it before relying on it."


@dataclass(frozen=True)
class Event:
    name: Literal["status", "delta", "final", "error"]
    data: dict[str, Any]


@dataclass(frozen=True)
class Written:
    """What is kept once an answer is complete."""

    question: str
    plan: QueryPlan
    result: SearchResult
    checked: CheckedAnswer
    notices: list[str]
    model: str | None
    usage: Usage | None


def answer_question(
    access: Access, conversation_id: UUID | None, question: str, gateway: AiGateway
) -> Iterator[Event]:
    """Checks the conversation at once, then gives events as they happen.

    Nothing is saved until the answer is complete, so a dropped connection leaves nothing behind.
    """
    history = _history(access, conversation_id) if conversation_id else []
    return _events(access, conversation_id, question, history, gateway)


def _events(
    access: Access,
    conversation_id: UUID | None,
    question: str,
    history: list[Turn],
    gateway: AiGateway,
) -> Iterator[Event]:
    written = yield from write_answer(access, question, history, gateway)
    conversation_id, message_id = _save(access, conversation_id, written)
    checked, result = written.checked, written.result
    files = [] if checked.found else files_of(result.hits, written.plan.text)[:CLOSEST_FILES]
    yield Event(
        "final",
        {
            "conversation_id": conversation_id,
            "message_id": message_id,
            "text": checked.text,
            "found": checked.found,
            "citations": [asdict(citation) for citation in checked.citations],
            "files": files,
            "notices": written.notices,
            "nothing_to_search": result.nothing_to_search,
        },
    )


def write_answer(
    access: Access,
    question: str,
    history: Sequence[Turn],
    gateway: AiGateway,
    mode: SearchMode = "hybrid_rerank",
    today: date | None = None,
) -> Generator[Event, None, Written]:
    """Gives events while it works and returns the whole answer. Saves nothing."""
    yield Event("status", {"step": "searching"})
    if has_documents(access):
        start = perf_counter()
        plan = plan_query(question, history, gateway)
        planned = round(perf_counter() - start, 4)
        result = search(access, plan, mode, gateway)
        result.timings["plan"] = planned
    else:
        plan, result = QueryPlan(question), SearchResult(nothing_to_search=True)

    model = usage = None
    notices = list(result.notices)
    if result.nothing_to_search:
        checked = CheckedAnswer(NO_DOCUMENTS)
    elif not result.hits:
        checked = check_answer(NOT_FOUND, [])
    else:
        yield Event("status", {"step": "writing"})
        model = gateway.language.model_id
        pieces: list[str] = []
        shown = 0
        prompt = build_prompt(plan.text, result.hits, today)
        try:
            with result.timed("answer"):
                for piece in gateway.language.stream_text(SYSTEM, prompt):
                    if isinstance(piece, Usage):
                        usage = piece
                        continue
                    pieces.append(piece)
                    text = "".join(pieces)
                    if not _may_be_not_found(text):
                        yield Event("delta", {"text": text[shown:]})
                        shown = len(text)
            checked = check_answer("".join(pieces), result.hits)
            if checked.found and checked.removed:
                notices.append(SOME_UNSUPPORTED)
        except PROVIDER_PROBLEMS as error:
            log.warning("no answer written: %s", type(error).__name__)
            checked = CheckedAnswer(UNAVAILABLE)
    return Written(question, plan, result, checked, notices, model, usage)


def _may_be_not_found(text: str) -> bool:
    """Holds back the start of a reply that could still turn out to be the not-found marker."""
    start = text.lstrip(" \n*`\"'")
    return NOT_FOUND.startswith(start) or start.startswith(NOT_FOUND)


def _history(access: Access, conversation_id: UUID) -> list[Turn]:
    with company_tx(access.company_id) as conn:
        own = conn.execute(
            "SELECT 1 FROM conversation WHERE id = %s AND user_id = %s",
            [conversation_id, access.user_id],
        ).fetchone()
        if own is None:
            raise NotFound
        rows = conn.execute(
            "SELECT question, answer FROM message WHERE conversation_id = %s "
            "ORDER BY created_at DESC LIMIT %s",
            [conversation_id, HISTORY],
        ).fetchall()
    return [Turn(row["question"], row["answer"]) for row in reversed(rows)]


def _save(access: Access, conversation_id: UUID | None, kept: Written) -> tuple[UUID, UUID]:
    company, message_id, trace_id = access.company_id, uuid4(), uuid4()
    with company_tx(company) as conn, conn.cursor() as cursor:
        if conversation_id is None:
            conversation_id = uuid4()
            cursor.execute(
                "INSERT INTO conversation (id, company_id, user_id) VALUES (%s, %s, %s)",
                [conversation_id, company, access.user_id],
            )
        cursor.execute(
            """INSERT INTO message (id, company_id, conversation_id, question, answer, found,
                                    notices)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            [
                message_id,
                company,
                conversation_id,
                kept.question,
                kept.checked.text,
                kept.checked.found,
                Jsonb(kept.notices),
            ],
        )
        # A document deleted while the answer was being written is cited by title alone.
        cursor.executemany(
            """INSERT INTO message_citation (company_id, message_id, number, document_id,
                                             document_title, page_from, page_to)
               VALUES (%s, %s, %s, (SELECT id FROM document WHERE id = %s), %s, %s, %s)""",
            [
                [company, message_id, c.number, c.document_id, c.title, c.page_from, c.page_to]
                for c in kept.checked.citations
            ],
        )
        steps = {
            "searched_for": kept.plan.text,
            "codes": kept.plan.codes,
            "doc_type": kept.plan.doc_type,
            "month": kept.plan.month,
            "year": kept.plan.year,
            "seconds": kept.result.timings,
        }
        cursor.execute(
            """INSERT INTO trace (id, company_id, message_id, user_id, steps, model,
                                  input_tokens, output_tokens)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            [
                trace_id,
                company,
                message_id,
                access.user_id,
                Jsonb(steps),
                kept.model,
                kept.usage.input_tokens if kept.usage else 0,
                kept.usage.output_tokens if kept.usage else 0,
            ],
        )
        cursor.executemany(
            """INSERT INTO trace_passage (company_id, trace_id, number, document_id, page_from,
                                          page_to, score, text)
               SELECT %s, %s, %s, id, %s, %s, %s, %s FROM document WHERE id = %s""",
            [
                [company, trace_id, n, h.page_from, h.page_to, h.score, h.text, h.document_id]
                for n, h in enumerate(kept.result.hits, 1)
            ],
        )
        record(conn, access, "question_asked", "message", message_id)
    return conversation_id, message_id
