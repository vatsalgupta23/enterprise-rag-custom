"""Server-side sessions. The browser holds a random token; the database holds only its hash."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from app.db import company_tx, plain_tx

LIFETIME = timedelta(hours=12)


@dataclass(frozen=True)
class FoundUser:
    user_id: UUID
    company_id: UUID
    password_hash: str


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def find_user(email: str) -> FoundUser | None:
    with plain_tx() as conn:
        row = conn.execute("SELECT * FROM auth_find_user(%s)", [email]).fetchone()
    return FoundUser(**row) if row else None


def start_session(company_id: UUID, user_id: UUID) -> str:
    token = secrets.token_urlsafe(32)
    with company_tx(company_id) as conn:
        conn.execute("DELETE FROM session WHERE user_id = %s AND expires_at <= now()", [user_id])
        conn.execute(
            "INSERT INTO session (token_hash, company_id, user_id, expires_at) "
            "VALUES (%s, %s, %s, now() + %s)",
            [_hash(token), company_id, user_id, LIFETIME],
        )
    return token


def find_session(token: str) -> tuple[UUID, UUID] | None:
    """The company and user a live token belongs to."""
    with plain_tx() as conn:
        row = conn.execute("SELECT * FROM auth_find_session(%s)", [_hash(token)]).fetchone()
    return (row["company_id"], row["user_id"]) if row else None


def end_session(company_id: UUID, token: str) -> None:
    with company_tx(company_id) as conn:
        conn.execute("DELETE FROM session WHERE token_hash = %s", [_hash(token)])
