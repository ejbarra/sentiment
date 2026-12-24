import os
from pathlib import Path

# Lo que genera el programa: base de datos y ultima corrida. No va a Git.
DATA_DIR = Path(__file__).parent / "data"

OLLAMA_BASE_URL = "http://localhost:11434"
# Unico lugar donde se elige el modelo. Para probar otro sin editar:
#   OIL_MODEL=qwen3.5:4b-q8_0 uv run main.py
# En 301 titulares etiquetados a mano, qwen3.5:9b acerto el 94 % y qwen3.5:4b-q8_0 el 87 %,
# con 6 falsas alarmas frente a 32.
OLLAMA_MODEL = os.environ.get("OIL_MODEL", "qwen3.5:9b")
OLLAMA_TIMEOUT = 60
OLLAMA_NUM_CTX = 4096

RELEVANCE_THRESHOLD = 0.6

# Textos mas cortos que esto se clasifican directo, sin resumirlos antes.
SUMMARIZE_MIN_CHARS = 900

# Similitud minima entre titulos (0-1) para tratarlos como la misma noticia.
TITLE_SIMILARITY = 0.7

MAX_ARTICLES_PER_FEED = 5  # salvo los feeds con su propio "limit" en feeds.py
REQUEST_TIMEOUT = 15
USER_AGENT = "OilSentimentBot/2.0"  # EIA responde 403 a un UA de navegador

# Largo del texto que muestra el reporte cuando no se resume el articulo completo.
READING_LEAD_CHARS = 700

MAX_NEWS_AGE_HOURS = 24

OLLAMA_TEMPERATURE = 0.0
OLLAMA_TOP_P = 0.9
OLLAMA_NUM_PREDICT = 512

VALID_SENTIMENTS = ("bullish", "medium bullish", "neutral", "medium bearish", "bearish")

SENTIMENT_VALUE_MAP = {
    "bullish": 2,
    "medium bullish": 1,
    "neutral": 0,
    "medium bearish": -1,
    "bearish": -2,
}

# Via que indica el clasificador cuando la noticia no afecta al crudo. Esas noticias no
# cuentan en la señal; un "neutral" con otra via ("el petroleo se mantiene") si cuenta.
NO_EFFECT = "none"
# El modelo se contradijo sobre si el precio sube o baja (ver nodes/sign_check.py).
UNCLEAR = "unclear"
NOT_COUNTED = (NO_EFFECT, UNCLEAR)

SUPPORTED_LANGUAGES = ("en", "es")

# Señal acumulada: noticias que cuentan, y horas en que una noticia pierde la mitad de su peso.
ROLLING_WINDOW_HOURS = 24
ROLLING_HALF_LIFE_HOURS = 12
# Con menos hechos la señal cambia mucho segun cuales toquen (unos 0.5 puntos con 5).
ROLLING_MIN_EVENTS = 8

# Agrupar noticias del mismo hecho: EMBED_MODEL propone parecidas y OLLAMA_MODEL decide.
EMBED_MODEL = "bge-m3"
EVENT_CANDIDATE_SIMILARITY = 0.65

FEED_RETRY_MAX_FAILURES = 3
FEED_RETRY_COOLDOWN_HOURS = 6
