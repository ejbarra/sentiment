import hashlib
import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from config import DATA_DIR

logger = logging.getLogger(__name__)

DB_PATH = DATA_DIR / "news_cache.db"


class NewsCache:
    """SQLite-backed cache for deduplication of analyzed news articles."""

    def __init__(self, db_path: str | Path | None = None):
        self._db_path = str(db_path or DB_PATH)
        self._conn: sqlite3.Connection | None = None
        self._ensure_table()

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(self._db_path)
            self._conn.execute("PRAGMA journal_mode=WAL")
        return self._conn

    def _ensure_table(self) -> None:
        conn = self._connect()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS analyzed_news (
                article_hash TEXT PRIMARY KEY,
                title        TEXT,
                source       TEXT,
                timestamp    TEXT NOT NULL,
                sentiment    TEXT NOT NULL,
                sentiment_value INTEGER NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS run_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_timestamp             TEXT NOT NULL,
                aggregate_signal          TEXT NOT NULL,
                aggregate_score           REAL NOT NULL,
                raw_articles              INTEGER NOT NULL,
                analyzed_articles         INTEGER NOT NULL,
                discarded_count           INTEGER NOT NULL,
                duplicate_count           INTEGER NOT NULL,
                expired_count             INTEGER NOT NULL,
                language_discarded_count  INTEGER NOT NULL,
                sentiment_breakdown       TEXT NOT NULL,
                top_drivers               TEXT NOT NULL
            )
        """)
        # Columnas agregadas despues; las filas viejas quedan en NULL.
        for table, name, sql_type in (
            ("run_history", "model", "TEXT"),
            ("run_history", "failed_count", "INTEGER"),
            ("run_history", "signal_24h", "TEXT"),
            ("run_history", "score_24h", "REAL"),
            ("run_history", "articles_24h", "INTEGER"),
            ("run_history", "events_24h", "INTEGER"),
            ("run_history", "price_score_24h", "REAL"),
            ("run_history", "price_articles_24h", "INTEGER"),
            ("analyzed_news", "published", "TEXT"),
            ("analyzed_news", "event_id", "TEXT"),
            ("analyzed_news", "channel", "TEXT"),
        ):
            columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            if name not in columns:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")
        conn.commit()

    @staticmethod
    def compute_hash(title: str, url: str) -> str:
        raw = f"{title.strip().lower()}|{url.strip().lower()}"
        return hashlib.sha256(raw.encode()).hexdigest()

    def is_duplicate(self, article_hash: str) -> bool:
        conn = self._connect()
        row = conn.execute(
            "SELECT 1 FROM analyzed_news WHERE article_hash = ?", (article_hash,)
        ).fetchone()
        return row is not None

    def store(
        self,
        article_hash: str,
        title: str,
        source: str,
        sentiment: str,
        sentiment_value: int,
        published: str = "",
        channel: str = "",
    ) -> None:
        conn = self._connect()
        conn.execute(
            """INSERT OR REPLACE INTO analyzed_news
               (article_hash, title, source, timestamp, sentiment, sentiment_value, published, channel)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                article_hash,
                title,
                source,
                datetime.now(timezone.utc).isoformat(),
                sentiment,
                sentiment_value,
                published,
                channel,
            ),
        )
        conn.commit()
        logger.debug("cache stored hash=%s sentiment=%s", article_hash[:12], sentiment)

    def recent(self, now: datetime, hours: float) -> list[dict]:
        """Noticias publicadas en las ultimas `hours` horas, con su antiguedad.

        Si no se conoce la fecha de publicacion se usa la de analisis.
        """
        rows = self._connect().execute(
            "SELECT article_hash, event_id, title, source, sentiment, sentiment_value, channel, "
            "COALESCE(NULLIF(published, ''), timestamp) "
            "FROM analyzed_news"
        )
        articles = []
        for article_hash, event_id, title, source, sentiment, value, channel, when in rows:
            moment = datetime.fromisoformat(when)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            age = max((now - moment).total_seconds() / 3600, 0.0)
            if age <= hours:
                articles.append({"article_hash": article_hash, "event_id": event_id, "title": title, "source": source or "", "sentiment": sentiment,
                                 "sentiment_value": value, "channel": channel or "", "age_hours": age})
        return articles

    def set_events(self, events: dict[str, str]) -> None:
        """Guarda a que hecho pertenece cada noticia: {article_hash: event_id}."""
        conn = self._connect()
        conn.executemany(
            "UPDATE analyzed_news SET event_id = ? WHERE article_hash = ?",
            [(event_id, article_hash) for article_hash, event_id in events.items()],
        )
        conn.commit()

    def record_run(
        self,
        run_timestamp: str,
        raw_articles: int,
        analyzed_articles: int,
        discarded_count: int,
        duplicate_count: int,
        expired_count: int,
        language_discarded_count: int,
        sentiment_breakdown: dict,
        model: str,
        failed_count: int,
        facts: dict,
        price: dict,
    ) -> None:
        """Guarda la corrida. facts y price son las dos señales de split_signals.

        signal_24h y las otras *_24h son la señal de hechos. En las filas donde price_score_24h es
        NULL mezclaban hechos y precio. Las columnas aggregate_* ya no se usan, pero no admiten
        NULL: repiten la señal de hechos.
        """
        conn = self._connect()
        conn.execute(
            """INSERT INTO run_history
               (run_timestamp, aggregate_signal, aggregate_score, raw_articles,
                analyzed_articles, discarded_count, duplicate_count, expired_count,
                language_discarded_count, sentiment_breakdown, top_drivers,
                model, failed_count, signal_24h, score_24h, articles_24h, events_24h,
                price_score_24h, price_articles_24h)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_timestamp,
                facts["signal"],
                facts["score"],
                raw_articles,
                analyzed_articles,
                discarded_count,
                duplicate_count,
                expired_count,
                language_discarded_count,
                json.dumps(sentiment_breakdown, ensure_ascii=False),
                json.dumps(facts["drivers"], ensure_ascii=False),
                model,
                failed_count,
                facts["signal"],
                facts["score"],
                facts["articles"],
                facts["events"],
                price["score"],
                price["articles"],
            ),
        )
        conn.commit()
        logger.debug("run_history recorded timestamp=%s signal=%s", run_timestamp, facts["signal"])

    def get(self, article_hash: str) -> dict | None:
        conn = self._connect()
        row = conn.execute(
            "SELECT article_hash, title, source, timestamp, sentiment, sentiment_value "
            "FROM analyzed_news WHERE article_hash = ?",
            (article_hash,),
        ).fetchone()
        if row is None:
            return None
        return {
            "article_hash": row[0],
            "title": row[1],
            "source": row[2],
            "timestamp": row[3],
            "sentiment": row[4],
            "sentiment_value": row[5],
        }

    def clear(self) -> int:
        conn = self._connect()
        cursor = conn.execute("DELETE FROM analyzed_news")
        conn.commit()
        return cursor.rowcount

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None
