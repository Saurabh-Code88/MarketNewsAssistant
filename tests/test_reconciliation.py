import json
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import Database
from app.intelligence import analyze
from app.main import create_app
from app.reconciliation import reconcile
from app.schemas import Article, Company


REGISTRY = [Company(ticker="FX", name="Fixture Motors", aliases=["Fixture"]),
            Company(ticker="GX", name="Generic Labs", aliases=[])]


def article(id, body, day=1, **changes):
    return Article.model_validate(dict(id=id, body=body, version=1, status="published",
        headline="Update", source="Independent", published_at=f"2026-01-{day:02}T12:00:00Z") | changes)


def events(rows, ticker="FX"):
    return [e.model_dump() for e in reconcile(rows, REGISTRY, ticker)]


def test_syndication_and_reversed_order():
    rows = [article("a", "Fixture Motors recalled 900 scooters after battery overheating."),
            article("b", "(Syndicated) Fixture Motors recalled 900 scooters after battery overheating.", 2)]
    result = events(rows)
    assert result == events(rows[::-1])
    assert result == [dict(event_type="recall", status="confirmed", value=900, date="2026-01-01", article_ids=["a", "b"])]


def test_correction_with_multiple_numbers():
    rows = [article("a", "Fixture Motors recalled 900 scooters after battery overheating."),
            article("b", "Correction: Fixture Motors scooter recall covers 1,500 units, not 900 reported earlier; 3 plants inspected.", 3)]
    result = events(rows)
    recall = [e for e in result if e["event_type"] == "recall"]
    assert len(recall) == 1
    assert recall[0]["value"] == 1500
    assert recall[0]["article_ids"] == ["a", "b"]
    assert events(rows[::-1]) == result


def test_correction_ignores_incidental_first_number():
    rows = [article("a", "Fixture Motors recalled 900 scooters."),
            article("b", "Correction: Fixture Motors scooter recall covers 3 models totaling 1,500 units, not 900 reported earlier.", 3)]
    result = events(rows)
    assert len(result) == 1 and result[0]["value"] == 1500


@pytest.mark.parametrize("update,status", [("denied talks to acquire", "denied"), ("confirmed it will acquire", "confirmed")])
def test_acquisition_resolution(update, status):
    rows = [article("a", "Fixture Motors may acquire a solar equipment maker."),
            article("b", f"Fixture Motors {update} a solar equipment maker.", 4)]
    result = events(rows)
    assert len(result) == 1
    assert result[0]["status"] == status
    assert result[0]["value"] is None
    assert result[0]["article_ids"] == ["a", "b"]


def test_distinct_events_same_type():
    rows = [article("a", "Fixture Motors recalled 900 scooters for battery overheating."),
            article("b", "Fixture Motors recalled 900 trucks for faulty brakes."),
            article("c", "Fixture Motors recalled 200 scooters for battery overheating.")]
    assert len(events(rows)) == 3
    combined = [article("d", "Fixture Motors recalled 40 scooters and recalled 70 trucks.")]
    assert len(events(combined)) == 2


def test_distinct_explicit_dates_and_distant_reports():
    a = article("a", "Fixture Motors recalled 900 scooters on 2026-01-01.")
    b = article("b", "Fixture Motors recalled 900 scooters on 2026-01-02.")
    assert len(events([a, b])) == 2
    c = article("c", a.body, 25)
    # Explicit event date, not report date, is authoritative.
    assert len(events([a, c])) == 1
    assert len(events([article("a", "Fixture Motors recalled 900 scooters."),
                       article("b", "Fixture Motors recalled 900 scooters.", 25)])) == 2


def test_missing_quantity_and_company_scope():
    rows = [article("a", "Fixture Motors may acquire a solar equipment maker. Generic Labs recalled 90 devices.")]
    assert events(rows)[0]["value"] is None
    assert events(rows, "GX")[0]["value"] == 90
    assert events(rows, "UNKNOWN") == []


def test_monetary_conversion_and_percentages():
    assert events([article("a", "Fixture Motors won an order worth 40 million.")])[0]["value"] == 4
    assert events([article("a", "Fixture Motors profit rose 20%.")])[0]["value"] is None


def test_revision_withdrawal_and_endpoint(tmp_path):
    settings = replace(Settings(), database_path=str(tmp_path / "timeline.sqlite3"))
    db = Database(settings.database_path)
    first = article("a", "Fixture Motors recalled 900 scooters.")
    newer = article("a", "Fixture Motors recalled 1200 scooters.", version=2)
    withdrawn = article("a", "Withdrawn.", version=3, status="withdrawn")
    assert events([newer, first])[0]["value"] == 1200
    assert events([withdrawn, first, newer]) == []
    db.save(REGISTRY, [first])
    with TestClient(create_app(settings)) as client:
        response = client.get("/companies/fx/timeline")
        assert response.status_code == 200
        assert response.json() == {"ticker": "FX", "events": events([first])}
        event = response.json()["events"][0]
        assert set(event) == {"event_type", "status", "value", "date", "article_ids"}
        assert isinstance(event["value"], (int, float))
        assert isinstance(event["date"], str) and isinstance(event["article_ids"], list)
        assert client.get("/companies/unknown/timeline").status_code == 404
        db.save([], [newer])
        assert client.get("/companies/FX/timeline").json()["events"][0]["value"] == 1200
        db.save([], [withdrawn, first])
        assert client.get("/companies/FX/timeline").json()["events"] == []
        assert client.get("/companies/GX/timeline").json() == {"ticker": "GX", "events": []}


@pytest.mark.parametrize("metric", ["profit", "profits", "revenue", "sales", "loss", "losses", "expense", "expenses"])
@pytest.mark.parametrize("verb,rising", [("rose", True), ("increased", True), ("fell", False), ("decreased", False)])
def test_financial_sentiment(metric, verb, rising):
    row = article("a", f"Fixture Motors {metric} {verb} by 20%.")
    adverse = metric.startswith(("loss", "expense"))
    expected = "positive" if rising != adverse else "negative"
    assert analyze(row, REGISTRY).sentiments["FX"][0] == expected


def test_supplied_timeline(tmp_path):
    data = json.loads(Path("feed/data.json").read_text(encoding="utf-8"))
    companies = [Company.model_validate(c) for c in data["companies"]]
    rows = []
    for raw in data["articles"]:
        try:
            rows.append(Article.model_validate(raw))
        except ValueError:
            pass
    settings = replace(Settings(), database_path=str(tmp_path / "supplied.sqlite3"))
    Database(settings.database_path).save(companies, rows)
    with TestClient(create_app(settings)) as client:
        recall = [e for e in client.get("/companies/KOVM/timeline").json()["events"] if e["event_type"] == "recall"]
        acquisition = [e for e in client.get("/companies/NIMG/timeline").json()["events"] if e["event_type"] == "acquisition"]
        assert len(recall) == 1 and recall[0]["value"] == 21000
        assert recall[0]["article_ids"] == ["n003", "n005", "n008"]
        assert len(acquisition) == 1 and acquisition[0]["status"] == "denied"
        assert acquisition[0]["article_ids"] == ["n009", "n014"]
        assert not any(e["event_type"] == "other" for e in client.get("/companies/KOVM/timeline").json()["events"])
        foods = client.get("/companies/ZENF/timeline").json()["events"]
        assert [e["event_type"] for e in foods] == ["results", "fire", "regulatory", "results"]
        grid_results = [e for e in client.get("/companies/NIMG/timeline").json()["events"] if e["event_type"] == "results"]
        assert len(grid_results) == 1 and grid_results[0]["value"] == 482
        print("Supplied recall:", json.dumps(recall))
        print("Supplied acquisition:", json.dumps(acquisition))
    for company in companies:
        assert reconcile(rows, companies, company.ticker) == reconcile(rows[::-1], companies, company.ticker)
