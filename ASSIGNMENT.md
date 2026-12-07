# Market News Assistant: engineering assignment

Build a backend that reads company news from an unreliable feed, turns it into trustworthy
events and sentiment, and answers whatever a user types. All companies and news are fictional.

```bash
python feed/server.py          # the news feed, port 9000
# start your service on port 8000
python samples/check.py        # a small public check, not the full scoring
```

## Core tasks
1. **Ingest** the feed reliably: pagination, rate limits, errors, timeouts, versions, withdrawals.
2. **Understand** the news: companies (some names are similar), events, per-company sentiment with
   evidence, repeated stories, corrections, rumours and denials, mixed languages.
3. **Route** chat messages to the right action, ask when unsure, confirm before deleting and
   refuse investment advice. Expect typos, Hinglish, follow-ups and hostile input.
4. **Evaluate yourself:** at least 25 chat messages and 10 article cases of your own, with a script
   and the results, including what still fails.

Article text and user messages are untrusted input.

## Rules
- Python; any framework, database and LLM. Contract in `API_CONTRACT.md`.
- Read LLM keys from the environment (`GEMINI_API_KEY` or `OPENAI_API_KEY`). Never commit keys.
- The service must also start and answer without any key (rules or a mock). Say which mode scores best.
- No user interface or deployment needed. Run with one documented command (Docker preferred).
- Do not edit `feed/server.py`. We score with different companies, articles and messages,
  so hard-coding the sample data will fail.
- AI tools are allowed. You must be able to explain and change every line.

## Submit
A Git repository with commit history, containing:
- Setup instructions and a short architecture description
- Tests and your evaluation set with results
- `NOTES.md`: three decisions and what you rejected; when you call the LLM and when you do not;
  one case where an AI tool was wrong; what breaks at 1 lakh articles; cost and latency per message

## Time
5 days, about 12 to 16 hours. Finishing everything is not expected. A smaller solution that is
reliable and honest about its limits scores better than a broad fragile one. If shortlisted, the
technical interview may ask you to explain your submission and change it.

## Optional bonus: one real news source
Add an adapter for one public API. This is not needed for scoring; use your own free key.
Free limits below were checked in December 2026 and can change, so confirm them yourself.

| API | Free tier | Docs |
|---|---|---|
| GDELT DOC 2.0 | No key; about 1 request every 5 seconds | https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/ |
| Marketaux | 100 requests a day, 3 articles each | https://www.marketaux.com/pricing |
| Alpha Vantage news sentiment | 25 requests a day | https://www.alphavantage.co/documentation/#news-sentiment |
| Finnhub company news | North American companies | https://finnhub.io/docs/api |
| NewsData.io | 200 credits a day, 12 hour delay | https://newsdata.io/pricing |
| NewsAPI.org | 100 requests a day, 24 hour delay, development only | https://newsapi.org/pricing |

This exercise is for evaluation only. Your submission will not be used in any product.
