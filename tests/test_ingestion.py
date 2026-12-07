import json
import os
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import Database
from app.ingestion import IngestionError, ingest, retry_delay
from app.main import create_app
from app.schemas import Article


def article(**changes):
    return dict(id="synthetic-a", version=1, status="published", headline="Independent headline",
                body="Independent body", source="Fixture", published_at="2026-01-01T10:00:00Z", **{}) | changes


@pytest.fixture
def setup(tmp_path):
    settings = replace(Settings(), database_path=str(tmp_path / "test.sqlite3"), backoff=0)
    return Database(settings.database_path), settings


def transport_for(pages):
    def handle(request):
        assert request.headers["X-Api-Key"] == "demo-key"
        if request.url.path == "/v1/companies":
            return httpx.Response(200, json={"companies": [{"ticker": "FIX", "name": "Fixture Co", "aliases": []}]})
        return httpx.Response(200, json=pages[request.url.params.get("cursor", "first")])
    return httpx.MockTransport(handle)


@pytest.mark.parametrize("changes", [{"id": ""}, {"headline": ""}, {"body": " "},
    {"published_at": "yesterday"}, {"published_at": 123}, {"version": True},
    {"version": 0}, {"version": "2"}, {"status": "deleted"}, {"body": None}])
def test_validation(changes):
    with pytest.raises(ValueError):
        Article.model_validate(article(**changes))


@pytest.mark.parametrize("field", ["id", "headline", "body", "published_at"])
def test_missing_fields(field):
    row = article()
    del row[field]
    with pytest.raises(ValueError):
        Article.model_validate(row)


def test_pagination_versions_withdrawals_idempotency(setup):
    db, settings = setup
    pages = {"first": {"articles": [article(), article(id="bad", body=""), article(id="bad", body="")], "next_cursor": "opaque token"},
             "opaque token": {"articles": [article(), article(version=3, status="withdrawn"),
                 article(version=2), article(version=3, body="equal must lose"), {"body": "no id"}], "next_cursor": None}}
    for _ in range(2):
        result = ingest(db, "http://fixture", settings, transport_for(pages))
        assert result.model_dump() == {"stored": 1, "rejected": ["bad"]}
    ingest(db, "http://fixture", settings, transport_for({"first": {"articles": [article(version=2)], "next_cursor": None}}))
    with db.connection() as conn:
        assert conn.execute("SELECT version, status, body FROM articles").fetchall() == [(3, "withdrawn", "Independent body")]
        assert conn.execute("SELECT count(*) FROM companies").fetchone()[0] == 1
    # Reopening the database retains its rows.
    reopened = Database(settings.database_path)
    with reopened.connection() as conn:
        assert conn.execute("SELECT count(*) FROM articles").fetchone()[0] == 1


@pytest.mark.parametrize("failure", [429, 503, "timeout", "connection", "json", "structure"])
def test_retry_same_page(setup, monkeypatch, failure):
    db, settings = setup
    calls, sleeps = [], []
    monkeypatch.setattr("app.ingestion.time.sleep", sleeps.append)
    good = transport_for({"first": {"articles": [article()], "next_cursor": None}})
    def handle(request):
        if request.url.path.endswith("news"):
            calls.append(str(request.url))
            if len(calls) == 1:
                if failure == "timeout":
                    raise httpx.ReadTimeout("slow")
                if failure == "connection":
                    raise httpx.ConnectError("offline")
                if failure == "json":
                    return httpx.Response(200, content=b'{"broken"')
                if failure == "structure":
                    return httpx.Response(200, json={"articles": []})
                return httpx.Response(failure, headers={"Retry-After": "2"})
        return good.handle_request(request)
    assert ingest(db, "http://fixture", settings, httpx.MockTransport(handle)).stored == 1
    assert calls[0] == calls[1]
    assert sleeps == ([2] if failure == 429 else [0])


@pytest.mark.parametrize("mode", ["loop", "permanent", "structure", "registry"])
def test_failure_atomicity(setup, mode):
    db, settings = setup
    db.save([], [Article.model_validate(article())])
    calls = []
    def handle(request):
        calls.append(request.url.path)
        if request.url.path.endswith("companies"):
            return httpx.Response(200, json={"companies": "wrong"} if mode == "registry" else {"companies": []})
        if request.url.params.get("cursor"):
            return httpx.Response(403) if mode == "permanent" else httpx.Response(200, json={"articles": [], "next_cursor": "again"})
        return httpx.Response(200, json={} if mode == "structure" else {"articles": [article(version=5)], "next_cursor": "again"})
    with pytest.raises(IngestionError):
        ingest(db, "http://fixture", settings, httpx.MockTransport(handle))
    with db.connection() as conn:
        assert conn.execute("SELECT version FROM articles").fetchone()[0] == 1
    if mode == "registry":
        assert len(calls) == settings.attempts


def test_endpoints_and_reset(setup):
    db, settings = setup
    transport = transport_for({"first": {"articles": [article()], "next_cursor": None}})
    with TestClient(create_app(settings, transport)) as client:
        assert client.post("/ingest", json={"feed_url": "not-url"}).status_code == 422
        assert client.post("/ingest", json={"feed_url": "http://fixture"}).json() == {"stored": 1, "rejected": []}
        assert client.post("/reset").json() == {"status": "ok"}
        assert client.post("/reset").json() == {"status": "ok"}
    with db.connection() as conn:
        assert conn.execute("SELECT count(*) FROM articles").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM companies").fetchone()[0] == 0
    with TestClient(create_app(settings, httpx.MockTransport(lambda r: httpx.Response(401)))) as client:
        assert client.post("/ingest", json={"feed_url": "http://fixture"}).status_code == 502


def test_retry_after():
    assert retry_delay("2", 1, 30) == 2
    assert retry_delay("bad", 1, 30) == 1
    assert retry_delay("Wed, 21 Oct 2015 07:28:00 GMT", 1, 30) == 0


@pytest.mark.skipif(os.getenv("RUN_FEED_INTEGRATION") != "1", reason="opt-in live feed")
def test_live_feed(setup):
    db, settings = setup
    settings = replace(settings, backoff=0.5)
    source = json.loads(Path("feed/data.json").read_text(encoding="utf-8"))
    expected, rejected = {}, set()
    for raw in source["articles"]:
        try:
            row = Article.model_validate(raw)
        except ValueError:
            if isinstance(raw.get("id"), str) and raw["id"].strip():
                rejected.add(raw["id"])
            continue
        if row.id not in expected or row.version > expected[row.id].version:
            expected[row.id] = row
    with TestClient(create_app(settings)) as client:
        for _ in range(2):
            response = client.post("/ingest", json={"feed_url": "http://localhost:9000"})
            assert response.status_code == 200, response.text
            assert set(response.json()["rejected"]) == rejected
            with db.connection() as conn:
                actual = conn.execute("SELECT * FROM articles ORDER BY id").fetchall()
                assert actual == sorted(tuple(a.model_dump().values()) for a in expected.values())
                companies = conn.execute("SELECT ticker, name, aliases FROM companies ORDER BY ticker").fetchall()
                assert companies == sorted((c["ticker"], c["name"], json.dumps(c["aliases"])) for c in source["companies"])
        print(f"Live feed verified twice: {len(companies)} companies, {len(actual)} articles, rejected={sorted(rejected)}, withdrawals={sum(a.status == 'withdrawn' for a in expected.values())}")
        assert client.post("/reset").json() == {"status": "ok"}


def test_invalid_newer_and_valid_correction(setup):
    db, settings = setup
    for rows in [[article()], [article(version=8, body="")], [article(version=2, body="corrected")]]:
        ingest(db, "http://fixture", settings, transport_for({"first": {"articles": rows, "next_cursor": None}}))
    with db.connection() as conn:
        assert conn.execute("SELECT version, body FROM articles").fetchone() == (2, "corrected")


def test_page_and_retry_budgets(setup, monkeypatch):
    db, settings = setup
    waits = []
    monkeypatch.setattr("app.ingestion.time.sleep", waits.append)
    with pytest.raises(IngestionError):
        ingest(db, "http://fixture", settings, httpx.MockTransport(lambda r: httpx.Response(503)))
    assert len(waits) == settings.attempts - 1
    with pytest.raises(IngestionError):
        ingest(db, "http://fixture", replace(settings, max_pages=1),
               transport_for({"first": {"articles": [], "next_cursor": "more"}}))
