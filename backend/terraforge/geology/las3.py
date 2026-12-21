"""LAS 3.0 reader (Canadian Well Logging Society, LAS 3.0 File Structure Specification, 2000).

LAS 3.0 keeps the LAS 2.0 line syntax but groups data into *data sections*, each defined by a ``~X_Definition``
section and holding its values in ``~X_Data | X_Definition`` (e.g. ``Log``, ``Core``, ``Drilling``, ``Inclinometry``,
``Tops``; runs are numbered ``~Log_Data[2]``). Values are separated by the delimiter declared in ``~Version`` (DLM:
SPACE, COMMA or TAB); text values may be quoted. A definition line reads

    MNEM .UNIT   VALUE : DESCRIPTION {FORMAT} | ASSOCIATION

where ``{FORMAT}`` gives the value type (F, E, I numeric; S text; D/T date-time; ``AF`` an array element) — the last
colon before ``{`` / ``|`` separates the description, as the specification requires for values containing colons.

What this reader does
* Every data section is listed; one is importable as downhole logs when its first channel is a measured-depth index
  (by name or length unit). Text, date/time and non-numeric channels are reported and skipped. Array channels
  (``NAME[1]``, ``NAME[2]`` …) become one curve per element.
* ``~Version`` WRAP must be NO (as the specification requires); NULL comes from ``~Well`` (or ``~X_Parameter``).
* Sections it does not use (e.g. tops, inclinometry) are reported, never silently dropped.
"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

LENGTH_UNITS = {"M", "METER", "METERS", "METRE", "METRES", "F", "FT", "FEET", "FOOT", "CM", "MM", "IN", "0.1IN"}


class Las3Error(ValueError):
    pass


@dataclass
class Item:
    mnemonic: str
    unit: str
    value: str
    description: str
    format: str = ""
    association: str = ""


@dataclass
class Section:
    name: str          # upper-case, e.g. "LOG_DATA", "LOG_DATA[2]", "CORE_DEFINITION"
    raw_name: str
    association: str   # after '|' in the title line, upper-case
    lines: list[str] = field(default_factory=list)


@dataclass
class DataSet:
    name: str                  # e.g. "Log", "Core", "Log[2]"
    definition: list[Item]
    parameters: list[Item]
    values: list[list[str]]    # rows of text values


@dataclass
class Las3File:
    version: str
    delimiter: str
    well: dict[str, Item]
    data_sets: list[DataSet]
    other: str
    unused_sections: list[str]


_TITLE = re.compile(r"^~\s*([^\s|]+)\s*(?:\|\s*(\S+))?")


def is_las3(text_head: str) -> bool:
    m = re.search(r"^\s*VERS\s*\.\S*\s+([0-9.]+)", text_head, re.MULTILINE | re.IGNORECASE)
    return bool(m and m.group(1).startswith("3"))


def parse_item(line: str) -> Item:
    """One header/definition line (see module docstring)."""
    s = line.strip()
    assoc = ""
    if "|" in s:
        s, assoc = s.rsplit("|", 1)
        assoc = assoc.strip()
    fmt = ""
    m = re.search(r"\{([^{}]*)\}\s*$", s)
    if m:
        fmt = m.group(1).strip()
        s = s[: m.start()]
    if ":" in s:
        head, desc = s.rsplit(":", 1)
    else:
        head, desc = s, ""
    if "." not in head:
        raise Las3Error(f"Header line without a '.': {line.strip()!r}")
    mnem, rest = head.split(".", 1)
    if rest[:1].isspace() or rest == "":
        unit, value = "", rest.strip()
    else:
        parts = rest.split(None, 1)
        unit, value = parts[0], (parts[1].strip() if len(parts) > 1 else "")
    return Item(mnem.strip(), unit.strip(), value, desc.strip(), fmt, assoc)


def _split_sections(text: str) -> list[Section]:
    out: list[Section] = []
    cur: Section | None = None
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if line.lstrip().startswith("~"):
            m = _TITLE.match(line.strip())
            if not m:
                raise Las3Error(f"Unreadable section title {line.strip()!r}")
            cur = Section(m.group(1).upper(), m.group(1), (m.group(2) or "").upper())
            out.append(cur)
        elif cur is not None:
            cur.lines.append(line)
    return out


def _items(sec: Section) -> list[Item]:
    return [parse_item(ln) for ln in sec.lines if ln.strip() and not ln.lstrip().startswith("#")]


def _split_values(line: str, dlm: str) -> list[str]:
    if dlm == "COMMA":
        return [v.strip() for v in next(csv.reader(io.StringIO(line), skipinitialspace=True))]
    if dlm == "TAB":
        return [v.strip().strip('"') for v in line.split("\t")]
    return [v.strip('"') for v in re.findall(r'"[^"]*"|\S+', line)]


def _base(name: str) -> tuple[str, str]:
    """('LOG', '[2]') from 'LOG_DATA[2]' / 'LOG_DEFINITION[2]' / …"""
    m = re.match(r"^(.*?)_(DATA|DEFINITION|PARAMETER)(\[\d+\])?$", name)
    return (m.group(1), m.group(3) or "") if m else (name, "")


def read_las3(path: Path) -> Las3File:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        text = path.read_text(encoding="latin-1")
    secs = _split_sections(text)
    if not secs:
        raise Las3Error(f"{path.name}: no sections")
    by = {}
    for s in secs:
        by.setdefault(s.name, s)
    ver = by.get("VERSION") or by.get("V")
    if ver is None:
        raise Las3Error(f"{path.name}: no ~Version section")
    vi = {i.mnemonic.upper(): i for i in _items(ver)}
    vers = vi.get("VERS").value if "VERS" in vi else ""
    if not vers.startswith("3"):
        raise Las3Error(f"{path.name}: not LAS 3.0 (VERS {vers!r})")
    if "WRAP" in vi and vi["WRAP"].value.strip().upper() not in ("NO", ""):
        raise Las3Error(f"{path.name}: LAS 3.0 does not allow wrapped data (WRAP {vi['WRAP'].value})")
    dlm = (vi["DLM"].value.strip().upper() if "DLM" in vi else "SPACE") or "SPACE"
    if dlm not in ("SPACE", "COMMA", "TAB"):
        raise Las3Error(f"{path.name}: unknown delimiter DLM {dlm!r}")
    wsec = by.get("WELL") or by.get("W")
    well = {i.mnemonic.upper(): i for i in (_items(wsec) if wsec else [])}
    used = {"VERSION", "V", "WELL", "W", "OTHER", "O"}
    data_sets: list[DataSet] = []
    for s in secs:
        legacy = s.name in ("ASCII", "A")
        if not (s.name.endswith("_DATA") or re.search(r"_DATA\[\d+\]$", s.name) or legacy):
            continue
        base, run = ("LOG", "") if legacy else _base(s.name)
        def_name = s.association or f"{base}_DEFINITION{run}"
        dsec = by.get(def_name) or (by.get("CURVE") or by.get("C") if base == "LOG" else None)
        if dsec is None:
            raise Las3Error(f"{path.name}: data section ~{s.raw_name} has no definition ~{def_name}")
        psec = by.get(f"{base}_PARAMETER{run}") or (by.get("PARAMETER") or by.get("P") if base == "LOG" else None)
        defs = _items(dsec)
        rows = []
        for ln in s.lines:
            if not ln.strip() or ln.lstrip().startswith("#"):
                continue
            vals = _split_values(ln, dlm)
            if len(vals) != len(defs):
                raise Las3Error(f"{path.name}: ~{s.raw_name} has a row of {len(vals)} values for {len(defs)} channels: {ln.strip()[:80]!r}")
            rows.append(vals)
        data_sets.append(DataSet(base.title() + run, defs, _items(psec) if psec else [], rows))
        used |= {s.name, dsec.name} | ({psec.name} if psec else set())
    unused = [s.raw_name for s in secs if s.name not in used]
    osec = by.get("OTHER") or by.get("O")
    return Las3File(vers, dlm, well, data_sets, "\n".join(osec.lines).strip()[:2000] if osec else "", unused)


def _num(v: str) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def null_value(f: Las3File, ds: DataSet) -> float | None:
    for it in ds.parameters:
        if it.mnemonic.upper() == "NULL":
            return _num(it.value)
    return _num(f.well["NULL"].value) if "NULL" in f.well else None


def numeric_columns(ds: DataSet, null: float | None) -> tuple[dict[int, np.ndarray], dict[int, str]]:
    """Numeric value arrays per channel index, and the reason each other channel is skipped."""
    out, skipped = {}, {}
    for k, d in enumerate(ds.definition):
        fmt = d.format.upper()
        if fmt.startswith(("S", "D", "T")) and not fmt.startswith("DEG"):
            skipped[k] = f"{'text' if fmt.startswith('S') else 'date/time'} channel ({{{d.format}}})"
            continue
        col = np.full(len(ds.values), np.nan)
        bad = 0
        for i, row in enumerate(ds.values):
            x = _num(row[k])
            if x is None:
                bad += row[k].strip() != ""
                continue
            col[i] = x
        if bad and bad == sum(1 for r in ds.values if r[k].strip()):
            skipped[k] = "no numeric values"
            continue
        if null is not None:
            col[np.isclose(col, null, rtol=0, atol=1e-9)] = np.nan
        out[k] = col
    return out, skipped


def is_depth_index(it: Item) -> bool:
    from .welllogs import MD_INDEX, NON_MD_INDEX

    m = re.sub(r"\[\d+\]$", "", it.mnemonic.strip().upper())
    if m in NON_MD_INDEX:
        return False
    return m in MD_INDEX or re.sub(r"\s", "", it.unit.upper()) in LENGTH_UNITS


__all__ = [
    "DataSet",
    "Item",
    "Las3Error",
    "Las3File",
    "is_depth_index",
    "is_las3",
    "null_value",
    "numeric_columns",
    "parse_item",
    "read_las3",
]
