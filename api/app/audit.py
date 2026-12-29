"""The audit trail: who did what, to which record, and when. Never holds document text."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from psycopg.types.json import Jsonb

from app.access import Access, OwnerAccess
from app.db import Connection, company_tx

Action = Literal[
    "login",
    "login_failed",
    "logout",
    "folder_created",
    "folder_access_changed",
    "document_uploaded",
    "document_opened",
    "document_deleted",
    "question_asked",
]

LAST_EVENT = 2**63 - 1  # the largest number the database can hold

router = APIRouter(tags=["audit"])


def record(
    conn: Connection,
    access: Access,
    action: Action,
    target_type: str,
    target_id: UUID | None,
    detail: dict[str, Any] | None = None,
) -> None:
    """Add one event, in the same transaction as the change it describes."""
    conn.execute(
        "INSERT INTO audit_event (company_id, user_id, action, target_type, target_id, detail) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        [access.company_id, access.user_id, action, target_type, target_id, Jsonb(detail or {})],
    )


@router.get("/audit")
def list_events(
    access: OwnerAccess,
    before: Annotated[int | None, Query(ge=1, le=LAST_EVENT)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[dict[str, Any]]:
    with company_tx(access.company_id) as conn:
        return conn.execute(
            """SELECT e.id, e.action, e.target_type, e.target_id, e.detail, e.created_at,
                      e.user_id, u.name AS user_name
               FROM audit_event e LEFT JOIN app_user u ON u.id = e.user_id
               WHERE %(before)s::bigint IS NULL OR e.id < %(before)s
               ORDER BY e.id DESC LIMIT %(limit)s""",
            {"before": before, "limit": limit},
        ).fetchall()
