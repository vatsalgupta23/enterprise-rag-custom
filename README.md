# Document assistant for small companies

Ask a question about your company's documents and get a short answer with the exact page it came from. Built for small manufacturing and chemical companies in India, whose test certificates, invoices, licences and contracts sit in folders, scans and phone photos.

**Every company and document here is fictional.** This is a portfolio project, not a finished product.

## What it does

- **Answers with sources.** Each claim carries a coloured flag. Press it and the page opens beside the answer.
- **Says when it doesn't know.** If the documents don't hold the answer, it says so and offers the closest files.
- **Finds files** by batch, invoice or certificate number, or by meaning. Questions can be in English, Hindi or a mix.
- **Reads** PDF, Word, Excel, text, scans and phone photos.
- **Keeps people to their folders.** Each company is separate, and each member of staff sees only the folders they are given.
- **Shows its work.** The owner can see how every answer was made: passages, scores, time and tokens.

## How it works

```mermaid
flowchart LR
  B[Browser] --> W[Next.js screens]
  W --> A[FastAPI<br>login, access, search, answers]
  A --> P[(Postgres<br>row-level security,<br>pgvector, BM25)]
  A --> R[(Redis)] --> C[Worker<br>reads and splits files]
  C --> P
  A -.-> G[Gemini]
  C -.-> G
  A -.-> V[Voyage reranker]
```

A question goes through these steps:

1. Rules pick out batch and document numbers, document types and dates. A follow-up such as "and its moisture?" is first rewritten to stand alone.
2. Two searches run over only the folders this person may see: one by exact words (BM25), one by meaning (vectors). Their rankings are merged.
3. A reranker reads the best 15 passages and orders them. Documents whose number was typed always come first. The top 8 are kept.
4. The model answers from those passages only. Code then checks each source number, and removes any that are not real.

The full reasoning is in [docs/design.md](docs/design.md).

## Results

<!-- results -->
Measured on 27 December 2026 with `gemini-3.5-flash-lite`, `gemini-embedding-2` and `rerank-3`, over 60 fictional documents from two companies. There are 120 questions. These are the 80 held out for reporting: 67 with an answer, and 13 that must be declined.

| Search setup | Found the source | Correct answer | Every claim supported | Wrongly answered | Leaks | Typical time |
|---|---|---|---|---|---|---|
| Keywords only | 97.0% | 62 of 67 (92.5%) | 98.4% | 0 of 13 | 0 | 0.6 s |
| Meaning only | 100% | 66 of 67 (98.5%) | 100% | 0 of 13 | 0 | 1.8 s |
| Both combined | 100% | 66 of 67 (98.5%) | 100% | 0 of 13 | 0 | 1.4 s |
| Both, then reranked (what the app uses) | 100% | 64 of 67 (95.5%) | 98.5% | 0 of 13 | 0 | 1.7 s |

**How to read this.** One question is 1.5 points, so the last three rows are too close to call. Searching by meaning clearly helps with Hindi and reworded questions. On a set this small and tidy, combining and reranking show no gain over meaning alone. Real documents are messier, so expect lower numbers. Time is the median, without waiting for free-tier limits.

**What went wrong in the app's own setup:**

- One answer copied an agreement number wrongly, as `ZDC/AGR/2025/1` instead of `ZDC/AGR/2025/11`. The company it named was right.
- One answer named the right drum but left out the test result.
- One question asked for an order's total. The answer gave the totals before and after tax, and was marked wrong for not choosing.
- Three correct answers about replaced certificates cited only the newer certificate, not both.
- A Hindi question typed in English letters was once declined although the right page had been found. This was a tuning question, so it is not in the table.

In the other setups, one English question was answered in Hindi. The grader does not check language, so it passed.

**Who graded it.** The same Gemini model that writes the answers also grades them. Every held-out answer was then read again against the known answer by the AI assistant that helped build this project, which disagreed only with grades that were too strict. No person has checked the grades independently.

Nothing was tuned to reach these numbers. The AI results are saved in `evals/recordings/`, so every pull request replays the whole run without keys and fails if anyone is shown a file they may not see, or if search gets worse.
<!-- /results -->

## Run it

You need Docker with about 4 GB of memory free. No keys are needed: by default, simple stand-ins take the place of the AI models. Search and access work fully, but answers are only a matching line from a document, and scans are not really read.

```bash
git clone https://github.com/vatsalgupta23/enterprise-rag-custom.git
cd enterprise-rag-custom
cp .env.example .env
docker compose up -d --build --wait db redis api worker web
docker compose run --rm seed
```

Open http://localhost:3000 and sign in. The password for each sample login is `sample-password-only`.

| Login | Sees |
|---|---|
| `owner@zintara.example` | everything in Zintara, plus Quality and Activity |
| `quality@zintara.example` | the Quality folder |
| `accounts@zintara.example` | the Accounts and Compliance folders |
| `owner@quorvex.example` | everything in the other company |

`docker compose down` stops it. Adding `-v` also deletes its data.

### With real AI models

1. Get a Gemini key from [Google AI Studio](https://aistudio.google.com) and a Voyage key from [Voyage AI](https://www.voyageai.com). Leave payment off and both stay within their free limits.
2. In `.env`, set `AI_MODE=live` and both keys. Without a Voyage key the app still works, but results are less well ordered.
3. If you already loaded the samples with stand-ins, start fresh with `docker compose down -v`, then run the last two commands above again.

Document text then goes to Google and Voyage. Use fictional documents only. [SECURITY.md](SECURITY.md) says exactly what is sent.

## Tests

```bash
docker compose up -d --wait db redis
cd api && uv sync && uv run pytest               # service and evals
cd .. && uv run --project api python -m evals.run --replay   # leaks, recall and saved answers
cd web && npm ci && npx playwright install chromium && npx playwright test          # screens; needs the whole app running
```

`python -m evals.run --record` runs the full set with live models. It pauses at a daily limit and prints the command to carry on.

Changing a prompt, a model or how documents are split makes the saved results out of date, and the replay says so. Record again with your own keys.

## Known limits

- Accounts are made by script. There is no screen for adding people or resetting a password.
- The document list shows 50 files at a time but loads them all, so it suits hundreds of files, not tens of thousands.
- Each document is read whole by one worker, so large batches take a while on the free tier.
- Text in Word headers, text boxes and pictures inside Word files is not read.
- Security limits are listed in [SECURITY.md](SECURITY.md).

## Folders

`api/` service and worker, `web/` screens, `evals/` questions and measuring, `sample-data/` the fictional documents and the script that makes them, `docs/` design and plan.
