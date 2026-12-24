"""Datos de mercado: precios diarios y rango esperado del crudo segun el indice OVX."""
import logging
import statistics as st
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)

NEW_YORK = ZoneInfo("America/New_York")
SESSION_CLOSED = time(16, 30)
# Con 40 dias parecidos el limite "1 de cada 10" se cumplio en dias no vistos tanto
# con OVX bajo (9 %) como alto (10 %), en dos años hasta diciembre de 2026.
SIMILAR_DAYS = 40


def load_daily(symbol: str) -> dict[date, dict]:
    """Velas diarias de los ultimos dos años, desde Yahoo Finance."""
    resp = requests.get(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
        params={"interval": "1d", "range": "2y"},
        headers={"User-Agent": "Mozilla/5.0"}, timeout=20,
    )
    resp.raise_for_status()
    result = resp.json()["chart"]["result"][0]
    quote = result["indicators"]["quote"][0]
    bars = {}
    for i, t in enumerate(result["timestamp"]):
        bar = {k: quote[k][i] for k in ("open", "high", "low", "close")}
        if None not in bar.values():
            bars[datetime.fromtimestamp(t, timezone.utc).date()] = bar
    return bars


def expected_range(ovx: dict[date, dict], uso: dict[date, dict], now: datetime) -> dict | None:
    """Rango (maximo-minimo) de USO en la sesion que sigue al ultimo cierre del OVX.

    Mira que paso al dia siguiente de los SIMILAR_DAYS cierres con OVX mas parecido.
    Descarta la sesion de hoy si no termino: su cierre y su rango aun pueden cambiar.
    """
    local = now.astimezone(NEW_YORK)
    closed = [d for d in sorted(ovx.keys() & uso.keys())
              if d < local.date() or (d == local.date() and local.time() >= SESSION_CLOSED)]
    if len(closed) <= SIMILAR_DAYS:
        return None
    last = closed[-1]
    level = ovx[last]["close"]
    history = [(abs(ovx[before]["close"] / level - 1), 100 * (uso[after]["high"] / uso[after]["low"] - 1))
               for before, after in zip(closed, closed[1:])]
    ranges = [move for _, move in sorted(history)[:SIMILAR_DAYS]]
    levels = [ovx[d]["close"] for d in closed[-250:]]
    return {
        "ovx": round(level, 1),
        "ovx_date": last.isoformat(),
        "ovx_percentile": round(100 * sum(v < level for v in levels) / len(levels)),
        "typical_range_pct": round(st.median(ranges), 1),
        "high_range_pct": round(st.quantiles(ranges, n=10)[-1], 1),
        "similar_days": len(ranges),
    }


def current_volatility() -> dict | None:
    """Volatilidad esperada, o None si no hay datos: nunca debe frenar el reporte."""
    try:
        return expected_range(load_daily("^OVX"), load_daily("USO"), datetime.now(timezone.utc))
    except (requests.exceptions.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
        logger.warning("ovx_unavailable error=%s", exc)
        return None
