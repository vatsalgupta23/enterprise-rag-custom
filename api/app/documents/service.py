"""Uploading, listing, opening and deleting documents, within the folders a person may see."""

import contextlib
import hashlib
import logging
import re
from typing import Any
from uuid import UUID, uuid4

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from app.access import Access
from app.audit import record
from app.db import Connection, company_tx
from app.folders.service import NotFound
from app.ingest.queue import enqueue
from app.ingest.sniff import sniff
from app.storage import get_storage

log = logging.getLogger("app")

MAX_FILE_BYTES = 25_000_000
MAX_TITLE = 200

COLUMNS = """d.id, d.folder_id, d.title, d.kind, d.size_bytes, d.status, d.status_reason,
    d.waiting_until, d.doc_type, d.fields, d.created_at, d.ready_at, u.name AS uploaded_by,
    (SELECT count(*) FROM page p WHERE p.document_id = d.id) AS page_count,
    (%(owner)s OR d.uploaded_by IS NOT DISTINCT FROM %(user)s) AS can_delete"""


class Duplicate(Exception):
    def __init__(self, title: str) -> None:
        super().__init__("The same file is already in this folder")
        self.title = title


class NotAllowed(Exception):
    pass


class NotFailed(Exception):
    pass


class NotDeleted(Exception):
    pass


def safe_title(filename: str) -> str:
    """Only the last part of any path, without characters that could confuse a screen or header."""
    name = re.split(r"[/\\]", filename)[-1]
    name = "".join(c for c in name if c.isprintable() or c in "\u200c\u200d").strip()
    if len(name) <= MAX_TITLE:
        return name
    stem, dot, extension = name.rpartition(".")
    return stem[: MAX_TITLE - 10] + dot + extension[:9]


def upload(
    access: Access, folder_id: UUID, filename: str, data: bytes, document_id: UUID | None = None
) -> UUID:
    if folder_id not in access.folder_ids:
        raise NotFound
    title = safe_title(filename)
    kind = sniff(data, title)
    sha256 = hashlib.sha256(data).hexdigest()
    document_id = document_id or uuid4()
    folder_key = f"{access.company_id}/{document_id}"
    try:
        with company_tx(access.company_id) as conn:
            conn.execute(
                """INSERT INTO document (id, company_id, folder_id, uploaded_by, title, kind,
                                         storage_key, sha256, size_bytes)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [
                    document_id,
                    access.company_id,
                    folder_id,
                    access.user_id,
                    title,
                    kind,
                    f"{folder_key}/original",
                    sha256,
                    len(data),
                ],
            )
            record(conn, access, "document_uploaded", "document", document_id)
            get_storage().put(f"{folder_key}/original", data)
    except UniqueViolation:
        raise Duplicate(_title_of(access, folder_id, sha256)) from None
    except BaseException:
        with contextlib.suppress(OSError):  # the first error is the one worth reporting
            get_storage().delete_folder(folder_key)
        raise
    enqueue(access.company_id, document_id)
    return document_id


def _title_of(access: Access, folder_id: UUID, sha256: str) -> str:
    with company_tx(access.company_id) as conn:
        row = conn.execute(
            "SELECT title FROM document WHERE folder_id = %s AND sha256 = %s", [folder_id, sha256]
        ).fetchone()
    return str(row["title"]) if row else "another file"


def list_documents(access: Access, folder_id: UUID | None) -> list[dict[str, Any]]:
    if folder_id is not None and folder_id not in access.folder_ids:
        raise NotFound
    folders = [folder_id] if folder_id else list(access.folder_ids)
    with company_tx(access.company_id) as conn:
        return conn.execute(
            f"""SELECT {COLUMNS} FROM document d LEFT JOIN app_user u ON u.id = d.uploaded_by
                WHERE d.folder_id = ANY(%(folders)s) ORDER BY d.created_at DESC, d.id""",  # noqa: S608 - fixed text
            {"folders": folders, "owner": access.is_owner, "user": access.user_id},
        ).fetchall()


def get_document(access: Access, document_id: UUID) -> dict[str, Any]:
    with company_tx(access.company_id) as conn:
        row = conn.execute(
            f"""SELECT {COLUMNS} FROM document d LEFT JOIN app_user u ON u.id = d.uploaded_by
                WHERE d.id = %(id)s AND d.folder_id = ANY(%(folders)s)""",  # noqa: S608 - fixed text
            {
                "id": document_id,
                "folders": list(access.folder_ids),
                "owner": access.is_owner,
                "user": access.user_id,
            },
        ).fetchone()
    if row is None:
        raise NotFound
    return row


def _find(conn: Connection, access: Access, document_id: UUID) -> dict[str, Any]:
    """The document, locked until the transaction ends, or NotFound if it is out of reach."""
    row = conn.execute(
        "SELECT title, storage_key, status, uploaded_by FROM document "
        "WHERE id = %s AND folder_id = ANY(%s) FOR UPDATE",
        [document_id, list(access.folder_ids)],
    ).fetchone()
    if row is None:
        raise NotFound
    return row


def _record_opened(
    conn: Connection, access: Access, document_id: UUID, detail: dict[str, Any]
) -> None:
    """One event per page looked at, though a page's text and picture are fetched separately."""
    recent = conn.execute(
        """SELECT 1 FROM audit_event WHERE user_id = %s AND action = 'document_opened'
             AND target_id = %s AND detail = %s AND created_at > now() - interval '5 minutes'
           LIMIT 1""",
        [access.user_id, document_id, Jsonb(detail)],
    ).fetchone()
    if recent is None:
        record(conn, access, "document_opened", "document", document_id, detail)


def open_file(access: Access, document_id: UUID) -> tuple[str, bytes]:
    with company_tx(access.company_id) as conn:
        row = _find(conn, access, document_id)
        data = _stored(row["storage_key"])
        _record_opened(conn, access, document_id, {"file": True})
    return row["title"], data


def open_page(access: Access, document_id: UUID, number: int) -> dict[str, Any]:
    with company_tx(access.company_id) as conn:
        _find(conn, access, document_id)
        page = _page(conn, document_id, number)
        _record_opened(conn, access, document_id, {"page": number})
    return {
        "number": number,
        "text": page["text"],
        "read_by_ai": page["method"] == "ai",
        "has_image": page["image_key"] is not None,
    }


def open_page_image(access: Access, document_id: UUID, number: int) -> bytes:
    with company_tx(access.company_id) as conn:
        _find(conn, access, document_id)
        key = _page(conn, document_id, number)["image_key"]
        if key is None:
            raise NotFound
        data = _stored(key)
        _record_opened(conn, access, document_id, {"page": number})
    return data


def _page(conn: Connection, document_id: UUID, number: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT text, method, image_key FROM page WHERE document_id = %s AND number = %s",
        [document_id, number],
    ).fetchone()
    if row is None:
        raise NotFound
    return row


def _stored(key: str) -> bytes:
    try:
        return get_storage().get(key)
    except FileNotFoundError:
        raise NotFound from None


def retry(access: Access, document_id: UUID) -> None:
    with company_tx(access.company_id) as conn:
        if _find(conn, access, document_id)["status"] != "failed":
            raise NotFailed
        conn.execute(
            "UPDATE document SET status = 'queued', status_reason = NULL, attempts = 0, "
            "waiting_until = NULL, progress_at = now() WHERE id = %s",
            [document_id],
        )
    enqueue(access.company_id, document_id)


def delete(access: Access, document_id: UUID) -> None:
    """Removes the document, everything made from it, and its files."""
    with company_tx(access.company_id) as conn:
        row = _find(conn, access, document_id)
        if not access.is_owner and row["uploaded_by"] != access.user_id:
            raise NotAllowed
        conn.execute("DELETE FROM document WHERE id = %s", [document_id])
        record(conn, access, "document_deleted", "document", document_id)
        # Still holding the row's lock, so a running job cannot add a file after this.
        try:
            get_storage().delete_folder(row["storage_key"].rsplit("/", 1)[0])
        except OSError as error:
            # Leaving the transaction this way keeps the document, so deleting can be tried again.
            log.error("could not delete files of %s: %s", document_id, type(error).__name__)
            raise NotDeleted from None
