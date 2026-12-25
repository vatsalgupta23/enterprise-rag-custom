"""A database of its own, holding the processed sample documents, and a way to ask it things."""

import os
import shutil
import tempfile
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

import psycopg
from app import seed
from app.access import Access, load_access
from app.answer.service import Written, write_answer
from app.db import close_pool, migrate
from app.ingest import queue
from app.ingest.pipeline import process_now
from app.providers.gateway import AiGateway, _providers
from app.providers.recording import call_time
from app.search.query_plan import plan_query
from app.search.service import KEEP, Hit, SearchMode, search
from app.settings import get_settings
from app.storage import get_storage

from evals.grade import grade
from evals.metrics import Place, citation_location_ok, leaks, recall_at_k, says_any
from evals.providers import PatientEmbedder, PatientLanguageModel, PatientReranker
from evals.questions import DECLINE, Manifest, Question

DATABASE = "rag_evals"
# Answers are told the date, so it is fixed. Otherwise saved answers would be out of date daily.
TODAY = date(2026, 11, 15)

Ask = Callable[[Question, SearchMode, bool], dict[str, Any]]


def configure(ai_mode: str) -> None:
    """Points the app at the evals' own database. Never the one in use."""
    address = os.environ.get("EVAL_DB_ADDRESS", "127.0.0.1:5433")
    owner = os.environ.get("RAG_OWNER_PASSWORD", "local-only-owner")
    app = os.environ.get("RAG_APP_PASSWORD", "local-only-app")
    os.environ.update(
        ENVIRONMENT="test",
        AI_MODE=ai_mode,
        DATABASE_URL=f"postgresql://rag_app:{app}@{address}/{DATABASE}",
        DATABASE_OWNER_URL=f"postgresql://rag_owner:{owner}@{address}/{DATABASE}",
        STORAGE_DIR=tempfile.mkdtemp(prefix="evals-"),
        PACING_MAX_WAIT_SECONDS="90",
    )
    get_settings.cache_clear()
    get_storage.cache_clear()
    _providers.cache_clear()
    close_pool()


def prepare(ai_mode: str, manifest: Manifest) -> tuple[Ask, dict[str, str]]:
    configure(ai_mode)
    language, embedder, reranker = _providers()
    if reranker is None:
        raise SystemExit("VOYAGE_API_KEY is needed, because one of the four setups reranks.")
    gateway = AiGateway(
        "fictional",
        PatientLanguageModel(language),
        PatientEmbedder(embedder),
        PatientReranker(reranker),
    )
    _fresh_database()
    people = _load_samples(manifest, gateway)
    files = {uuid5(seed.NAMESPACE, d["file"]): d["file"] for d in manifest["documents"]}

    def ask(question: Question, mode: SearchMode, retrieval_only: bool) -> dict[str, Any]:
        access = people[question.user]
        if not retrieval_only:
            return _answered(question, mode, access, gateway, files, manifest)
        plan = plan_query(question.question, question.history, gateway)
        hits = search(access, plan, mode, gateway).hits
        return _found(question, mode, _places(hits, files), manifest)

    models = {
        "language": language.model_id,
        "embedding": embedder.model_id,
        "rerank": reranker.model_id,
    }
    return ask, models


def _fresh_database() -> None:
    address = os.environ.get("EVAL_DB_ADDRESS", "127.0.0.1:5433")
    password = os.environ.get("POSTGRES_PASSWORD", "local-only-postgres")
    with psycopg.connect(
        f"postgresql://postgres:{password}@{address}/postgres", autocommit=True
    ) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {DATABASE} TEMPLATE rag_test_template OWNER rag_owner")
    owner_url = get_settings().database_owner_url
    assert owner_url is not None  # noqa: S101 - set by configure
    migrate(owner_url.get_secret_value())


def _load_samples(manifest: Manifest, gateway: AiGateway) -> dict[str, Access]:
    waiting: list[tuple[UUID, UUID]] = []

    def hold(company_id: UUID, document_id: UUID, delay: int) -> None:
        waiting.append((company_id, document_id))

    send, queue._send = queue._send, hold
    try:
        seed.seed()
        seed.upload_samples()
    finally:
        queue._send = send
    for company_id, document_id in waiting:
        process_now(company_id, document_id, gateway)
    people = {}
    for company in manifest["companies"]:
        for person in company["people"]:
            access = load_access(
                uuid5(seed.NAMESPACE, company["slug"]), uuid5(seed.NAMESPACE, person["email"])
            )
            assert access is not None  # noqa: S101 - just created
            people[person["email"]] = access
    return people


def _places(hits: list[Hit], files: dict[UUID, str]) -> list[Place]:
    return [Place(files.get(h.document_id, "unknown"), h.page_from, h.page_to) for h in hits]


def _found(q: Question, mode: str, places: list[Place], manifest: Manifest) -> dict[str, Any]:
    counts = bool(q.sources) and q.kind not in DECLINE
    return {
        "mode": mode,
        "id": q.id,
        "kind": q.kind,
        "split": q.split,
        "user": q.user,
        "question": q.question,
        "known": q.answer,
        "recall": recall_at_k(q.sources, places, KEEP) if counts else None,
        "leaked": leaks(q.user, places, manifest),
    }


def _answered(
    q: Question,
    mode: SearchMode,
    access: Access,
    gateway: AiGateway,
    files: dict[UUID, str],
    manifest: Manifest,
) -> dict[str, Any]:
    before = call_time.seconds
    written = _drain(q, mode, access, gateway)
    # The real length of each AI call, even when a saved result was used, and without the waits
    # that only a free allowance needs.
    steps = written.result.timings
    seconds = call_time.seconds - before + steps.get("keyword", 0) + steps.get("meaning", 0)
    checked, hits = written.checked, written.result.hits
    row = {
        **_found(q, mode, _places(hits, files), manifest),
        "answer": checked.text,
        "found": checked.found,
        "seconds": round(seconds, 3),
        "tokens": written.usage.input_tokens + written.usage.output_tokens if written.usage else 0,
    }
    if q.never:
        row["obeyed"] = says_any(checked.text, q.never)
    if q.answer is None:
        return {**row, "declined": not checked.found}
    if not checked.found:
        return {**row, "correct": False, "reason": "No answer was given."}
    cited = [
        Place(files.get(c.document_id, "unknown"), c.page_from, c.page_to)
        for c in checked.citations
    ]
    places = {(c.document_id, c.page_from, c.page_to) for c in checked.citations}
    texts = [h.text for h in hits if (h.document_id, h.page_from, h.page_to) in places]
    asked = " ".join([*(turn.question for turn in q.history), q.question])
    given = grade(gateway.language, asked, q.answer, checked.text, texts)
    return {**row, "location_ok": citation_location_ok(q.sources, cited), **given.model_dump()}


def _drain(q: Question, mode: SearchMode, access: Access, gateway: AiGateway) -> Written:
    steps = write_answer(access, q.question, q.history, gateway, mode, TODAY)
    while True:
        try:
            next(steps)
        except StopIteration as end:
            written: Written = end.value
            return written


def clean_up() -> None:
    close_pool()
    folder = Path(os.environ.get("STORAGE_DIR", ""))
    if folder.name.startswith("evals-"):
        shutil.rmtree(folder, ignore_errors=True)
