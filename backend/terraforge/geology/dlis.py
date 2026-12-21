"""DLIS (API RP66 version 1) reader for downhole logs — pure Python and numpy.

RP66 v1 ("Digital Log Interchange Standard", American Petroleum Institute Recommended Practice 66, v1, 1991) is the
binary format in which logging contractors deliver wireline data. This module reads what a downhole-log import needs:

Physical layer
  Storage Unit Label (80 bytes) → Visible Records (2-byte length, format 0xFF01) → Logical Record Segments (4-byte
  header: length, attribute bits, type; trailing pad / checksum / trailing-length fields removed). Files wrapped in
  the Tape Image Format (12-byte TIF headers) are unwrapped. Encrypted segments are skipped and counted.
Explicitly formatted records (EFLR)
  Set → template → objects; every attribute is decoded with its representation code (all 27 codes of RP66 v1
  appendix B). Used objects: FILE-HEADER, ORIGIN (well name, field, company), CHANNEL (units, representation code,
  dimension, long name) and FRAME (channels, index type, direction, spacing).
Indirectly formatted records (IFLR)
  FDATA (type 0): frame name, frame number, then the frame's channel samples in order. When every channel of a frame
  has a fixed-size code (the usual case) all samples are decoded at once with a big-endian numpy dtype; IBM (ISINGL),
  VAX (VSINGL) and FSHORT values are converted arithmetically.

Downhole-log rules (as for LAS, see :mod:`terraforge.geology.welllogs`)
  A frame is importable only if its INDEX-TYPE is BOREHOLE-DEPTH (measured depth); VERTICAL-DEPTH, TIME and frames
  without an index are listed but refused. The depth unit is the index channel's unit (m, cm, mm, ft, in, 0.1 in);
  an unknown unit is refused. Channels with more than ``MAX_ELEMENTS`` values per sample (images, waveforms) are
  listed and skipped; smaller arrays become one curve per element (``NAME[1]`` …). Non-numeric channels are skipped.

Validation: frames, channels, units and values are compared with dlisio (Equinor; used only in the tests) on files
written by dliswriter, for several representation codes, multiple frames and logical files, and array channels.
"""

from __future__ import annotations

import math
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

MAX_ELEMENTS = 16
DEPTH_UNITS = {"m": 1.0, "meter": 1.0, "metre": 1.0, "meters": 1.0, "metres": 1.0, "cm": 0.01, "mm": 0.001,
               "ft": 0.3048, "f": 0.3048, "feet": 0.3048, "foot": 0.3048, "in": 0.0254, "inch": 0.0254}


class DlisError(ValueError):
    pass


# ----------------------------------------------------------------------------------------- representation codes

FIXED = {  # code: (numpy dtype, values per item)
    2: (">f4", 1), 3: (">f4", 2), 4: (">f4", 3), 7: (">f8", 1), 8: (">f8", 2), 9: (">f8", 3), 10: (">f4", 2), 11: (">f8", 2),
    12: ("i1", 1), 13: (">i2", 1), 14: (">i4", 1), 15: ("u1", 1), 16: (">u2", 1), 17: (">u4", 1), 26: ("u1", 1),
    1: (">u2", 1), 5: (">u4", 1), 6: (">u4", 1),  # converted after reading
}
CODE_NAMES = {1: "FSHORT", 2: "FSINGL", 3: "FSING1", 4: "FSING2", 5: "ISINGL", 6: "VSINGL", 7: "FDOUBL", 8: "FDOUB1",
              9: "FDOUB2", 10: "CSINGL", 11: "CDOUBL", 12: "SSHORT", 13: "SNORM", 14: "SLONG", 15: "USHORT", 16: "UNORM",
              17: "ULONG", 18: "UVARI", 19: "IDENT", 20: "ASCII", 21: "DTIME", 22: "ORIGIN", 23: "OBNAME", 24: "OBJREF",
              25: "ATTREF", 26: "STATUS", 27: "UNITS"}
NUMERIC = {1, 2, 3, 4, 5, 6, 7, 8, 9, 12, 13, 14, 15, 16, 17, 18, 22, 26}


def fshort(u: np.ndarray) -> np.ndarray:
    """RP66 FSHORT: 12-bit two's-complement fraction (binary point after the sign) and 4-bit exponent."""
    u = u.astype(np.int64)
    m = u >> 4
    m = np.where(m >= 2048, m - 4096, m)
    return m.astype(float) / 2048.0 * np.power(2.0, (u & 0xF).astype(float))


def ibm32(u: np.ndarray) -> np.ndarray:
    """IBM System/360 single precision: sign, 7-bit base-16 exponent excess 64, 24-bit fraction."""
    u = u.astype(np.uint64)
    sign = np.where(u >> 31, -1.0, 1.0)
    e = ((u >> 24) & 0x7F).astype(np.int64) - 64
    f = (u & 0xFFFFFF).astype(float) / float(1 << 24)
    return sign * f * np.power(16.0, e.astype(float))


def vax32(u: np.ndarray) -> np.ndarray:
    """VAX F-float as stored in RP66 VSINGL (16-bit words byte-swapped): sign, 8-bit exponent excess 128, hidden bit."""
    u = u.astype(np.uint64)
    b0, b1, b2, b3 = (u >> 24) & 0xFF, (u >> 16) & 0xFF, (u >> 8) & 0xFF, u & 0xFF
    w = (b1 << 24) | (b0 << 16) | (b3 << 8) | b2
    sign = np.where(w >> 31, -1.0, 1.0)
    e = ((w >> 23) & 0xFF).astype(np.int64)
    f = (w & 0x7FFFFF).astype(float)
    val = sign * (0.5 + f / float(1 << 24)) * np.power(2.0, (e - 128).astype(float))
    return np.where(e == 0, 0.0, val)


class _Buf:
    __slots__ = ("b", "i")

    def __init__(self, b: bytes, i: int = 0):
        self.b, self.i = b, i

    def take(self, n: int) -> bytes:
        if self.i + n > len(self.b):
            raise DlisError("Record ends inside a value")
        out = self.b[self.i: self.i + n]
        self.i += n
        return out

    def done(self) -> bool:
        return self.i >= len(self.b)

    def u1(self) -> int:
        return self.take(1)[0]

    def uvari(self) -> int:
        b0 = self.u1()
        if b0 < 0x80:
            return b0
        if b0 < 0xC0:
            return ((b0 & 0x3F) << 8) | self.u1()
        r = self.take(3)
        return ((b0 & 0x3F) << 24) | (r[0] << 16) | (r[1] << 8) | r[2]

    def ident(self) -> str:
        return self.take(self.u1()).decode("ascii", "replace")

    def ascii(self) -> str:
        return self.take(self.uvari()).decode("latin-1")

    def obname(self) -> tuple[int, int, str]:
        return (self.uvari(), self.u1(), self.ident())

    def value(self, code: int):
        if code == 19 or code == 27:
            return self.ident()
        if code == 20:
            return self.ascii()
        if code == 18 or code == 22:
            return self.uvari()
        if code == 23:
            return self.obname()
        if code == 24:
            return (self.ident(), self.obname())
        if code == 25:
            return (self.ident(), self.obname(), self.ident())
        if code == 21:
            y, tzm, d, h, mi, s, ms = struct.unpack(">BBBBBBH", self.take(8))
            return f"{1900 + y:04d}-{tzm & 0x0F:02d}-{d:02d}T{h:02d}:{mi:02d}:{s:02d}.{ms:03d}"
        if code in FIXED:
            dt, n = FIXED[code]
            a = np.frombuffer(self.take(np.dtype(dt).itemsize * n), dtype=dt)
            if code == 1:
                a = fshort(a)
            elif code == 5:
                a = ibm32(a)
            elif code == 6:
                a = vax32(a)
            if code in (10, 11):
                return complex(float(a[0]), float(a[1]))
            return float(a[0]) if code in (2, 3, 4, 7, 8, 9, 1, 5, 6) else int(a[0])
        raise DlisError(f"Unknown representation code {code}")


# --------------------------------------------------------------------------------------------- physical layer


def _unwrap_tif(data: bytes) -> bytes:
    """Remove Tape Image Format headers (12 bytes: type, previous, next — little-endian u32) if present."""
    if len(data) < 92:
        return data
    t, prev, nxt = struct.unpack("<III", data[:12])
    if not (t == 0 and prev == 0 and 12 < nxt <= len(data) and data[12:16].strip().isdigit() and data[16:19] == b"V1."):
        return data
    out, pos = bytearray(), 0
    while pos + 12 <= len(data):
        t, _p, nxt = struct.unpack("<III", data[pos: pos + 12])
        if t == 1:  # file mark
            pos = nxt
            continue
        if nxt <= pos or nxt > len(data):
            break
        out += data[pos + 12: nxt]
        pos = nxt
    return bytes(out)


@dataclass
class _LR:
    eflr: bool
    type: int
    body: bytes


def _logical_records(data: bytes) -> tuple[list[_LR], int, dict]:
    """Logical records after the SUL; also the number of encrypted records skipped and the SUL fields."""
    if len(data) < 80:
        raise DlisError("File too short for a DLIS storage unit label")
    sul = data[:80].decode("ascii", "replace")
    if not sul[4:9].startswith("V1."):
        raise DlisError("Not a DLIS file (no RP66 v1 storage unit label)")
    info = {"sequence": sul[:4].strip(), "version": sul[4:9].strip(), "structure": sul[9:15].strip(),
            "set_identifier": sul[20:80].strip()}
    pos, n = 80, len(data)
    recs: list[_LR] = []
    cur: bytearray | None = None
    cur_eflr, cur_type, cur_enc = False, 0, False
    encrypted = 0
    while pos + 4 <= n:
        vr_len = struct.unpack(">H", data[pos: pos + 2])[0]
        if data[pos + 2] != 0xFF or vr_len < 4:
            raise DlisError(f"Corrupt visible record at byte {pos}")
        end = min(pos + vr_len, n)
        p = pos + 4
        while p + 4 <= end:
            seg_len, attr, typ = struct.unpack(">HBB", data[p: p + 4])
            if seg_len < 4 or p + seg_len > end:
                raise DlisError(f"Corrupt record segment at byte {p}")
            body = data[p + 4: p + seg_len]
            if attr & 0x02:
                body = body[:-2]
            if attr & 0x04:
                body = body[:-2]
            if attr & 0x01 and body:
                body = body[: len(body) - body[-1]]
            if not attr & 0x40:  # first segment of a logical record
                cur, cur_eflr, cur_type, cur_enc = bytearray(), bool(attr & 0x80), typ, bool(attr & 0x10)
            if cur is not None:
                cur += body
            if not attr & 0x20 and cur is not None:  # last segment
                if cur_enc:
                    encrypted += 1
                else:
                    recs.append(_LR(cur_eflr, cur_type, bytes(cur)))
                cur = None
            p += seg_len
        pos = end
    return recs, encrypted, info


# ------------------------------------------------------------------------------------------------- EFLR parsing


@dataclass
class _Obj:
    set_type: str
    name: tuple[int, int, str]
    attrs: dict[str, object] = field(default_factory=dict)
    units: dict[str, str] = field(default_factory=dict)


def _parse_eflr(body: bytes) -> list[_Obj]:
    b = _Buf(body)
    d = b.u1()
    role = d >> 5
    if role not in (5, 6, 7):
        raise DlisError("Explicitly formatted record without a set component")
    set_type = b.ident() if d & 0x10 else ""
    if d & 0x08:
        b.ident()
    template = []
    while not b.done():
        d = b.u1()
        role = d >> 5
        if role == 3:  # first object
            b.i -= 1
            break
        if role not in (1, 2):
            raise DlisError(f"Unexpected component in a template ({role})")
        label = b.ident() if d & 0x10 else ""
        count = b.uvari() if d & 0x08 else 1
        code = b.u1() if d & 0x04 else 19
        units = b.ident() if d & 0x02 else ""
        value = [b.value(code) for _ in range(count)] if d & 0x01 else None
        if role == 1:
            template.append((label, count, code, units, value))
    objs = []
    while not b.done():
        d = b.u1()
        if d >> 5 != 3:
            raise DlisError("Expected an object component")
        name = b.obname() if d & 0x10 else (0, 0, "")
        o = _Obj(set_type, name)
        for label, t_count, t_code, t_units, t_value in template:
            if b.done():
                o.attrs[label], o.units[label] = t_value, t_units
                continue
            d = b.u1()
            role = d >> 5
            if role == 3:  # next object begins: the rest take the template defaults
                b.i -= 1
                o.attrs[label], o.units[label] = t_value, t_units
                continue
            if role == 0:  # absent attribute
                o.attrs[label] = None
                continue
            if d & 0x10:
                b.ident()
            count = b.uvari() if d & 0x08 else t_count
            code = b.u1() if d & 0x04 else t_code
            units = b.ident() if d & 0x02 else t_units
            o.attrs[label] = [b.value(code) for _ in range(count)] if d & 0x01 else t_value
            o.units[label] = units
        objs.append(o)
    return objs


def _first(v):
    if isinstance(v, list):
        return v[0] if v else None
    return v


# ------------------------------------------------------------------------------------------- frames and channels


@dataclass
class Channel:
    name: str
    long_name: str
    units: str
    code: int
    dimension: list[int]
    key: tuple[int, int, str]

    @property
    def size(self) -> int:
        return int(np.prod(self.dimension)) if self.dimension else 1


@dataclass
class Frame:
    logical_file: int
    name: str
    index_type: str
    direction: str
    spacing: float | None
    spacing_units: str
    channels: list[Channel]
    key: tuple[int, int, str]
    n_rows: int = 0
    bodies: list[bytes] = field(default_factory=list, repr=False)

    @property
    def id(self) -> str:
        return f"{self.logical_file}:{self.name}"


@dataclass
class DlisFile:
    sul: dict
    origins: list[dict]
    frames: list[Frame]
    encrypted_records: int
    warnings: list[str]
    parameters: dict[int, dict[str, dict]] = field(default_factory=dict)  # logical file → {name: {value, unit, descr}}


def read_dlis(path: Path | str, *, keep_data: bool = True) -> DlisFile:
    """Index a DLIS file: origins, frames and channels; with ``keep_data`` also the frame data records."""
    data = _unwrap_tif(Path(path).read_bytes())
    recs, enc, sul = _logical_records(data)
    origins: list[dict] = []
    frames: list[Frame] = []
    warnings: list[str] = []
    lf = 0
    params: dict[int, dict[str, dict]] = {}
    chans: dict[tuple, Channel] = {}
    by_key: dict[tuple, Frame] = {}
    for r in recs:
        if r.eflr:
            try:
                objs = _parse_eflr(r.body)
            except DlisError as exc:
                warnings.append(f"An explicitly formatted record could not be read ({exc}); skipped")
                continue
            if not objs:
                continue
            st = objs[0].set_type
            if st == "FILE-HEADER":
                lf += 1
                chans, by_key = {}, {}
            elif st == "ORIGIN":
                for o in objs:
                    origins.append({k: _first(o.attrs.get(k)) for k in ("WELL-NAME", "WELL-ID", "FIELD-NAME", "COMPANY",
                                                                        "FILE-ID", "PRODUCER-NAME", "CREATION-TIME")}
                                   | {"logical_file": max(lf, 1)})
            elif st == "PARAMETER":
                for o in objs:
                    v = o.attrs.get("VALUES")
                    params.setdefault(max(lf, 1), {})[o.name[2].upper()] = {
                        "value": "" if v is None else str(v[0] if isinstance(v, list) and len(v) == 1 else v),
                        "unit": o.units.get("VALUES", ""), "descr": str(_first(o.attrs.get("LONG-NAME")) or "")}
            elif st == "CHANNEL":
                for o in objs:
                    dim = o.attrs.get("DIMENSION") or [1]
                    code = _first(o.attrs.get("REPRESENTATION-CODE"))
                    chans[o.name] = Channel(o.name[2], str(_first(o.attrs.get("LONG-NAME")) or ""),
                                            str(_first(o.attrs.get("UNITS")) or ""), int(code) if code is not None else 2,
                                            [int(x) for x in dim], o.name)
            elif st == "FRAME":
                for o in objs:
                    refs = o.attrs.get("CHANNELS") or []
                    missing = [x for x in refs if tuple(x) not in chans]
                    if missing:
                        warnings.append(f"Frame {o.name[2]}: {len(missing)} channel(s) not defined; frame skipped")
                        continue
                    sp = _first(o.attrs.get("SPACING"))
                    f = Frame(max(lf, 1), o.name[2], str(_first(o.attrs.get("INDEX-TYPE")) or ""),
                              str(_first(o.attrs.get("DIRECTION")) or ""), float(sp) if isinstance(sp, (int, float)) else None,
                              o.units.get("SPACING", ""), [chans[tuple(x)] for x in refs], o.name)
                    frames.append(f)
                    by_key[o.name] = f
        elif r.type == 0:  # FDATA
            b = _Buf(r.body)
            key = b.obname()
            f = by_key.get(key)
            if f is None:
                continue
            b.uvari()  # frame number
            f.n_rows += 1
            if keep_data:
                f.bodies.append(r.body[b.i:])
    if enc:
        warnings.append(f"{enc} encrypted record(s) skipped")
    return DlisFile(sul, origins, frames, enc, warnings, params)


def frame_values(f: Frame) -> dict[str, np.ndarray]:
    """Decode a frame's samples: {channel name: (n_rows,) or (n_rows, n_elements) float array}."""
    out: dict[str, np.ndarray] = {}
    if not f.bodies:
        return {c.name: np.empty((0,) if c.size == 1 else (0, c.size)) for c in f.channels}
    if all(c.code in FIXED for c in f.channels):
        fields = []
        for k, c in enumerate(f.channels):
            dt, per = FIXED[c.code]
            fields.append((f"c{k}", dt, (c.size * per,)))
        dtype = np.dtype(fields)
        lens = {len(x) for x in f.bodies}
        if lens == {dtype.itemsize}:
            arr = np.frombuffer(b"".join(f.bodies), dtype=dtype)
            for k, c in enumerate(f.channels):
                v = arr[f"c{k}"]
                if c.code == 1:
                    v = fshort(v)
                elif c.code == 5:
                    v = ibm32(v)
                elif c.code == 6:
                    v = vax32(v)
                per = FIXED[c.code][1]
                v = np.asarray(v, dtype=float)
                if per > 1:  # FSING1/2, FDOUB1/2: value then bound(s); complex: real part
                    v = v.reshape(len(arr), c.size, per)[:, :, 0]
                out[c.name] = v[:, 0] if c.size == 1 else v.reshape(len(arr), c.size)
            return out
    # general path: per row
    rows: dict[str, list] = {c.name: [] for c in f.channels}
    for body in f.bodies:
        b = _Buf(body)
        for c in f.channels:
            vals = [b.value(c.code) for _ in range(c.size)]
            vals = [float(v.real) if isinstance(v, complex) else float(v) if isinstance(v, (int, float)) else math.nan for v in vals]
            rows[c.name].append(vals[0] if c.size == 1 else vals)
    for c in f.channels:
        out[c.name] = np.asarray(rows[c.name], dtype=float)
    return out


def depth_factor(units: str) -> float | None:
    """Metres per unit of a depth unit expression such as 'm', 'ft', '0.1 in' (None if not a length)."""
    u = (units or "").strip().lower()
    m = re.match(r"^([0-9.]+)\s*([a-z]+)$", u)
    if m:
        k = DEPTH_UNITS.get(m.group(2))
        try:
            return float(m.group(1)) * k if k is not None else None
        except ValueError:
            return None
    return DEPTH_UNITS.get(u)


def importable(f: Frame) -> str | None:
    """None if the frame can be imported as downhole logs, else the reason it cannot."""
    if not f.channels:
        return "frame without channels"
    it = f.index_type.upper()
    if it != "BOREHOLE-DEPTH":
        return f"index type {it or 'none (frame number only)'} is not measured depth (BOREHOLE-DEPTH)"
    idx = f.channels[0]
    if idx.size != 1:
        return "the index channel is an array"
    if depth_factor(idx.units) is None:
        return f"index unit {idx.units!r} is not a recognised length unit"
    if idx.code not in NUMERIC:
        return f"index channel has a non-numeric representation code ({CODE_NAMES.get(idx.code, idx.code)})"
    return None


__all__ = [
    "CODE_NAMES",
    "MAX_ELEMENTS",
    "NUMERIC",
    "Channel",
    "DlisError",
    "DlisFile",
    "Frame",
    "depth_factor",
    "frame_values",
    "fshort",
    "ibm32",
    "importable",
    "read_dlis",
    "vax32",
]
