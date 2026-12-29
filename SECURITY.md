# Security

## Reporting a problem

Please report privately through **Security → Report a vulnerability** on this repository. Don't open a public issue. This is a portfolio project kept by one person, so there is no promised reply time.

## What the app does to protect documents

| Risk | Protection | Where |
|---|---|---|
| One company sees another's data | Postgres row-level security, forced on every company table. The app's database login cannot bypass it. The company comes from the session, never from the request. | `api/migrations/`, `api/app/db.py` |
| Staff see folders they shouldn't | The search query itself is limited to the person's folders. A document out of reach gives the same "not found" as one that doesn't exist. | `api/app/access.py`, `api/app/search/service.py` |
| Real documents reach an AI provider not cleared for them | Every company is marked `fictional` or `private`, and `private` is the default. Each call checks this, and refuses. | `api/app/providers/gateway.py` |
| Instructions hidden in a document | Document text is passed as data. The answering model has no tools and can take no action. Answers are shown as plain text. | `api/app/answer/` |
| Made-up sources | A source number that doesn't match a passage given to the model is removed, and an answer with no real source is not shown as an answer. | `api/app/answer/citations.py` |
| Stolen passwords or sessions | Argon2id password hashes. Random session tokens, stored only as hashes, in `HttpOnly`, `SameSite` cookies (`Secure` in production). Sign-in attempts are limited for each email and each address. | `api/app/auth/` |
| Requests forged by other websites | Writes need a known origin and a header that other sites can't add. | `api/app/http.py` |
| Script injection | A content policy with a fresh nonce for each page. No raw HTML is ever shown. | `web/proxy.ts` |
| Harmful or huge files | Type is checked by content, not by name. Limits: 25 MB and 100 pages. | `api/app/ingest/` |
| Secrets in the repository | Every commit is scanned. Production refuses to start with a missing, short or example session secret, with the example database password, without a Gemini key, or with stand-in AI. | `.github/workflows/ci.yml`, `api/app/settings.py` |

Every pull request runs a check that asks 120 questions as different people. It fails if anyone is given even one passage from a file they may not see.

## What leaves the machine

With `AI_MODE=fake`, the default, nothing does. With `AI_MODE=live`:

- **Google Gemini** gets page images of scans, document text and questions.
- **Voyage AI** gets questions and passages, if a key is set.

Google's terms for free use say that content may be used to improve its products and may be read by people. **Use only fictional documents with the free tier.** The app enforces this for companies marked `private`.

## Known limits

- Sign-in limits use the address the web app sees. Behind a proxy that replaces `X-Forwarded-For`, start the web app with `TRUST_PROXY_HEADERS=true`, or everyone shares one limit. Don't expose the API's own port, because it believes the web app's word.
- Five wrong passwords for an email block that email for up to 15 minutes, so someone else can cause a short lockout.
- There is no password reset, two-step login or account screen yet. Accounts are created by script.
- Past answers stay in the history of the person who asked. After they lose access to a folder, or a document is deleted, they can still read the old answer, but the source no longer opens.
- Files and the database are not encrypted by the app. Use an encrypted disk.
- Uploaded files are not scanned for viruses.
- Keyword scores depend slightly on how common a word is across all companies. The scores are never shown outside the service, except in an owner's own answer records, as a combined rank.
- The sample logins have a public password. The command that creates them refuses to run in production.
- The app has had no outside security review.
