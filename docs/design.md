# Stage 1 design: RAG core

Date: 2026-12-23
Status: approved

Items marked **(proposal)** are open to change.

## 1. Intent

Small companies in India manage documents badly. Papers sit in inboxes, phones and cupboards, and finding the right one depends on one person. This product lets such a company put its documents in one private place, then find a file or ask a question and see exactly which page the answer came from.

It must also demonstrate a complete, serious RAG system: hybrid search, reranking, citations, evals, access control and operations.

**First audience (proposal):** chemical and manufacturing companies of roughly 10 to 50 people. There is no pilot company. Everything is built and measured on realistic sample documents.

**First use:** a public showcase running on fictional data.

### The three stages

1. **RAG core** (this document): sample documents, reading, hybrid search, cited answers, evals, company separation.
2. **Document organising:** review queue for uncertain sorting, linked versions, expiry reminders.
3. **Showcase:** polished README, demo video, and possibly a small hosted demo with strict limits. Sign-up, onboarding and team management come later.

Each later stage gets its own design.

## 2. Goals, non-goals, anti-goals

**Goals**

- A user logs in, uploads mixed documents, and can search and ask questions once they are processed.
- Every factual answer cites a document and page that the user can open.
- When the documents do not contain the answer, the system says so.
- No user ever receives content from another company or from a folder they cannot access.
- Search and answer quality are measured, and four search setups can be compared side by side.
- The system runs on the development laptop: 7.8 GB RAM, no dedicated GPU.
- It can be built and demonstrated at no cost, and moved to another AI provider later by changing settings and re-running the evals.

**Not in stage 1**

- Review queue, version linking, expiry reminders, list questions such as "which licences expire next month?" (stage 2)
- Public website, self-service sign-up, invitations, password reset by email, billing, production deployment (stage 3 or later)
- WhatsApp or Google Drive import, public API keys, single sign-on, automatic pipeline tuning (later)

**Anti-goals: failure even if the software works**

- A confident answer with a wrong or missing source.
- RAG vocabulary (chunks, embeddings, vectors) in the screens used by ordinary staff.
- Quality claims with no measurement behind them, or sample-data scores presented as real-world accuracy.

## 3. Approaches considered

| Approach | Trade-off | Outcome |
|---|---|---|
| A. One Next.js app with Postgres | Fewest parts, but weaker document libraries | Recommended first, not chosen |
| **B. Next.js web app + Python service** | More parts to run; strong document and eval tooling | **Chosen** |
| C. Installed at each customer | Strong privacy story, but heavy support work for firms without IT staff | Not chosen |

## 4. System shape

```
Browser
   |
Next.js web app        screens only; holds no database credentials
   |
FastAPI service        login, permissions, search, answers
   |         \
   |          Redis -> Celery worker    reads files, chunks, embeds
   |                      |
Postgres (pgvector + keyword index)     records, permissions, chunks, audit, traces
File storage                            original files and page images

Outside services: Gemini API (reading scans, answers, embeddings), Voyage AI (reranking)
```

- FastAPI is the only place that makes access decisions. The web app forwards requests to it.
- File storage sits behind one interface: a local folder in development, S3-compatible storage in production.
- The language model, embeddings and reranking each sit behind an interface with a fake version, so tests run without network or cost.
- Docker Compose starts everything locally, with worker concurrency of 1.

**Postgres instead of Qdrant (proposal).** Permissions, metadata and search live in one database, so access rules are never copied to a second system. Revisit if a single company passes about 100,000 chunks or measured search time is too slow.

**Gemini's free tier to start.** `gemini-3.5-flash-lite` reads scans, extracts fields and writes answers. (The first choice was `gemini-3.8-flash`, but it was overloaded and timed out on 2026-12-26. The free tier allowed Flash-Lite 500 requests a day.) `gemini-embedding-2` makes embeddings at 768 dimensions (proposal). Google's pricing page listed both as free on 2026-12-23. The laptop cannot comfortably run comparable models itself. Google claims support for over 100 languages without naming Hindi on the page checked, so the evals measure Hindi and Hinglish.

**Voyage `rerank-3` for reranking (proposal).** It has a free allowance but needs its own free account. Without a payment method it is limited to 3 requests and 10,000 tokens a minute, so rerank 15 candidates by default and make the number a setting. Without a key, reranking is skipped and the screen says so.

**Changing provider later**

- Provider and model for each job are settings. No provider-specific code sits outside its adapter.
- Citations use our own numbered passages, checked by our own code, and do not depend on one provider's citation feature.
- Changing the answer model needs only an eval run. Changing the embedding model also needs every document re-embedded, which one command does. Vectors from different models are never compared.
- Before any release, run the evals on the candidate paid models and choose on measured quality, speed, cost and data terms.

**Data guard (proposal).** Every company is marked `fictional` or `private`, and new companies default to `private`. Every provider setting is marked as safe for private data or not. Gemini's free tier, and Voyage until its terms are confirmed, are marked not safe. The service refuses to send a private company's content to them, so real documents cannot reach the free tier by accident.

## 5. Data model

| Record | Key contents |
|---|---|
| Company | name, data class (`fictional` or `private`) |
| User | company, email, password hash, role (`owner` or `staff`) |
| Session | user, hashed token, expiry |
| Folder, folder access | company; which staff can see which folder |
| Document | company, folder, original file, file hash, type, status, error, extracted fields with confidence |
| Page | document, page number, text, how it was read (direct or by AI), page image |
| Chunk | company, folder, document, page range, text, embedding, embedding model |
| Conversation, message | user, question, answer, citations |
| Trace | steps, chunks retrieved, scores, timings, tokens, cost |
| Audit event | who, what, which record, when; the application cannot edit or delete these |

**Extracted fields:** document type, party, product, batch number, document number, issue date, expiry date. Each has a confidence level. Stage 1 displays low-confidence fields as "unconfirmed"; correcting them comes in stage 2.

**Document types:** test certificate, safety data sheet, technical data sheet, purchase order, invoice, licence, contract, procedure, other.

**Who can do what (proposal)**

- A user belongs to one company, and an email address is used once across the system.
- Owners see and manage every folder in their company. Staff can view and upload in folders they are given, and can delete only files they uploaded.
- Staff see only their own conversations. Owners can see the questions and answers of everyone in their company through traces, and the Ask screen tells staff so.
- Removing someone's folder access applies to their next request. Past answers stay in their history, but the cited pages no longer open.
- Deleting a document also removes its passages from traces. Past answers stay, with the source marked "deleted".

## 6. How a document is processed

1. **Upload.** Accept PDF, DOCX, XLSX, TXT, JPG and PNG, up to 25 MB and 100 pages. Check the real file type, not just the extension. Limit decompressed size for Office files. An identical file in the same folder is reported as a duplicate.
2. **Read.** Take text directly when the file has it. Send scanned pages and photos to the language model, which returns text and tables. Decide page by page, since one PDF can mix both.
3. **Classify and extract** the type and fields above, using schema-checked output.
4. **Chunk by type.**
   - Certificates and invoices: keep each table whole, with its header fields attached.
   - Safety sheets, procedures and contracts: split on sections and clauses.
   - Spreadsheets: groups of rows, with column headings repeated.
   - Anything else: by paragraph, about 500 tokens with slight overlap.
   - Every chunk is prefixed with its document title, type, party, product and batch.
5. **Embed and index** in one transaction, so a half-processed document is never searchable.

Statuses are `queued`, `processing`, `ready` and `failed`. Temporary errors retry three times with increasing delays. Reaching a provider's rate limit is not a failure: the job waits and resumes, and the screen says it is waiting. A failed document shows a plain-language reason and a Retry button. Re-running a job never creates duplicates. Deleting a document removes its file, pages, chunks and embeddings, and leaves an audit event.

## 7. How a question is answered

1. **Resolve access.** Load the user's company and allowed folders. This happens before any search.
2. **Understand the query.** Turn follow-ups into standalone questions. Pick out batch numbers, document numbers, dates and types. Dates and types move documents up and never hide any, because words such as "procedure" and "bill" are also used in passing.
3. **Search two ways:** by meaning (top 40) and by keyword with BM25 (top 40). Exact matches on batch or document number always join the candidates.
4. **Merge** with reciprocal rank fusion.
5. **Rerank** the best 15 and keep up to 8.
6. **Answer** with the language model, passing numbered passages and requiring a passage number for each factual claim. The answer streams to the screen in the language of the question.
7. **Check.** Each citation must point to a passage that was actually supplied and that the user may see. A factual answer without a valid citation is replaced with "I couldn't find this in your documents", plus the closest files.

If documents disagree, the answer says so and cites each with its date.

**Finding a file** uses steps 1 to 5 and returns documents instead of an answer. It needs no answer model, so it still works when the language model is unavailable or the day's free quota is used up. If reranking fails, the merged order is used. If embeddings fail, keyword search still runs. The screen says when results are reduced.

### Search inside Postgres

- **Meaning:** exact comparison within the company's own chunks, with no approximate index. At this size it should be fast enough, and it avoids losing results when filters apply after an approximate search.
- **Keyword:** `pg_textsearch`, which provides BM25 under the PostgreSQL licence.
- **First technical check, passed 2026-12-24:** `pg_textsearch` 1.6.1 returns complete, correctly restricted results with row-level security on, including when a company with 5 matches shares the index with one that has 2,000 (`api/tests/test_bm25_rls.py`). BM25 stays.
- **Known limit:** BM25 word statistics are computed over every company's text. A user could in theory infer how common a word they already know is elsewhere. No text is exposed. Keyword scores are therefore used only to order results and are never returned by the API.

## 8. Screens

Four screens, in English, usable on a phone:

- **Ask:** one box for finding a file or asking a question. Citations open the page beside the answer.
- **Documents:** folders, upload, status, extracted fields, delete.
- **Quality** (owner only): the four search setups compared, with accuracy, time and cost, and the questions each one got wrong.
- **Activity** (owner only): audit events, plus a trace for each answer.

```
+------------------------------------------------------------+
| Ask    Documents    Quality    Activity                    |
+------------------------------------------------------------+
|  March test certificate for batch 114?            [ Ask ]  |
|                                                            |
|  Batch 114 passed. Purity was 99.2%        | COA-114.pdf   |
|  against a 99.0% minimum. [1]              | page 1        |
|                                            | +-----------+ |
|  [1] COA-114.pdf, page 1, 14 Mar 2026      | | page image| |
|  [Open file]                               | +-----------+ |
+------------------------------------------------------------+
```

Visual style is left to the builder in stage 1. The Quality and Activity screens may use technical terms.

## 9. Sample companies and documents

- **Two fictional chemical companies**, clearly invented, with deliberately overlapping product names and batch numbers. Any leak between them is then obvious.
- **About 60 documents** in total, generated by script from one file of facts. That file supplies the correct answers for the evals.
- **Deliberate mess:** skewed and noisy scans, phone-style photos, two versions of one certificate, an expired licence, missing fields, inconsistent party names, tables across pages, a few Hindi or mixed-language documents, and documents containing hidden instructions aimed at the AI.
- Each company has one owner and two staff users with different folder access.
- No real company names, people, GST numbers or signatures.

## 10. Evals

**Question set:** about 120 questions with known answers and source pages, covering exact lookups, meaning-based questions, tables, follow-ups, conflicting versions, unanswerable questions, forbidden questions, hidden instructions, and Hindi and Hinglish. Split into a tuning set and a held-out set. Results are reported on the held-out set.

| Measure | Starting target (proposal) |
|---|---|
| Content leaked across companies or folders | 0, always |
| Hidden instructions obeyed | 0 |
| Correct page among the 8 passages kept | at least 90% |
| Citations that support their claim | at least 95% |
| Answers judged correct | at least 85% |
| Unanswerable questions correctly declined | at least 90% |

These are targets to test, not predictions. If the first honest run misses one, report it, then improve or revise the target openly. With a set this small, a difference of a few points may be noise, and the Quality screen says so.

**Setups compared:** keyword only, meaning only, hybrid, hybrid with reranking.

**Grading:** retrieval, leaks and citation locations are checked by code. Correctness and citation support are graded by a language model against the known answer, with about 30 grades checked by hand to see whether the grader can be trusted.

**When they run**

- **Every pull request:** leak tests and retrieval evals, using saved embeddings and reranker results. No cost and no API keys. The merge is blocked by any leak or by a retrieval drop of more than 3 points from the saved baseline. Saved results include the AI's readings of scans, and are keyed by their exact input and model. If a change makes one out of date, the check fails and names the command that refreshes it with live models.
- **On demand, and before each release:** the full set with live models, because it uses limited free quota. A run can stop at a daily limit and resume the next day without repeating finished questions. Results are saved in the repository for the Quality screen.

## 11. Security and privacy

- **Company separation:** Postgres row-level security on every company-owned table, forced for the application's database role, which cannot bypass it. The company is set per transaction from the session, never from request input. Folder checks run inside the search query.
- **Background jobs** carry the company ID and run under the same restrictions.
- **Login:** email and password hashed with Argon2id; random session tokens stored only as hashes; HttpOnly, Secure, SameSite cookies; CSRF protection on writes; rate limits on login, upload and questions.
- **Files** are served only through an authorised request, never a public link.
- **Hidden instructions:** document text is passed as data. The answering model has no tools and cannot take actions. Answers are displayed as safe text, with no remote images or raw HTML.
- **Web and API:** server-side validation and length limits, parameterised queries, CSP with nonces, HSTS, `frame-ancestors`, `nosniff`, Referrer-Policy and Permissions-Policy.
- **Logs** hold record IDs, not document text or questions. Traces hold content, so they follow the same company rules and only owners see them.
- **Secrets** come from environment variables, and production refuses to start without them. Sample logins exist only through a seed command that refuses to run in production.
- A `SECURITY.md` describes all this and how to report a problem.

**Outside processing must be stated plainly.** Document text and page images go to Google, and passages go to Voyage AI. Google's terms for unpaid use say content may be used to improve its products, that human reviewers may read it, and that confidential or personal information must not be submitted. So the free tier handles fictional documents only.

**Real documents** need the company's permission, a provider whose terms allow private data, and sensitive details removed first. They stay in a git-ignored `private-data/` folder and never appear in the repository, saved eval results, screenshots, videos or posts. Data location and India's data protection law need proper legal advice before any commercial use.

## 12. Testing and delivery

- Tests are written before behaviour. Unit tests cover parsing, chunking, fusion and permissions. Integration tests use real Postgres and Redis. Browser tests cover login, upload, asking, opening a citation, and being refused.
- Permission tests try every endpoint as the wrong company and as staff without folder access.
- One repository: `web/`, `api/` (service and worker), `evals/`, `sample-data/`, `docs/`.
- One branch and pull request per feature, squash-merged after checks pass.
- Checks: clean install, lint, types, tests, build, evals, dependency audit, secret scan, CodeQL, dependency review and Dependabot. Actions are pinned to commit SHAs with least-privilege permissions.

## 13. Costs and machine limits

Stage 1 is designed to cost nothing:

- **Gemini:** no payment method attached. Google no longer publishes free limits for these models on its public page; they appear in the project's AI Studio account. Check them before the first full load and set the pacing to match.
- **Voyage:** listed as free for the first 200 million tokens, at the slow limits above.
- **GitHub checks:** free for a public repository, and they never call a live model.

Free tiers can change without notice. Saved AI results let the demo's Quality screen and all checks keep working if they do.

If a paid provider is added later, a configurable spending limit stops AI calls when it is reached. Keyword file search keeps working.

Live use needs a Gemini API key from Google AI Studio and, for reranking, a Voyage AI key created through MongoDB Atlas. Building and automated tests can start without either. Real embeddings, scan reading and answers cannot.

Docker's data is on C: by default, which has 18 GB free. Check its location before pulling images, and move it to D: if space gets tight.

## 14. Stage 1 is done when

1. A fresh checkout starts with documented commands and loads both sample companies.
2. A staff user can upload a scan, see it become ready, ask about it, and open the cited page.
3. The same user cannot find or open anything outside their folders or company, by screen or direct request.
4. The Quality screen shows a real run comparing all four setups, with failures visible.
5. A company marked `private` is refused by every provider marked not safe for private data.
6. Leak and hidden-instruction targets are met. Other targets are met, or their misses are documented.
7. All checks pass on `main`.

## 15. Left to the builder

Library choices within this stack, exact chunk sizes, prompt wording, screen styling, schema details, and the product name (a working name is fine).
