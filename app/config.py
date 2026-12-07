import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_path: str = os.getenv("DATABASE_PATH", "news.sqlite3")
    feed_api_key: str = os.getenv("FEED_API_KEY", "demo-key")
    timeout: float = 3.0
    attempts: int = 5
    backoff: float = 0.5
    max_delay: float = 30.0
    max_pages: int = 10000
