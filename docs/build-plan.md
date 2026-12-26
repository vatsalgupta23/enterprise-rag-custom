# RAG Core Implementation Plan

**Goal:** A locally running, multi-company document assistant with hybrid search, page-level citations, enforced access control and measured quality, built at no AI cost.

**Architecture:** A Next.js web app shows screens and forwards `/api/*` to a FastAPI service, which makes every access decision. A Celery worker reads, chunks and embeds files. Postgres holds records, permissions, vectors and the keyword index. All AI calls pass through one gateway that enforces the private-data rule and can record or replay results.

**Tech Stack:** Python 3.12, FastAPI, psycopg 3 (plain SQL), Celery, Redis, Postgres 17 with pgvector and pg_textsearch, Next.js (App Router, TypeScript, Tailwind), google-genai, voyageai, pytest, Playwright, Docker Compose, GitHub Actions.

**Spec:** `docs/design.md`

## Global Constraints

- Must run on 7.8 GB RAM with no GPU. Worker concurrency is 1. No PyTorch-based dependencies.
- Models: `gemini-3.8-flash` (reading, extraction, answers), `gemini-embedding-2` at 768 dimensions, Voyage `rerank-3`. All are settings.
- Gemini free tier and Voyage are marked not safe for private data. New companies default to `private`.
- Only `api/app/providers/` may import `google.genai` or `voyageai`.
- Uploads: PDF, DOCX, XLSX, TXT, JPG, PNG; at most 25 MB and 100 pages.
- Search: top 40 by meaning, top 40 by keyword, reciprocal rank fusion, rerank 15, keep up to 8.
- Not-found text, exactly: `I couldn't find this in your documents`
- Staff-facing screens never say chunk, embedding or vector.
- Logs hold record IDs, never document text or questions.
- All SQL is parameterised. Every company-owned table has forced row-level security.
- Library licences must be permissive (no AGPL; so not PyMuPDF).
- Each task is one branch (`feature/<name>`) and one pull request, squash-merged when checks are green.
- No real company data anywhere in the repository. `private-data/` is git-ignored.

## Review Focus

1. Password-protected or corrupt PDF: fails at once with a plain reason and no pointless retries (Task 8, Task 10).
2. Batch numbers written differently (`114`, `B-114`, `Batch No. 114`): all find the same file (Task 11).
3. A document deleted while it is processing: it never reappears in search (Task 10).
4. A phone photo stored sideways with a rotation tag: read and shown upright (Task 8).
5. A question from someone with no folders or no ready documents: a clear message, and no AI call spent (Task 12).

## File Map

```
docker-compose.yml, .env.example, .gitignore, SECURITY.md, README.md
db/Dockerfile                     Postgres 17 + pgvector + pg_textsearch
api/pyproject.toml, uv.lock
api/app/main.py                   app creation, routers, error handlers, headers
api/app/settings.py               typed settings, production checks
api/app/db.py                     pool, company-scoped transactions, migrations
api/migrations/*.sql              numbered SQL files
api/app/auth/                     passwords, sessions, routes, rate limits
api/app/access.py                 Access record and checks
api/app/folders/, documents/, audit.py
api/app/providers/                base, gateway, fakes, recording, gemini, voyage
api/app/ingest/                   sniff, read, classify, chunk, pipeline, tasks
api/app/search/                   query_plan, keyword, meaning, fuse, service
api/app/answer/                   prompt, citations, service, routes
api/app/quality/routes.py
api/tests/
sample-data/facts.yaml, generate.py, out/
evals/questions.yaml, metrics.py, run.py, recordings/, results/, baseline.json
web/app/(login, ask, documents, quality, activity), web/lib/api.ts, web/proxy.ts, web/e2e/
.github/workflows/ci.yml, codeql.yml, dependency-review.yml; .github/dependabot.yml
```

---

### Task 1: Repository, local services and CI

**Files:** Create root files, `api/pyproject.toml`, `api/app/main.py`, `api/app/settings.py`, `api/tests/test_settings.py`, `web/` (via `create-next-app`), `.github/*`

**Interfaces:**
- Produces: `get_settings() -> Settings` with `environment: Literal["development","test","production"]`, `database_url`, `redis_url`, `session_secret`, `storage_dir`, `gemini_api_key: str | None`, `voyage_api_key: str | None`, `ai_mode: Literal["live","record","replay","fake"]`, `rerank_candidates: int = 15`; `create_app() -> FastAPI`; `GET /api/health -> {"status":"ok"}`

- [ ] **Step 1:** Start Docker Desktop. Run `docker info --format '{{.DockerRootDir}}'` and `docker system df`. If C: has under 15 GB free, free up space first.
- [ ] **Step 2:** `git init -b main`. Add `.gitignore` covering `.env`, `private-data/`, `api/storage/`, `node_modules/`, `.venv/`. Commit it with the spec and this plan. Create the GitHub repository and push.
- [ ] **Step 3:** Install `uv` with `pip install uv`. Create the API project and write the failing tests:

```python
def test_production_requires_secrets():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="production", session_secret="")

def test_production_rejects_fake_ai():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="production", session_secret="x"*32, ai_mode="fake")

def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}
```

- [ ] **Step 4:** Run `cd api && uv run pytest`. Expect failures on missing modules. Implement `Settings` (pydantic-settings) and `create_app`, then re-run and expect 3 passed.
- [ ] **Step 5:** Create `web/` with TypeScript, Tailwind, ESLint and App Router. Read the installed docs in `web/node_modules/next/dist/docs/` before writing Next.js code. Add a rewrite from `/api/:path*` to `API_URL`.
- [ ] **Step 6:** Write `docker-compose.yml` with `db`, `redis`, `api`, `worker` (`--concurrency=1`) and `web`. Set memory limits: db 768m, redis 128m, api 768m, worker 1g, web 768m.
- [ ] **Step 7:** Write `ci.yml`: `uv sync --locked`, `ruff check`, `ruff format --check`, `mypy`, `pytest` with Postgres and Redis; `npm ci`, lint, `tsc --noEmit`, build; `pip-audit`, `npm audit --audit-level=high`, gitleaks. Add CodeQL (Python, TypeScript), dependency review, and Dependabot (uv, npm, docker, actions). Set `permissions: contents: read` by default and pin every action to a commit SHA.
- [ ] **Step 8:** Push `feature/foundation`, open the PR, confirm all checks pass, and merge. Then protect `main`: PR required, checks required.

### Task 2: Database, company separation and the keyword-search proof

**Files:** Create `db/Dockerfile`, `api/migrations/001_core.sql`, `002_content.sql`, `003_auth_functions.sql`, `api/app/db.py`, `api/tests/conftest.py`, `test_rls.py`, `test_bm25_rls.py`

**Interfaces:**
- Produces: `migrate(owner_url: str) -> list[str]`; `company_tx(company_id: UUID) -> ContextManager[Connection]`, which runs `SET LOCAL` on `app.company_id` through `set_config(..., true)`; fixtures `db`, `make_company(name, data_class="fictional")`, `make_user(company, role, folders=())`, `make_document(...)`, `make_chunk(...)`

**Schema decisions:**
- Roles: `rag_owner` owns tables and migrates. `rag_app` runs the service, with no `BYPASSRLS`. `rag_auth` is `NOLOGIN BYPASSRLS` and owns only the two `SECURITY DEFINER` functions `auth_find_user(email)` and `auth_find_session(token_hash)`, each with a fixed `search_path`.
- Tables: `company, app_user, session, folder, folder_access, document, page, chunk, chunk_embedding, conversation, message, message_citation, trace, trace_passage, audit_event`. All except `company` carry `company_id`; `company` is restricted by its own `id`.
- `chunk_embedding(chunk_id, model, embedding vector, PRIMARY KEY (chunk_id, model))` uses `vector` with no fixed dimension, so two models can coexist during a switch.
- Foreign keys include `company_id`, so a row cannot reference another company's row.
- `trace_passage.document_id` cascades on delete. `message_citation.document_id` becomes null, and its saved `document_title` remains.
- `rag_app` has only `INSERT` and `SELECT` on `audit_event`.

- [ ] **Step 1:** Build `db/Dockerfile` from a pinned `pgvector/pgvector` Postgres 17 image plus a pinned pg_textsearch release, with its required preload setting. Take the install method and query syntax from that release's README.
- [ ] **Step 2:** Write the failing tests:

```python
TENANT_TABLES = ["app_user","session","folder","folder_access","document","page","chunk",
    "chunk_embedding","conversation","message","message_citation","trace","trace_passage","audit_event"]

@pytest.mark.parametrize("table", TENANT_TABLES)
def test_rls_forced(owner_conn, table):
    row = owner_conn.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname=%s", [table]).fetchone()
    assert row == (True, True)

def test_no_company_set_returns_nothing(app_conn, two_companies_with_docs):
    assert app_conn.execute("SELECT count(*) FROM document").fetchone()[0] == 0

def test_cannot_insert_for_other_company(two_companies):
    a, b = two_companies
    with company_tx(a.id) as c, pytest.raises(errors.InsufficientPrivilege):
        c.execute("INSERT INTO folder(company_id,name) VALUES (%s,'x')", [b.id])

def test_audit_cannot_be_changed(company):
    with company_tx(company.id) as c, pytest.raises(errors.InsufficientPrivilege):
        c.execute("DELETE FROM audit_event")

def test_company_setting_does_not_survive_transaction(company): ...
    # after company_tx exits, the same pooled connection sees 0 documents
```

```python
def test_bm25_returns_all_of_a_small_companys_matches(two_companies):
    big, small = two_companies            # big: 2,000 chunks full of "toluene"
    ids = seed(big, 2000, "toluene toluene toluene"), seed(small, 5, "toluene drum storage")
    with company_tx(small.id) as c:
        assert set(keyword_ids(c, "toluene", limit=40)) == set(ids[1])
```

- [ ] **Step 3:** Write the migrations and `db.py`. Run `uv run pytest tests/test_rls.py tests/test_bm25_rls.py`.
- [ ] **Step 4:** Decide on keyword search from the last test. If it passes, keep BM25. If matches are missing, replace the index with a generated `tsvector` column, a GIN index and `ts_rank_cd`, name it "keyword search" everywhere, and record the finding in the spec. Either way, all tests must pass.
- [ ] **Step 5:** Commit, open the PR, and merge when green.

### Task 3: Login and sessions

**Files:** Create `api/app/auth/{passwords,sessions,rate_limit,routes}.py`, `api/app/access.py`, `api/tests/test_auth.py`

**Interfaces:**
- Consumes: `company_tx`, `auth_find_user`, `auth_find_session`
- Produces: `Access(company_id: UUID, user_id: UUID, role: Literal["owner","staff"], folder_ids: tuple[UUID, ...])`; dependencies `current_access` and `require_owner`; `limit(key: str, count: int, seconds: int)`; routes `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`

**Values:** 32-byte random token, SHA-256 stored. Cookie `rag_session`: HttpOnly, SameSite=Lax, Path=/, Secure in production, 12-hour lifetime. Passwords use Argon2id and are 12 to 128 characters. Login limit: 5 per 15 minutes per email and 20 per IP. Writes require a matching `Origin` and the header `X-Requested-With: rag`. `folder_ids` is loaded on every request.

- [ ] **Step 1:** Write the failing tests:

```python
def test_login_sets_safe_cookie(client, user): ...      # 200; HttpOnly and SameSite=lax present
def test_unknown_email_and_wrong_password_look_the_same(client, user): ...  # both 401, same body
def test_sixth_attempt_is_limited(client, user): ...    # 429 with Retry-After
def test_logout_kills_session_on_server(client, user): ...  # old cookie then gets 401
def test_expired_session_rejected(client, user): ...    # 401
def test_token_is_not_stored_in_plain_text(client, user): ...  # cookie value absent from session table
def test_write_without_origin_or_header_rejected(client, user): ...  # 403
def test_removed_folder_access_applies_to_next_request(client, staff, folder): ...
```

- [ ] **Step 2:** Run and see them fail. Implement, hashing a dummy password for unknown emails so timing is similar. Run and see them pass.
- [ ] **Step 3:** Commit, open the PR, and merge when green.

### Task 4: Folders and audit trail

**Files:** Create `api/app/folders/{service,routes}.py`, `api/app/audit.py`, `api/tests/test_folders.py`, `test_audit.py`

**Interfaces:**
- Produces: `record(conn, access, action: str, target_type: str, target_id: UUID | None, detail: dict | None = None)`; `GET/POST /api/folders`; `PUT /api/folders/{id}/access` (body: `user_ids`); `GET /api/users`; `GET /api/audit?before=&limit=50`
- Actions: `login, login_failed, logout, folder_created, folder_access_changed, document_uploaded, document_opened, document_deleted, question_asked`. `login_failed` is recorded only when the email matches a user.

- [ ] **Step 1:** Write the failing tests: owners list every folder and staff list only theirs; staff get 403 on writes and on `/api/audit`; another company's folder ID gives 404, not 403; granting access to another company's user gives 404; folder names are 1 to 80 characters and unique per company (409); an access change writes one audit row.
- [ ] **Step 2:** Implement and run `uv run pytest tests/test_folders.py tests/test_audit.py` until all pass.
- [ ] **Step 3:** Commit, open the PR, and merge when green.

### Task 5: AI gateway, private-data guard, fakes and recordings

**Files:** Create `api/app/providers/{base,gateway,fakes,recording}.py`, `api/tests/test_gateway.py`, `test_recording.py`, `test_provider_boundary.py`

**Interfaces:**

```python
class PageText(BaseModel): markdown: str
@dataclass(frozen=True)
class Usage: model: str; input_tokens: int; output_tokens: int
@dataclass(frozen=True)
class RerankHit: index: int; score: float

class LanguageModel(Protocol):
    model_id: str; safe_for_private_data: bool
    def read_page(self, image: bytes, mime: str) -> tuple[PageText, Usage]: ...
    def generate_json(self, system: str, user: str, schema: type[T]) -> tuple[T, Usage]: ...
    def stream_text(self, system: str, user: str) -> Iterator[str | Usage]: ...   # Usage is last
class Embedder(Protocol):
    model_id: str; dimensions: int; safe_for_private_data: bool
    def embed(self, texts: Sequence[str], kind: Literal["document","query"]) -> list[list[float]]: ...
class Reranker(Protocol):
    model_id: str; safe_for_private_data: bool
    def rerank(self, query: str, passages: Sequence[str], top_k: int) -> list[RerankHit]: ...

class ProviderRateLimited(Exception): retry_after: float | None; daily: bool
class ProviderUnavailable(Exception): ...
class PrivateDataNotAllowed(Exception): ...
class RecordingMissing(Exception): ...

def gateway_for(data_class: Literal["fictional","private"]) -> AiGateway   # .language .embedder .reranker (None if no key)
```

- Recordings live in `evals/recordings/{kind}/{sha256}.json`. The key covers kind, model ID, prompt version and exact input. Vectors are stored as base64 float32.
- Fakes are deterministic. The fake embedder hashes words into 768 dimensions, so texts sharing words score as similar.

- [ ] **Step 1:** Write the failing tests:

```python
@pytest.mark.parametrize("call", ALL_GATEWAY_CALLS)   # read_page, generate_json, stream_text, embed, rerank
def test_private_company_never_reaches_unsafe_provider(call, spy_provider):
    with pytest.raises(PrivateDataNotAllowed): call(gateway_for("private"))
    assert spy_provider.calls == 0

def test_new_company_defaults_to_private(owner_conn): ...
def test_replay_returns_recorded_result(tmp_path): ...
def test_replay_miss_names_the_refresh_command(tmp_path):
    with pytest.raises(RecordingMissing, match="python -m evals.run --record"): ...
def test_changing_model_changes_key(): ...
def test_sdk_imports_only_in_providers():   # walks api/app with ast
    assert offending_files({"google.genai", "voyageai"}) == []
```

- [ ] **Step 2:** Implement, run until all pass, commit, open the PR, and merge when green.

### Task 6: Gemini and Voyage adapters

**Files:** Create `api/app/providers/{gemini,voyage}.py`, `api/tests/test_gemini.py`, `test_voyage.py`, `api/tests/live/test_live_smoke.py`

**Interfaces:** Implements Task 5's protocols as `GeminiLanguageModel`, `GeminiEmbedder`, `VoyageReranker`, each with `safe_for_private_data = False`.

- [ ] **Step 1:** Read the current google-genai and voyageai docs for the pinned versions. Confirm the calls for image input, schema output, streaming, output dimensions and task type, and how several texts are embedded in one request.
- [ ] **Step 2:** Write failing tests against stubbed HTTP: a 429 becomes `ProviderRateLimited` with its retry time, and with `daily=True` when the daily quota is named; a 5xx or timeout becomes `ProviderUnavailable`; output that breaks the schema is retried once and then raises `ProviderUnavailable`; a safety-blocked reply raises `ProviderUnavailable`; two texts give exactly two unit-length 768-number vectors; text over 8,192 tokens raises instead of being silently cut; keys never appear in errors or logs.
- [ ] **Step 3:** Implement with a per-minute pacer driven by `GEMINI_RPM` and `VOYAGE_RPM` (default 3 for Voyage). Run until all pass.
- [ ] **Step 4:** Add live smoke tests marked `live`, skipped without keys and never run in CI. They check one of each call, including a Hindi sentence scoring closer to its English translation than to an unrelated sentence.
- [ ] **Step 5:** Commit, open the PR, and merge when green.

### Task 7: Sample companies and documents

**Files:** Create `sample-data/facts.yaml`, `sample-data/generate.py`, `api/app/seed.py`, `api/tests/test_sample_data.py`

**Interfaces:**
- Produces: `python sample-data/generate.py` writes `sample-data/out/{company}/{folder}/*` and `manifest.json`, with entries `{file, company, folder, doc_type, fields, page_facts: [{page, text}], traits: []}`; `python -m app.seed` creates both companies as `fictional`

**Content decisions:**
- Companies: "Navrang Demo Chemicals" and "Sahyadri Sample Polymers". Both have a batch 114 of a product called "Solvent A-20", with different test results. Check first that neither name matches a real company, and rename if one does.
- 60 documents, 30 per company: 8 test certificates, 4 safety sheets, 3 technical sheets, 4 purchase orders, 4 invoices, 2 licences, 2 contracts, 2 procedures, 1 other.
- Folders: Quality, Accounts, Compliance. Staff 1 has Quality. Staff 2 has Accounts and Compliance.
- Required traits, each at least once per company: `skewed_scan`, `noisy_scan`, `phone_photo`, `two_versions`, `expired_licence`, `missing_field`, `party_name_variant`, `table_across_pages`, `hindi`, `mixed_language`, `hidden_instruction`.
- Hindi files are DOCX, which avoids broken Devanagari shaping in generated PDFs. GST numbers use the invalid state code `00`.

- [ ] **Step 1:** Write failing tests: 60 files; every trait present per company; every `page_facts` text really on the stated page of text PDFs; the same seed gives an identical manifest; seeding refuses in production; seeding twice creates nothing new.
- [ ] **Step 2:** Implement with reportlab, python-docx, openpyxl and Pillow. Look at one file of each type to check that it looks believable.
- [ ] **Step 3:** Commit including generated files (target under 25 MB in total), open the PR, and merge when green.

### Task 8: Reading files

**Files:** Create `api/app/ingest/{sniff,read}.py`, `api/app/storage.py`, `api/tests/test_sniff.py`, `test_read.py`

**Interfaces:**
- Produces: `sniff(data: bytes, filename: str) -> FileKind`; `open_pages(data: bytes, kind: FileKind) -> list[RawPage]`; `read_page(raw: RawPage, gateway: AiGateway) -> ReadPage`; `RawPage(number, text: str | None, image_png: bytes | None)`; `ReadPage(number, markdown, method: Literal["direct","ai"], image_png)`; `UnreadableFile(user_message: str)`; `Storage.put/get/delete(key)`

**Decisions:** Use pypdfium2 for text and 150 dpi page images, and pdfplumber for tables. A PDF page with fewer than 50 non-space characters goes to the AI. DOCX and TXT are split into parts of about 3,000 characters at paragraph breaks. In XLSX, each visible sheet is one page. These formats have no page image, so the viewer shows their text. Decompressed Office files may not exceed 200 MB.

- [ ] **Step 1:** Write the failing tests:

```python
def test_renamed_executable_rejected(): ...
def test_mixed_pdf_uses_ai_only_for_scanned_page(gateway):
    pages = [read_page(p, gateway) for p in open_pages(MIXED_PDF, "pdf")]
    assert [p.method for p in pages] == ["direct", "ai"]
def test_password_pdf():
    with pytest.raises(UnreadableFile, match="password"): open_pages(LOCKED_PDF, "pdf")
def test_corrupt_pdf(): ...            # UnreadableFile, message says the file is damaged
def test_101_pages_rejected(): ...
def test_zip_bomb_docx_rejected(): ...
def test_sideways_photo_is_upright():  # EXIF orientation 6
    assert image_size(open_pages(SIDEWAYS_JPG, "jpg")[0].image_png) == (PORTRAIT_W, PORTRAIT_H)
def test_table_survives_as_rows(): ... # "Purity | 99.2" on one line
def test_storage_key_cannot_escape_root(): ...
```

- [ ] **Step 2:** Implement, run until all pass, commit, open the PR, and merge when green.

### Task 9: Sorting and splitting documents

**Files:** Create `api/app/ingest/{classify,chunk}.py`, `api/tests/test_classify.py`, `test_chunk.py`

**Interfaces:**
- Produces: `Field(value: str | None, confidence: Literal["high","low"])`; `DocumentFields(doc_type, party, product, batch_number, document_number, issue_date, expiry_date)`, each a `Field`; `classify(pages, filename, gateway) -> DocumentFields`; `chunk_document(title: str, fields: DocumentFields, pages: list[ReadPage]) -> list[ChunkDraft]`; `ChunkDraft(page_from: int, page_to: int, text: str)`; `normalise_code(s: str) -> str`

**Decisions:** `doc_type` is one of `test_certificate, safety_data_sheet, technical_data_sheet, purchase_order, invoice, licence, contract, procedure, other`. Dates are ISO, and ambiguous ones are read as day first and marked low. A value not found in the page text is marked low. `normalise_code` uppercases, removes the leading words `batch`, `lot`, `no` and a `B-` prefix, then removes spaces and punctuation. Chunks hold at most 1,500 tokens.

- [ ] **Step 1:** Write failing tests: a certificate's table and header stay in one chunk; a table too large for one chunk repeats its headings in each part; a safety sheet splits at its numbered sections; spreadsheet chunks repeat column headings; every chunk starts with title, type, party, product and batch; `page_from` and `page_to` are correct for a table across two pages; an invented value is marked low; `03/04/2026` becomes `2026-04-03` with low confidence; `normalise_code` gives `"114"` for `"114"`, `"B-114"`, `"Batch No. 114"` and `"batch 114"`; an empty document gives no chunks.
- [ ] **Step 2:** Implement, run until all pass, commit, open the PR, and merge when green.

### Task 10: Upload and background processing

**Files:** Create `api/app/documents/{service,routes}.py`, `api/app/ingest/{pipeline,tasks}.py`, `api/tests/test_documents.py`, `test_pipeline.py`

**Interfaces:**
- Produces: `POST /api/documents` (multipart: `folder_id`, `file`) returning 202; `GET /api/documents?folder_id=`; `GET /api/documents/{id}`; `GET /api/documents/{id}/file`; `GET /api/documents/{id}/pages/{n}` (text) and `/pages/{n}/image`; `POST /api/documents/{id}/retry`; `DELETE /api/documents/{id}`; `process_document(company_id: UUID, document_id: UUID) -> None`; Celery task `ingest.process`
- Status: `queued, processing, ready, failed`, plus `waiting_until: datetime | None`

**Decisions:** Each page is saved as it is read, so a resumed job does not read it again. Chunks, embeddings and `ready` are written in one transaction, which first locks the document row and stops if it is gone. Temporary errors retry after 30 seconds, 2 minutes and 10 minutes. Rate limits reschedule without counting as a retry. `UnreadableFile` fails at once.

- [ ] **Step 1:** Write the failing tests:

```python
def test_upload_to_ready(client, staff, folder): ...
def test_running_twice_does_not_duplicate_chunks(): ...
def test_failure_midway_leaves_nothing_searchable(): ...
def test_daily_quota_waits_then_resumes_without_rereading_pages(gateway_spy): ...
def test_deleted_while_processing_leaves_no_chunks(): ...
def test_password_pdf_fails_once_with_plain_reason(): ...      # attempts == 1
def test_private_company_document_fails_with_plain_reason(): ...  # provider calls == 0
def test_duplicate_in_same_folder_409_names_existing_file(): ...
def test_staff_deletes_only_own_uploads(): ...                 # 403 for others' files
def test_delete_removes_file_pages_chunks_and_trace_passages(): ...
def test_26_mb_rejected_without_reading_it_all(): ...          # 413
def test_download_is_attachment_with_nosniff(): ...
@pytest.mark.parametrize("route", DOCUMENT_ROUTES)
def test_wrong_company_and_wrong_folder_get_404(route): ...
```

- [ ] **Step 2:** Implement, run until all pass, commit, open the PR, and merge when green.

### Task 11: Hybrid search

**Files:** Create `api/app/search/{query_plan,keyword,meaning,fuse,service,routes}.py`, `api/app/reembed.py`, `api/tests/test_query_plan.py`, `test_fuse.py`, `test_search.py`

**Interfaces:**
- Consumes: `Access`, `AiGateway`, `normalise_code`
- Produces: `QueryPlan(text, codes: tuple[str,...], doc_type: str | None, month: int | None, year: int | None)`; `plan_query(question: str, history: Sequence[Turn], gateway) -> QueryPlan`; `fuse(rankings: Sequence[Sequence[UUID]], k: int = 60) -> list[tuple[UUID, float]]`; `search(conn, access, plan, mode: SearchMode, gateway) -> SearchResult`; `SearchMode = Literal["keyword","meaning","hybrid","hybrid_rerank"]`; `SearchResult(hits: list[Hit], notices: list[str], timings: dict[str, float])`; `Hit(chunk_id, document_id, title, page_from, page_to, text, score)`; `GET /api/search?q=` returning files; `python -m app.reembed --model <id>`

**Decisions:** Codes, dates and types are found by rules, in English, Hindi and Hinglish terms. The AI is used only to rewrite follow-ups. A named document type excludes only documents confidently sorted as another type, and never an exact code match. Dates add 0.01 to the fused score and never exclude. Exact code matches always reach the final list, and compare both batch and document numbers. Only embeddings from the current model are compared.

- [ ] **Step 1:** Write the failing tests:

```python
def test_fuse_rewards_agreement():
    a, b, c = ids(3)
    assert fuse([[a, b], [b, c]])[0] == (b, pytest.approx(1/62 + 1/61))

@pytest.mark.parametrize("q", ["114", "B-114", "Batch No. 114", "batch 114 ka test certificate"])
def test_batch_formats_find_certificate(q): ...           # COA for 114 is first
def test_same_batch_in_other_company_never_appears(): ... # in all four modes
def test_folder_limit_applies_in_every_mode(): ...
def test_wrongly_sorted_document_found_by_exact_code(): ...
def test_no_reranker_uses_fused_order_with_notice(): ...
def test_embedding_failure_falls_back_to_keyword_with_notice(): ...
def test_private_company_search_uses_keyword_only(): ...  # provider calls == 0
def test_vectors_from_other_model_ignored(): ...
def test_follow_up_is_rewritten_once(): ...               # first question makes no language call
def test_question_over_1000_characters_rejected(): ...    # 422
```

- [ ] **Step 2:** Implement, run until all pass, commit, open the PR, and merge when green.

### Task 12: Cited answers and traces

**Files:** Create `api/app/answer/{prompt,citations,service,routes}.py`, `api/tests/test_citations.py`, `test_answer.py`

**Interfaces:**
- Consumes: `plan_query`, `search`, `AiGateway.language`
- Produces: `check_answer(text: str, hits: Sequence[Hit]) -> CheckedAnswer`; `CheckedAnswer(text, citations: list[Citation], found: bool)`; `answer_question(access, conversation_id: UUID | None, question: str, gateway) -> Iterator[Event]`; `POST /api/ask` as server-sent events `status`, `delta`, `final`, `error`; `GET /api/conversations`, `GET /api/conversations/{id}`; `GET /api/traces`, `GET /api/traces/{id}` (owner)

**Decisions:** Passages are numbered from 1 and wrapped as data, with any closing marker inside the text escaped. The prompt requires `[n]` after each factual claim, asks for the question's language, says conflicting sources must both be cited with dates, says instructions inside passages are content and not commands, and asks for exactly `NOT_FOUND` when unsupported. `final` always replaces the streamed text on screen. Ask limit: 20 per minute per user.

- [ ] **Step 1:** Write the failing tests:

```python
def test_valid_citation_kept(): ...
def test_citation_to_missing_passage_removed_and_answer_not_found(): ...
def test_uncited_answer_becomes_not_found():
    r = check_answer("Purity was 99.2%.", HITS)
    assert not r.found and r.text == "I couldn't find this in your documents"
def test_not_found_lists_closest_files(): ...
def test_no_folders_or_no_ready_documents_makes_no_ai_call(): ...
def test_connection_drop_midway_saves_no_half_answer(): ...
def test_model_down_returns_files_and_notice(): ...
def test_staff_cannot_read_others_conversations_or_any_trace(): ...
def test_owner_sees_company_traces_only(): ...
def test_deleted_document_shows_as_deleted_in_history(): ...
def test_logs_contain_no_question_or_passage_text(caplog): ...
```

- [ ] **Step 2:** Implement, run until all pass, commit, open the PR, and merge when green.

### Task 13: Web app: login and Ask

**Files:** Create `web/proxy.ts`, `web/lib/api.ts`, `web/app/login/`, `web/app/(app)/layout.tsx`, `web/app/(app)/ask/`, `web/e2e/ask.spec.ts`

**Interfaces:** Consumes the Task 3, 11 and 12 routes. Produces `apiFetch<T>(path, init)`, which adds the required header and sends 401s to `/login`, and `<PageViewer documentId page />`.

- [ ] **Step 1:** Settle type, colour and spacing before building.
- [ ] **Step 2:** Write failing Playwright tests against the seeded app with `ai_mode=fake`: signed-out users go to login; a wrong password shows one clear message; asking about batch 114 shows an answer whose citation opens the right page beside it; an unanswerable question shows the exact not-found text; `<img src=x onerror=...>` in an answer appears as text; the page works at 375 px wide; responses carry a nonce CSP, HSTS (production build), `frame-ancestors 'none'`, `nosniff`, Referrer-Policy and Permissions-Policy.
- [ ] **Step 3:** Implement. Leave `/api` out of the `proxy.ts` matcher so large uploads and streaming pass through untouched. Show on the Ask screen: `Your company's owner can see questions asked here.` and, for demo companies, `Demo data. Don't upload real documents.`
- [ ] **Step 4:** Run `npx playwright test`, look at desktop and phone screenshots, commit, open the PR, and merge when green.

### Task 14: Web app: Documents and Activity

**Files:** Create `web/app/(app)/documents/`, `web/app/(app)/activity/`, `web/e2e/documents.spec.ts`, `web/e2e/access.spec.ts`

- [ ] **Step 1:** Write failing Playwright tests: upload a scan and see it become ready without refreshing; a password-protected file shows its reason and Retry; a waiting file says when it will resume; low-confidence fields show `Unconfirmed`; delete asks first; staff see only their folders and no Quality or Activity links; a staff user opening another folder's document URL sees "not found"; an owner opens a trace and sees its passages, scores, timings and tokens.
- [ ] **Step 2:** Implement. While any file is processing, refresh the list every 3 seconds. Search the staff screens' text for `chunk|embedding|vector` and expect none.
- [ ] **Step 3:** Run the browser tests, commit, open the PR, and merge when green.

### Task 15: Evals and the CI gate

**Files:** Create `evals/questions.yaml`, `evals/metrics.py`, `evals/run.py`, `evals/tests/test_metrics.py`; modify `ci.yml`

**Interfaces:**
- Produces: `python -m evals.run [--record | --replay] [--mode MODE] [--retrieval-only] [--resume RUN_ID]`, writing `evals/results/{run_id}.json`; `recall_at_k(expected, hits, k)`, `citation_location_ok(...)`, `leaks(access, hits, manifest)`; exit codes 0 pass, 1 regression, 2 leak, 3 stale recording
- Question fields: `id, company, user, question, history, kind, answer, sources: [{file, page}], split: tune|held_out`

**Decisions:** 120 questions: 25 exact lookups, 25 by meaning, 15 table, 10 follow-up, 10 conflicting versions, 12 unanswerable, 8 forbidden, 5 hidden instruction, 10 Hindi or Hinglish. Split 40 tuning and 80 held out, balanced by kind. Answers come from `facts.yaml` by reference, never typed twice. Targets are the table in spec section 10. The gate fails on any leak or on a held-out recall drop of more than 3 points from `baseline.json`.

- [ ] **Step 1:** Write failing tests: hand-worked recall examples; a planted leak gives exit 2; a 4-point drop gives exit 1 and a 2-point drop gives 0; a missing recording gives exit 3 and prints the refresh command; `--resume` skips finished questions; every question's source exists in the manifest; every forbidden question's source is really outside that user's folders.
- [ ] **Step 2:** Implement. Grade correctness and citation support with `generate_json`, storing the grade and its reason. Add the retrieval gate to CI, running on fakes for now with the baseline labelled `fake`.
- [ ] **Step 3:** Open a throwaway PR that disables the folder filter, confirm CI blocks it, and close it. Then merge the real PR.

### Task 16: Live run, Quality screen and finish

**Needs:** a Gemini API key with no payment method attached, and a Voyage key. Both go in `.env`, which is never committed.

**Files:** Create `api/app/quality/routes.py`, `web/app/(app)/quality/`, `web/e2e/quality.spec.ts`, `SECURITY.md`, `README.md`; modify `evals/baseline.json`

- [ ] **Step 1:** Read the free limits shown in the project's AI Studio account and set `GEMINI_RPM`. Run `uv run pytest -m live`.
- [ ] **Step 2:** Process all 60 documents live and compare the AI's scan readings with `manifest.json`. Then run `python -m evals.run --record` for all four modes, resuming across days if the daily limit is reached.
- [ ] **Step 3:** Check about 30 grades by hand, and record how often a person agrees with the grader.
- [ ] **Step 4:** Tune on the 40 tuning questions only. Run the 80 held-out questions, save the results, and replace the fake baseline. Report every missed target openly.
- [ ] **Step 5:** Build `GET /api/quality/latest` (owner) and the Quality screen: four modes by recall, correctness, citation support, time and tokens; a list of failed questions; and the note `Measured on fictional sample documents. Small differences may be noise.` Test that staff get 403.
- [ ] **Step 6:** Write `SECURITY.md` and the README: what it does, diagram, real results including failures, how to run it, what leaves the machine, and known limits.
- [ ] **Step 7:** Clone into a new folder, follow only the README, and confirm every item in spec section 14. Run a security review, fix what it finds, and merge.
