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

    # --- Geopolitical (event-driven) ---
    {"name": "Al Jazeera",            "url": "https://www.aljazeera.com/xml/rss/all.xml"},
    {"name": "Middle East Eye",       "url": "https://www.middleeasteye.net/rss"},

    # --- Google News (robusto, sin bloqueo) ---
    {"name": "GNews Petroleo ES",     "url": "https://news.google.com/rss/search?q=petroleo+OPEP+when:1d&hl=es-419&gl=CL&ceid=CL:es-419"},
    {"name": "GNews WTI Brent",       "url": "https://news.google.com/rss/search?q=WTI+OR+Brent+crude+oil+when:1d&hl=en-US&gl=US&ceid=US:en"},
    {"name": "GNews Gold",            "url": "https://news.google.com/rss/search?q=gold+price+when:1d&hl=en-US&gl=US&ceid=US:en"},

    # --- Español ---
    {"name": "Expansion Energia",     "url": "https://www.expansion.com/rss/empresas/energia.xml"},

    # Retirados 2026-12 porque ya no entregan RSS: API News (404), Bolsamania (404),
    # El Economista (403), Upstream Online (devuelve HTML).
]
