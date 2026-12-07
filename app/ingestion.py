import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx
from pydantic import ValidationError

from app.config import Settings
from app.database import Database
from app.schemas import Article, CompaniesPage, IngestResult, NewsPage


class IngestionError(Exception):
    """The feed could not be completely read; no data was committed."""


def retry_delay(value: str | None, fallback: float, maximum: float) -> float:
    try:
        delay = float(value)
    except (TypeError, ValueError):
        try:
            delay = (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            delay = fallback
    return min(maximum, max(0, delay))


def fetch(client: httpx.Client, url: str, model, settings: Settings, params=None):
    for attempt in range(settings.attempts):
        delay = min(settings.max_delay, settings.backoff * 2**attempt)
        try:
            response = client.get(url, params=params)
            if response.status_code == 429:
                delay = retry_delay(response.headers.get("Retry-After"), delay, settings.max_delay)
                # Never retry earlier than a provider's requested wait.
                if retry_delay(response.headers.get("Retry-After"), delay, float("inf")) > settings.max_delay:
                    raise IngestionError("Retry-After exceeds retry wait budget")
            elif 500 <= response.status_code < 600:
                pass
            else:
                if response.is_error:
                    raise IngestionError(f"Feed returned HTTP {response.status_code}")
                return model.model_validate(response.json())
        except (httpx.TransportError, ValueError, ValidationError):
            pass
        if attempt + 1 < settings.attempts:
            time.sleep(delay)
    raise IngestionError("Feed request exhausted retries")


def ingest(database: Database, feed_url: str, settings: Settings, transport=None) -> IngestResult:
    articles: dict[str, Article] = {}
    rejected: dict[str, None] = {}
    cursor = None
    visited = set()
    base = feed_url.rstrip("/")
    with httpx.Client(headers={"X-Api-Key": settings.feed_api_key},
                      timeout=httpx.Timeout(settings.timeout), transport=transport,
                      trust_env=False) as client:
        companies = fetch(client, base + "/v1/companies", CompaniesPage, settings).companies
        for _ in range(settings.max_pages):
            page = fetch(client, base + "/v1/news", NewsPage, settings,
                         None if cursor is None else {"cursor": cursor})
            for raw in page.articles:
                try:
                    article = Article.model_validate(raw)
                except ValidationError:
                    if isinstance(raw, dict) and isinstance(raw.get("id"), str) and raw["id"].strip():
                        rejected[raw["id"]] = None
                    continue
                current = articles.get(article.id)
                if current is None or article.version > current.version:
                    articles[article.id] = article
            cursor = page.next_cursor
            if cursor is None:
                break
            if cursor in visited:
                raise IngestionError("Repeated pagination cursor")
            visited.add(cursor)
        else:
            raise IngestionError("Page budget exceeded")
    return IngestResult(stored=database.save(companies, list(articles.values())),
                        rejected=list(rejected))
