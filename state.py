from typing import TypedDict


class Article(TypedDict):
    title: str
    summary: str
    url: str
    source: str
    published: str
    relevance_score: float
    matched_categories: list[str]
    llm_summary: str
    article_hash: str
    sentiment: str            # bullish | medium bullish | neutral | medium bearish | bearish
    sentiment_score: float    # -2.0 a 2.0
    sentiment_value: int      # -2, -1, 0, 1, 2
    channel: str              # supply | demand | price report | none (sin efecto en el crudo)
    impact_level: str         # high | medium | low
    impact_reason: str
    reading: str              # texto para leer en el reporte
    idioma_detectado: str     # en | es | unknown
    feed_origen: str          # nombre del feed RSS de origen


class PipelineState(TypedDict):
    raw_articles: list[Article]
    filtered_articles: list[Article]
    scored_articles: list[Article]
    discarded_count: int
    duplicate_count: int
    failed_count: int          # articulos que el LLM no pudo clasificar
    expired_count: int
    language_discarded_count: int
    aggregate_signal: str      # una etiqueta de sentimiento, o "no data"
    aggregate_score: float
    top_drivers: list[str]
    run_timestamp: str
