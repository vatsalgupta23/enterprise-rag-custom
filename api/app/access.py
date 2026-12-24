"""Who is asking, and what they may see. Loaded fresh for every request."""

from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Cookie, Depends, HTTPException

from app.auth.sessions import find_session
from app.db import company_tx

SESSION_COOKIE = "rag_session"


@dataclass(frozen=True)
class Access:
    company_id: UUID
    user_id: UUID
    role: Literal["owner", "staff"]
    folder_ids: tuple[UUID, ...]

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"


def load_access(company_id: UUID, user_id: UUID) -> Access | None:
    with company_tx(company_id) as conn:
        user = conn.execute("SELECT role FROM app_user WHERE id = %s", [user_id]).fetchone()
        if user is None:
            return None
        if user["role"] == "owner":
            folders = conn.execute("SELECT id FROM folder ORDER BY id").fetchall()
        else:
            folders = conn.execute(
                "SELECT folder_id AS id FROM folder_access WHERE user_id = %s ORDER BY id",
                [user_id],
            ).fetchall()
    return Access(company_id, user_id, user["role"], tuple(row["id"] for row in folders))


def current_access(rag_session: Annotated[str | None, Cookie()] = None) -> Access:
    found = find_session(rag_session) if rag_session else None
    access = load_access(*found) if found else None
    if access is None:
        raise HTTPException(401, "Please sign in.")
    return access


CurrentAccess = Annotated[Access, Depends(current_access)]


def require_owner(access: CurrentAccess) -> Access:
    if not access.is_owner:
        raise HTTPException(403, "Only the owner can do this.")
    return access


OwnerAccess = Annotated[Access, Depends(require_owner)]
