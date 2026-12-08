# Market News Assistant

A Python backend for an engineering assignment: ingest an unreliable fictional news feed, retain current article versions, derive company-specific events and sentiment, and answer conversational questions with source IDs. It runs without model credentials.

The original brief is preserved in [ASSIGNMENT.md](ASSIGNMENT.md). [API_CONTRACT.md](API_CONTRACT.md) is authoritative. [NOTES.md](NOTES.md) explains decisions, costs and limitations.

## Features and architecture

- Cursor pagination, bounded retries, timeouts, validation and atomic SQLite ingestion.
- Version-aware upserts, withdrawals and idempotency.
- Deterministic entity matching, exact sentiment evidence and conservative event reconciliation.
- Persistent session context, ambiguity clarification and confirmed company-scoped deletion.
- Optional read-only Gemini/OpenAI routing; facts always come from stored news.

```mermaid
flowchart LR
    F[Provided feed :9000] --> I[HTTPX ingestion and validation]
    I --> DB[(SQLite)]
    U[Client / Swagger] --> API[FastAPI :8000]
    API --> DB
    DB --> E[Deterministic intelligence]
    E --> R[Event reconciliation]
    R --> C[Grounded chat templates]
    API --> C
    C -. uncertain read-only query, opt-in .-> L[Gemini / OpenAI adapter]
    L -. validated intent and tickers only .-> C
```

Stack: Python 3.12, FastAPI, Uvicorn, HTTPX, Pydantic, built-in sqlite3 and Pytest. No frontend, vector database or agent framework.

## One-command Docker startup

Requires a running Docker Engine/Desktop and Docker Compose. Stop local feed/backend processes first so ports 8000 and 9000 are free. From the repository root:

```sh
docker compose up --build
```

Separate `backend` and `feed` containers use one Python 3.12 image. Ports bind to host loopback only. SQLite persists in the `news-data` named volume at `/data/news.sqlite3`; `docker compose down` retains it. The backend runs as a non-root user with one worker. Health checks use OpenAPI and the authenticated feed registry. Ingestion is explicit, not automatic.

- Swagger: http://localhost:8000/docs
- OpenAPI: http://localhost:8000/openapi.json
- Host-visible feed: http://localhost:9000, header `X-Api-Key: demo-key`.
- **Feed URL submitted to a containerized backend: `http://feed:9000`.** Its `localhost` is not the feed container.

```sh
docker compose config --quiet
docker compose ps
curl -X POST http://localhost:8000/ingest -H 'Content-Type: application/json' -d '{"feed_url":"http://feed:9000"}'
curl http://localhost:8000/companies/KOVM/timeline
docker compose down
```

PowerShell ingestion equivalent:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8000/ingest -ContentType 'application/json' -Body '{"feed_url":"http://feed:9000"}'
```

`docker compose config --quiet` passed in Session 08, when the authoring environment's Docker daemon was unavailable. **Developer-performed manual validation, reported 8 December 2026**, subsequently confirmed:

- Compose image build and Python 3.12-slim dependency installation succeeded.
- After stopping the previous local Python backend to free port 8000, both containers were running and healthy.
- Ingestion using `http://feed:9000` stored 22 articles and rejected `n011`, `n017`, `n023`.
- Kovrin timeline showed the corrected 21,000-unit recall and new order; contextual sentiment and comparison with Nimbus succeeded; investment advice returned `refuse`.
- Backend restart succeeded, and timeline retrieval worked without reingestion, demonstrating persisted article data.

These are developer-reported manual Docker results, separate from the historical automated evaluation. No container pytest run, Docker sample-checker run, deletion test, model-provider test, or container latency measurement is claimed.

## Alternative: local Python

Use separate terminals from the repository root. Ports 8000 and 9000 must be free.

### Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# Terminal 1
.\.venv\Scripts\python.exe feed/server.py
# Terminal 2, same directory
$env:LLM_ENABLED='false'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
# Terminal 3
Invoke-RestMethod -Method Post -Uri http://localhost:8000/ingest -ContentType 'application/json' -Body '{"feed_url":"http://localhost:9000"}'
```

### Linux

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
# Terminal 1
.venv/bin/python feed/server.py
# Terminal 2, same directory
LLM_ENABLED=false .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
# Terminal 3
curl -X POST http://localhost:8000/ingest -H 'Content-Type: application/json' -d '{"feed_url":"http://localhost:9000"}'
```

Local SQLite defaults to `news.sqlite3`. Set `DATABASE_PATH` before startup for another file; its parent must exist. Local Python does not automatically read `.env`; Compose does for interpolation. [.env.example](.env.example) lists settings. Never commit populated secrets.

## API and representative responses

Complete shapes/enums: [API contract](API_CONTRACT.md). Examples below were actually observed with the supplied dataset; sample IDs/names are not implementation constants.

| Method | Path | Purpose |
|---|---|---|
| POST | `/reset` | Clear all stored rows, sessions and company exclusions |
| POST | `/ingest` | Finish ingestion; permanent feed failure returns 502 |
| GET | `/companies/{ticker}/timeline` | Reconciled current events |
| GET | `/companies/{ticker}/sentiment` | Article sentiment and exact cleaned-body quotes |
| POST | `/chat` | Conversational routing and grounded replies |

Ingestion returns:

```json
{"stored":22,"rejected":["n011","n017","n023"]}
```

```sh
curl http://localhost:8000/companies/KOVM/timeline
curl http://localhost:8000/companies/KOVM/sentiment
curl -X POST http://localhost:8000/chat -H 'Content-Type: application/json' -d '{"session_id":"demo","message":"What happened to Kovrin?"}'
```

Observed timeline:

```json
{"ticker":"KOVM","events":[{"event_type":"recall","status":"confirmed","value":21000.0,"date":"2026-11-03","article_ids":["n003","n005","n008"]},{"event_type":"order_win","status":"confirmed","value":null,"date":"2026-11-14","article_ids":["n021"]}]}
```

Observed chat:

```json
{"intent":"timeline","tickers":["KOVM"],"reply":"Kovrin Motors: Recent developments.\n- 3 Nov 2026: Recall affecting 21,000 units (corrected figure).\n- 14 Nov 2026: New order.","article_ids":["n003","n005","n008","n021"],"needs_confirmation":false}
```

Sentiment returns `{"ticker":"KOVM","articles":[...]}`. One observed item:

```json
{"article_id":"n008","sentiment":"negative","quote":"Correction: the Kovrin Motors scooter recall covers 21,000 units, not 12,000 as reported earlier."}
```

Reuse `session_id` for “Is the news good or bad?” or “Is it positive or negative?”. Context and pending clarification persist in SQLite. An ambiguous alias such as “Zentara” asks which full company name is intended.

“Delete the Kovrin articles” returns `intent: delete` and `needs_confirmation: true`. Standalone “yes” in that session executes the exclusion; “no” returns `cancelled`. Intervening messages invalidate confirmation. Other sessions cannot confirm it. Shared articles remain for other companies; exclusions survive reingestion until reset. Physical shared-article ownership and restoration are unspecified by the contract.

**Destructive example; use a disposable database:**

```sh
curl -X POST http://localhost:8000/reset
```

Response: `{"status":"ok"}`. Unknown ticker GET returns 404; known companies with no news return empty collections.

## Deterministic and optional model modes

Default: `LLM_ENABLED=false`. Article processing, reconciliation, storage, factual retrieval, confirmation and deletion do not use a model.

Optional variables: `LLM_ENABLED=true`, `LLM_PROVIDER=auto|gemini|openai`, `LLM_MODEL`, and `GEMINI_API_KEY` or `OPENAI_API_KEY`. Credentials alone do not enable requests. Auto prefers Gemini if its key exists; defaults are `gemini-2.5-flash` / `gpt-4.1-mini`. Availability and authenticated compatibility are **not live validated**.

Only eligible uncertain read-only questions with an explicit or remembered company reach the adapter. It accepts only validated `timeline`, `sentiment` or `compare` routes and allow-listed tickers, receives no article bodies and generates no factual answers. Five-second timeout, one request, no retries; failures preserve deterministic fallback. Known ambiguity, safety refusals and pending destructive state cannot be overridden. Enabling calls may incur charges. Both adapters have mock tests only; no authenticated model requests were made. Exact gate: [NOTES.md](NOTES.md).

## Evaluation and tests

Use the virtual environment's Python (Windows `.\.venv\Scripts\python.exe`, Linux `.venv/bin/python`). With the environment activated and `LLM_ENABLED=false`:

```sh
python -m pytest -q
python evaluation/run_eval.py
```

Optional live tests require the feed on localhost:9000:

```powershell
$env:RUN_FEED_INTEGRATION='1'
python -m pytest -q
```

```sh
RUN_FEED_INTEGRATION=1 python -m pytest -q
```

Formal evaluation forces keyless mode and temporary SQLite databases. **Exit 1 is expected because two semantic failures are retained**, not a runner crash. Fresh outputs go to ignored `evaluation/latest/`; tracked [results.json](evaluation/results.json) and [RESULTS.md](evaluation/RESULTS.md), including verification metadata, remain unchanged. `--output-dir PATH` chooses another destination. `--update-baseline` explicitly replaces the baseline and clears old verification; revalidation is required.

With **local Python** feed/backend running against a disposable database:

```sh
python samples/check.py
```

The unchanged checker resets the backend and hard-codes `feed_url=http://localhost:9000`. It assumes the local two-process layout. For separate containers, use the Docker smoke requests above; do not point the checker at valuable data.

Recorded Session 07 baseline:

| Check | Actual result |
|---|---|
| Default pytest | 223 passed, 1 skipped |
| Live-enabled pytest | 224 passed |
| Sample checker | Exit 0 |
| Formal chat / article cases | 35/36 and 19/20 |
| Evidence quotes | 57/57 valid |
| Keyless latency | Median 40.62 ms; P95 69.07 ms; max 77.27 ms |
| Model calls / API cost | 0 / USD 0 |

Session 08 revalidation: 223 tests passed and one optional integration was skipped (17.12 s); the sample checker exited 0; formal evaluation retained the same two failures. Compose configuration validation passed, but the Docker daemon was unavailable, so no container build/startup was validated. Baseline measurements and verification metadata were preserved.

Session 09 final audit (8 December 2026): a clean local clone of commit `bf760c014712022e9fd295428ce1e416b69676ee` installed all pinned dependencies into a fresh virtual environment; `pip check` passed. With LLM disabled and a fresh explicit pytest temp directory, **223 tests passed and one optional live integration was skipped** (26.19 s). The initial attempt had Windows temp-directory ACL errors, not application assertion failures. Formal evaluation again retained the same two semantic failures without changing baseline records. Keyless Uvicorn HTTP startup, Swagger, all five schema routes, disposable reset and chat were verified on an ephemeral loopback port. Compose configuration passed. Docker runtime evidence is the separate developer-performed manual validation described above; no additional container tests are implied. Local main and the worktree were synchronized; no remote is configured, so remote synchronization was not verified. Documentation updates from this audit are intentionally uncommitted.

Latency: 60 sequential in-process TestClient requests after six warmups, six companies and 22 stored articles. It includes routing/SQLite/reconciliation/serialization, excludes network/startup/ingestion; Python 3.12.6 on Windows, background load uncontrolled. Not a load test, container benchmark or large-corpus measurement. Raw timings and environment are recorded. New runs can differ.

## Limitations and security boundary

- Retained **c36**: relative-date filtering (“yesterday”) is unsupported. **a18**: decreasing losses gets positive sentiment but `other`, not `results`, extraction.
- Finite language/negation/alias/Hinglish coverage, conservative lexical reconciliation and limited complex-table interpretation. Paraphrases can remain separate; similar recurring events can merge.
- Counts unchanged; money scaled to crore without FX conversion; percentage-only absolute values null. Dates are earliest explicit event dates, else earliest supporting report dates. Ordering is deterministic date/type/status/value/IDs. Chat shows at most five events per company and labels truncation.
- Whole-corpus analysis, buffering, quadratic worst-case reconciliation and single-process locking limit scale. Use one Uvicorn worker.
- **Local demo only:** arbitrary feed URLs enable SSRF and forward the feed key; reset has no authentication; caller-chosen session IDs are not authorization; corpus/response/session quotas are incomplete. Do not expose publicly or use privileged feed credentials. Loopback Docker bindings are not authentication.

See the [focused audit](evaluation/RESULTS.md) and [engineering notes](NOTES.md). No production-readiness claim or public deployment is included.
