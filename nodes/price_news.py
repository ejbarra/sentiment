"""Separa las noticias que cuentan un hecho de las que cuentan lo que hizo el precio.

"El petroleo cae 3 %" describe algo que ya ocurrio: sumada a los hechos, la señal repetiria
el precio. El clasificador lo indica con channel, pero marca como oferta titulares como "Oil
falls as Trump rules out strike"; por eso se mira tambien el titular.
"""
import re

PRICE_CHANNEL = "price report"

# "crude stocks rise" o "oil exports surge" hablan de barriles, no del precio.
_NOT_A_PRICE = (
    r"(?!(?:\W+(?:crude|oil))?\W+(?:stocks?\b(?!\s+market)|stockpiles?|inventor\w+|output|production|exports?|imports?|"
    r"suppl\w+|demand|tankers?|refiner\w+|flows?|shipments?|sanctions?|facilit\w+|fields?|"
    r"pipelines?|terminals?|spill|loadings?|products?|industry|companies|company|exporters?|"
    r"producers?|quotas?|sales|revenues?|leverage|reserves?|depots?|ports?|smuggling|psus))"
)
_CRUDE = rf"\b(?:oil|crude|brent|wti|usoil|petr[oó]leo|crudo)\b{_NOT_A_PRICE}"
_MOVE = (
    r"\b(?:ris(?:e|es|ing)|rose|falls?|falling|fell|jump\w*|surg\w+|slid(?:e|es|ing)?|slip\w*|drops?|dropp\w+|"
    r"gain\w*|climb\w*|settl\w+|stead(?:y|ies)|edg(?:e|es|ed|ing)|rall(?:y|ies|ied)|soar\w*|plung\w+|tumbl\w+|"
    r"sinks?|crash\w*|retreats?|rebounds?|drifts?|eas(?:es?|ed|ing)|dips?|dipped|holds?|tops?|hits?|nears?|"
    r"extends?|erases?|closes?|spikes?|declin\w+|wavers?|higher|lower|above|below|prices?|pricing|futures|forecasts?|outlook|"
    r"precios?|cotiza\w*|sube\w*|subi[oó]|baja\w*|baj[oó]|cae\w*|cay[oó]|retroced\w+|repunt\w+|avanz\w+|cierr\w+)\b"
)
_HEADLINE = re.compile(
    rf"{_CRUDE}.{{0,45}}?(?:{_MOVE}|\$\s?\d)"            # Brent slips, WTI near $80
    rf"|\b(?:prices? of|precios? del?) .{{0,12}}{_CRUDE}"  # precio del petroleo
    rf"|\b(?:higher|lower|pushes?|lifts?|sends?|sending) {_CRUDE}"
    rf"|{_CRUDE} (?:is |are )?(?:up|down)\b",              # oil down on Hormuz talks
    re.I,
)


def tells_price(title: str, channel: str = "") -> bool:
    """True si la noticia cuenta un movimiento, un nivel o un pronostico del precio del crudo."""
    return channel == PRICE_CHANNEL or bool(_HEADLINE.search(title.rsplit(" - ", 1)[0]))
