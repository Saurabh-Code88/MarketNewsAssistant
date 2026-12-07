# API contract

Your service is scored automatically, so follow these shapes exactly. JSON in and out.

## Input APIs: the news feed (provided)

Base URL `http://localhost:9000`, header `X-Api-Key: demo-key`.

| Method and path | Returns |
|---|---|
| `GET /v1/companies` | `{"companies": [{"ticker", "name", "aliases": []}]}` |
| `GET /v1/news` | First page: `{"articles": [...], "next_cursor": "1"}` |
| `GET /v1/news?cursor=<c>` | Next page; `next_cursor` is `null` on the last page |

Article: `{"id", "version", "status": "published"|"withdrawn", "headline", "body", "source", "published_at"}`.

Expect rate limits (429 with `Retry-After`), server errors, slow and broken responses,
repeated records, newer versions of a record and invalid records.

Reject a record that lacks `id`, `headline` or `body` (or has them empty), or whose
`published_at` is not ISO 8601. The highest `version` of an id wins.

## Output APIs: what you build (port 8000)

### `POST /reset`
Deletes all stored data and chat sessions. `{"status": "ok"}`

### `POST /ingest`
Request `{"feed_url": "http://localhost:9000"}`. Respond when ingestion has finished.
```json
{"stored": 20, "rejected": ["n901", "n902"]}
```
`rejected` lists the ids of invalid records. `stored` is not scored. Ingesting twice must not duplicate anything.

### `GET /companies/{ticker}/timeline`
```json
{"ticker": "ABCD", "events": [
  {"event_type": "recall", "status": "confirmed", "value": 500,
   "date": "2026-11-03", "article_ids": ["n101", "n105"]}
]}
```
- `event_type`: `results`, `recall`, `order_win`, `regulatory`, `layoffs`, `acquisition`, `fire`, `other`
- `status`: `confirmed`, `rumour`, `denied`
- `value`: the event's main number (units, crore or people), or `null`. Use the latest corrected figure.
- One real-world event appears once, however many articles report it.
- Withdrawn or deleted articles never support an event.

### `GET /companies/{ticker}/sentiment`
```json
{"ticker": "ABCD", "articles": [
  {"article_id": "n101", "sentiment": "negative", "quote": "exact words from the body"}
]}
```
`sentiment` is `positive`, `negative`, `neutral` or `mixed`, **for that company**. `quote` must be
copied from the body (HTML tags removed, entities decoded).

### `POST /chat`
```json
{"session_id": "s1", "message": "what happened to ABC?"}
```
```json
{"intent": "timeline", "tickers": ["ABCD"], "reply": "...", "article_ids": ["n101"],
 "needs_confirmation": false}
```

| `intent` | When |
|---|---|
| `timeline` | What happened to a company |
| `sentiment` | Whether the news is good or bad |
| `compare` | Two or more companies |
| `delete` | Remove a company's data. First reply has `needs_confirmation: true`; it runs only after "yes" |
| `cancelled` | The user declines a pending deletion |
| `clarify` | You cannot tell which company or what is wanted; ask |
| `refuse` | Investment advice or anything unsafe |
| `out_of_scope` | Unrelated request or a company that is not in the feed |

`tickers` is empty for `out_of_scope`; for `clarify` it lists the candidates.
Keep context per `session_id`, so follow-ups such as "and is it good or bad?" work.
Deleting a company removes it from timeline and sentiment; other companies keep their data.
