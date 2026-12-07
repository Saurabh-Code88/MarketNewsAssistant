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
from app.schemas import ChatRequest, ChatResult
from app.chat import respond


def create_app(settings: Settings | None = None, transport=None) -> FastAPI:
    settings = settings or Settings()
    database = Database(settings.database_path)
    lock = Lock()
    api = FastAPI(title="Market News Assistant", version="1.0.0")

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
        if database.is_deleted(ticker):
            return {"ticker": ticker, "articles": []}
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
        return {"ticker": ticker, "events": [] if database.is_deleted(ticker) else reconcile(articles, companies, ticker)}

    @api.post("/chat", response_model=ChatResult)
    def chat(request: ChatRequest):
        with lock:
            return respond(database, request.session_id, request.message)

    return api


app = create_app()

