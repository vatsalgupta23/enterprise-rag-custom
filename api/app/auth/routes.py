"""Signing in and out."""

from typing import Annotated, Any

from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from pydantic import BaseModel, StringConstraints

from app.access import SESSION_COOKIE, CurrentAccess, load_access
from app.audit import Action, record
from app.auth.passwords import MAX_LENGTH, verify_password
from app.auth.rate_limit import give_back, limit
from app.auth.sessions import LIFETIME, FoundUser, end_session, find_user, start_session
from app.db import company_tx
from app.settings import get_settings
from app.text import STORABLE

router = APIRouter(prefix="/auth", tags=["auth"])

WINDOW_SECONDS = 15 * 60


class Login(BaseModel):
    email: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, to_lower=True, min_length=3, max_length=254, pattern=STORABLE
        ),
    ]
    password: Annotated[str, StringConstraints(min_length=1, max_length=MAX_LENGTH)]


def client_address(request: Request) -> str:
    """The caller's address. Forwarded addresses count only behind a proxy we were told about."""
    hops = get_settings().trusted_proxy_hops
    forwarded = request.headers.get("x-forwarded-for", "").split(",")
    if 0 < hops <= len(forwarded) and forwarded[-hops].strip():
        return forwarded[-hops].strip()
    return request.client.host if request.client else "unknown"


def _record(user: FoundUser, action: Action) -> None:
    access = load_access(user.company_id, user.user_id)
    if access is not None:
        with company_tx(user.company_id) as conn:
            record(conn, access, action, "user", user.user_id)


@router.post("/login")
def login(body: Login, request: Request, response: Response) -> dict[str, str]:
    address, email = f"login-address:{client_address(request)}", f"login-email:{body.email}"
    limit(address, 20, WINDOW_SECONDS)
    limit(email, 5, WINDOW_SECONDS)
    user = find_user(body.email)
    correct = verify_password(body.password, user.password_hash if user else None)
    if user is not None:
        _record(user, "login" if correct else "login_failed")
    if user is None or not correct:
        raise HTTPException(401, "That email and password don't match.")
    give_back(address)
    give_back(email)
    response.set_cookie(
        SESSION_COOKIE,
        start_session(user.company_id, user.user_id),
        max_age=int(LIFETIME.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=get_settings().is_production,
        path="/",
    )
    return {"status": "ok"}


@router.post("/logout", status_code=204)
def logout(
    access: CurrentAccess, response: Response, rag_session: Annotated[str, Cookie()]
) -> None:
    end_session(access.company_id, rag_session)
    with company_tx(access.company_id) as conn:
        record(conn, access, "logout", "user", access.user_id)
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/me")
def me(access: CurrentAccess) -> dict[str, Any]:
    with company_tx(access.company_id) as conn:
        row = conn.execute(
            """SELECT u.id, u.email, u.name, u.role,
                      json_build_object('name', c.name, 'data_class', c.data_class) AS company
               FROM app_user u JOIN company c ON c.id = u.company_id WHERE u.id = %s""",
            [access.user_id],
        ).fetchone()
    if row is None:
        raise HTTPException(401, "Please sign in.")
    return row
