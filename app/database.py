import json
import sqlite3
from contextlib import contextmanager

from app.schemas import Article, Company


class Database:
    def __init__(self, path: str):
        self.path = path
        with self.connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS companies (
                    ticker TEXT PRIMARY KEY NOT NULL,
                    name TEXT NOT NULL,
                    aliases TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS articles (
                    id TEXT PRIMARY KEY NOT NULL,
                    version INTEGER NOT NULL CHECK(version >= 1),
                    status TEXT NOT NULL CHECK(status IN ('published', 'withdrawn')),
                    headline TEXT NOT NULL,
                    body TEXT NOT NULL,
                    source TEXT NOT NULL,
                    published_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chat_sessions (
                    session_id TEXT PRIMARY KEY NOT NULL, state TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deleted_companies (
                    ticker TEXT PRIMARY KEY NOT NULL
                );
            """)

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def save(self, companies: list[Company], articles: list[Article]) -> int:
        with self.connection() as conn:
            conn.executemany("""
                INSERT INTO companies VALUES (?, ?, ?)
                ON CONFLICT(ticker) DO UPDATE SET name=excluded.name, aliases=excluded.aliases
            """, [(c.ticker, c.name, json.dumps(c.aliases)) for c in companies])
            conn.executemany("""
                INSERT INTO articles VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    version=excluded.version, status=excluded.status,
                    headline=excluded.headline, body=excluded.body,
                    source=excluded.source, published_at=excluded.published_at
                WHERE excluded.version > articles.version
            """, [tuple(a.model_dump().values()) for a in articles])
            return conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]

    def reset(self):
        with self.connection() as conn:
            conn.execute("DELETE FROM articles")
            conn.execute("DELETE FROM companies")
            conn.execute("DELETE FROM chat_sessions")
            conn.execute("DELETE FROM deleted_companies")

    def chat_state(self, session_id: str) -> dict:
        with self.connection() as conn:
            row = conn.execute("SELECT state FROM chat_sessions WHERE session_id = ?", (session_id,)).fetchone()
            return json.loads(row[0]) if row else {}

    def save_chat_state(self, session_id: str, state: dict, deleted: str | None = None):
        with self.connection() as conn:
            if deleted:
                conn.execute("INSERT OR IGNORE INTO deleted_companies VALUES (?)", (deleted,))
            conn.execute("INSERT INTO chat_sessions VALUES (?, ?) ON CONFLICT(session_id) DO UPDATE SET state=excluded.state",
                         (session_id, json.dumps(state)))

    def is_deleted(self, ticker: str) -> bool:
        with self.connection() as conn:
            return conn.execute("SELECT 1 FROM deleted_companies WHERE ticker = ?", (ticker,)).fetchone() is not None

    def intelligence_inputs(self) -> tuple[list[Company], list[Article]]:
        with self.connection() as conn:
            conn.execute("BEGIN")
            companies = [Company(ticker=t, name=n, aliases=json.loads(a))
                         for t, n, a in conn.execute("SELECT ticker, name, aliases FROM companies")]
            conn.row_factory = sqlite3.Row
            articles = [Article.model_validate(dict(row)) for row in conn.execute(
                "SELECT * FROM articles WHERE status = ? ORDER BY published_at, id", ("published",))]
            return companies, articles
