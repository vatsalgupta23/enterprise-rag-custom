"""Shared fixtures. Tests use a throwaway database made fresh for each run."""

import contextlib
import json
import os
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
import redis
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

HOST = os.environ.get("TEST_DB_ADDRESS", "127.0.0.1:5433")
ADMIN_URL = f"postgresql://postgres:local-only-postgres@{HOST}/postgres"
# Tests run in several processes at once. Each has its own database and Redis number.
WORKER = int(os.environ.get("PYTEST_XDIST_WORKER", "gw0").removeprefix("gw"))
DATABASE = f"rag_test_{WORKER}"
OWNER_URL = f"postgresql://rag_owner:local-only-owner@{HOST}/{DATABASE}"
APP_URL = f"postgresql://rag_app:local-only-app@{HOST}/{DATABASE}"

# Set outright, not as defaults, so tests can never touch a real database.
os.environ.update(
    ENVIRONMENT="test",
    AI_MODE="fake",
    DATABASE_URL=APP_URL,
    DATABASE_OWNER_URL=OWNER_URL,
    REDIS_URL=f"redis://{os.environ.get('TEST_REDIS_ADDRESS', '127.0.0.1:6380')}/{15 - WORKER}",
    SESSION_SECRET="test-session-secret-that-is-long-enough",
)


SAMPLE = Path(__file__).resolve().parents[2] / "sample-data" / "out"
PARTS = 4  # slow checks of every sample are split, so that they can run side by side
PASSWORD = "correct horse battery"
WRITE_HEADERS = {"Origin": "http://localhost:3000", "X-Requested-With": "rag"}


def sample_part(part: int) -> list[dict[str, Any]]:
    """Every PARTS-th sample document. All parts together cover each one once."""
    documents = json.loads((SAMPLE / "manifest.json").read_text(encoding="utf-8"))["documents"]
    return documents[part::PARTS]


@dataclass(frozen=True)
class Company:
    id: UUID
    name: str


@dataclass(frozen=True)
class User:
    id: UUID
    company: Company
    email: str
    role: str


@lru_cache
def password_hash() -> str:
    from app.auth.passwords import hash_password

    return hash_password(PASSWORD)


@dataclass(frozen=True)
class Row:
    """A record made by a fixture, with the company it belongs to."""

    id: UUID
    company: Company


@pytest.fixture(scope="session")
def database() -> Iterator[None]:
    from app.db import close_pool, migrate

    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        name = psycopg.sql.Identifier(DATABASE)
        admin.execute(psycopg.sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        admin.execute("SELECT pg_advisory_lock(1)")  # a template can be copied once at a time
        make = "CREATE DATABASE {} TEMPLATE rag_test_template OWNER rag_owner"
        admin.execute(psycopg.sql.SQL(make).format(name))
    migrate(OWNER_URL)
    yield
    close_pool()


@pytest.fixture
def owner_conn(database: None) -> Iterator[psycopg.Connection]:
    with psycopg.connect(OWNER_URL, autocommit=True) as conn:
        yield conn


@pytest.fixture
def db(owner_conn: psycopg.Connection) -> psycopg.Connection:
    """An empty, migrated database."""
    owner_conn.execute("TRUNCATE company CASCADE")
    return owner_conn


@pytest.fixture
def app_conn(db: psycopg.Connection) -> Iterator[psycopg.Connection]:
    with psycopg.connect(APP_URL, autocommit=True) as conn:
        yield conn


@pytest.fixture
def insert(db: psycopg.Connection) -> Callable[..., None]:
    """Insert one row as the table owner, who is bound by row-level security too."""

    def run(company: Company, table: str, **values: object) -> None:
        columns = psycopg.sql.SQL(",").join(map(psycopg.sql.Identifier, values))
        marks = psycopg.sql.SQL(",").join(psycopg.sql.Placeholder() * len(values))
        query = psycopg.sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            psycopg.sql.Identifier(table), columns, marks
        )
        with db.transaction():
            db.execute("SELECT set_config('app.company_id', %s, true)", [str(company.id)])
            db.execute(query, list(values.values()))

    return run


@pytest.fixture
def make_company(insert: Callable[..., None]) -> Callable[..., Company]:
    def make(name: str = "Company", data_class: str = "fictional") -> Company:
        company = Company(uuid4(), name)
        insert(company, "company", id=company.id, name=name, data_class=data_class)
        return company

    return make


@pytest.fixture
def make_folder(insert: Callable[..., None]) -> Callable[..., Row]:
    def make(company: Company, name: str = "Quality") -> Row:
        folder = Row(uuid4(), company)
        insert(company, "folder", id=folder.id, company_id=company.id, name=name)
        return folder

    return make


@pytest.fixture
def make_user(insert: Callable[..., None]) -> Callable[..., User]:
    def make(
        company: Company,
        role: str = "owner",
        folders: Sequence[Row] = (),
        email: str | None = None,
    ) -> User:
        user = User(uuid4(), company, email or f"{uuid4().hex[:10]}@example.test", role)
        insert(
            company,
            "app_user",
            id=user.id,
            company_id=company.id,
            email=user.email,
            name=role.title(),
            password_hash=password_hash(),
            role=role,
        )
        for folder in folders:
            insert(
                company,
                "folder_access",
                company_id=company.id,
                folder_id=folder.id,
                user_id=user.id,
            )
        return user

    return make


@pytest.fixture
def make_document(insert: Callable[..., None]) -> Callable[..., Row]:
    def make(folder: Row, title: str = "file.pdf", status: str = "ready", **extra: object) -> Row:
        document = Row(uuid4(), folder.company)
        values: dict[str, object] = {
            "id": document.id,
            "company_id": folder.company.id,
            "folder_id": folder.id,
            "title": title,
            "kind": "pdf",
            "storage_key": f"{document.id}/original",
            "sha256": uuid4().hex * 2,
            "size_bytes": 10,
            "status": status,
        }
        insert(folder.company, "document", **{**values, **extra})
        return document

    return make


@pytest.fixture
def make_chunk(insert: Callable[..., None]) -> Callable[..., Row]:
    def make(folder: Row, document: Row, text: str, page: int = 1, position: int = 0) -> Row:
        chunk = Row(uuid4(), folder.company)
        insert(
            folder.company,
            "chunk",
            id=chunk.id,
            company_id=folder.company.id,
            folder_id=folder.id,
            document_id=document.id,
            position=position,
            page_from=page,
            page_to=page,
            text=text,
        )
        return chunk

    return make


@pytest.fixture
def add(make_document: Any, make_chunk: Any, insert: Any) -> Callable[..., Row]:
    """Adds a ready document with its passages, as processing would leave it."""

    def run(
        folder: Row,
        title: str,
        *texts: str,
        model: str = "fake-embedder",
        certain: bool = True,
        **known: Any,
    ) -> Row:
        from app.providers.fakes import FakeEmbedder

        fields = {
            "doc_type": {
                "value": known.get("doc_type"),
                "confidence": "high" if certain else "low",
            },
            "issue_date": {"value": known.get("issued"), "confidence": "high"},
        }
        document = make_document(
            folder,
            title,
            doc_type=known.get("doc_type"),
            codes=known.get("codes", []),
            fields=Jsonb(fields),
        )
        for position, text in enumerate(texts):
            chunk = make_chunk(folder, document, text, page=position + 1, position=position)
            vector = FakeEmbedder().embed([text], "document")[0]
            insert(
                folder.company, "chunk_embedding", company_id=folder.company.id, chunk_id=chunk.id,
                model=model, embedding=str(vector),
            )  # fmt: skip
        return document

    return run


@pytest.fixture
def new_client(db: psycopg.Connection) -> Iterator[Callable[[], TestClient]]:
    """Makes separate browsers, each with its own cookies."""
    from app.main import create_app

    redis.Redis.from_url(os.environ["REDIS_URL"]).flushdb()
    with contextlib.ExitStack() as stack:
        yield lambda: stack.enter_context(TestClient(create_app(), headers=WRITE_HEADERS))


@pytest.fixture
def client(new_client: Callable[[], TestClient]) -> TestClient:
    return new_client()


@pytest.fixture
def sign_in(new_client: Callable[[], TestClient]) -> Callable[[User], TestClient]:
    """A browser signed in as the given user."""

    def run(user: User) -> TestClient:
        browser = new_client()
        reply = browser.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
        assert reply.status_code == 200, reply.text
        return browser

    return run


@pytest.fixture(autouse=True)
def storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """File storage in a folder that is thrown away after each test."""
    from app import storage as module

    module.get_storage.cache_clear()
    monkeypatch.setattr(module.get_settings(), "storage_dir", tmp_path / "storage")
    yield tmp_path / "storage"
    module.get_storage.cache_clear()


@pytest.fixture(autouse=True)
def jobs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[UUID, UUID, int]]:
    """Background jobs that were asked for, as (company, document, delay). None run by itself."""
    from app.ingest import queue

    asked: list[tuple[UUID, UUID, int]] = []
    monkeypatch.setattr(queue, "_send", lambda c, d, delay: asked.append((c, d, delay)))
    return asked
