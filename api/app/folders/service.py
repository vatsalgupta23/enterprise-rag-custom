"""Folders and who may see them."""

from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation

from app.access import Access
from app.audit import record
from app.db import company_tx


class FolderNameTaken(Exception):
    pass


class NotFound(Exception):
    pass


def list_folders(access: Access) -> list[dict[str, Any]]:
    """The folders this person may see. Only owners learn who else has access."""
    with company_tx(access.company_id) as conn:
        rows = conn.execute(
            """SELECT f.id, f.name,
                      coalesce(array_agg(a.user_id ORDER BY a.user_id)
                               FILTER (WHERE a.user_id IS NOT NULL), '{}') AS user_ids
               FROM folder f LEFT JOIN folder_access a ON a.folder_id = f.id
               WHERE f.id = ANY(%s) GROUP BY f.id ORDER BY lower(f.name)""",
            [list(access.folder_ids)],
        ).fetchall()
    return rows if access.is_owner else [{"id": r["id"], "name": r["name"]} for r in rows]


def create_folder(access: Access, name: str) -> UUID:
    try:
        with company_tx(access.company_id) as conn:
            row = conn.execute(
                "INSERT INTO folder (company_id, name) VALUES (%s, %s) RETURNING id",
                [access.company_id, name],
            ).fetchone()
            assert row is not None  # noqa: S101 - RETURNING always gives a row
            folder_id: UUID = row["id"]
            record(conn, access, "folder_created", "folder", folder_id)
    except UniqueViolation as error:
        raise FolderNameTaken from error
    return folder_id


def set_access(access: Access, folder_id: UUID, user_ids: set[UUID]) -> None:
    """Replace the folder's access list. All or nothing."""
    wanted = sorted(user_ids)
    with company_tx(access.company_id) as conn:
        folder = conn.execute("SELECT 1 FROM folder WHERE id = %s FOR UPDATE", [folder_id])
        # Row-level security hides other companies' people, so they count as missing.
        people = conn.execute("SELECT id FROM app_user WHERE id = ANY(%s)", [wanted])
        if folder.fetchone() is None or len(people.fetchall()) != len(wanted):
            raise NotFound
        conn.execute("DELETE FROM folder_access WHERE folder_id = %s", [folder_id])
        conn.execute(
            "INSERT INTO folder_access (company_id, folder_id, user_id) "
            "SELECT %s, %s, unnest(%s::uuid[])",
            [access.company_id, folder_id, wanted],
        )
        detail = {"user_ids": [str(user_id) for user_id in wanted]}
        record(conn, access, "folder_access_changed", "folder", folder_id, detail)


def list_people(access: Access) -> list[dict[str, Any]]:
    with company_tx(access.company_id) as conn:
        return conn.execute(
            "SELECT id, name, email, role FROM app_user ORDER BY role, lower(name)"
        ).fetchall()
