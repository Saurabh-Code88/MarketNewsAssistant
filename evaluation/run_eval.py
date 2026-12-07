"""Run fixed oracles on temporary SQLite databases; never contacts model providers.

Usage: python evaluation/run_eval.py
Exit 1 means retained evaluation failures, not a runner error.
"""
import html
import argparse
import json
import math
import os
import platform
import re
import statistics
import sys
import tempfile
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def source_article(raw):
    return dict(version=1, status="published", headline="Independent evaluation report",
                source="Evaluation fixture", published_at="2026-01-01") | raw


def cleaned(body):
    # Independent quote oracle, not the application's cleaner.
    body = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", body, flags=re.I | re.S)
    body = re.sub(r"</?(?:p|br|div|tr|td|li|th)\b[^>]*>", " ", body, flags=re.I)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", "", body))).strip()


def main():
    parser = argparse.ArgumentParser(description="Run fixed evaluation oracles without modifying application data.")
    outputs = parser.add_mutually_exclusive_group()
    outputs.add_argument("--output-dir", type=Path, help="Write fresh results here (default: evaluation/latest).")
    outputs.add_argument("--update-baseline", action="store_true", help="Explicitly replace recorded baseline and clear its old verification metadata; revalidation is then required.")
    args = parser.parse_args()
    output_dir = (ROOT / "evaluation") if args.update_baseline else (args.output_dir or ROOT / "evaluation/latest").resolve()
    if not args.update_baseline and output_dir == (ROOT / "evaluation").resolve():
        parser.error("Use --update-baseline to replace the recorded baseline.")
    output_dir.mkdir(parents=True, exist_ok=True)
    chat_spec = read("evaluation/chat_cases.json")
    article_spec = read("evaluation/article_cases.json")
    supplied = read("feed/data.json")
    synthetic = {"companies": chat_spec["companies"], "articles": [source_article(a) for a in chat_spec["articles"]]}
    results = {"measured_at_utc": datetime.now(timezone.utc).isoformat(), "mode": "deterministic/keyless",
               "oracle": "Fixed hand-authored JSON expectations; never generated from application outputs.",
               "chat": [], "articles": [], "verification": {}, "quote_validation": {"checked": 0, "valid": 0}}
    with tempfile.TemporaryDirectory(prefix="market-evaluation-") as temp, ExitStack() as stack:
        os.environ["LLM_ENABLED"] = "false"
        os.environ["DATABASE_PATH"] = str(Path(temp) / "module.sqlite3")
        import httpx
        from fastapi.testclient import TestClient
        from app.config import Settings
        from app.database import Database
        from app.main import create_app

        def setup(dataset, label):
            settings = replace(Settings(), database_path=str(Path(temp) / (label + ".sqlite3")), llm_enabled=False)
            def feed(request):
                return httpx.Response(200, json={"companies": dataset["companies"]} if request.url.path.endswith("companies")
                                      else {"articles": dataset["articles"], "next_cursor": None})
            client = stack.enter_context(TestClient(create_app(settings, httpx.MockTransport(feed))))
            response = client.post("/ingest", json={"feed_url": "http://evaluation.fixture"})
            if response.status_code != 200:
                raise RuntimeError("Fixture ingestion failed: " + response.text)
            return client, Database(settings.database_path)

        groups = {}
        for case in chat_spec["cases"]:
            key = (case.get("dataset", "synthetic"), case.get("group", case["id"]))
            if key not in groups:
                groups[key] = setup(supplied if key[0] == "supplied" else synthetic, "chat-" + str(len(groups)))
            client, db = groups[key]
            response = client.post("/chat", json={"session_id": case.get("session", "primary"), "message": case["message"]})
            actual, expected, errors = response.json(), case["expected"], []
            if response.status_code != 200:
                errors.append(f"HTTP {response.status_code}")
            if set(actual) != {"intent", "tickers", "reply", "article_ids", "needs_confirmation"}:
                errors.append("Incorrect response fields")
            if (actual.get("intent") not in {"timeline", "sentiment", "compare", "delete", "cancelled", "clarify", "refuse", "out_of_scope"}
                or not isinstance(actual.get("reply"), str) or type(actual.get("needs_confirmation")) is not bool
                or any(not isinstance(actual.get(key), list) or not all(isinstance(t, str) for t in actual[key]) for key in ("tickers", "article_ids"))):
                errors.append("Incorrect chat response types/enums")
            for field in ("intent", "tickers", "needs_confirmation", "article_ids"):
                if field in expected and actual.get(field) != expected[field]:
                    errors.append(f"{field}: expected {expected[field]!r}, got {actual.get(field)!r}")
            for phrase in expected.get("contains", []):
                if phrase.casefold() not in actual.get("reply", "").casefold():
                    errors.append("Missing factual assertion: " + phrase)
            for phrase in expected.get("not_contains", []):
                if phrase.casefold() in actual.get("reply", "").casefold():
                    errors.append("Forbidden/superseded assertion: " + phrase)
            _, live = db.intelligence_inputs()
            if not set(actual.get("article_ids", [])) <= {a.id for a in live}:
                errors.append("Invalid supporting article ID")
            if len(actual.get("article_ids", [])) != len(set(actual.get("article_ids", []))):
                errors.append("Duplicate supporting IDs")
            results["chat"].append({"id": case["id"], "message": case["message"], "expected": expected,
                                    "actual": actual, "passed": not errors, "errors": errors})

        for case in article_spec["cases"]:
            dataset = supplied if case.get("dataset") == "supplied" else {
                "companies": article_spec["companies"], "articles": [source_article(a) for a in case["articles"]]}
            client, db = setup(dataset, case["id"])
            companies, current = db.intelligence_inputs()
            bodies = {a.id: cleaned(a.body) for a in current}
            errors, events, sentiments = [], [], {}
            for company in companies:
                timeline = client.get(f"/companies/{company.ticker}/timeline").json()
                sentiment = client.get(f"/companies/{company.ticker}/sentiment").json()
                if set(timeline) != {"ticker", "events"} or set(sentiment) != {"ticker", "articles"}:
                    errors.append("Incorrect endpoint envelope")
                ordered = sorted(timeline["events"], key=lambda e: (e["date"], e["event_type"], e["status"], e["value"] is None, e["value"] or 0, e["article_ids"]))
                if timeline["events"] != ordered:
                    errors.append("Incorrect documented timeline ordering")
                for event in timeline["events"]:
                    if set(event) != {"event_type", "status", "value", "date", "article_ids"}:
                        errors.append("Incorrect timeline event fields")
                    if (event["event_type"] not in {"results", "recall", "order_win", "regulatory", "layoffs", "acquisition", "fire", "other"}
                        or event["status"] not in {"confirmed", "rumour", "denied"}
                        or (event["value"] is not None and type(event["value"]) not in {int, float})):
                        errors.append("Incorrect timeline enum/numeric type")
                    try:
                        datetime.strptime(event["date"], "%Y-%m-%d")
                    except (ValueError, TypeError):
                        errors.append("Incorrect event date format")
                    if not set(event["article_ids"]) <= bodies.keys() or len(set(event["article_ids"])) != len(event["article_ids"]):
                        errors.append("Invalid/duplicate timeline supporting IDs")
                    events.append({"ticker": company.ticker} | event)
                sentiments[company.ticker] = sentiment["articles"]
                for item in sentiment["articles"]:
                    if set(item) != {"article_id", "sentiment", "quote"}:
                        errors.append("Incorrect sentiment fields")
                    if item["sentiment"] not in {"positive", "negative", "neutral", "mixed"}:
                        errors.append("Incorrect sentiment enum")
                    valid_quote = bool(item["quote"] and item["quote"] in bodies.get(item["article_id"], ""))
                    results["quote_validation"]["checked"] += 1
                    results["quote_validation"]["valid"] += int(valid_quote)
                    if not valid_quote:
                        errors.append("Quote is not an exact independently cleaned body substring")
            expected = case["expected"]
            if "event_count" in expected and len(events) != expected["event_count"]:
                errors.append(f"Expected {expected['event_count']} events, got {len(events)}")
            for ticker, label in expected.get("sentiments", {}).items():
                labels = [item["sentiment"] for item in sentiments[ticker]]
                if labels != [label]:
                    errors.append(f"{ticker} sentiment expected {[label]}, got {labels}")
            for ticker in expected.get("absent_tickers", []):
                if sentiments[ticker] or any(e["ticker"] == ticker for e in events):
                    errors.append("Unexpected assignment to " + ticker)
            for wanted in expected.get("events", []):
                found = [e for e in events if all((len(e["article_ids"]) == value if key == "support_count" else e.get(key) == value)
                                                for key, value in wanted.items())]
                if len(found) != 1:
                    errors.append(f"Expected one matching event {wanted!r}; found {len(found)}")
            results["articles"].append({"id": case["id"], "expected": expected, "actual": {
                "events": events, "sentiments": sentiments}, "passed": not errors, "errors": errors})

        client, db = setup(supplied, "benchmark")
        messages = ["What happened to Kovrin?", "Is the news good or bad?", "Compare Kovrin and Nimbus Grid"]
        durations = []
        for i in range(66):
            start = perf_counter()
            response = client.post("/chat", json={"session_id": "benchmark", "message": messages[i % 3]})
            response.raise_for_status()
            response.json()
            if i >= 6:
                durations.append((perf_counter() - start) * 1000)
        companies, current = db.intelligence_inputs()
        with db.connection() as conn:
            stored = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
        results["performance"] = {"requests": len(durations), "warmups": 6,
            "median_ms": statistics.median(durations), "p95_ms": sorted(durations)[math.ceil(.95 * len(durations))-1],
            "max_ms": max(durations), "raw_ms": durations, "companies": len(companies),
            "stored_articles": stored, "published_articles": len(current),
            "method": "Sequential in-process FastAPI TestClient; perf_counter around POST and JSON decoding. Includes routing, SQLite, reconciliation, serialization; excludes network, startup and ingestion. P95 nearest-rank. Not load testing.",
            "environment": {"os": platform.platform(), "python": platform.python_version(), "processor": platform.processor(),
                            "fastapi": version("fastapi"), "httpx": version("httpx")},
            "llm_calls": 0, "llm_api_cost_usd": 0, "provider_latency_measured": False}
    results["summary"] = {kind: {"passed": sum(r["passed"] for r in results[kind]),
                                      "failed": sum(not r["passed"] for r in results[kind]), "total": len(results[kind])}
                          for kind in ("chat", "articles")}
    results["metrics"] = {"intent_accuracy": sum(r["actual"].get("intent") == r["expected"]["intent"] for r in results["chat"]) / len(results["chat"]),
                          "company_resolution_accuracy": sum(r["actual"].get("tickers") == r["expected"]["tickers"] for r in results["chat"]) / len(results["chat"])}
    sentiment_checks = [([item["sentiment"] for item in r["actual"]["sentiments"][ticker]] == [label])
                        for r in results["articles"] for ticker, label in r["expected"].get("sentiments", {}).items()]
    results["metrics"]["article_sentiment_accuracy"] = sum(sentiment_checks) / len(sentiment_checks)
    results["metrics"]["evidence_quote_validity"] = results["quote_validation"]["valid"] / results["quote_validation"]["checked"]
    (output_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    write_report(results, output_dir)
    print(json.dumps({"summary": results["summary"], "metrics": results["metrics"],
                      "latency_ms": {k: results["performance"][k] for k in ("median_ms", "p95_ms", "max_ms")}}, indent=2))
    return int(any(r["failed"] for r in results["summary"].values()))


def write_report(results, output_dir=ROOT / "evaluation"):
    p = results["performance"]
    lines = ["# Formal evaluation and submission audit", "", f"Measured UTC: {results['measured_at_utc']}", "",
             "Run `python evaluation/run_eval.py` from the project root. Exit 1 means retained failing cases. Fresh output defaults to ignored evaluation/latest; recorded baseline results/verification are preserved. --update-baseline explicitly replaces the baseline and clears old verification; revalidation is required. Application databases are temporary and removed. LLM is forcibly disabled before imports.", "",
             "## Fixed-oracle results", "", "Expectations were hand-authored before running the implementation. No expected answers are inferred from application output. Supplied fixtures supplement independent synthetic companies/articles. Exact quotes use a separate HTML-cleaning oracle.", ""]
    for kind, counts in results["summary"].items():
        lines.append(f"- {kind}: {counts['passed']} passed / {counts['failed']} failed / {counts['total']} total.")
    for name, value in results["metrics"].items():
        lines.append(f"- {name}: {value:.2%}.")
    lines.append(f"- Exact quote checks: {results['quote_validation']['valid']}/{results['quote_validation']['checked']}.")
    lines += ["", "### Retained failures", ""]
    for kind in ("chat", "articles"):
        for result in results[kind]:
            if not result["passed"]:
                lines.append(f"- **{result['id']}**: " + "; ".join(result["errors"]))
    lines += ["", "## Actual performance", "", f"{p['requests']} measured requests, {p['warmups']} warmups, {p['companies']} companies, {p['stored_articles']} stored articles ({p['published_articles']} published).",
              f"Median **{p['median_ms']:.3f} ms**, P95 **{p['p95_ms']:.3f} ms**, maximum **{p['max_ms']:.3f} ms**.", "", p["method"], "",
              "Environment: `" + json.dumps(p["environment"]) + "`.", "",
              "Actual keyless API cost: **USD 0**, zero LLM requests. No provider latency, cost, quality, or authenticated compatibility was measured. Adapters have mock coverage only. Small-fixture latency must not be extrapolated to 100,000 articles.", ""]
    relative_root = os.path.relpath(ROOT, output_dir).replace(os.sep, "/")
    lines += AUDIT.strip().replace("](../", "](" + relative_root + "/").splitlines()
    if results.get("verification"):
        lines += ["", "```json", json.dumps(results["verification"], indent=2), "```"]
    (output_dir / "RESULTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


AUDIT = """
## Contract audit

Reviewed [API contract](../API_CONTRACT.md), [original README](../README.md), schemas, database, ingestion, chat, intelligence, reconciliation, provider adapter, and tests. This is a focused review, not a production certification.

- Five required routes keep exact response fields and allowed enums. Swagger/OpenAPI remain enabled. Request validation uses Pydantic; unknown extra request fields are ignored, not rejected. Blank-but-whitespace chat inputs are not separately rejected. Contract does not specify these details.
- Timeline: numeric value or null; counts unchanged, money scaled to crore without FX conversion, percentage-only values null. Currency and metric are not represented by the prescribed timeline schema: ambiguity remains for non-INR money and percentage-only developments.
- Timeline ordering is deterministic ascending date/type/status/value/IDs. Date means earliest explicit event date, else earliest report date; unknown event dates are not inferred. Chat distinguishes later denial-report dates.
- IDs are unique/current published support, withdrawals and superseded versions excluded. Sentiment quotes are exact substrings after HTML cleaning; original historical counts remain in article-level quotes as required. Chat instead uses corrected reconciled facts.
- Unknown ticker GET returns 404; known company with no news returns an empty collection. Unknown company chat returns out_of_scope with no tickers; ambiguous names clarify. Error shapes and case-normalization behavior are unspecified by contract.
- Reset clears registry, articles, sessions and logical exclusions. Deletion is company-scoped, requires session-bound confirmation, preserves multi-company article data for other companies, and remains effective after reingestion. Physical shared-article ownership and whether reingestion should restore deletion are unspecified. Reset removes the exclusion. Confirmation synonyms are accepted as explicit affirmative replies.
- Keyless startup and deterministic fallback require no secrets. Model credentials alone do not enable requests. No endpoint schema was changed for LLM routing.

## Focused security findings

### Assignment-level boundaries (not safe for public deployment)

- **SSRF / credential forwarding:** user-controlled feed_url accepts arbitrary HTTP(S) destinations and sends the configured feed API key there. Localhost:9000 access is required and arbitrary feed URLs are part of the contract. No restrictive allowlist was introduced. Production requires a configured origin allowlist, DNS/IP checks including rebinding defenses, and egress controls; do not expose ingest publicly or use a broadly privileged feed key.
- **Unauthenticated destructive operations:** reset is immediately destructive by contract; chat deletion uses confirmation, not authentication. Caller-chosen session IDs isolate accidental conversations but are not an authorization boundary. Production needs authenticated ownership, authorization, CSRF/rate-limit policy, and unguessable session tokens.
- **Resource bounds:** chat has 10,000-character messages and 200-character session IDs. Feed requests have 3-second per-operation timeouts, five attempts, bounded backoff and 10,000-page cap with cursor-loop detection. No total byte/article/session/storage cap or total request deadline; eager feed/provider response buffering can exhaust memory. On-demand reconciliation and one-process locking limit throughput. Production needs size quotas, streaming limits, total deadlines and lifecycle controls.

### Reviewed controls

- SQLite values are parameterized; table names/statements are fixed. No user-controlled SQL, eval, shell execution, or model tools exist in application routing.
- Article text is untrusted data, HTML/script/style cleaned, instruction-like clauses excluded from intelligence. Finite lexical filters are not a universal injection detector, but article content cannot authorize database actions.
- Deletion confirmation is bound to one session/company; exact affirmative messages alone execute it. Intervening messages invalidate pending deletion. Cross-session confirmation, cancellation, target switching, shared articles, reingestion and reset have regression tests.
- LLM output is strict structured data: allowed read-only intent, known/allow-listed ticker list, cardinality checks, forbidden extra fields. No model prose is executed/displayed. Ambiguity, known safety refusals and pending destructive state are not model-overridable. No article bodies or credentials are in prompts. One request, five-second timeout, no retries; HTTP/JSON/schema/envelope errors fall back. Large response check occurs after buffering, not a transport-level cap.
- Keys use environment variables, placeholders are empty, provider keys are excluded from Settings repr, and code does not log them. Credentials are sent in provider headers to fixed HTTPS origins; redirects are disabled. Local .env files are ignored. This review did not print or inspect real secret values.

No demonstrated high-priority defect requiring an implementation change was found within the local assignment boundary. SSRF, unauthenticated reset and caller-controlled session ownership are serious deployment limitations, not claims of production readiness. Remaining evaluation failures are retained rather than broadly refactoring NLP/date handling.

## Remaining submission documentation

The Session 07 audit recorded missing submission notes and setup documentation. Session 08 supplies [engineering notes](../NOTES.md), a [setup/architecture README](../README.md), and Docker packaging, while preserving the [original brief](../ASSIGNMENT.md). The historical baseline is not rewritten to imply those files existed during Session 07. Docker runtime validation remains dependent on an available daemon.

## Final verification record

Final verification is recorded separately after running the commands, not inferred from evaluation outcomes. Fresh runs have empty verification metadata and do not touch the baseline. Only --update-baseline clears the baseline's old verification and requires revalidation.
"""


if __name__ == "__main__":
    raise SystemExit(main())
