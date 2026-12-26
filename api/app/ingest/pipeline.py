"""Turns an uploaded file into a searchable document.

A job can stop at any point and run again. Each page is saved as it is read, and passages appear
together with the `ready` status or not at all. Every write first locks the document's row, so
nothing is written for a document that has been deleted.
"""

import logging
import math
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid5

from psycopg.types.json import Jsonb

from app.db import Connection, company_tx, plain_tx
from app.ingest.chunk import ChunkDraft, chunk_document
from app.ingest.classify import DocumentFields, classify
from app.ingest.queue import enqueue
from app.ingest.read import ReadPage, open_pages, read_page
from app.ingest.sniff import FileKind, UnreadableFile
from app.providers.base import PrivateDataNotAllowed, ProviderRateLimited
from app.providers.gateway import AiGateway, gateway_for
from app.storage import get_storage

log = logging.getLogger("app.ingest")

RETRY_DELAYS = (30, 120, 600)
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
# Redis hands a job out again if it is held for an hour, so long waits are taken in steps.
LONGEST_STEP = 900
DEFAULT_WAIT, DEFAULT_DAILY_WAIT = 60, 3600

GAVE_UP = "This file couldn't be processed. Please try again later."
WAITING_FOR_LIMIT = "Waiting for the AI service's usage limit to reset."
WAITING_TO_RETRY = "Something went wrong. This will be tried again shortly."
NOT_CLEARED = (
    "This company's documents are marked private, and the AI service in use isn't cleared "
    "for private documents."
)
NO_TEXT = "No text could be found in this file."


class _Gone(Exception):
    """The document was deleted while it was being processed."""


@dataclass(frozen=True)
class _Job:
    company_id: UUID
    document_id: UUID
    title: str
    kind: FileKind
    storage_key: str
    attempts: int
    data_class: str

    @property
    def folder_key(self) -> str:
        return self.storage_key.rsplit("/", 1)[0]


def process_document(company_id: UUID, document_id: UUID) -> None:
    job = _start(company_id, document_id)
    if job is None:
        return
    try:
        _run(job, gateway_for(job.data_class))
    except _Gone:
        log.info("document %s was deleted while processing", document_id)
    except UnreadableFile as error:
        _fail(job, error.user_message)
    except PrivateDataNotAllowed:
        _fail(job, NOT_CLEARED)
    except ProviderRateLimited as limit:
        seconds = limit.retry_after or (DEFAULT_DAILY_WAIT if limit.daily else DEFAULT_WAIT)
        _wait(job, math.ceil(seconds), WAITING_FOR_LIMIT, job.attempts - 1)
    except Exception as error:
        # The message can hold document text, so only its type is logged.
        log.error("document %s failed: %s", document_id, type(error).__name__)
        if job.attempts >= MAX_ATTEMPTS:
            _fail(job, GAVE_UP)
        else:
            _wait(job, RETRY_DELAYS[job.attempts - 1], WAITING_TO_RETRY, job.attempts)


def requeue_stuck() -> int:
    """Asks again for documents whose job was lost, for example when the database went away."""
    with plain_tx() as conn:
        stuck = conn.execute("SELECT * FROM claim_stuck_documents()").fetchall()
    for row in stuck:
        enqueue(row["company_id"], row["document_id"])
    if stuck:
        log.warning("%d stuck documents were queued again", len(stuck))
    return len(stuck)


def process_now(company_id: UUID, document_id: UUID, gateway: AiGateway) -> None:
    """For evals: does all the work at once, and raises whatever goes wrong."""
    job = _start(company_id, document_id)
    if job is not None:
        _run(job, gateway)


def _start(company_id: UUID, document_id: UUID) -> _Job | None:
    """Claims the document, or returns None if there is nothing to do now."""
    with company_tx(company_id) as conn:
        row = conn.execute(
            """SELECT d.title, d.kind, d.storage_key, d.status, d.attempts, c.data_class,
                      extract(epoch FROM d.waiting_until - now())::float AS seconds_left
               FROM document d JOIN company c ON c.id = d.company_id
               WHERE d.id = %s FOR UPDATE OF d""",
            [document_id],
        ).fetchone()
        if row is None or row["status"] in ("ready", "failed"):
            return None
        early = (row["seconds_left"] or 0) > 2
        if not early:
            # Counted before any work, so a file that crashes the worker is not tried for ever.
            worn_out = row["attempts"] >= MAX_ATTEMPTS
            conn.execute(
                """UPDATE document SET status = %s, status_reason = %s, waiting_until = NULL,
                          attempts = attempts + %s, progress_at = now() WHERE id = %s""",
                ["failed", GAVE_UP, 0, document_id]
                if worn_out
                else ["processing", None, 1, document_id],
            )
            if worn_out:
                return None
    if early:
        enqueue(company_id, document_id, _step(row["seconds_left"]))
        return None
    return _Job(
        company_id,
        document_id,
        row["title"],
        row["kind"],
        row["storage_key"],
        row["attempts"] + 1,
        row["data_class"],
    )


def _run(job: _Job, gateway: AiGateway) -> None:
    data = get_storage().get(job.storage_key)
    done = {page.number for page in _saved_pages(job)}
    for raw in open_pages(data, job.kind, skip=done):
        _save_page(job, read_page(raw, gateway))
    pages = _saved_pages(job)
    if not any(page.markdown.strip() for page in pages):
        raise UnreadableFile(NO_TEXT)
    fields = classify(pages, job.title, gateway)
    chunks = chunk_document(job.title, fields, pages)
    vectors = gateway.embedder.embed([chunk.text for chunk in chunks], "document")
    _finish(job, fields, chunks, vectors, gateway)


@contextmanager
def _locked(job: _Job) -> Iterator[tuple[Connection, dict[str, Any]]]:
    with company_tx(job.company_id) as conn:
        row = conn.execute(
            "SELECT folder_id FROM document WHERE id = %s FOR UPDATE", [job.document_id]
        ).fetchone()
        if row is None:
            raise _Gone
        yield conn, row


def _saved_pages(job: _Job) -> list[ReadPage]:
    with company_tx(job.company_id) as conn:
        rows = conn.execute(
            "SELECT number, text, method FROM page WHERE document_id = %s ORDER BY number",
            [job.document_id],
        ).fetchall()
    return [ReadPage(row["number"], row["text"], row["method"], None) for row in rows]


def _save_page(job: _Job, page: ReadPage) -> None:
    # Damaged fonts can give characters that the database does not accept.
    text = page.markdown.replace("\x00", "").encode("utf-8", "ignore").decode()
    image_key = f"{job.folder_key}/page-{page.number}.png" if page.image_png else None
    with _locked(job) as (conn, _):
        if page.image_png and image_key:
            get_storage().put(image_key, page.image_png)
        conn.execute(
            """INSERT INTO page (company_id, document_id, number, text, method, image_key)
               VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
            [job.company_id, job.document_id, page.number, text, page.method, image_key],
        )
        conn.execute("UPDATE document SET progress_at = now() WHERE id = %s", [job.document_id])


def _finish(
    job: _Job,
    fields: DocumentFields,
    chunks: list[ChunkDraft],
    vectors: list[list[float]],
    gateway: AiGateway,
) -> None:
    # Ids that follow from the document, so that equal scores always sort the same way.
    ids = [uuid5(job.document_id, str(position)) for position in range(len(chunks))]
    with _locked(job) as (conn, document), conn.cursor() as cursor:
        cursor.execute("DELETE FROM chunk WHERE document_id = %s", [job.document_id])
        cursor.executemany(
            """INSERT INTO chunk (id, company_id, folder_id, document_id, position,
                                  page_from, page_to, text)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            [
                [
                    chunk_id,
                    job.company_id,
                    document["folder_id"],
                    job.document_id,
                    position,
                    chunk.page_from,
                    chunk.page_to,
                    chunk.text,
                ]
                for position, (chunk_id, chunk) in enumerate(zip(ids, chunks, strict=True))
            ],
        )
        cursor.executemany(
            """INSERT INTO chunk_embedding (company_id, chunk_id, model, embedding)
               VALUES (%s, %s, %s, %s::vector)""",
            [
                [job.company_id, chunk_id, gateway.embedder.model_id, str(vector)]
                for chunk_id, vector in zip(ids, vectors, strict=True)
            ],
        )
        cursor.execute(
            """UPDATE document SET status = 'ready', status_reason = NULL, waiting_until = NULL,
                      ready_at = now(), doc_type = %s, fields = %s, codes = %s
               WHERE id = %s""",
            [
                fields.doc_type.value,
                Jsonb(fields.model_dump()),
                fields.codes(),
                job.document_id,
            ],
        )


def _fail(job: _Job, reason: str) -> None:
    with company_tx(job.company_id) as conn:
        conn.execute(
            "UPDATE document SET status = 'failed', status_reason = %s WHERE id = %s",
            [reason, job.document_id],
        )


def _wait(job: _Job, seconds: int, reason: str, attempts: int) -> None:
    with company_tx(job.company_id) as conn:
        found = conn.execute(
            """UPDATE document SET status = 'queued', status_reason = %s, attempts = %s,
                      waiting_until = now() + make_interval(secs => %s), progress_at = now()
               WHERE id = %s""",
            [reason, attempts, seconds, job.document_id],
        ).rowcount
    if found:
        enqueue(job.company_id, job.document_id, _step(seconds))


def _step(seconds: float) -> int:
    return min(LONGEST_STEP, max(1, math.ceil(seconds)))
