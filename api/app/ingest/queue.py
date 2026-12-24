"""Hands a document to the background worker."""

import logging
from uuid import UUID

from app.db import company_tx

log = logging.getLogger("app.ingest")

NOT_STARTED = "Processing couldn't be started. Please try again."


def _send(company_id: UUID, document_id: UUID, delay: int) -> None:
    from app.worker import celery

    celery.send_task(
        "ingest.process", args=[str(company_id), str(document_id)], countdown=delay, retry=False
    )


def enqueue(company_id: UUID, document_id: UUID, delay: int = 0) -> None:
    """Asks for processing after `delay` seconds. If that fails, the document says so."""
    try:
        _send(company_id, document_id, delay)
    except Exception as error:
        log.error("could not queue document %s: %s", document_id, type(error).__name__)
        with company_tx(company_id) as conn:
            conn.execute(
                "UPDATE document SET status = 'failed', status_reason = %s, waiting_until = NULL "
                "WHERE id = %s",
                [NOT_STARTED, document_id],
            )
