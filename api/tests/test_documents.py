import asyncio
import json

import pytest

from app.ingest.pipeline import process_document
from app.main import create_app
from tests.conftest import SAMPLE, WRITE_HEADERS

COA = (SAMPLE / "zintara/Quality/COA-114.pdf").read_bytes()


@pytest.fixture
def company(make_company):
    return make_company()


@pytest.fixture
def folder(company, make_folder):
    return make_folder(company)


@pytest.fixture
def staff(company, folder, make_user, sign_in):
    return sign_in(make_user(company, "staff", [folder]))


@pytest.fixture
def owner(company, make_user, sign_in):
    return sign_in(make_user(company))


@pytest.fixture
def run_jobs(jobs):
    def run():
        while jobs:
            company_id, document_id, _ = jobs.pop(0)
            process_document(company_id, document_id)

    return run


def upload(browser, folder, data=COA, name="COA-114.pdf"):
    return browser.post(
        "/api/documents", data={"folder_id": str(folder.id)}, files={"file": (name, data)}
    )


def test_upload_to_ready(staff, folder, run_jobs):
    reply = upload(staff, folder)
    assert reply.status_code == 202, reply.text
    path = f"/api/documents/{reply.json()['id']}"
    assert staff.get(path).json()["status"] == "queued"
    run_jobs()
    document = staff.get(path).json()
    assert document["status"] == "ready"
    assert document["doc_type"] == "test_certificate"
    assert document["page_count"] == 1
    assert document["fields"]["batch_number"]["value"] == "114"
    listed = staff.get("/api/documents", params={"folder_id": str(folder.id)}).json()
    assert [d["id"] for d in listed] == [document["id"]]
    assert staff.get(f"{path}/pages/1").json()["text"].startswith("Zintara Demo Chemicals")
    image = staff.get(f"{path}/pages/1/image")
    assert image.headers["content-type"] == "image/png"
    assert image.content.startswith(b"\x89PNG")
    assert staff.get(f"{path}/pages/2").status_code == 404


def test_queue_down_shows_as_failed_and_can_be_retried(staff, folder, monkeypatch, run_jobs):
    from app.ingest import queue

    working = queue._send

    def down(*_):
        raise ConnectionError("redis")

    monkeypatch.setattr(queue, "_send", down)
    path = f"/api/documents/{upload(staff, folder).json()['id']}"
    assert staff.get(path).json()["status"] == "failed"
    monkeypatch.setattr(queue, "_send", working)
    assert staff.post(f"{path}/retry").status_code == 202
    run_jobs()
    assert staff.get(path).json()["status"] == "ready"


def test_only_failed_documents_can_be_retried(staff, folder):
    path = f"/api/documents/{upload(staff, folder).json()['id']}"
    assert staff.post(f"{path}/retry").status_code == 409


def test_duplicate_in_same_folder_409_names_existing_file(
    owner, company, folder, make_folder, run_jobs
):
    upload(owner, folder, name="first.pdf")
    reply = upload(owner, folder, name="second.pdf")
    assert reply.status_code == 409
    assert "first.pdf" in reply.json()["detail"]
    assert upload(owner, make_folder(company, "Accounts"), name="second.pdf").status_code == 202


@pytest.mark.parametrize(
    ("data", "name"), [(b"MZ\x90\x00", "a.pdf"), (b"", "a.txt"), (COA, "a.jpg"), (COA, "noext")]
)
def test_unusable_file_rejected(staff, folder, jobs, data, name):
    assert upload(staff, folder, data, name).status_code == 422
    assert staff.get("/api/documents").json() == [] and jobs == []


@pytest.mark.parametrize(
    "name", ["../../etc/passwd.pdf", "C:\\Users\\a\\b.pdf", "a\r\nSet-Cookie: x.pdf"]
)
def test_file_name_is_made_safe(staff, folder, name):
    reply = upload(staff, folder, name=name)
    assert reply.status_code == 202
    title = staff.get("/api/documents").json()[0]["title"]
    assert not set(title) & set("/\\\r\n") and title.endswith(".pdf")


def raw_upload(headers, chunks):
    """Sends an upload piece by piece, straight to the app. Returns its status and pieces read."""
    read = 0
    status = []

    async def receive():
        nonlocal read
        read += 1
        return {"type": "http.request", "body": next(chunks), "more_body": True}

    async def send(message):
        if message["type"] == "http.response.start":
            status.append(message["status"])

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/documents",
        "raw_path": b"/api/documents",
        "query_string": b"",
        "root_path": "",
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", 80),
        "headers": [
            (name.lower().encode(), value.encode())
            for name, value in (WRITE_HEADERS | headers).items()
        ],
    }
    asyncio.run(create_app()(scope, receive, send))
    return status[0], read


def endless_file():
    yield b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.pdf"\r\n\r\n'
    while True:
        yield b"x" * 1_000_000


FORM = {"content-type": "multipart/form-data; boundary=b"}


def test_26_mb_rejected_without_reading_it_all(staff):
    cookie = {"cookie": f"rag_session={staff.cookies['rag_session']}"}
    assert raw_upload(FORM | cookie, endless_file()) == (413, 27)
    assert raw_upload(FORM | cookie | {"content-length": "26000000"}, endless_file()) == (413, 0)


def test_signed_out_upload_is_refused_before_reading_the_file(db):
    assert raw_upload(FORM, endless_file()) == (401, 0)


def test_other_requests_have_a_small_limit(staff):
    assert staff.post("/api/folders", json={"name": "x" * 100_000}).status_code == 413


@pytest.mark.parametrize("form", [{}, {"folder_id": "not-an-id"}])
def test_incomplete_upload_rejected(staff, form):
    assert staff.post("/api/documents", data=form).status_code == 422


def test_download_is_attachment_with_nosniff(staff, folder):
    document_id = upload(staff, folder, name='प्रमाणपत्र "a".pdf').json()["id"]
    reply = staff.get(f"/api/documents/{document_id}/file")
    assert reply.content == COA
    assert reply.headers["content-disposition"].startswith("attachment; filename*=UTF-8''")
    assert reply.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in reply.headers["content-security-policy"]


def test_staff_deletes_only_own_uploads(owner, staff, folder):
    theirs = upload(owner, folder).json()["id"]
    mine = upload(staff, folder, b"my own notes", "notes.txt").json()["id"]
    assert staff.delete(f"/api/documents/{theirs}").status_code == 403
    assert staff.delete(f"/api/documents/{mine}").status_code == 204
    listed = {d["id"]: d["can_delete"] for d in staff.get("/api/documents").json()}
    assert listed == {theirs: False}
    assert owner.delete(f"/api/documents/{theirs}").status_code == 204


def test_delete_removes_file_pages_chunks_and_trace_passages(
    owner, folder, company, run_jobs, storage, insert, db, make_user
):
    from uuid import uuid4

    document_id = upload(owner, folder).json()["id"]
    run_jobs()
    user, chat, message, trace = make_user(company), uuid4(), uuid4(), uuid4()
    own = {"company_id": company.id}
    insert(company, "conversation", id=chat, user_id=user.id, **own)
    insert(
        company, "message", id=message, conversation_id=chat, question="q", answer="a",
        found=True, **own,
    )  # fmt: skip
    insert(
        company, "message_citation", message_id=message, number=1, document_id=document_id,
        document_title="COA-114.pdf", page_from=1, page_to=1, **own,
    )  # fmt: skip
    insert(company, "trace", id=trace, message_id=message, user_id=user.id, steps="[]", **own)
    insert(
        company, "trace_passage", trace_id=trace, number=1, document_id=document_id, page_from=1,
        page_to=1, score=1.0, text="Purity", **own,
    )  # fmt: skip

    assert owner.delete(f"/api/documents/{document_id}").status_code == 204
    assert not [p for p in storage.rglob("*") if p.is_file()]
    with db.transaction():
        db.execute("SELECT set_config('app.company_id', %s, true)", [str(company.id)])
        for table in ("document", "page", "chunk", "chunk_embedding", "trace_passage"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,), table  # noqa: S608
        kept = db.execute("SELECT document_id, document_title FROM message_citation").fetchone()
    assert kept == (None, "COA-114.pdf")


def test_upload_open_and_delete_are_audited(owner, folder, run_jobs):
    document_id = upload(owner, folder).json()["id"]
    run_jobs()
    owner.get(f"/api/documents/{document_id}/file")
    owner.get(f"/api/documents/{document_id}/pages/1")
    owner.delete(f"/api/documents/{document_id}")
    seen = [e for e in owner.get("/api/audit").json() if e["target_type"] == "document"]
    assert [e["action"] for e in reversed(seen)] == [
        "document_uploaded",
        "document_opened",
        "document_opened",
        "document_deleted",
    ]


DOCUMENT_ROUTES = [
    ("GET", ""),
    ("GET", "/file"),
    ("GET", "/pages/1"),
    ("GET", "/pages/1/image"),
    ("POST", "/retry"),
    ("DELETE", ""),
]


@pytest.mark.parametrize(("method", "route"), DOCUMENT_ROUTES)
def test_wrong_company_and_wrong_folder_get_404(
    method, route, owner, folder, company, make_company, make_folder, make_user, sign_in, run_jobs
):
    document_id = upload(owner, folder).json()["id"]
    run_jobs()
    stranger = sign_in(make_user(make_company("Other")))
    elsewhere = sign_in(make_user(company, "staff", [make_folder(company, "Accounts")]))
    no_folders = sign_in(make_user(company, "staff"))
    for browser in (stranger, elsewhere, no_folders):
        reply = browser.request(method, f"/api/documents/{document_id}{route}")
        assert reply.status_code == 404
    assert owner.get(f"/api/documents/{document_id}").status_code == 200


def test_cannot_list_or_upload_to_a_folder_without_access(
    owner, folder, company, make_company, make_folder, make_user, sign_in
):
    upload(owner, folder)
    stranger = sign_in(make_user(make_company("Other")))
    elsewhere = sign_in(make_user(company, "staff", [make_folder(company, "Accounts")]))
    for browser in (stranger, elsewhere):
        assert browser.get("/api/documents").json() == []
        listed = browser.get("/api/documents", params={"folder_id": str(folder.id)})
        assert listed.status_code == 404
        assert upload(browser, folder).status_code == 404


def test_signed_out_upload_is_refused(client, folder):
    assert upload(client, folder).status_code == 401


def test_uploads_are_limited(staff, folder, monkeypatch):
    from app.documents import routes

    monkeypatch.setattr(routes, "UPLOADS_PER_WINDOW", 1)
    assert upload(staff, folder, b"one", "1.txt").status_code == 202
    assert upload(staff, folder, b"two", "2.txt").status_code == 429


def test_file_that_cannot_be_deleted_is_reported_and_kept(owner, folder, monkeypatch):
    document = upload(owner, folder).json()["id"]

    def refuse(*_, **__):
        raise PermissionError

    with monkeypatch.context() as broken:
        broken.setattr("os.unlink", refuse)
        reply = owner.delete(f"/api/documents/{document}")
    assert reply.status_code == 503
    assert reply.json()["detail"] == "This document couldn't be deleted. Please try again."
    assert owner.get(f"/api/documents/{document}").status_code == 200
    assert owner.delete(f"/api/documents/{document}").status_code == 204


@pytest.mark.parametrize("bad", ["a\x00b", "a\ud800b"])
def test_characters_that_cannot_be_stored_are_refused_everywhere(owner, bad):
    for path, body in [
        ("/api/folders", {"name": bad}),
        ("/api/search", {"q": bad}),
        ("/api/ask", {"question": bad}),
        ("/api/auth/login", {"email": bad + "@example.test", "password": "x"}),
    ]:
        headers = {"Content-Type": "application/json"}
        reply = owner.post(path, content=json.dumps(body), headers=headers)
        assert (path, reply.status_code) == (path, 422)
