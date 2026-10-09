# Flujo de trabajo — Oil Sentiment Pipeline

Documento del recorrido completo de ejecución: desde `python main.py` hasta que el análisis
termina y se persisten los resultados.

## Vista general

El proyecto es un pipeline construido con **LangGraph** (`graph.py`) que recolecta noticias
sobre petróleo, las filtra por relevancia e idioma, las resume y clasifica con un LLM local
(**Ollama / Qwen3.5:9B**), y agrega los resultados en una señal de sentimiento de mercado
(bullish/bearish). El estado fluye entre nodos como un diccionario tipado (`PipelineState`,
definido en `state.py`).

```
python main.py
      │
      ▼
build_graph()  (graph.py)
      │
      ▼
graph.invoke({})
      │
      ▼
 fetch ──▶ filter ──┬──▶ summarize ──▶ score ──▶ aggregate ──▶ END
                     │
                     └──▶ END   (si no quedan artículos relevantes)
      │
      ▼
print_report()  +  NewsCache.record_run()  +  output.json
```

### Diagrama del pipeline

```mermaid
flowchart TD
    Start(["python main.py"]) --> Build["build_graph()\ngraph.py"]
    Build --> Invoke["graph.invoke({})"]

    Invoke --> Fetch["fetch\nnodes/fetcher.py\nRSS x24 feeds → raw_articles"]
    Fetch --> Filter["filter\nnodes/filter.py\nidioma + antigüedad + relevancia"]

    Filter --> Cond{"¿quedan\nfiltered_articles?"}
    Cond -- no --> End(["END"])
    Cond -- sí --> Summarize["summarize\nnodes/summarizer.py\nOllama: resumen JSON"]

    Summarize --> Score["score\nnodes/scorer.py\ndedup SQLite + Ollama: sentimiento"]
    Score --> Aggregate["aggregate\nnodes/aggregator.py\nscore ponderado + señal"]
    Aggregate --> End

    End --> Report["print_report()"]
    Report --> Cache["NewsCache.record_run()\n→ news_cache.db (run_history)"]
    Cache --> Output["output.json\n(final_state completo)"]
    Output --> Done(["Fin"])

    Score -.->|"store() por artículo"| DB[("news_cache.db\nanalyzed_news")]
    Score -.->|"is_duplicate()"| DB
```

---

## 1. Arranque (`main.py`)

1. Se configura `logging` a stdout con timestamps (`HH:MM:SS`).
2. `build_graph()` construye y compila el `StateGraph` de LangGraph.
3. `graph.invoke({})` ejecuta el pipeline completo con un estado inicial vacío; LangGraph va
   pasando el `PipelineState` de nodo en nodo, cada uno mutando y devolviendo el mismo dict.
4. Al terminar:
   - `print_report(final_state)` imprime un reporte de consola con conteos, señal agregada,
     score, desglose por idioma/feed/sentimiento y los "top drivers".
   - Se calcula `sentiment_breakdown` (conteo por etiqueta) y se guarda la corrida en SQLite
     vía `NewsCache.record_run(...)` (tabla `run_history`).
   - Se vuelca el `final_state` completo a `output.json`.

---

## 2. Nodo `fetch` (`nodes/fetcher.py`)

**Entrada:** estado vacío. **Salida:** `raw_articles` + reinicio de todos los contadores.

- Recorre `RSS_FEEDS` (`feeds.py`, 24 fuentes: petróleo/energía en inglés y español, y medios
  geopolíticos como Al Jazeera).
- Por cada feed:
  - Comprueba si está deshabilitado por *cooldown* (`_is_feed_available`). Un feed que falla
    `FEED_RETRY_MAX_FAILURES` veces (3) queda inhabilitado `FEED_RETRY_COOLDOWN_HOURS` horas (6),
    con reintento automático al expirar el cooldown.
  - Descarga el RSS con `requests` (timeout 15s, `User-Agent` propio) y lo parsea con
    `feedparser`.
  - Toma como máximo `MAX_ARTICLES_PER_FEED` (5) entradas por feed.
  - Normaliza cada entrada a un dict `Article` con campos vacíos/por defecto (score, sentimiento,
    idioma, etc. se completan en fases posteriores).
  - Si la petición falla, incrementa el contador de fallos del feed (`_record_feed_failure`).
- Inicializa `run_timestamp` (UTC ISO) y resetea `filtered_articles`, `scored_articles` y todos
  los contadores (`discarded_count`, `duplicate_count`, `expired_count`,
  `language_discarded_count`) a cero/vacío.

---

## 3. Nodo `filter` (`nodes/filter.py`)

**Entrada:** `raw_articles`. **Salida:** `filtered_articles` + contadores de descarte.

Por cada artículo, se aplican tres filtros en orden (cualquiera que falle descarta el artículo):

1. **Idioma** — `langdetect` detecta el idioma de `title + summary`. Solo se aceptan
   `SUPPORTED_LANGUAGES = ("en", "es")`; el resto incrementa `language_discarded_count`.
2. **Antigüedad** — se parsea la fecha `published`; si supera `MAX_NEWS_AGE_HOURS` (24h) se
   descarta como `expired`. Si la fecha no se puede parsear, se conserva el artículo (fail-open).
3. **Relevancia temática** — `_score_article` usa listas de términos de `wordlist.py`:
   - `OIL_DIRECT` (petróleo, WTI, Brent, OPEC, barril, etc.) → si hay match directo, score = 1.0.
   - Si no hay match directo, se evalúan categorías secundarias con pesos decrecientes:
     `OIL_GEOPOLITICAL` (0.75), `OIL_DISASTERS_WEATHER` (0.8), `OIL_SUPPLY_CHAIN` (0.65),
     `OIL_MACRO_ECONOMY` (0.6). Se toma el score más alto entre las categorías que matchean.
   - Los términos se buscan con regex de límites de palabra "seguros" (soportan símbolos como
     `OPEC+`).
   - Solo pasan artículos con `score >= RELEVANCE_THRESHOLD` (0.6); el resto se descarta
     (`discarded_count`).

**Nodo condicional** (`graph.py: _has_articles`): si `filtered_articles` queda vacío, el grafo
salta directo a `END` sin pasar por `summarize/score/aggregate` (evita llamadas innecesarias al
LLM).

---

## 4. Nodo `summarize` (`nodes/summarizer.py`)

**Entrada:** `filtered_articles`. **Salida:** mismos artículos + `llm_summary`.

- Para cada artículo filtrado, llama a Ollama (`POST /api/chat`, modelo `qwen3.5:9b`,
  `temperature=0`, `think=False`) con un prompt de sistema que pide un resumen JSON
  (`{"summary": "..."}`) de máximo 80 palabras, enfocado en el impacto sobre oferta/demanda/precio
  del petróleo, respetando el idioma original del artículo.
- Limpia la respuesta si viene envuelta en ```` ```json ```` y parsea el JSON.
- Si falla la llamada o el parseo, hace *fallback*: usa los primeros 300 caracteres del
  `summary` original como `llm_summary`.

---

## 5. Nodo `score` (`nodes/scorer.py`)

**Entrada:** `filtered_articles`. **Salida:** `scored_articles` + `duplicate_count`.

1. **Deduplicación** — se calcula `article_hash = sha256(title|url)` y se consulta
   `NewsCache.is_duplicate()` contra la tabla SQLite `analyzed_news` (`news_cache.db`). Si el
   artículo ya fue analizado en una corrida anterior, se descarta silenciosamente (cuenta como
   duplicado).
2. **Clasificación de sentimiento** (`score_article`) — llama a Ollama (mismo modelo, prompt de
   sistema estricto: responder solo una etiqueta de `bullish | medium bullish | neutral |
   medium bearish | bearish`, sin explicación):
   - **Intento 1** con `temperature=0`.
   - Si la respuesta no produce una etiqueta válida tras `clean_label()` (limpieza de tags
     `<think>`, puntuación, etc.), se hace **intento 2** con `temperature=0.1`.
   - Si ambos intentos fallan o hay timeout/excepción, se cae a `"neutral"` como fallback seguro,
     marcando `success=False` (y por tanto **no** se cachea ese resultado).
3. Se mapea la etiqueta a un valor numérico (`SENTIMENT_VALUE_MAP`: bearish=-2 … bullish=+2) y se
   infiere `impact_level` (`high` si |valor|=2, `medium` si |valor|=1, `low` si neutral).
4. Si la clasificación tuvo éxito, se guarda en `NewsCache.store()` (tabla `analyzed_news`) para
   que no vuelva a analizarse en corridas futuras.
5. Se acumulan latencia total y conteo de reintentos para logging.
6. `duplicate_count = artículos_filtrados - artículos_puntuados`.

> Si **todos** los artículos filtrados resultan duplicados, `scored_articles` queda vacío. El
> pipeline sigue hacia `aggregate`, pero `main.py` lo reporta como **"NO NEW DATA"** en vez de
> mostrar una señal neutral engañosa.

---

## 6. Nodo `aggregate` (`nodes/aggregator.py`)

**Entrada:** `scored_articles`. **Salida:** `aggregate_signal`, `aggregate_score`, `top_drivers`.

- Si no hay artículos puntuados: señal `neutral`, score `0.0`, sin drivers.
- En caso contrario, calcula un **promedio ponderado** del `sentiment_score` de cada artículo,
  usando `IMPACT_WEIGHT` (`high=1.5, medium=1.0, low=0.5`) como peso, y recorta el resultado al
  rango `[-2, 2]`.
- Convierte el score a una señal categórica (`_aggregate_to_signal`):
  - `> 1.5` → bullish · `> 0.5` → medium bullish · `< -1.5` → bearish · `< -0.5` → medium bearish
    · resto → neutral.
- Calcula **top drivers**: los hasta 5 artículos de `impact_level == "high"` con mayor
  `|sentiment_score|`, formateados como `[SENTIMENT] título (fuente)`.

---

## 7. Cierre en `main.py`

Al volver de `graph.invoke()` con el `final_state` completo:

1. `print_report()` imprime en consola el resumen legible (timestamp, conteos, señal, score,
   desglose por idioma/feed/sentimiento, drivers y el detalle de cada artículo puntuado).
2. Se guarda la corrida en `run_history` (SQLite, vía `NewsCache.record_run`) con todos los
   contadores y el desglose de sentimientos — esto alimenta el histórico para graficar tendencias.
3. Se escribe `output.json` con el `final_state` completo (incluye todos los artículos crudos,
   filtrados y puntuados) — sirve como snapshot detallado de la corrida.
4. Fin de la ejecución.

---

## 8. Análisis posterior (opcional, fuera del pipeline principal)

`plot_history.py` es un script independiente que lee `news_cache.db` → tabla `run_history` y
genera `sentiment_history.png`: un panel superior con la evolución del score agregado en el
tiempo (área rellena divergente azul/rojo) y un panel inferior con barras apiladas de la mezcla de
sentimientos por corrida. Excluye corridas sin artículos nuevos (`analyzed_articles == 0`) para no
distorsionar la serie. No se ejecuta automáticamente desde `main.py`; se corre manualmente:

```bash
python plot_history.py [--db ruta.db] [--output out.png] [--show]
```

---

## Resumen de persistencia

| Artefacto              | Cuándo se escribe        | Contenido                                   |
|------------------------|---------------------------|----------------------------------------------|
| `news_cache.db` (`analyzed_news`) | En `score` node, por artículo exitoso | Hash, título, fuente, sentimiento (dedup entre corridas) |
| `news_cache.db` (`run_history`)   | Al final de `main.py`     | Snapshot agregado de cada corrida completa   |
| `output.json`           | Al final de `main.py`     | Estado completo de la última corrida          |
| `sentiment_history.png` | Manual (`plot_history.py`) | Gráfico histórico de tendencia de sentimiento |

## Dependencias externas en tiempo de ejecución

- **Ollama** corriendo en `http://localhost:11434` con el modelo `qwen3.5:9b` descargado
  (usado por `summarize` y `score`).
- Acceso a internet para los 24 feeds RSS de `feeds.py`.
- SQLite local (`news_cache.db`, creado automáticamente si no existe).
