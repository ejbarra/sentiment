# oil_sentiment

Multi-agent sentiment analyzer for crude oil news using LangGraph + Ollama.

## Stack

- LangGraph — orchestration
- Ollama (qwen3.5:4b-q8_0) — sentiment scoring, and summaries of long articles
- feedparser — RSS ingestion

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Ollama must be running locally with the model pulled:

```bash
ollama pull qwen3.5:4b-q8_0
ollama serve
```

## Run

```bash
python main.py
```

Output is printed to stdout and written to `output.json`.

## Pipeline

```
fetch → filter → dedup → summarize → score → aggregate
                   ↓
          (no new articles) → end
```

### Nodes

| Node | File | Description |
|---|---|---|
| fetch | nodes/fetcher.py | Downloads articles from RSS feeds |
| filter | nodes/filter.py | Two-layer wordlist filter with scoring |
| dedup | nodes/dedup.py | Drops articles already analyzed and repeated headlines |
| summarize | nodes/summarizer.py | LLM summary, only for long articles |
| score | nodes/scorer.py | LLM sentiment (effect on crude price) + reason per article |
| aggregate | nodes/aggregator.py | Weighted average → final signal |

## Configuration

Edit `config.py` to change model, threshold, or feed limits.
Edit `wordlist.py` to add/remove terms per category.
Edit `feeds.py` to add/remove RSS sources.

## Output signal

| Score range | Signal |
|---|---|
| > +1.5 | BULLISH |
| +0.5 to +1.5 | MEDIUM BULLISH |
| -0.5 to +0.5 | NEUTRAL |
| -1.5 to -0.5 | MEDIUM BEARISH |
| < -1.5 | BEARISH |
| no articles scored | NO DATA |

## Switching models

Change `OLLAMA_MODEL` in `config.py`, or for a single run:

```bash
OIL_MODEL=qwen3.5:9b python main.py
```

## Tests

```bash
pip install pytest
python -m pytest
```
