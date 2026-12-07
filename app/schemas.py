from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

Nonempty = Annotated[str, Field(min_length=1)]


class Company(BaseModel):
    model_config = ConfigDict(strict=True)
    ticker: Nonempty
    name: Nonempty
    aliases: list[str]


class Article(BaseModel):
    model_config = ConfigDict(strict=True)
    id: Nonempty
    version: Annotated[int, Field(ge=1, le=9223372036854775807)]
    status: Literal["published", "withdrawn"]
    headline: Nonempty
    body: Nonempty
    source: str
    published_at: str

    @field_validator("id", "headline", "body")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("published_at")
    @classmethod
    def iso_date(cls, value: str) -> str:
        # Do not accept Pydantic's numeric epoch coercion as ISO 8601.
        datetime.fromisoformat(value)
        return value


class CompaniesPage(BaseModel):
    companies: list[Company]


class NewsPage(BaseModel):
    model_config = ConfigDict(strict=True)
    articles: list[object]
    next_cursor: Nonempty | None


class IngestRequest(BaseModel):
    feed_url: HttpUrl


class IngestResult(BaseModel):
    stored: int
    rejected: list[str]


class SentimentEvidence(BaseModel):
    article_id: str
    sentiment: Literal["positive", "negative", "neutral", "mixed"]
    quote: str


class SentimentResult(BaseModel):
    ticker: str
    articles: list[SentimentEvidence]


class TimelineEvent(BaseModel):
    event_type: Literal["results", "recall", "order_win", "regulatory", "layoffs", "acquisition", "fire", "other"]
    status: Literal["confirmed", "rumour", "denied"]
    value: float | None
    date: str
    article_ids: list[str]


class TimelineResult(BaseModel):
    ticker: str
    events: list[TimelineEvent]


class ChatRequest(BaseModel):
    session_id: Annotated[str, Field(min_length=1, max_length=200)]
    message: Annotated[str, Field(min_length=1, max_length=10000)]


class ChatResult(BaseModel):
    intent: Literal["timeline", "sentiment", "compare", "delete", "cancelled", "clarify", "refuse", "out_of_scope"]
    tickers: list[str]
    reply: str
    article_ids: list[str]
    needs_confirmation: bool = False
