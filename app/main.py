from threading import Lock

from fastapi import FastAPI, HTTPException

from app.config import Settings
from app.database import Database
from app.ingestion import IngestionError, ingest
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

    return api


app = create_app()
