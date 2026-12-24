from uuid import UUID

from app.ingest.pipeline import process_document
from app.worker import celery


@celery.task(name="ingest.process")  # type: ignore[untyped-decorator]
def process(company_id: str, document_id: str) -> None:
    process_document(UUID(company_id), UUID(document_id))
