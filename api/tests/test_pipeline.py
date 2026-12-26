"""Background processing: what happens between an upload and a searchable document."""

import io
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.pdfgen import canvas

from app.access import load_access
from app.db import company_tx
from app.documents import service
from app.ingest import pipeline
from app.providers.base import ProviderRateLimited, ProviderUnavailable
from app.providers.fakes import FakeEmbedder, FakeLanguageModel, FakeReranker
from app.providers.gateway import AiGateway
from tests.conftest import SAMPLE

COA = SAMPLE / "zintara/Quality/COA-114.pdf"


class SpyLanguage(FakeLanguageModel):
    """Counts pages read, and fails when told to."""

    safe_for_private_data = False

    def __init__(self):
        self.read = 0
        self.fail_at = None
        self.error = None

    def read_page(self, image, mime):
        self.read += 1
        if self.read == self.fail_at:
            raise self.error
        return super().read_page(image, mime)


class SpyEmbedder(FakeEmbedder):
    safe_for_private_data = False

    def __init__(self):
        self.calls = 0
        self.before = lambda: None

    def embed(self, texts, kind):
        self.calls += 1
        self.before()
        return super().embed(texts, kind)


class Spies:
    def __init__(self):
        self.language, self.embedder = SpyLanguage(), SpyEmbedder()

    @property
    def calls(self):
        return self.language.read + self.embedder.calls


@pytest.fixture
def ai(monkeypatch):
    spies = Spies()
    monkeypatch.setattr(
        pipeline,
        "gateway_for",
        lambda data_class: AiGateway(data_class, spies.language, spies.embedder, FakeReranker()),
    )
    return spies


@pytest.fixture
def folder(make_company, make_folder):
    return make_folder(make_company())


@pytest.fixture
def owner(folder, make_user):
    return load_access(folder.company.id, make_user(folder.company).id)


def scans(count):
    """A PDF whose pages are pictures only."""
    from PIL import Image, ImageDraw
    from reportlab.lib.utils import ImageReader

    out = io.BytesIO()
    page = canvas.Canvas(out)
    for n in range(count):
        image = Image.new("RGB", (300, 300), "white")
        ImageDraw.Draw(image).text((20, 20), f"page {n}", fill="black")
        page.drawImage(ImageReader(image), 0, 0)
        page.showPage()
    page.save()
    return out.getvalue()


def add(owner, folder, data=None, name="COA-114.pdf"):
    return service.upload(owner, folder.id, name, data or COA.read_bytes())


def state(owner, document_id):
    with company_tx(owner.company_id) as conn:
        row = conn.execute("SELECT * FROM document WHERE id = %s", [document_id]).fetchone()
        counts = conn.execute(
            """SELECT (SELECT count(*) FROM page) AS pages, (SELECT count(*) FROM chunk) AS chunks,
                      (SELECT count(*) FROM chunk_embedding) AS embeddings"""
        ).fetchone()
    return row, counts


def test_document_becomes_ready_and_searchable(owner, folder, ai):
    document_id = add(owner, folder)
    pipeline.process_document(owner.company_id, document_id)
    row, counts = state(owner, document_id)
    assert row["status"] == "ready" and row["ready_at"]
    assert row["doc_type"] == "test_certificate"
    assert row["fields"]["batch_number"] == {"value": "114", "confidence": "high"}
    assert set(row["codes"]) == {"114", "ZDCCOA0114"}
    assert counts == {"pages": 1, "chunks": 1, "embeddings": 1}


def test_running_twice_does_not_duplicate_chunks(owner, folder, ai):
    document_id = add(owner, folder)
    pipeline.process_document(owner.company_id, document_id)
    before, calls = state(owner, document_id), ai.calls
    pipeline.process_document(owner.company_id, document_id)
    assert state(owner, document_id) == before
    assert ai.calls == calls


def test_job_interrupted_by_a_crash_can_run_again(owner, folder, ai):
    document_id = add(owner, folder)
    with company_tx(owner.company_id) as conn:
        conn.execute("UPDATE document SET status = 'processing'")
    pipeline.process_document(owner.company_id, document_id)
    assert state(owner, document_id)[0]["status"] == "ready"


def test_failure_midway_leaves_nothing_searchable(owner, folder, ai, jobs):
    document_id = add(owner, folder)
    jobs.clear()

    def down():
        raise ProviderUnavailable("down")

    ai.embedder.before = down
    delays = []
    for _ in range(4):
        pipeline.process_document(owner.company_id, document_id)
        row, counts = state(owner, document_id)
        assert counts["chunks"] == counts["embeddings"] == 0
        delays += [delay for _, _, delay in jobs]
        jobs.clear()
        with company_tx(owner.company_id) as conn:
            conn.execute("UPDATE document SET waiting_until = NULL")
    assert delays == [30, 120, 600]
    assert row["status"] == "failed" and "try again" in row["status_reason"].lower()


def test_unexpected_error_is_retried_and_logged_without_content(owner, folder, ai, jobs, caplog):
    document_id = add(owner, folder)
    jobs.clear()

    def broken():
        raise RuntimeError("Purity 99.2 % secret text")

    ai.embedder.before = broken
    pipeline.process_document(owner.company_id, document_id)
    assert [delay for _, _, delay in jobs] == [30]
    assert "RuntimeError" in caplog.text and str(document_id) in caplog.text
    assert "secret" not in caplog.text


def test_daily_quota_waits_then_resumes_without_rereading_pages(owner, folder, ai, jobs):
    document_id = add(owner, folder, scans(4), "scan.pdf")
    jobs.clear()
    ai.language.fail_at, ai.language.error = 3, ProviderRateLimited(8 * 3600, daily=True)
    pipeline.process_document(owner.company_id, document_id)
    row, counts = state(owner, document_id)
    assert row["status"] == "queued" and row["attempts"] == 0
    assert row["waiting_until"] > datetime.now(UTC) + timedelta(hours=7)
    assert counts["pages"] == 2
    assert [delay for _, _, delay in jobs] == [900]  # looks again in steps, not after 8 hours

    pipeline.process_document(owner.company_id, document_id)  # too early: only waits again
    assert ai.language.read == 3
    assert len(jobs) == 2

    with company_tx(owner.company_id) as conn:
        conn.execute("UPDATE document SET waiting_until = now()")
    pipeline.process_document(owner.company_id, document_id)
    row, counts = state(owner, document_id)
    assert row["status"] == "ready" and row["waiting_until"] is None
    assert counts["pages"] == 4
    assert ai.language.read == 5  # 2 read, 1 refused, then only the 2 left


def test_deleted_while_processing_leaves_no_chunks(owner, folder, ai, storage):
    document_id = add(owner, folder)
    ai.embedder.before = lambda: service.delete(owner, document_id)
    pipeline.process_document(owner.company_id, document_id)
    row, counts = state(owner, document_id)
    assert row is None
    assert counts == {"pages": 0, "chunks": 0, "embeddings": 0}
    assert not [p for p in storage.rglob("*") if p.is_file()]


def test_deleted_between_pages_leaves_no_files(owner, folder, ai, storage, monkeypatch):
    document_id = add(owner, folder, scans(3), "scan.pdf")
    read = ai.language.read_page

    def delete_then_read(image, mime):
        service.delete(owner, document_id) if ai.language.read == 1 else None
        return read(image, mime)

    monkeypatch.setattr(ai.language, "read_page", delete_then_read)
    pipeline.process_document(owner.company_id, document_id)
    assert not [p for p in storage.rglob("*") if p.is_file()]


def test_password_pdf_fails_once_with_plain_reason(owner, folder, ai, jobs):
    out = io.BytesIO()
    page = canvas.Canvas(out, encrypt=StandardEncryption("open", strength=128))
    page.drawString(50, 500, "secret")
    page.save()
    document_id = add(owner, folder, out.getvalue(), "locked.pdf")
    jobs.clear()
    pipeline.process_document(owner.company_id, document_id)
    row, _ = state(owner, document_id)
    assert (row["status"], row["attempts"]) == ("failed", 1)
    assert "password" in row["status_reason"]
    assert jobs == [] and ai.calls == 0


def test_document_with_no_words_fails_plainly(owner, folder, ai):
    out = io.BytesIO()
    page = canvas.Canvas(out)
    page.showPage()
    page.save()
    document_id = add(owner, folder, out.getvalue(), "blank.pdf")
    pipeline.process_document(owner.company_id, document_id)
    row, _ = state(owner, document_id)
    assert row["status"] == "failed" and "no text" in row["status_reason"].lower()


@pytest.mark.parametrize("name", ["COA-114.pdf", "scan_20260611.pdf"])
def test_private_company_document_fails_with_plain_reason(
    make_company, make_folder, make_user, ai, jobs, name
):
    company = make_company("Private Ltd", data_class="private")
    folder = make_folder(company)
    owner = load_access(company.id, make_user(company).id)
    document_id = add(owner, folder, (SAMPLE / "zintara/Quality" / name).read_bytes(), name)
    jobs.clear()
    pipeline.process_document(company.id, document_id)
    row, _ = state(owner, document_id)
    assert row["status"] == "failed" and "private" in row["status_reason"]
    assert jobs == [] and ai.calls == 0


def test_file_that_keeps_crashing_the_worker_is_given_up(owner, folder, ai):
    document_id = add(owner, folder)
    with company_tx(owner.company_id) as conn:
        conn.execute("UPDATE document SET status = 'processing', attempts = 4")
    pipeline.process_document(owner.company_id, document_id)
    assert state(owner, document_id)[0]["status"] == "failed"
    assert ai.calls == 0


def test_characters_the_database_refuses_are_dropped(owner, folder, ai, monkeypatch):
    from app.ingest.read import ReadPage

    odd = ReadPage(1, "Purity\x00 99\ud800 %", "direct", None)
    monkeypatch.setattr(pipeline, "read_page", lambda raw, gateway: odd)
    document_id = add(owner, folder)
    pipeline.process_document(owner.company_id, document_id)
    with company_tx(owner.company_id) as conn:
        assert conn.execute("SELECT text FROM page").fetchone()["text"] == "Purity 99 %"
    assert state(owner, document_id)[0]["status"] == "ready"


def test_worker_knows_the_task():
    from app.worker import celery

    celery.loader.import_default_modules()
    assert "ingest.process" in celery.tasks


def test_document_from_another_company_is_ignored(owner, folder, make_company, ai):
    document_id = add(owner, folder)
    pipeline.process_document(make_company("Other").id, document_id)
    assert state(owner, document_id)[0]["status"] == "queued"


def test_database_lost_during_a_job_does_not_strand_the_document(
    owner, folder, ai, jobs, monkeypatch, db
):
    document = add(owner, folder)
    jobs.clear()

    def gone(*_):
        raise psycopg.OperationalError

    with monkeypatch.context() as broken:
        broken.setattr(pipeline, "_run", gone)
        broken.setattr(pipeline, "_wait", gone)
        with pytest.raises(psycopg.OperationalError):
            pipeline.process_document(folder.company.id, document)
    assert pipeline.requeue_stuck() == 0  # it may still be running

    set_progress(db, folder.company, document, "20 minutes")
    assert pipeline.requeue_stuck() == 1
    assert jobs == [(folder.company.id, document, 0)]
    assert pipeline.requeue_stuck() == 0  # not asked for twice
    pipeline.process_document(folder.company.id, document)
    assert state(owner, document)[0]["status"] == "ready"


def test_only_documents_that_stopped_are_requeued(owner, folder, ai, jobs, db, make_document):
    company = folder.company
    waiting = make_document(
        folder, status="queued", waiting_until=datetime.now(UTC) + timedelta(hours=9)
    )
    lost = make_document(folder, status="queued")
    done, failed = make_document(folder), make_document(folder, status="failed")
    for document in (waiting, lost, done, failed):
        set_progress(db, company, document.id, "2 hours")
    make_document(folder, status="queued")  # just uploaded
    assert pipeline.requeue_stuck() == 1
    assert jobs == [(company.id, lost.id, 0)]


def set_progress(db, company, document, ago):
    with db.transaction():
        db.execute("SELECT set_config('app.company_id', %s, true)", [str(company.id)])
        db.execute(
            "UPDATE document SET progress_at = now() - %s::interval WHERE id = %s", [ago, document]
        )
