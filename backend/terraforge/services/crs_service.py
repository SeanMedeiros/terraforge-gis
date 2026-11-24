"""Coordinate reference system services built on PROJ (via pyproj).

Important distinctions enforced here:
* *Transforming* coordinates changes numbers (``transform_coords``).
* *Assigning* a CRS only declares what existing numbers mean; this is only
  permitted when a source has **no** CRS and is always recorded as
  ``crs_origin = "user_assigned"`` in provenance.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from pyproj import CRS, Transformer
from pyproj.database import query_crs_info
from pyproj.enums import PJType


class CRSError(ValueError):
    pass


@dataclass
class CRSInfo:
    wkt: str
    epsg: int | None
    name: str
    is_geographic: bool
    is_projected: bool
    units: str | None
    proj4: str | None
    area_of_use: list[float] | None
    auth: str | None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def parse_crs(value: str | int | CRS) -> CRS:
    try:
        return value if isinstance(value, CRS) else CRS.from_user_input(value)
    except Exception as exc:  # pyproj raises CRSError subclasses
        raise CRSError(f"Unrecognised CRS: {value!r} ({exc})") from exc


def describe(crs: CRS) -> CRSInfo:
    epsg = crs.to_epsg(min_confidence=90)
    units = None
    try:
        units = crs.axis_info[0].unit_name if crs.axis_info else None
    except Exception:
        units = None
    try:
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            proj4 = crs.to_proj4()
    except Exception:
        proj4 = None
    aou = None
    if crs.area_of_use is not None:
        a = crs.area_of_use
        aou = [a.west, a.south, a.east, a.north]
    auth = None
    ae = crs.to_authority(min_confidence=90)
    if ae:
        auth = f"{ae[0]}:{ae[1]}"
    return CRSInfo(
        wkt=crs.to_wkt(),
        epsg=epsg,
        name=crs.name,
        is_geographic=crs.is_geographic,
        is_projected=crs.is_projected,
        units=units,
        proj4=proj4,
        area_of_use=aou,
        auth=auth,
    )


@lru_cache(maxsize=256)
def _transformer(src_wkt: str, dst_wkt: str) -> Transformer:
    return Transformer.from_crs(CRS.from_wkt(src_wkt), CRS.from_wkt(dst_wkt), always_xy=True)


def transformer(src: CRS, dst: CRS) -> Transformer:
    """Cached, axis-order-safe (x=easting/longitude, y=northing/latitude) transformer."""
    return _transformer(src.to_wkt(), dst.to_wkt())


def transform_coords(src: CRS, dst: CRS, xs: list[float], ys: list[float]) -> tuple[list[float], list[float]]:
    t = transformer(src, dst)
    ox, oy = t.transform(xs, ys, errcheck=True)
    return list(map(float, ox)), list(map(float, oy))


WGS84 = CRS.from_epsg(4326)


@lru_cache(maxsize=1)
def _crs_catalogue() -> list[dict]:
    rows = []
    for t in (PJType.GEOGRAPHIC_2D_CRS, PJType.PROJECTED_CRS, PJType.COMPOUND_CRS, PJType.GEOGRAPHIC_3D_CRS):
        for info in query_crs_info(auth_name="EPSG", pj_types=t):
            rows.append(
                {
                    "code": f"EPSG:{info.code}",
                    "name": info.name,
                    "type": t.name.lower(),
                    "deprecated": info.deprecated,
                    "area": info.area_of_use.name if info.area_of_use else None,
                    "bounds": list(info.area_of_use.bounds) if info.area_of_use else None,
                }
            )
    return rows


def search_crs(query: str, limit: int = 50, include_deprecated: bool = False) -> list[dict]:
    q = query.strip().lower()
    out = []
    for r in _crs_catalogue():
        if r["deprecated"] and not include_deprecated:
            continue
        hay = f"{r['code']} {r['name']} {r['area'] or ''}".lower()
        if not q or all(tok in hay for tok in q.split()):
            out.append(r)
            if len(out) >= limit:
                break
    return out
