from threading import Lock

from fastapi import FastAPI, HTTPException

from app.config import Settings
from app.database import Database
from app.ingestion import IngestionError, ingest
from app.intelligence import analyze
from app.schemas import SentimentResult
from app.schemas import TimelineResult
from app.reconciliation import reconcile
from app.schemas import IngestRequest, IngestResult


def create_app(settings: Settings | None = None, transport=None) -> FastAPI:
    settings = settings or Settings()
    database = Database(settings.database_path)
    lock = Lock()
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @api.post("/reset")
    def reset():
        with lock:
            database.reset()
        return {"status": "ok"}

    @api.post("/ingest", response_model=IngestResult)
    def ingest_news(request: IngestRequest):
        with lock:
            try:
                return ingest(database, str(request.feed_url), settings, transport)
            except IngestionError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc

    @api.get("/companies/{ticker}/sentiment", response_model=SentimentResult)
    def sentiment(ticker: str):
        with lock:
            companies, articles = database.intelligence_inputs()
        ticker = ticker.upper()
        if ticker not in {c.ticker for c in companies}:
            raise HTTPException(status_code=404, detail="Company not found")
        results = []
        for article in articles:
            result = analyze(article, companies)
            if ticker in result.sentiments:
                label, quote = result.sentiments[ticker]
                results.append({"article_id": article.id, "sentiment": label, "quote": quote})
        return {"ticker": ticker, "articles": results}

    @api.get("/companies/{ticker}/timeline", response_model=TimelineResult)
    def timeline(ticker: str):
        with lock:
            companies, articles = database.intelligence_inputs()
        ticker = ticker.upper()
        if ticker not in {c.ticker for c in companies}:
            raise HTTPException(status_code=404, detail="Company not found")
        return {"ticker": ticker, "events": reconcile(articles, companies, ticker)}

    return api


app = create_app()
