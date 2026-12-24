OIL_DIRECT = {
    "name": "OIL_DIRECT",
    "terms": [
        "oil", "crude oil", "crude", "WTI", "Brent", "OPEC", "OPEC+",
        "petroleum", "petróleo", "oil price", "oil market",
        "oil production", "oil supply", "oil demand", "oil inventory",
        "barrel", "bbls", "refinery", "refineries", "gasoline", "diesel", "fuel oil",
        "natural gas", "LNG", "pipeline", "upstream", "downstream",
        "oil field", "oilfield", "shale", "fracking", "EIA", "IEA",
        "Strategic Petroleum Reserve", "SPR", "energy market",
        "oil rig", "tanker", "supertanker", "VLCC", "energy prices",
        "oil exports", "oil imports", "oil output", "oil stockpile",
        "oil futures", "oil rally", "oil slump", "oil crash",
        "OPEP", "OPEP+", "crudo", "barril", "refinería", "gasolina", "diésel",
        "gas natural", "oleoducto", "petrolero", "petrolera", "gasóleo",
    ],
    "weight": 1.0,
}

OIL_GEOPOLITICAL = {
    "name": "OIL_GEOPOLITICAL",
    "terms": [
        "war", "warfare", "airstrike", "air strike", "missile attack",
        "bombing", "military operation", "invasion", "offensive",
        "ceasefire", "armed conflict", "insurgency", "coup",
        "sanctions", "embargo", "export ban", "trade restriction",
        "tariff", "import ban", "energy sanctions", "asset freeze",
        "nationalization", "energy policy",
        "Middle East", "Persian Gulf", "Strait of Hormuz", "Hormuz",
        "Gulf of Mexico", "North Sea", "Caspian", "Libya", "Nigeria",
        "Venezuela", "Iraq", "Iran", "Saudi Arabia", "Kuwait",
        "UAE", "Russia", "Kazakhstan", "Azerbaijan", "Angola",
        "Permian Basin", "Eagle Ford", "Bakken",
        "geopolitical tension", "geopolitical risk", "proxy war",
        "Ormuz", "Oriente Medio", "Oriente Próximo", "Irán", "Irak",
        "Arabia Saudita", "Arabia Saudí", "Rusia", "sanciones", "guerra",
        "nuclear deal", "drone attack", "Houthi", "Red Sea attack",
    ],
    "weight": 0.75,
}

OIL_MACRO_ECONOMY = {
    "name": "OIL_MACRO_ECONOMY",
    "terms": [
        "GDP growth", "recession", "economic slowdown", "industrial output",
        "manufacturing PMI", "China demand", "emerging markets",
        "global trade", "freight", "shipping rates",
        "US dollar", "USD index", "DXY", "dollar strength",
        "interest rate", "Fed rate", "Federal Reserve", "FOMC",
        "inflation", "CPI", "stagflation",
        "commodity market", "futures market", "hedge fund",
        "speculative position", "COT report", "short squeeze",
        "energy consumption", "demand outlook", "supply glut",
        "energy crisis", "fuel shortage", "power crunch",
    ],
    "weight": 0.6,
}

OIL_DISASTERS_WEATHER = {
    "name": "OIL_DISASTERS_WEATHER",
    "terms": [
        "hurricane", "tropical storm", "cyclone", "typhoon",
        "earthquake", "tsunami", "flood", "wildfire", "blizzard",
        "extreme weather", "storm surge", "natural disaster",
        "pipeline explosion", "refinery fire", "oil spill",
        "tanker accident", "platform explosion", "rig collapse",
        "infrastructure attack", "sabotage", "power outage",
        "cold snap", "heat wave", "polar vortex", "energy demand surge",
        "force majeure", "production halt", "facility shutdown",
    ],
    "weight": 0.8,
}

OIL_SUPPLY_CHAIN = {
    "name": "OIL_SUPPLY_CHAIN",
    "terms": [
        "port congestion", "shipping disruption", "Suez Canal",
        "Panama Canal", "Red Sea", "Bab-el-Mandeb", "chokepoint",
        "supply disruption", "production cut", "output reduction",
        "inventory draw", "stockpile", "supply chain",
        "EV adoption", "electric vehicle", "renewable energy",
        "energy transition", "peak oil demand",
        "refining capacity", "crack spread", "distillate",
        "storage capacity", "floating storage", "contango", "backwardation",
    ],
    "weight": 0.65,
}

CATEGORIES = [
    OIL_DIRECT,
    OIL_GEOPOLITICAL,
    OIL_MACRO_ECONOMY,
    OIL_DISASTERS_WEATHER,
    OIL_SUPPLY_CHAIN,
]
