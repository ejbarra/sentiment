OLLAMA_BASE_URL = "http://localhost:11434"
OLLAMA_MODEL = "tev1:4b"

RELEVANCE_THRESHOLD = 0.6

MAX_ARTICLES_PER_FEED = 5
REQUEST_TIMEOUT = 15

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

SUPPORTED_LANGUAGES = ("en", "es")

FEED_RETRY_MAX_FAILURES = 3
FEED_RETRY_COOLDOWN_HOURS = 6
