import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    database_path: str = os.getenv("DATABASE_PATH", "news.sqlite3")
    feed_api_key: str = os.getenv("FEED_API_KEY", "demo-key")
    timeout: float = 3.0
    attempts: int = 5
    backoff: float = 0.5
    max_delay: float = 30.0
    max_pages: int = 10000
    # Opt-in prevents credential presence alone from causing paid usage.
    llm_enabled: bool = field(default_factory=lambda: os.getenv("LLM_ENABLED", "false").lower() == "true")
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "auto").lower())
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", ""))
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""), repr=False)
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", ""), repr=False)
    llm_timeout: float = 5.0
