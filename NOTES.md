# Engineering notes

Implementation decisions and measured limits for the [original assignment](ASSIGNMENT.md). The [API contract](API_CONTRACT.md) governs behavior.

## 1. Three architectural decisions

### Deterministic intelligence first; optional model routing

Selected registry matching, explicit event/sentiment rules, reconciliation and templates. A model may classify an uncertain read-only question only after deterministic routing falls through.

Rejected LLM-only article processing and unconstrained generated answers: they add credentials, cost, nondeterminism and hallucination risk to every request. No agent framework/vector store was needed.

Trade-off: reproducible, explainable keyless behavior, but finite language coverage. Optional routing cannot repair extraction errors. Only deterministic mode has measured quality; model adapters have mocks, so there is no evidence model-enabled mode scores better.

### SQLite and version-aware transactions

Selected built-in sqlite3, primary-key company/article storage and higher-valid-version-only upserts. Withdrawal records prevent stale resurrection. Ingestion buffers current valid records and commits the registry/articles together after all pages succeed. SQL values are parameterized.

Rejected distributed databases, queues and service infrastructure for a small local assignment: operational complexity would not solve the immediate correctness problem.

Trade-off: persistence and atomic failures are simple, but buffering increases memory. The app repeatedly reads/analyzes all published articles, and a process-wide lock serializes ingestion/reset/chat. Deletion is a persistent company exclusion, not physical removal of shared articles; reingestion does not restore it until reset. The contract is silent about shared ownership/restoration.

### Structured reconciliation and source-grounded answers

Selected candidates retain evidence, quantities, dates, source, article/version and status. Clustering uses company/type plus meaningful context, dates and quantities, not ticker/type alone. Complete-cluster compatibility avoids weak transitive bridges. Explicit corrections select corrected values; later reports resolve status. Replies use reconciled events and valid source IDs.

Rejected raw per-article summarization, treating syndication as independent events and unrestricted model narratives: these can repeat obsolete values or present denied rumours as facts.

Trade-off: inspectable evidence and deterministic output, but lexical matching can miss paraphrases or merge near-identical recurring events in the 14-day window. Article sentiment retains original quotes; chat uses corrected facts. The prescribed timeline schema cannot fully express currencies, units and metric semantics.

## 2. Exact model-use policy

See [chat.py](app/chat.py) and [llm.py](app/llm.py).

1. Deterministic safety, names/tickers, ambiguity, context and actions run first.
2. Only two `out_of_scope` fallthroughs opt into assistance: unresolved routing with remembered companies, or a resolved company but an unfamiliar question form. Explicit unknown-company rejection and known ambiguous aliases do not opt in.
3. Eligibility words: news, business, corporate, outlook, headwinds, tailwinds, briefing, performance, developments, faring, headlines, overview or pulse.
4. Explicit or remembered tickers must exist. Ambiguity, pending deletion or pending clarification block the model. Deletion/reset/confirmation/SQL/buy/sell/invest/recommend action vocabulary also blocks it. Existing safety refusals win.
5. `LLM_ENABLED=true` plus the selected provider's key is required. `LLM_PROVIDER=auto` prefers Gemini when its key exists, otherwise OpenAI. Explicit providers do not switch silently. `LLM_MODEL` overrides `gemini-2.5-flash` / `gpt-4.1-mini` defaults.
6. Prompts contain only question, registry and allowed tickers, not article bodies, secrets or tools. Strict validation rejects extra fields, invalid intents, unknown/disallowed/duplicate tickers and wrong cardinality. Timeline/sentiment require one company, compare at least two; explicit company selection cannot be switched.
7. Accepted routes call local read-only summaries. Model prose is neither displayed as facts nor executed. One HTTPX request, five-second timeout, no retries. HTTP/transport, rate-limit, JSON/envelope/schema failures return deterministic fallback.

Ingestion, version selection, storage, session confirmation, deletion, evidence and factual retrieval remain deterministic: correctness and authorization must not depend on model output. Provider credentials are environment variables, excluded from Settings repr and not logged. No authenticated/paid model calls were made. Real provider compatibility, quality, latency and cost are unmeasured.

## 3. A genuine AI coding-tool mistake

Manual testing after the earlier automated suite passed exposed this same-session conversation:

- “What happened to Kovrin?” correctly returned timeline/KOVM.
- “Is the news good or bad?” incorrectly returned `out_of_scope`, saying “That company is not in the feed.”
- “Is it positive or negative?” correctly remembered KOVM.

The AI-generated unknown-company rule interpreted “the news” as an entity before consulting context. Session storage worked. Automated follow-up tests included pronouns (“it”), not the generic news subject, leaving a coverage gap. This is a documented project mistake, not an invented personal experience.

Session 05 added bounded generic sentiment recognition before unknown-subject rejection and retained explicit unknown-company/switching rules. A pending new ambiguity cannot borrow older company context. Independent [regressions](tests/test_chat.py) cover all reported variants, fresh sessions, unknown companies and switching. Current chat summarizes the corrected 21,000-unit recall once and distinguishes the separate positive order.

## 4. What breaks at 100,000 articles

Code observations and projected limits below are **not measured 100,000-article results**:

- [database.py](app/database.py) opens connections per operation and selects all published articles. Only primary-key indexes exist: no company/article association or targeted retrieval index. Reads materialize bodies and Pydantic objects.
- Sentiment analyzes all published articles. Reconciliation analyzes the corpus for each company. Chat then repeats candidate analysis for representative evidence; comparisons multiply this work. Cost is at least linear in corpus/text size, multiplied by companies and registry/regex matching.
- [reconciliation.py](app/reconciliation.py) sorts candidates in O(C log C), then checks compatibility against groups/members. Worst-case pairwise work is O(C²) for a company's candidates; tokenization/context comparisons repeat.
- [main.py](app/main.py) has a process-wide lock for ingestion/reset/chat and locked GET snapshots. A slow feed/provider call inside a locked operation blocks others. Multiple workers have separate locks, not shared confirmation/ingestion coordination; configuration intentionally uses one worker.
- Ingestion buffers the whole latest-record dictionary. HTTPX buffers pages eagerly. Bodies, candidates, quotes and non-expiring session rows consume memory/storage. A 10,000-page cap is not a byte quota or total deadline.
- SQLite does not automatically fail at 100,000 rows. Unfiltered reads, repeated analysis, absent targeted access paths, serialization and algorithmic complexity are the immediate concerns. No fixed throughput/memory estimate is claimed.

Practical improvements, not implemented: profile large fixtures; persist version-keyed derived candidates and indexed company/article associations; invalidate on updates/withdrawals/deletion; batch reads; cache registries/views with invalidation; bound bytes/session lifetime; stage ingestion on disk; bucket comparisons by date/context. Evaluate WAL and authenticated concurrency before adding workers. Adopt a server database only when measured workloads justify it.

## 5. Actual cost and latency

[Session 07 baseline](evaluation/results.json):

| Measurement | Actual value |
|---|---:|
| Measured sequential requests / excluded warmups | 60 / 6 |
| Stored articles / companies | 22 / 6 |
| Median | 40.62 ms |
| P95, nearest-rank | 69.07 ms |
| Maximum | 77.27 ms |
| LLM calls / API cost | 0 / USD 0 |

Python 3.12.6 on Windows. `perf_counter` surrounds TestClient POST and JSON decoding, including routing, SQLite, analysis, reconciliation and serialization. Excludes network/startup/ingestion; background load uncontrolled. Not concurrent load, container, large-corpus or SLA measurements. Zero API cost excludes local hardware/electricity. New runs can differ.

Optional provider latency/billing are unmeasured. Planning formula:

`estimated API cost = sum((input_tokens * input_price_per_million + output_tokens * output_price_per_million) / 1,000,000)`

Use the provider/model's verified current prices, cached-token rates and applicable billing rules when budgeting; no current prices are asserted here. Registry size affects input tokens. The 200-token output cap is not actual billed usage. There is one attempt per eligible query, no retries. Provider network/queue/inference time would add latency; no numeric estimate is claimed.

## 6. Known failures and boundaries

- **c36** (`c36-hard-expenses` fixture ID): relative-date filtering is unsupported; “yesterday” returns historical news. The failure is retained.
- **a18** (`a18-hard-loss-event`): “losses fell by 20%” gets positive sentiment but `other`, not `results`, extraction; the two engines use different vocabulary.
- Finite language/negation/Hinglish coverage; conservative fuzzy matching; limited complex tables/implicit relationships. One unambiguous financial table column is supported.
- Dates are earliest explicit event dates, else earliest report dates; chat identifies later denial-report dates. Counts unchanged, money scaled to crore without FX conversion, percentage-only absolute values null. Missing facts remain missing.
- Logical deletion hides the target's views but retains shared raw rows for other companies. Reingestion does not undo it; reset clears it. This is not physical erasure or authenticated ownership.
- Local-only deployment: arbitrary feed URLs permit SSRF and forward a feed key; reset lacks authentication; session IDs are caller-chosen; corpus/response/session quotas are incomplete. Finite injection filters are not universal, but article/model text cannot authorize execution/deletion. See the [audit](evaluation/RESULTS.md).

## 7. Reproducibility and submission checklist

- [Formal runner](evaluation/run_eval.py): temporary databases, forced keyless mode, fixed independent oracles. Exit 1 reports two retained semantic failures.
- Default output is ignored `evaluation/latest/`. Tracked [results.json](evaluation/results.json) and [RESULTS.md](evaluation/RESULTS.md) retain baseline measurements and verification. `--update-baseline` intentionally clears verification and requires new checks. Historical audit statements about missing documentation refer to Session 07; README/NOTES complete those items in Session 08.
- Feed, sample checker and API contract remain unchanged. Credentials/databases/caches/virtual environments are excluded; fixtures and recorded results are retained. No frontend/public deployment.
- Docker has separate services, one named SQLite volume, and loopback host ports. Compose ingestion uses `http://feed:9000`; local Python uses `http://localhost:9000`. The unchanged checker assumes local networking and resets its target, so use a disposable database.
- Session 08 could validate only Compose configuration because its Docker daemon was unavailable. In Session 09 the developer independently reported successful image/dependency build, healthy backend/feed containers, ingestion (22 stored; three rejected), corrected recall/new-order timeline, contextual sentiment, comparison, advice refusal and persisted timeline retrieval after backend restart. These manual Docker results do not change historical evaluation records or imply additional container tests. Gemini/OpenAI validation remains mock-only.
