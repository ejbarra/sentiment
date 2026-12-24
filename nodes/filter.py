import logging
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from langdetect import DetectorFactory, LangDetectException, detect as ld_detect

from config import MAX_NEWS_AGE_HOURS, RELEVANCE_THRESHOLD, SUPPORTED_LANGUAGES
from wordlist import CATEGORIES, OIL_DIRECT
from state import PipelineState

logger = logging.getLogger(__name__)

DetectorFactory.seed = 0  # sin semilla, el mismo titular puede dar idiomas distintos

# Ningun feed publica en estos idiomas: son titulares en español mal detectados.
_MISREAD_SPANISH = {"ca", "pt", "it"}


def _term_pattern(term: str) -> re.Pattern:
    # Boundary via lookaround (not \b) so terms ending in symbols like "OPEC+" still
    # require a non-alphanumeric neighbor instead of \b's word/non-word symmetry quirk.
    # Plural opcional: "tanker" tambien debe encontrar "tankers".
    return re.compile(rf"(?<![^\W_]){re.escape(term.lower())}(?:e?s)?(?![^\W_])")


_OIL_DIRECT_PATTERNS = [(term, _term_pattern(term)) for term in OIL_DIRECT["terms"]]
_CATEGORY_PATTERNS = [
    (category, [(term, _term_pattern(term)) for term in category["terms"]])
    for category in CATEGORIES[1:]
]


def _score_article(text: str) -> tuple[float, list[str]]:
    normalized = text.lower()
    matched: list[str] = []

    hits_direct = [term for term, pattern in _OIL_DIRECT_PATTERNS if pattern.search(normalized)]
    if hits_direct:
        return 1.0, [f"OIL_DIRECT:{hits_direct[:3]}"]

    best_score = 0.0
    for category, patterns in _CATEGORY_PATTERNS:
        hits = [term for term, pattern in patterns if pattern.search(normalized)]
        if hits:
            matched.append(f"{category['name']}:{hits[:3]}")
            if category["weight"] > best_score:
                best_score = category["weight"]

    return best_score, matched


def names_oil(text: str) -> bool:
    return _score_article(text)[0] == OIL_DIRECT["weight"]


def _is_within_age_limit(published: str, max_hours: int) -> bool:
    if not published:
        return True
    try:
        pub_str = published.strip()
        if pub_str.endswith("Z"):
            pub_str = pub_str[:-1] + "+00:00"
        try:
            pub_date = datetime.fromisoformat(pub_str)
        except ValueError:
            pub_date = parsedate_to_datetime(pub_str)  # RFC 822, el formato normal de RSS
        if pub_date.tzinfo is None:
            pub_date = pub_date.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        age = now - pub_date
        return age <= timedelta(hours=max_hours)
    except (ValueError, TypeError):
        logger.debug("could_not_parse_date published=%s — keeping article", published)
        return True


def detect_language(text: str) -> str:
    try:
        code = ld_detect(text)
        return "es" if code in _MISREAD_SPANISH else code
    except LangDetectException:
        return "unknown"


def filter_node(state: PipelineState) -> PipelineState:
    raw = state["raw_articles"]
    passed: list[dict] = []
    discarded = 0
    expired = 0
    lang_discarded = 0

    for article in raw:
        text_for_lang = f"{article.get('title', '')} {article.get('summary', '')}".strip()

        lang = detect_language(text_for_lang)
        article["idioma_detectado"] = lang

        if lang not in SUPPORTED_LANGUAGES:
            lang_discarded += 1
            logger.info(
                "lang_discarded lang=%s title=%s source=%s",
                lang, article["title"][:60], article.get("source", ""),
            )
            continue

        if not _is_within_age_limit(article.get("published", ""), MAX_NEWS_AGE_HOURS):
            expired += 1
            logger.debug("expired title=%s published=%s", article["title"][:60], article.get("published", ""))
            continue

        text = f"{article['title']} {article['summary']}"
        score, matched = _score_article(text)

        if score >= RELEVANCE_THRESHOLD:
            article["relevance_score"] = round(score, 3)
            article["matched_categories"] = matched
            passed.append(article)
        else:
            discarded += 1
            logger.debug("discarded title=%s score=%.2f", article["title"][:60], score)

    state["filtered_articles"] = passed
    state["discarded_count"] = discarded
    state["expired_count"] = expired
    state["language_discarded_count"] = lang_discarded

    logger.info(
        "filter_node passed=%d discarded=%d expired=%d lang_discarded=%d threshold=%.2f",
        len(passed), discarded, expired, lang_discarded, RELEVANCE_THRESHOLD,
    )
    return state
