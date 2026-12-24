# oil_sentiment

Multi-agent sentiment analyzer for crude oil news using LangGraph + Ollama.

## Stack

- LangGraph — orchestration
- Ollama (qwen3.5:9b) — sentiment scoring, and summaries of long articles
- feedparser — RSS ingestion
- uv — Python version, dependencies and environment

## Setup

```bash
uv sync
```

This creates `.venv` with the Python version in `.python-version` and the exact package
versions in `uv.lock`. There is no need to activate it: `uv run` uses it.

Ollama must be running locally with the model pulled:

```bash
ollama pull qwen3.5:9b
ollama pull bge-m3              # groups articles about the same event
ollama serve
```

## Run

```bash
uv run main.py
uv run plot_history.py   # chart of past runs
```

Output is printed to stdout and written to `data/output.json`. Everything the program generates
is in `data/`, which Git ignores: copy that folder to keep or move your history.

## Pipeline

```
fetch → filter → dedup → summarize → score → read → group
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
| score | nodes/scorer.py | LLM sentiment (effect on crude price) + reason per article; `nodes/sign_check.py` double-checks the direction |
| read | nodes/reader.py | Text to read in the report: summary of the original article |
| group | nodes/grouper.py | Joins articles about the same event, across runs and languages |

## Configuration

Edit `config.py` to change model, threshold, or feed limits.
Edit `wordlist.py` to add/remove terms per category.
Edit `feeds.py` to add/remove RSS sources.

## Reading the news

The report lists the articles first and the signal at the end, where the terminal stops.
Articles that affect crude come first, with a summary of 100 to 150 words written from the
original page; a summary with a figure that is not in the article is replaced by the start of
the article. The rest show how the article begins. Google News only gives the headline, so
those have no summary.

```bash
uv run main.py --open 7           # open article 7 of the last run in the browser
uv run main.py --last             # show the last report that had news again
uv run main.py --last | less      # page by page
```

Pages are only read when the site's `robots.txt` allows it. This text does not change the
sentiment, which is still decided from the headline and the feed text. Technical detail of the
last run is in `data/last_run.log`.

## How much news

Each feed gives at most 5 articles unless `feeds.py` sets its own `limit`. On 2026-12-24, with
8 random articles the 24 h score moved ±0.65 depending on which ones came up; with 40, ±0.28.
The Google News searches are general on purpose: a search for Hormuz or refineries returns
mostly attacks and fires, and the signal would lean bullish because of the search. Most headlines
only tell what the price did, so some searches skip them (`no_prices`) to leave room for events.

## Output signal

| Score range | Signal |
|---|---|
| > +1.5 | BULLISH |
| +0.5 to +1.5 | MEDIUM BULLISH |
| -0.5 to +0.5 | NEUTRAL |
| -1.5 to -0.5 | MEDIUM BEARISH |
| < -1.5 | BEARISH |
| no articles scored | NO DATA |

### Events and price are separate

"Oil falls 3%" describes something that already happened: adding it to the events would make the
signal repeat the price. The report gives two readings of the last 24 h:

- **Supply and demand**: what is happening (attacks, sanctions, output, inventories). This is the
  main signal, and the one saved for `plot_history.py`.
- **Price**: the last WTI price, how much it moved, and the headlines that tell it.

A headline that mentions a price move goes to the price part even if it gives a cause, as in "Oil
falls as Trump rules out strike". When an event is only told that way it is missing from the
first reading, so read both. The rule (`nodes/price_news.py`) sorted 106 of 107 hand-labeled
headlines correctly. Neither reading anticipated the price in the backtest.

### 24-hour signal

Both readings use every article published in the last 24 h, whichever run analyzed it, so
one new article does not decide the result and a run with nothing new still shows a signal.
Each event counts once, however many outlets report it, and loses half its weight every 12 h
after its newest article. These values, and the number of events below which the report warns
that the signal is unstable, are in `config.py`.

Articles with no effect on crude (gas, gold, company news...) are listed in the report but do
not count: as "neutral" they would pull the signal toward zero depending on how many there were
that day. A real neutral, such as "exports continue despite the attack", does count.

The model sometimes reasons that risk falls and still answers "bullish". A second, simpler question
(more or less crude available? price up or down?) catches most of these. When the two answers are
opposite, the article is shown as `DIRECTION UNCLEAR, NOT COUNTED`. On 156 new hand-labeled
headlines this left 1 reversed sign instead of 4 and dropped no correct one; on an earlier set of
114, 2 instead of 6, dropping 4 correct ones.

`bge-m3` proposes similar headlines and the main model decides whether they are the same
event. On 112 hand-labeled pairs from July 2026 it joined 28 of 40 correctly and 2 wrongly, so
some repeats remain. If `bge-m3` is missing, the report continues without grouping.

## Expected move

The report also shows the OVX index (the oil volatility the options market expects) and how
much USO, a fund that tracks WTI, moved within the day after the 40 closes with the most
similar OVX in the last two years. It says how much oil may move, not in which direction.
If the market data cannot be fetched, the report says so and continues.

## Switching models

Change `OLLAMA_MODEL` in `config.py`, or for a single run:

```bash
OIL_MODEL=qwen3.5:4b-q8_0 uv run main.py
```

The default needs about 7 GB of video memory together with `bge-m3`. `qwen3.5:4b-q8_0` uses
a little less and is faster, but gives a direction to many more articles that do not affect crude.

## Tests

```bash
uv run pytest
```

## Checking the signal against real prices

```bash
uv run backtest.py                # last 250 market days (first run takes ~50 min)
uv run backtest.py --report-only  # re-analyze what is already classified
```

Rebuilds the signal for each past day from the previous day's Google News headlines (the
archive gives only the date, so same-day headlines could leak the future), and compares it with WTI and with the USO/BNO funds before and after that
time. Results are cached in `backtest_data/` per model and prompt, so rerun it after changing
either one to see whether the change helped.

```bash
uv run backtest_volatility.py     # after backtest.py; does news anticipate HOW MUCH prices move?
```

Tests whether news volume or tone anticipates the size of the day's move beyond what recent
volatility and the OVX index already tell.

## Managing versions

Dependencies live in `pyproject.toml`; `uv.lock` pins the exact versions. Commit both.

| Task | Command |
|---|---|
| Add / remove a package | `uv add NAME` / `uv remove NAME` |
| Add a development tool | `uv add --dev NAME` |
| Upgrade everything within the allowed ranges | `uv lock --upgrade && uv sync` |
| Upgrade one package | `uv lock --upgrade-package NAME && uv sync` |
| See outdated packages | `uv tree --outdated --depth 1` |
| Raise the project version | `uv version --bump minor` |
