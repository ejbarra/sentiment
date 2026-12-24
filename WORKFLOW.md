# Flujo de trabajo — Oil Sentiment Pipeline

Documento del recorrido completo de ejecución: desde `uv run main.py` hasta que el análisis
termina y se persisten los resultados.

## Vista general

El proyecto es un pipeline construido con **LangGraph** (`graph.py`) que recolecta noticias
sobre petróleo, las filtra por relevancia e idioma, las resume y clasifica con un LLM local
(**Ollama**, modelo definido en `config.py`), y agrega los resultados en una señal de sentimiento de mercado
(bullish/bearish). El estado fluye entre nodos como un diccionario tipado (`PipelineState`,
definido en `state.py`).

```
uv run main.py
      │
      ▼
build_graph()  (graph.py)
      │
      ▼
run_pipeline()
      │
      ▼
 fetch ──▶ filter ──▶ dedup ──┬──▶ summarize ──▶ score ──▶ read ──▶ group ──▶ aggregate ──▶ END
                               │
                               └──▶ END   (si no quedan artículos nuevos)
      │
      ▼
print_report()  +  NewsCache.record_run()  +  output.json
```

### Diagrama del pipeline

```mermaid
flowchart TD
    Start(["uv run main.py"]) --> Build["build_graph()\ngraph.py"]
    Build --> Invoke["graph.invoke({})"]

    Invoke --> Fetch["fetch\nnodes/fetcher.py\nfeeds RSS → raw_articles"]
    Fetch --> Filter["filter\nnodes/filter.py\nidioma + antigüedad + relevancia"]

    Filter --> Dedup["dedup\nnodes/dedup.py\nya analizados + titulares repetidos"]
    Dedup --> Cond{"¿quedan\nfiltered_articles?"}
    Cond -- no --> End(["END"])
    Cond -- sí --> Summarize["summarize\nnodes/summarizer.py\nOllama: solo textos largos"]

    Summarize --> Score["score\nnodes/scorer.py\nOllama: sentimiento + razón"]
    Score --> Read["read\nnodes/reader.py\ntexto para leer en el reporte"]
    Read --> Group["group\nnodes/grouper.py\nnoticias del mismo hecho"]
    Group --> Aggregate["aggregate\nnodes/aggregator.py\nscore ponderado + señal"]
    Aggregate --> End

    End --> Report["print_report()"]
    Report --> Cache["NewsCache.record_run()\n→ news_cache.db (run_history)"]
    Cache --> Output["output.json\n(final_state completo)"]
    Output --> Done(["Fin"])

    Score -.->|"store() por artículo"| DB[("news_cache.db\nanalyzed_news")]
    Dedup -.->|"is_duplicate()"| DB
```

---

## 1. Arranque (`main.py`)

1. El detalle técnico (`logging`) va a `last_run.log`; en la terminal solo salen los avisos y en
   qué fase va. Con `--last` se vuelve a mostrar el último reporte y con `--open N` se abre el
   artículo N en el navegador; ninguna de las dos ejecuta el pipeline.
2. `build_graph()` construye y compila el `StateGraph` de LangGraph.
3. `run_pipeline()` ejecuta el pipeline completo con un estado inicial vacío; LangGraph va
   pasando el `PipelineState` de nodo en nodo, cada uno mutando y devolviendo el mismo dict.
4. Al terminar:
   - `print_report(final_state)` (`report.py`) imprime las noticias y, al final, los conteos y la
     señal.
   - Se calcula `sentiment_breakdown` (conteo por etiqueta) y se guarda la corrida en SQLite
     vía `NewsCache.record_run(...)` (tabla `run_history`).
   - Se vuelca el `final_state` completo a `output.json`.

---

## 2. Nodo `fetch` (`nodes/fetcher.py`)

**Entrada:** estado vacío. **Salida:** `raw_articles` + reinicio de todos los contadores.

- Descarga en paralelo `RSS_FEEDS` (`feeds.py`: petróleo/energía en inglés y español, y medios
  geopolíticos como Al Jazeera).
- Por cada feed:
  - Comprueba si está deshabilitado por *cooldown* (`_is_feed_available`). Un feed que falla
    `FEED_RETRY_MAX_FAILURES` veces (3) queda inhabilitado `FEED_RETRY_COOLDOWN_HOURS` horas (6),
    con reintento automático al expirar el cooldown.
  - Descarga el RSS con `requests` (timeout 15s, `User-Agent` propio) y lo parsea con
    `feedparser`.
  - Normaliza la fecha a UTC (si el feed no la da, la busca en la URL), ordena de más nueva a más
    vieja y toma como máximo `MAX_ARTICLES_PER_FEED` (5) entradas por feed, o el `limit` propio
    del feed. Con `only_oil` toma solo los titulares que nombran petróleo o energía, y descarta
    los medios de `BLOCKED_OUTLETS`, que republican noticias viejas con fecha de hoy.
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

**Duplicados** (`nodes/dedup.py`): antes de usar el LLM se quitan los artículos ya guardados en
`analyzed_news` (hash de título + URL) y los titulares casi iguales (`TITLE_SIMILARITY`) de la misma
corrida o de las últimas 24 horas.

**Nodo condicional** (`graph.py: _has_articles`): si `filtered_articles` queda vacío, el grafo
salta directo a `END` sin pasar por `summarize/score/aggregate` (evita llamadas innecesarias al
LLM).

---

## 4. Nodo `summarize` (`nodes/summarizer.py`)

**Entrada:** `filtered_articles`. **Salida:** mismos artículos + `llm_summary`.

- Limpia el HTML del texto. Si tiene menos de `SUMMARIZE_MIN_CHARS` caracteres se usa tal cual.
- Los textos más largos se resumen con Ollama (JSON `{"summary": "..."}`, máximo 80 palabras).
- Si falla la llamada, usa el comienzo del texto original.

---

## 5. Nodo `score` (`nodes/scorer.py`)

**Entrada:** `filtered_articles`. **Salida:** `scored_articles` + `failed_count`.

1. `score_article` pide a Ollama la etiqueta y una razón breve. El prompt define el sentimiento como
   **efecto sobre el precio del crudo**, no como noticia buena o mala: un ataque a petroleros es
   `bullish`. El formato JSON y las cinco etiquetas válidas se imponen con un esquema.
   Antes de la etiqueta el modelo indica por qué vía afecta al crudo (`supply`, `demand`,
   `price report` o `none`); con `none` la etiqueta es siempre `neutral`
   y la noticia no cuenta en ninguna señal, aunque aparece en el reporte. Así no toman dirección
   las noticias de gas, oro, contratos de empresas o política ajena al petróleo.
2. Si la respuesta no es válida o hay un error, reintenta una vez con `temperature=0.1`.
3. Si vuelve a fallar, el artículo **se excluye** de la señal, se cuenta en `failed_count` y no se
   cachea, así que la próxima corrida lo reintenta. Un fallo nunca se convierte en `neutral`.
4. La etiqueta se convierte en valor (`SENTIMENT_VALUE_MAP`, -2 a +2) y en `impact_level` (`high` si
   |valor|=2, `medium` si 1, `low` si neutral), y se guarda en `analyzed_news`.

> `main.py` comprueba antes de empezar que Ollama responde y que el modelo está instalado; si no,
> termina con un mensaje y no registra la corrida.


### Nodo `read` (`nodes/reader.py`)

Prepara `reading`, el texto que se lee en el reporte. No influye en el sentimiento ni en la señal.

1. Descarga la página original si `robots.txt` lo permite. Los enlaces de Google News no llevan al
   artículo, así que de esas noticias solo hay titular.
2. Si la noticia afecta al crudo, el modelo la resume en 100-150 palabras. Si el resumen trae una
   cifra que no está en el artículo, se descarta y se usa el comienzo del texto.
3. Las demás muestran el comienzo del artículo (`READING_LEAD_CHARS`), o el texto del RSS.

---

## 5b. Nodo `group` (`nodes/grouper.py`)

**Entrada:** las noticias de las últimas 24 horas en `analyzed_news`. **Salida:** su `event_id`.

1. `bge-m3` convierte cada titular en un vector. Las noticias con similitud de al menos
   `EVENT_CANDIDATE_SIMILARITY` son solo candidatas: textos parecidos pueden contar hechos opuestos.
2. El modelo principal decide si es el mismo hecho, comparando con la primera noticia de cada uno
   (hasta 3 candidatos). Nunca se unen noticias de dirección opuesta.
3. Si algo falla, las noticias quedan sin agrupar, cuentan por separado y la próxima corrida lo reintenta.

---

## 6. Nodo `aggregate` (`nodes/aggregator.py`)

**Entrada:** `scored_articles`. **Salida:** `aggregate_signal`, `aggregate_score`, `top_drivers`.

- Si no hay artículos puntuados: señal `no data`, score `0.0`, sin drivers.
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

Al volver de `graph.invoke()` con el `final_state` completo, `market.py` agrega
`market_volatility`: el último cierre del índice OVX y el rango esperado de USO en la sesión
siguiente. Si Yahoo Finance no responde queda en `None` y el reporte sigue.

También agrega `rolling`, la **señal de 24 horas**: `NewsCache.recent()` lee de `analyzed_news` todo
lo publicado en las últimas `ROLLING_WINDOW_HOURS` horas y `rolling_signal()` lo promedia contando
**cada hecho una vez**, y reduce el peso a la mitad cada `ROLLING_HALF_LIFE_HOURS` horas.
Es la señal principal del reporte y se guarda en `run_history` (`signal_24h`, `score_24h`,
`articles_24h`, `events_24h`). Después:

1. `print_report()` imprime cada artículo con su texto completo, sin cortar, y al final conteos,
   señal, drivers y movimiento esperado.
2. Se guarda la corrida en `run_history` (SQLite, vía `NewsCache.record_run`) con todos los
   contadores y el desglose de sentimientos — esto alimenta el histórico para graficar tendencias.
3. Si hubo noticias nuevas, se escribe `output.json` con el `final_state` completo (incluye todos los artículos crudos,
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
uv run plot_history.py [--db ruta.db] [--output out.png] [--show]
```

---

## Resumen de persistencia

| Artefacto              | Cuándo se escribe        | Contenido                                   |
|------------------------|---------------------------|----------------------------------------------|
| `news_cache.db` (`analyzed_news`) | En `score` node, por artículo exitoso | Hash, título, fuente, sentimiento (dedup entre corridas) |
| `news_cache.db` (`run_history`)   | Al final de `main.py`     | Snapshot agregado de cada corrida completa   |
| `output.json`           | Al final de `main.py`     | Estado completo de la última corrida con noticias nuevas |
| `sentiment_history.png` | Manual (`plot_history.py`) | Gráfico histórico de tendencia de sentimiento |

## Dependencias externas en tiempo de ejecución

- **Ollama** corriendo en `http://localhost:11434` con el modelo de `config.py` descargado
  (usado por `summarize`, `score`, `read` y `group`).
- Acceso a internet para los feeds RSS de `feeds.py`.
- SQLite local (`news_cache.db`, creado automáticamente si no existe).
