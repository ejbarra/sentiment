# oil_sentiment

Multi-agent sentiment analyzer for crude oil news using LangGraph + Ollama.

## Stack

- LangGraph — orchestration
- Ollama (llama3.2:3b) — summarization + sentiment scoring
- feedparser — RSS ingestion

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Ollama must be running locally with the model pulled:

```bash
ollama pull llama3.2:3b
ollama serve
```

## Run

```bash
python main.py
```

Output is printed to stdout and written to `output.json`.

## Pipeline

```
fetch → filter → summarize → score → aggregate
              ↓
          (no articles) → end
```

### Nodes

| Node | File | Description |
|---|---|---|
| fetch | nodes/fetcher.py | Downloads articles from RSS feeds |
| filter | nodes/filter.py | Two-layer wordlist filter with scoring |
| summarize | nodes/summarizer.py | LLM summary focused on oil market impact |
| score | nodes/scorer.py | LLM sentiment + impact level per article |
| aggregate | nodes/aggregator.py | Weighted average → final signal |

## Configuration

Edit `config.py` to change model, threshold, or feed limits.
Edit `wordlist.py` to add/remove terms per category.
Edit `feeds.py` to add/remove RSS sources.

## Output signal

| Score range | Signal |
|---|---|
| > +0.15 | BULLISH |
| < -0.15 | BEARISH |
| -0.15 to +0.15 | NEUTRAL |

## Switching to mistral:7b

In `config.py`:

```python
OLLAMA_MODEL = "mistral:7b"
```
