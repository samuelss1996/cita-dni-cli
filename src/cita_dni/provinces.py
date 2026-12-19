"""Búsqueda de provincias por código o nombre."""

from __future__ import annotations

import unicodedata

from .errors import UsageError
from .models import Province
from .provinces_data import PROVINCES

__all__ = ["PROVINCES", "Province", "find_province"]

_ALIASES = {
    "CORUNA": "15",
    "LA CORUNA": "15",
    "ALAVA": "01",
    "ALICANTE": "03",
    "BALEARES": "07",
    "CASTELLON": "12",
    "GERONA": "17",
    "GUIPUZCOA": "20",
    "LERIDA": "25",
    "ORENSE": "32",
    "VIZCAYA": "48",
    "TENERIFE": "38",
    "VALENCIA": "46",
}


def _norm(value: str) -> str:
    text = unicodedata.normalize("NFD", value.upper())
    return " ".join("".join(c for c in text if unicodedata.category(c) != "Mn").split())


def find_province(value: str) -> Province:
    """Acepta el código (15), el nombre (A Coruña, coruna) o un alias tradicional."""
    query = _norm(value)
    by_code = {p.code: p for p in PROVINCES}
    if query.isdigit():
        code = query.zfill(2)
        if code in by_code:
            return by_code[code]
    if query in _ALIASES:
        return by_code[_ALIASES[query]]
    exact = [p for p in PROVINCES if _norm(p.name) == query]
    if exact:
        return exact[0]
    partial = [p for p in PROVINCES if query in _norm(p.name)]
    if len(partial) == 1:
        return partial[0]
    raise UsageError(
        f"Provincia desconocida o ambigua: {value!r}.",
        hint="Consulta la lista con `cita-dni provinces`.",
        details={"candidates": [p.name for p in partial]} if partial else None,
    )
