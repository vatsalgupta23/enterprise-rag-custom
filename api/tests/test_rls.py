"""Companies are kept apart by the database itself, whatever the service code does."""

from uuid import uuid4

import pytest
from psycopg import errors

from app.db import company_tx, migrate, plain_tx
from tests.conftest import OWNER_URL

TENANT_TABLES = [
    "app_user",
    "session",
    "folder",
    "folder_access",
    "document",
    "page",
    "chunk",
    "chunk_embedding",
    "conversation",
    "message",
    "message_citation",
    "trace",
    "trace_passage",
    "audit_event",
]


@pytest.mark.parametrize("table", ["company", *TENANT_TABLES])
def test_rls_forced(owner_conn, table):
    row = owner_conn.execute(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = %s", [table]
    ).fetchone()
    assert row == (True, True)


def test_no_table_is_left_unlisted(owner_conn):
    """A new table must be added to the list above, and so to the checks on it."""
    rows = owner_conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tableowner = 'rag_owner'"
    ).fetchall()
    assert {name for (name,) in rows} == {"company", "schema_migration", *TENANT_TABLES}


@pytest.fixture
def two_companies(make_company):
    return make_company("A"), make_company("B")


@pytest.fixture
def two_companies_with_docs(two_companies, make_folder, make_document):
    return [make_document(make_folder(company)) for company in two_companies]


def test_no_company_set_returns_nothing(app_conn, two_companies_with_docs):
    assert app_conn.execute("SELECT count(*) FROM document").fetchone()[0] == 0
    assert app_conn.execute("SELECT count(*) FROM company").fetchone()[0] == 0


def test_company_sees_only_its_own_rows(two_companies_with_docs):
    mine, _ = two_companies_with_docs
    with company_tx(mine.company.id) as conn:
        assert [r["id"] for r in conn.execute("SELECT id FROM document")] == [mine.id]
        assert [r["id"] for r in conn.execute("SELECT id FROM company")] == [mine.company.id]


def test_cannot_insert_for_other_company(two_companies):
    a, b = two_companies
    with company_tx(a.id) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("INSERT INTO folder (company_id, name) VALUES (%s, 'x')", [b.id])


def test_cannot_move_a_row_to_another_company(two_companies_with_docs):
    mine, other = two_companies_with_docs
    with company_tx(mine.company.id) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("UPDATE document SET company_id = %s", [other.company.id])


def test_cannot_reference_another_companys_row(two_companies, make_folder, make_user):
    a, b = two_companies
    folder, stranger = make_folder(a), make_user(b, "staff")
    with company_tx(a.id) as conn, pytest.raises(errors.ForeignKeyViolation):
        conn.execute(
            "INSERT INTO folder_access (company_id, folder_id, user_id) VALUES (%s, %s, %s)",
            [a.id, folder.id, stranger.id],
        )


@pytest.mark.parametrize(
    "statement", ["DELETE FROM audit_event", "UPDATE audit_event SET action='x'"]
)
def test_audit_cannot_be_changed(two_companies, statement):
    with company_tx(two_companies[0].id) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(statement)


def test_company_setting_does_not_survive_transaction(two_companies_with_docs):
    mine, _ = two_companies_with_docs
    with company_tx(mine.company.id) as conn:
        backend = conn.info.backend_pid
    for _ in range(20):
        with plain_tx() as conn:
            assert conn.execute("SELECT count(*) AS n FROM document").fetchone()["n"] == 0
            if conn.info.backend_pid == backend:
                return
    pytest.fail("the pool never handed back the same connection")


def test_new_company_defaults_to_private(db):
    company_id = uuid4()
    with db.transaction():
        db.execute("SELECT set_config('app.company_id', %s, true)", [str(company_id)])
        row = db.execute(
            "INSERT INTO company (id, name) VALUES (%s, 'New') RETURNING data_class", [company_id]
        ).fetchone()
    assert row == ("private",)


def test_login_lookup_finds_a_user_without_a_company_set(app_conn, two_companies, make_user):
    user = make_user(two_companies[0], email="asha@example.test")
    row = app_conn.execute(
        "SELECT user_id, company_id FROM auth_find_user('Asha@Example.test')"
    ).fetchone()
    assert row == (user.id, user.company.id)


def test_app_role_cannot_become_a_stronger_role(app_conn):
    for role in ("rag_auth", "rag_owner"):
        with pytest.raises(errors.InsufficientPrivilege):
            app_conn.execute(f"SET ROLE {role}")


def test_migrating_twice_applies_nothing_new(database):
    assert migrate(OWNER_URL) == []
