"""Minimal Mapbox Vector Tile reader: the layer names, geometry types and attribute keys of a tile.

Used to style a vector-tile service when its metadata does not list its layers (a MapLibre style needs the name of
every source layer). Only the structure is read — geometries are not decoded; MapLibre renders the tiles itself.

Format: Mapbox Vector Tile Specification 2.1 (https://github.com/mapbox/vector-tile-spec, CC BY 3.0), a Protocol
Buffers message: Tile { repeated Layer layers = 3 }; Layer { string name = 1; repeated Feature features = 2;
repeated string keys = 3; repeated Value values = 4; uint32 extent = 5; uint32 version = 15 };
Feature { uint64 id = 1; repeated uint32 tags = 2 [packed]; GeomType type = 3; repeated uint32 geometry = 4 }.
"""

from __future__ import annotations

import gzip
import zlib

GEOM_TYPES = {1: "point", 2: "line", 3: "polygon"}
MAX_BYTES = 32 * 1024**2  # decompressed


class MVTError(ValueError):
    pass


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        if i >= len(buf):
            raise MVTError("truncated varint")
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7
        if shift > 63:
            raise MVTError("varint too long")


def _fields(buf: bytes):
    """(field number, wire type, value) of a message; length-delimited values are returned as bytes."""
    i, n = 0, len(buf)
    while i < n:
        key, i = _varint(buf, i)
        field, wire = key >> 3, key & 7
        if wire == 0:
            v, i = _varint(buf, i)
        elif wire == 1:
            v, i = buf[i:i + 8], i + 8
        elif wire == 2:
            ln, i = _varint(buf, i)
            if i + ln > n:
                raise MVTError("truncated field")
            v, i = buf[i:i + ln], i + ln
        elif wire == 5:
            v, i = buf[i:i + 4], i + 4
        else:
            raise MVTError(f"unsupported wire type {wire}")
        if i > n:
            raise MVTError("truncated field")
        yield field, wire, v


def decompress(data: bytes) -> bytes:
    """Tiles are often stored gzip- or zlib-compressed and sometimes served without Content-Encoding."""
    if data[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(data)[:MAX_BYTES + 1]
        except OSError as exc:
            raise MVTError(f"bad gzip data: {exc}") from exc
    if data[:1] == b"\x78":  # a plain tile cannot start with 0x78: its first key is field 3, length-delimited (0x1a)
        try:
            return zlib.decompress(data)[:MAX_BYTES + 1]
        except zlib.error as exc:
            raise MVTError(f"bad zlib data: {exc}") from exc
    return data


def layers(data: bytes) -> list[dict]:
    """[{id, geometry: [point|line|polygon …], fields: [...], features: n, extent}] for each layer of a tile."""
    data = decompress(data)
    if len(data) > MAX_BYTES:
        raise MVTError("tile too large")
    out: dict[str, dict] = {}
    for field, wire, v in _fields(data):
        if field != 3 or wire != 2:
            continue
        name, keys, geoms, count, extent = None, [], set(), 0, 4096
        for f, w, lv in _fields(v):
            if f == 1 and w == 2:
                name = lv.decode("utf-8", "replace")
            elif f == 3 and w == 2:
                keys.append(lv.decode("utf-8", "replace"))
            elif f == 5 and w == 0:
                extent = lv
            elif f == 2 and w == 2:
                count += 1
                for ff, fw, fv in _fields(lv):
                    if ff == 3 and fw == 0 and fv in GEOM_TYPES:
                        geoms.add(GEOM_TYPES[fv])
        if name is None:
            raise MVTError("a layer has no name")
        cur = out.setdefault(name, {"id": name, "geometry": set(), "fields": [], "features": 0, "extent": extent})
        cur["geometry"] |= geoms
        cur["fields"] += [k for k in keys if k not in cur["fields"]]
        cur["features"] += count
    return [{**v, "geometry": sorted(v["geometry"])} for v in out.values()]


def merge(*lists: list[dict]) -> list[dict]:
    """Union of layer summaries from several tiles (first-seen order)."""
    out: dict[str, dict] = {}
    for lst in lists:
        for lyr in lst:
            cur = out.setdefault(lyr["id"], {"id": lyr["id"], "geometry": [], "fields": [], "features": 0})
            cur["geometry"] = sorted(set(cur["geometry"]) | set(lyr.get("geometry", [])))
            cur["fields"] += [k for k in lyr.get("fields", []) if k not in cur["fields"]]
            cur["features"] += lyr.get("features", 0)
    return list(out.values())
