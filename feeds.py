# Medios que Google News incluye y no sirven. EnergyNow vuelve a publicar noticias de hace meses
# con la fecha de hoy (visto el 2026-12-24: "OPEC+ keeps output policy unchanged for October").
BLOCKED_OUTLETS = ("EnergyNow",)

RSS_FEEDS = [
    # --- Oil & Energy (English) - estables ---
    {"name": "OilPrice.com",          "url": "https://oilprice.com/rss/main"},
    {"name": "Rigzone",               "url": "https://www.rigzone.com/news/rss/rigzone_latest.aspx"},
    {"name": "EIA Today in Energy",   "url": "https://www.eia.gov/rss/todayinenergy.xml"},
    {"name": "EIA Press",             "url": "https://www.eia.gov/rss/press_rss.xml"},
    {"name": "EIA Gas & Diesel",      "url": "https://www.eia.gov/petroleum/gasdiesel/includes/gas_diesel_rss.xml"},
    {"name": "MarketWatch",           "url": "https://feeds.marketwatch.com/marketwatch/topstories"},
    {"name": "CNBC Energy",           "url": "https://www.cnbc.com/id/19836768/device/rss/rss.html"},
    {"name": "World Oil",             "url": "https://www.worldoil.com/rss?feed=news"},
    {"name": "Hellenic Shipping Oil", "url": "https://www.hellenicshippingnews.com/category/oil-energy/feed/"},
    {"name": "Offshore Engineer",     "url": "https://www.oedigital.com/rss"},
    {"name": "Investing.com Oil",     "url": "https://www.investing.com/rss/news_25.rss"},

    # Hablan de muchos temas: "only_oil" toma solo los titulares que nombran petroleo o energia.
    # Dan el texto completo de noticias que en Google News llegan solo como titular.
    {"name": "FXEmpire",              "limit": 10, "only_oil": True, "url": "https://www.fxempire.com/api/v1/en/articles/rss/forecasts"},
    {"name": "FXStreet ES",           "limit": 10, "only_oil": True, "url": "https://www.fxstreet.es/rss/news"},
    {"name": "investingLive",         "limit": 10, "only_oil": True, "url": "https://investinglive.com/feed/"},
    {"name": "MarineLink",            "only_oil": True, "url": "https://www.marinelink.com/news/rss"},
    {"name": "gCaptain",              "only_oil": True, "url": "https://gcaptain.com/feed/"},

    # --- Geopolitical (event-driven) ---
    {"name": "Al Jazeera",            "url": "https://www.aljazeera.com/xml/rss/all.xml"},
    {"name": "Middle East Eye",       "url": "https://www.middleeasteye.net/rss"},

    # --- Google News (robusto, sin bloqueo) ---
    # Aqui esta casi todo lo que habla de crudo, por eso llevan un "limit" mayor. Son temas
    # generales a proposito: buscar "Hormuz" o "refinery" trae sobre todo ataques e incendios,
    # y la señal saldria alcista solo por la busqueda. "no_prices" descarta los titulares que
    # cuentan el precio: hay muchos mas que hechos y ocuparian todo el "limit".
    {"name": "GNews Supply",          "limit": 20, "no_prices": True, "url": "https://news.google.com/rss/search?q=oil+production+OR+exports+OR+shipments+when:1d&hl=en-US&gl=US&ceid=US:en"},
    {"name": "GNews Sanctions",       "limit": 20, "no_prices": True, "url": "https://news.google.com/rss/search?q=oil+sanctions+Russia+OR+Iran+OR+Venezuela+when:1d&hl=en-US&gl=US&ceid=US:en"},
    {"name": "GNews OPEC",            "limit": 10, "no_prices": True, "url": "https://news.google.com/rss/search?q=OPEC+oil+output+when:1d&hl=en-US&gl=US&ceid=US:en"},
    {"name": "GNews Demand",          "limit": 10, "no_prices": True, "url": "https://news.google.com/rss/search?q=oil+demand+China+OR+IEA+OR+forecast+when:1d&hl=en-US&gl=US&ceid=US:en"},
    {"name": "GNews Inventories",     "limit": 10, "no_prices": True, "url": "https://news.google.com/rss/search?q=crude+inventories+OR+stockpiles+EIA+API+when:1d&hl=en-US&gl=US&ceid=US:en"},
    {"name": "GNews WTI Brent",       "limit": 15, "url": "https://news.google.com/rss/search?q=WTI+OR+Brent+crude+oil+when:1d&hl=en-US&gl=US&ceid=US:en"},
    {"name": "GNews Petroleo ES",     "limit": 15, "url": "https://news.google.com/rss/search?q=precio+petroleo+crudo+when:1d&hl=es-419&gl=US&ceid=US:es-419"},

    # --- Español ---
    {"name": "Expansion Energia",     "url": "https://www.expansion.com/rss/empresas/energia.xml"},

    # Retirados 2026-12 porque ya no entregan RSS: API News (404), Bolsamania (404),
    # El Economista (403), Upstream Online (devuelve HTML). GNews Gold: ninguna afectaba al crudo.
]
