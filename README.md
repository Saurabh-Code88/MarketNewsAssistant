# Market News Assistant

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)

A backend service that ingests financial news from a supplied fictional feed and answers company-specific questions with supporting article IDs. It handles duplicate stories, corrections, withdrawn articles and contextual follow-up questions.

Built with Python 3.12, FastAPI, HTTPX, Pydantic, SQLite and Pytest. No LLM API key is required.

## Features

- Cursor-based ingestion with retries, exponential backoff, rate-limit handling and validation.
- Version-aware storage and idempotent ingestion.
- Company matching, sentiment analysis and event reconciliation with article evidence.
- Persistent chat context, ambiguity clarification and confirmation before logical deletion.
- Optional LLM-assisted intent classification; factual answers remain deterministic.

## Quick start

Requires Docker with Compose and free ports 8000 and 9000.

```bash
git clone https://github.com/Saurabh-Code88/MarketNewsAssistant.git
cd MarketNewsAssistant
docker compose up --build
```

Open [Swagger UI](http://localhost:8000/docs). Ingest the feed using `POST /ingest`:

```json
{"feed_url": "http://feed:9000"}
```

Then call `POST /chat`:

```json
{"session_id": "demo", "message": "What happened to Kovrin?"}
```

Reuse the session ID to ask follow-up questions such as "Is the news good or bad?".

For PowerShell, the equivalent requests are:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8000/ingest -ContentType 'application/json' -Body '{"feed_url":"http://feed:9000"}'

Invoke-RestMethod -Method Post -Uri http://localhost:8000/chat -ContentType 'application/json' -Body '{"session_id":"demo","message":"What happened to Kovrin?"}'
```

SQLite data persists in the `news-data` Docker volume. Stop the services with:

```bash
docker compose down
```

## Architecture

```mermaid
flowchart LR
    F[News feed] --> I[Ingestion and validation]
    I --> DB[(SQLite)]
    U[Client] --> API[FastAPI]
    API --> DB
    DB --> E[News intelligence]
    E --> R[Event reconciliation]
    R --> C[Chat engine]
    API --> C
    C -. Optional intent routing .-> L[LLM adapter]
    L -. Validated intent and tickers .-> C
```

| Module | Responsibility |
|---|---|
| `app/main.py` | API endpoints and request coordination |
| `app/ingestion.py` | Feed retrieval, validation and deduplication |
| `app/database.py` | SQLite storage and session management |
| `app/intelligence.py` | Company matching, sentiment and event extraction |
| `app/reconciliation.py` | Corrections, duplicates and event status |
| `app/chat.py` | Intent routing, context and grounded responses |
| `app/llm.py` | Optional LLM-assisted routing |

## API endpoints

| Method | Endpoint | Description |
|---|---|---|
| POST | `/ingest` | Fetch and store news |
| GET | `/companies/{ticker}/timeline` | Reconciled company events |
| GET | `/companies/{ticker}/sentiment` | Article-level sentiment and evidence quotes |
| POST | `/chat` | Conversational news queries |
| POST | `/reset` | Clear data, sessions and deletion exclusions |

The supplied feed returns 22 stored articles and rejects `n011`, `n017` and `n023`. For example, Kovrin's timeline reports the corrected recall of 21,000 vehicles rather than the original 12,000.

Deletion requires confirmation in the same session. It suppresses company-specific results while preserving shared articles. Reset is destructive; use it only with disposable data.

See [API_CONTRACT.md](API_CONTRACT.md) for request and response schemas.

## Local setup

With Docker services stopped, run the following in PowerShell using Python 3.12:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Terminal 1
.\.venv\Scripts\python.exe feed/server.py

# Terminal 2
$env:LLM_ENABLED='false'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

For Linux, create the environment with `python3.12 -m venv .venv` and use `.venv/bin/python` instead of `.\.venv\Scripts\python.exe`.

For local Python ingestion, use `http://localhost:9000` instead of `http://feed:9000`. Direct requests to the supplied feed require `X-Api-Key: demo-key`. The local database defaults to `news.sqlite3`; override it with `DATABASE_PATH` if needed.

## Optional LLM integration

The application runs without credentials by default (`LLM_ENABLED=false`). To opt in, set `LLM_ENABLED=true`, choose `LLM_PROVIDER` (`auto`, `gemini` or `openai`) and provide the corresponding `GEMINI_API_KEY` or `OPENAI_API_KEY`.

`LLM_MODEL` is optional. See [.env.example](.env.example). Compose reads `.env` for interpolation; local Python requires environment variables to be set explicitly.

The LLM only classifies uncertain read-only queries with known company context. Its output is validated against supported intents and tickers. Article bodies are not sent to the provider, and destructive operations remain deterministic.

Provider errors fall back to rule-based routing. Both adapters are mock-tested only; live provider behavior has not been verified.

## Testing and evaluation

Run from the repository root with the virtual environment activated and `LLM_ENABLED=false`, `RUN_FEED_INTEGRATION=0`:

```bash
python -m pytest -q
python evaluation/run_eval.py
```

| Check | Recorded result |
|---|---|
| Default tests | 223 passed, 1 skipped |
| Tests with supplied live feed | 224 passed |
| Formal evaluation | 54/56 (96.43%) |
| Evidence quote validity | 57/57 |
| Keyless latency (median / P95) | 40.62 ms / 69.07 ms |
| Keyless LLM calls / API cost | 0 / $0 |

Latency was measured using 60 sequential in-process requests after six warmups with 22 stored articles; it is not a network or concurrent-load benchmark.

The evaluation runner returns exit code 1 because two semantic failures are retained. To include the optional local feed integration test, start the supplied feed and set `RUN_FEED_INTEGRATION=1` before running pytest.

The supplied checker also passed:

```bash
python samples/check.py
```

It assumes local Python networking and resets the database, so use disposable data only. Clean-clone setup, Docker ingestion and persistence after backend restart were verified.

See [evaluation results](evaluation/RESULTS.md) and [recorded metrics](evaluation/results.json) for details.

## Known limitations

- Relative-date queries such as "yesterday" are unsupported (`c36`). Decreasing losses receive positive sentiment but may be misclassified as an `other` event (`a18`).
- Rule-based language handling and reconciliation have limited coverage of complex phrasing.
- Whole-corpus analysis, in-memory ingestion buffering and single-process locking limit scalability. Use one Uvicorn worker.
- Logical deletion is not physical erasure and persists until reset.
- Intended for local evaluation only: arbitrary feed URLs introduce SSRF and credential-forwarding risks, reset is unauthenticated, session IDs do not establish ownership, and resource quotas are incomplete. Do not expose publicly or use privileged feed credentials.

Further details:

- [Engineering notes](NOTES.md)
- [API contract](API_CONTRACT.md)
- [Assignment brief](ASSIGNMENT.md)
