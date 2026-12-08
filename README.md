# Market News Assistant

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)

News feeds repeat stories, revise figures and withdraw reports. A useful answer must distinguish the latest supported facts from stale or unconfirmed claims.

Market News Assistant is a Python backend that ingests an unreliable fictional news feed, reconciles company events, and answers conversational questions with supporting article IDs. It runs deterministically without model credentials; optional LLM assistance is limited to read-only query classification.

## Verified results

| Check | Recorded result |
|---|---|
| Live-enabled tests | **224 passed** |
| Default tests | **223 passed, 1 optional live-feed test skipped** |
| Formal evaluation | **54/56 cases passed**: 35/36 chat, 19/20 article/reconciliation |
| Evidence quote validity | **57/57** |
| Median keyless latency | **40.62 ms**, in-process |
| Keyless LLM API cost | **USD 0**, zero model calls |

Latency was measured over 60 sequential TestClient requests after six warmups, with six companies and 22 stored articles: P95 **69.07 ms**, maximum **77.27 ms**. It includes routing, SQLite, analysis and serialization, but excludes network, ingestion and startup. Background load was uncontrolled; this is not a concurrent-load or container benchmark. See the [recorded results](evaluation/results.json) and [evaluation report](evaluation/RESULTS.md) for methodology and retained failures.

## Quick start

Requires Git and a running Docker Engine/Desktop with Docker Compose. Free ports 8000 and 9000 before starting.

```sh
git clone https://github.com/Saurabh-Code88/MarketNewsAssistant.git
cd MarketNewsAssistant
docker compose up --build
```

Open **[Swagger UI](http://localhost:8000/docs)**. The [OpenAPI schema](http://localhost:8000/openapi.json) is also available.

In another terminal, ingest the feed explicitly, then ask a question:

```sh
curl -X POST http://localhost:8000/ingest \
  -H 'Content-Type: application/json' \
  -d '{"feed_url":"http://feed:9000"}'

curl -X POST http://localhost:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"session_id":"demo","message":"What happened to Kovrin?"}'
```

PowerShell equivalents:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8000/ingest -ContentType 'application/json' -Body '{"feed_url":"http://feed:9000"}'
Invoke-RestMethod -Method Post -Uri http://localhost:8000/chat -ContentType 'application/json' -Body '{"session_id":"demo","message":"What happened to Kovrin?"}'
```

The separate backend and feed containers use Python 3.12-slim. The backend runs as a non-root user with one worker; health checks cover OpenAPI and the feed registry. Host ports bind to loopback only. SQLite persists at `/data/news.sqlite3` in the `news-data` volume; `docker compose down` retains that volume.

| Backend location | `feed_url` for ingestion |
|---|---|
| Docker Compose | `http://feed:9000` |
| Local Python | `http://localhost:9000` |

Inside the backend container, `localhost` does **not** refer to the feed container. The host-visible feed at port 9000 requires `X-Api-Key: demo-key` for direct requests.

```sh
docker compose config --quiet
docker compose ps
docker compose down
```

## Design

- **Resilient ingestion:** cursor pagination, bounded retries/backoff, rate-limit handling, explicit timeouts, validation and atomic persistence.
- **Current-version storage:** higher valid versions replace older records; withdrawal records prevent stale resurrection; repeated ingestion is idempotent.
- **Grounded intelligence:** registry-based company matching, exact sentiment evidence, and conservative reconciliation of duplicates, corrections and rumours/denials.
- **Conversation state:** persistent company context, ambiguity clarification and session-bound deletion confirmation.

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

### Repository layout

```text
app/
  main.py                 FastAPI endpoints and request coordination
  config.py               Environment configuration
  database.py             SQLite storage, sessions and deletion exclusions
  schemas.py              Request, response and feed validation
  ingestion.py            Feed retrieval and version-aware ingestion
  intelligence.py         Company matching, event candidates and sentiment
  reconciliation.py       Deduplication, corrections and event status
  chat.py                 Routing, conversation state and grounded templates
  llm.py                  Optional validated read-only provider adapter
tests/                    Ingestion, intelligence, reconciliation, chat and LLM tests
evaluation/
  chat_cases.json         Fixed chat oracles
  article_cases.json      Fixed article/reconciliation oracles
  run_eval.py             Isolated evaluation and latency measurement
  results.json            Recorded baseline results and verification
  RESULTS.md              Evaluation report and contract/security audit
feed/                     Unchanged supplied server and dataset
samples/check.py          Unchanged contract smoke checker
Dockerfile
docker-compose.yml
requirements.txt          Pinned Python dependencies
NOTES.md                  Engineering decisions and limitations
ASSIGNMENT.md             Original assignment brief
API_CONTRACT.md           Authoritative API specification
```

## API

All five mandatory endpoints are implemented. [API_CONTRACT.md](API_CONTRACT.md) defines the exact request/response fields and enums. The examples below are recorded responses from the supplied dataset, not hard-coded application answers.

| Method | Endpoint | Behavior |
|---|---|---|
| POST | `/ingest` | Finish feed ingestion; permanent feed failure returns 502 |
| GET | `/companies/{ticker}/timeline` | Return reconciled, currently supported events |
| GET | `/companies/{ticker}/sentiment` | Return per-article sentiment and exact cleaned-body quotes |
| POST | `/chat` | Route a conversational request and return grounded facts |
| POST | `/reset` | Clear stored data, sessions and deletion exclusions |

### Ingestion

The quick-start ingestion request returns:

```json
{
  "stored": 22,
  "rejected": ["n011", "n017", "n023"]
}
```

### Timeline

```sh
curl http://localhost:8000/companies/KOVM/timeline
```

```json
{
  "ticker": "KOVM",
  "events": [
    {
      "event_type": "recall",
      "status": "confirmed",
      "value": 21000.0,
      "date": "2026-11-03",
      "article_ids": ["n003", "n005", "n008"]
    },
    {
      "event_type": "order_win",
      "status": "confirmed",
      "value": null,
      "date": "2026-11-14",
      "article_ids": ["n021"]
    }
  ]
}
```

### Sentiment evidence

```sh
curl http://localhost:8000/companies/KOVM/sentiment
```

The response contains `ticker` and an `articles` array. One recorded article item is:

```json
{
  "article_id": "n008",
  "sentiment": "negative",
  "quote": "Correction: the Kovrin Motors scooter recall covers 21,000 units, not 12,000 as reported earlier."
}
```

Article-level quotes retain the original evidence, including historical figures. Chat summaries instead use reconciled, corrected facts.

### Chat and memory

The quick-start chat request returns:

```json
{
  "intent": "timeline",
  "tickers": ["KOVM"],
  "reply": "Kovrin Motors: Recent developments.\n- 3 Nov 2026: Recall affecting 21,000 units (corrected figure).\n- 14 Nov 2026: New order.",
  "article_ids": ["n003", "n005", "n008", "n021"],
  "needs_confirmation": false
}
```

Reuse `session_id` for contextual follow-ups:

```sh
curl -X POST http://localhost:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"session_id":"demo","message":"Is the news good or bad?"}'
```

The reply identifies mixed news for Kovrin Motors: the negative corrected recall and the separate positive order. Ambiguous aliases such as "Zentara" prompt clarification using full company names. Comparisons are presented company by company; investment recommendations are refused.

### Deletion and reset

"Delete the Kovrin articles" returns `intent: delete` with `needs_confirmation: true`. A standalone "yes" in the same session confirms; "no" cancels. Intervening messages invalidate the pending confirmation, and another session cannot authorize it.

Deletion is company-scoped and logical: shared raw articles remain available to other companies. Exclusions survive reingestion until reset. Physical shared-article ownership and restoration are not defined by the contract.

**Reset is destructive. Use only against a disposable database:**

```sh
curl -X POST http://localhost:8000/reset
```

```json
{
  "status": "ok"
}
```

Unknown ticker GET requests return 404. Known companies without available news return empty collections.

## Local Python setup

Use Python 3.12 and separate terminals from the repository root. Stop Compose first to avoid port conflicts.

### Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Terminal 1
.\.venv\Scripts\python.exe feed/server.py

# Terminal 2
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

# Terminal 2
LLM_ENABLED=false .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1

# Terminal 3
curl -X POST http://localhost:8000/ingest \
  -H 'Content-Type: application/json' \
  -d '{"feed_url":"http://localhost:9000"}'
```

Local SQLite defaults to `news.sqlite3`. Set `DATABASE_PATH` before startup to choose another file; its parent directory must exist. Local Python does not automatically load `.env`; Compose reads it for interpolation. See [.env.example](.env.example). Do not commit populated credentials.

## Deterministic-first and optional LLM routing

Keyless operation is the default: `LLM_ENABLED=false`. Ingestion, article analysis, reconciliation, storage, confirmation, deletion and factual retrieval remain deterministic.

| Variable | Purpose |
|---|---|
| `LLM_ENABLED` | Explicit opt-in; credentials alone do not enable requests |
| `LLM_PROVIDER` | `auto`, `gemini` or `openai`; auto prefers Gemini when its key exists |
| `LLM_MODEL` | Optional model override; defaults are `gemini-2.5-flash` / `gpt-4.1-mini` |
| `GEMINI_API_KEY` / `OPENAI_API_KEY` | Selected provider credential |

Only eligible, uncertain read-only news questions with an explicit or remembered company reach the adapter. It receives no article bodies and may return only validated `timeline`, `sentiment` or `compare` routes with allow-listed tickers. It cannot override known ambiguity, safety refusals or pending destructive state. Factual replies still come from local engines.

Provider failures fall back to deterministic behavior: five-second timeout, one request, no retries. **Gemini and OpenAI adapters are mock-tested only.** No authenticated provider compatibility, latency, cost or quality measurement is claimed; enabling calls may incur charges. See [NOTES.md](NOTES.md) for the exact gate, trade-offs and cost-estimation formula.

## Testing and evaluation

With the virtual environment activated, run the default suite with LLM assistance and the optional live test disabled.

Windows PowerShell:

```powershell
$env:LLM_ENABLED='false'
$env:RUN_FEED_INTEGRATION='0'
python -m pytest -q
python evaluation/run_eval.py
```

Linux:

```sh
LLM_ENABLED=false RUN_FEED_INTEGRATION=0 python -m pytest -q
python evaluation/run_eval.py
```

The default suite records **223 passed, 1 skipped**; enabling the optional test against the supplied local feed records **224 passed**:

```powershell
$env:LLM_ENABLED='false'
$env:RUN_FEED_INTEGRATION='1'
python -m pytest -q
```

```sh
LLM_ENABLED=false RUN_FEED_INTEGRATION=1 python -m pytest -q
```

The formal runner uses isolated temporary databases and forces keyless mode. Its [36 chat cases](evaluation/chat_cases.json) and [20 article/reconciliation cases](evaluation/article_cases.json) combine independent synthetic fixtures with supplied-data cases. **Exit code 1 is expected: two semantic failures are deliberately retained.** It does not mean the runner crashed.

Fresh output goes to ignored `evaluation/latest/`; the recorded [results.json](evaluation/results.json) and [RESULTS.md](evaluation/RESULTS.md), including verification metadata, are preserved. Use `--output-dir PATH` for another destination. `--update-baseline` explicitly replaces the baseline and clears previous verification; revalidation is required.

With the local Python feed/backend running against a **disposable** database:

```sh
python samples/check.py
```

The supplied checker passed. It resets its target and hard-codes `feed_url=http://localhost:9000`, so it assumes local Python networking. For separate containers, use the quick-start ingestion/chat commands and timeline query instead; do not run the checker against valuable data.

### Validation evidence

- **Clean clone:** pinned dependencies installed in a fresh virtual environment; `pip check` passed; 223 default tests passed with one optional test skipped. Keyless Uvicorn startup, Swagger, all five schema routes, reset on a disposable database and chat were verified.
- **Docker, developer-performed manual validation:** Python 3.12-slim image/dependency build succeeded; both containers were healthy. Container-to-container ingestion stored 22 articles and rejected the three invalid IDs shown above. Corrected timeline, contextual sentiment, comparison and investment-advice refusal worked. Timeline retrieval after backend restart succeeded without reingestion, demonstrating article persistence.
- **Compose configuration:** validation passed. Docker runtime evidence is separate from the recorded automated evaluation; no container pytest run, Docker sample-checker run, deletion test, live-provider test or container latency measurement is claimed.

## Known limitations and security boundaries

- **c36:** relative-date filtering such as "yesterday" is unsupported; chat may return historical events.
- **a18:** decreasing losses receives positive sentiment but is classified as `other`, not `results`.
- Language, negation, Hinglish, aliases and complex-table handling are finite. Conservative reconciliation may miss paraphrases or merge similar recurring events.
- Counts are unchanged; monetary scales convert to crore without FX conversion; percentage-only absolute values are null. Dates are the earliest explicit event date, otherwise the earliest supporting report date. Ordering is deterministic by date, type, status, value and IDs. Chat shows at most five events per company and labels truncation.
- Whole-corpus analysis, ingestion buffering, quadratic worst-case reconciliation and single-process locking limit scale. Use one Uvicorn worker; large-corpus performance has not been measured.
- Logical deletion retains shared article rows and remains effective after reingestion until reset. It is not physical erasure or authenticated ownership.
- **Local evaluation/demo only:** arbitrary feed URLs permit SSRF and forward the feed key; reset is unauthenticated; caller-chosen session IDs are not authorization; response/corpus/session quotas are incomplete. Do not expose publicly or use privileged feed credentials. Loopback bindings do not replace authentication.

For deeper detail, see [engineering notes](NOTES.md), the [contract/security audit](evaluation/RESULTS.md), the [API specification](API_CONTRACT.md) and the [original assignment](ASSIGNMENT.md). No production-readiness claim is made.
