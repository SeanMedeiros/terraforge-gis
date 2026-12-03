"""International Chronostratigraphic Chart units and CGMW colours (bundled table, see data/README.md)."""

from __future__ import annotations

import csv
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data" / "ics_chart.csv"
VERSION = "2026-06"
SOURCE = ("International Commission on Stratigraphy, International Chronostratigraphic Chart v2026-06 (linked data, "
          "CC BY 4.0); colours of the Commission for the Geological Map of the World")


@lru_cache(maxsize=1)
def units() -> list[dict]:
    with DATA.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for k in ("begin_ma", "end_ma"):
            r[k] = float(r[k]) if r[k] else None
        r["order"] = int(r["order"]) if r["order"] else None
    return rows


def _key(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(early)\b", "lower", s)
    s = re.sub(r"\b(late)\b", "upper", s)
    s = re.sub(r"\b(period|epoch|age|era|eon|system|series|stage)\b", "", s)
    return re.sub(r"[^a-z0-9]+", "", s)


@lru_cache(maxsize=1)
def _index() -> tuple[dict, dict]:
    by_name, by_code = {}, {}
    for u in units():
        for name in (u["name_en"], u["name_pt_br"], u["id"]):
            if name:
                by_name.setdefault(_key(name), u)
        if u["notation"]:
            by_code.setdefault(u["notation"], u)
    return by_name, by_code


def match(value: str) -> dict | None:
    """Unit for a stratigraphic name (English or Brazilian Portuguese, Early/Late or Lower/Upper, case and accents
    ignored; 'Jurassic Period' = 'Jurassic') or an exact CCGM notation ('J1'). None when nothing matches."""
    if value is None:
        return None
    v = str(value).strip()
    if not v:
        return None
    by_name, by_code = _index()
    return by_code.get(v) or by_name.get(_key(v))
