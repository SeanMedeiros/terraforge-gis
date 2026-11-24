"""Terrain derivatives from gridded elevation models.

Algorithms
----------
Gradients use Horn's (1981) third-order finite difference over a 3x3 window::

    a b c
    d e f
    g h i

    dz/dx = ((c + 2f + i) - (a + 2d + g)) / (8 * dx)      (east positive)
    dz/dy = ((g + 2h + i) - (a + 2b + c)) / (8 * dy)      (south positive, rows increase southward)

* slope   = atan(z_factor * sqrt(dz/dx^2 + dz/dy^2))
* aspect  = azimuth (clockwise from grid north) of the *downslope* direction,
            computed from atan2(dz/dy, -dz/dx) and converted to azimuth
            (same convention as GDAL ``gdaldem aspect``; flat cells -> nodata)
* hillshade (Burrough & McDonnell 1998)::

    hs = cos(zenith) cos(slope) + sin(zenith) sin(slope) cos(azimuth_math - aspect_math)

  scaled to 1..255 (uint8) with 0 reserved for nodata, as in GDAL.

Edge cells and cells whose 3x3 window touches nodata are written as nodata.
Processing is done in row blocks with a one-row halo so arbitrarily large
grids are never fully loaded into memory.
"""

from __future__ import annotations

import math
import uuid
from typing import Literal

import numpy as np
import rasterio
from pydantic import BaseModel, Field
from pyproj import CRS

from ..models import Dataset
from ..services.importers import _dataset_dir, register_raster, write_cog
from ..services.storage import abs_from_data
from .base import ExecContext, InputSpec, Operation, OperationValidationError

BLOCK_ROWS = 512

REFS = [
    "Horn, B.K.P. (1981). Hill shading and the reflectance map. Proceedings of the IEEE, 69(1), 14-47.",
    "Burrough, P.A. & McDonnell, R.A. (1998). Principles of Geographical Information Systems. Oxford University Press.",
]


def horn_gradients(z: np.ndarray, xres: float, yres: float) -> tuple[np.ndarray, np.ndarray]:
    """Return (dz/dx east-positive, dz/dy south-positive) for interior cells.

    Output has shape (rows-2, cols-2).  NaN propagates from any NaN in the window.
    """
    a = z[:-2, :-2]
    b = z[:-2, 1:-1]
    c = z[:-2, 2:]
    d = z[1:-1, :-2]
    f = z[1:-1, 2:]
    g = z[2:, :-2]
    h = z[2:, 1:-1]
    i = z[2:, 2:]
    dzdx = ((c + 2 * f + i) - (a + 2 * d + g)) / (8.0 * xres)
    dzdy = ((g + 2 * h + i) - (a + 2 * b + c)) / (8.0 * yres)
    # The centre cell is not part of Horn's stencil, but a nodata centre must
    # still yield nodata (same rule as GDAL).
    centre_nan = np.isnan(z[1:-1, 1:-1])
    if centre_nan.any():
        dzdx = np.where(centre_nan, np.nan, dzdx)
        dzdy = np.where(centre_nan, np.nan, dzdy)
    return dzdx, dzdy


def slope_from_gradients(dzdx: np.ndarray, dzdy: np.ndarray, z_factor: float = 1.0) -> np.ndarray:
    """Slope angle in radians."""
    return np.arctan(z_factor * np.hypot(dzdx, dzdy))


def aspect_from_gradients(dzdx: np.ndarray, dzdy: np.ndarray) -> np.ndarray:
    """Downslope azimuth in degrees [0, 360), clockwise from north. NaN for flat cells."""
    ang = np.degrees(np.arctan2(dzdy, -dzdx))
    az = np.where(ang > 90.0, 450.0 - ang, 90.0 - ang)
    az = np.where(az >= 360.0, az - 360.0, az)
    flat = (dzdx == 0) & (dzdy == 0)
    return np.where(flat, np.nan, az)


def hillshade_from_gradients(
    dzdx: np.ndarray, dzdy: np.ndarray, azimuth: float, altitude: float, z_factor: float = 1.0
) -> np.ndarray:
    """Illumination in [0, 1] (Burrough & McDonnell)."""
    zenith = math.radians(90.0 - altitude)
    az_math = math.radians((360.0 - azimuth + 90.0) % 360.0)
    slope = slope_from_gradients(dzdx, dzdy, z_factor)
    aspect = np.arctan2(dzdy, -dzdx)
    aspect = np.where(aspect < 0, aspect + 2 * np.pi, aspect)
    hs = math.cos(zenith) * np.cos(slope) + math.sin(zenith) * np.sin(slope) * np.cos(az_math - aspect)
    return np.clip(hs, 0.0, 1.0)


class _TerrainParams(BaseModel):
    band: int = Field(1, ge=1, description="Elevation band")
    z_factor: float = Field(
        1.0, gt=0, description="Multiplier converting elevation units to horizontal CRS units (1 if both metres)"
    )
    output_name: str | None = Field(None, description="Name of the output layer")


class HillshadeParams(_TerrainParams):
    azimuth: float = Field(315.0, ge=0, lt=360, description="Sun azimuth, degrees clockwise from north")
    altitude: float = Field(45.0, gt=0, le=90, description="Sun altitude above horizon, degrees")


class SlopeParams(_TerrainParams):
    units: Literal["degrees", "percent"] = Field("degrees", description="Output units")


class AspectParams(_TerrainParams):
    pass


class _TerrainOp(Operation):
    category = "Raster / Terrain"
    output_kind = "raster"
    inputs = [InputSpec("dem", "raster", "Digital elevation model (projected CRS)")]
    references = REFS
    limitations = [
        "Requires a projected CRS with metric (or consistent) horizontal units; geographic (degree) grids are rejected.",
        "Elevation units are assumed equal to horizontal units multiplied by z_factor.",
        "Edge cells and cells adjacent to nodata are set to nodata.",
        "Assumes north-up grids (no rotation terms in the geotransform).",
    ]

    def validate(self, inputs: dict[str, Dataset], params) -> list[str]:
        dem = inputs["dem"]
        if dem.kind != "raster":
            raise OperationValidationError("Input must be a raster")
        meta = dem.metadata_ or {}
        if params.band > meta.get("count", 1):
            raise OperationValidationError(f"Band {params.band} does not exist")
        crs = CRS.from_wkt(dem.crs_wkt)
        if crs.is_geographic:
            raise OperationValidationError(
                "The DEM uses a geographic CRS (degrees). Reproject it to a projected CRS before computing terrain derivatives."
            )
        t = meta.get("transform", [1, 0, 0, 0, -1, 0])
        if abs(t[1]) > 1e-12 or abs(t[3]) > 1e-12:
            raise OperationValidationError("Rotated grids are not supported")
        w = []
        unit = meta.get("crs_units")
        if unit and unit.lower() not in ("metre", "meter", "m"):
            w.append(f"Horizontal CRS units are '{unit}'. Ensure z_factor converts elevation units accordingly.")
        if params.z_factor == 1.0:
            w.append("z_factor = 1: elevation values are assumed to be in the same units as the horizontal CRS.")
        return w

    def compute_block(self, z: np.ndarray, xres: float, yres: float, params) -> np.ndarray:
        raise NotImplementedError

    out_dtype = "float32"
    out_nodata: float | int = float("nan")
    out_description = ""

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        dem = ctx.inputs["dem"]
        path = abs_from_data(dem.storage_path)
        out_id = uuid.uuid4()
        out_dir = _dataset_dir(out_id)
        tmp = out_dir / "work.tif"
        with rasterio.open(path) as src:
            xres = abs(src.transform.a)
            yres = abs(src.transform.e)
            prof = src.profile.copy()
            prof.update(driver="GTiff", count=1, dtype=self.out_dtype, nodata=self.out_nodata,
                        compress="DEFLATE", tiled=True, blockxsize=256, blockysize=256, BIGTIFF="IF_SAFER")
            for k in ("photometric", "interleave"):
                prof.pop(k, None)
            H, W = src.height, src.width
            with rasterio.open(tmp, "w", **prof) as dst:
                for r0 in range(0, H, BLOCK_ROWS):
                    r1 = min(H, r0 + BLOCK_ROWS)
                    rr0, rr1 = max(0, r0 - 1), min(H, r1 + 1)
                    win = rasterio.windows.Window(0, rr0, W, rr1 - rr0)
                    z = src.read(params.band, window=win, masked=True).astype("float64").filled(np.nan)
                    inner = self.compute_block(z, xres, yres, params)  # (rows-2, W-2)
                    full = np.full((rr1 - rr0, W), np.nan)
                    if inner.size:
                        full[1:-1, 1:-1] = inner
                    # top/bottom halo rows that are true raster edges stay NaN
                    out = full[(r0 - rr0) : (r0 - rr0) + (r1 - r0)]
                    if self.out_dtype == "uint8":
                        out = np.where(np.isnan(out), self.out_nodata, np.rint(out)).astype("uint8")
                    else:
                        out = out.astype(self.out_dtype)
                    dst.write(out, 1, window=rasterio.windows.Window(0, r0, W, r1 - r0))
                    ctx.progress(r1 / H * 0.9, f"Processed rows {r1}/{H}")
                dst.set_band_description(1, self.out_description)
        cog = out_dir / "data.tif"
        write_cog(tmp, cog)
        tmp.unlink()
        ds = Dataset(
            id=out_id,
            project_id=ctx.project.id,
            kind="raster",
            data_status="processed",
            name=params.output_name or f"{dem.name} — {self.title.lower()}",
            source_format="derived",
            crs_origin="inherited",
        )
        ds = register_raster(
            ctx.db, ctx.project, ds, cog, operation=self.id, params=params.model_dump(), inputs=[str(dem.id)],
            run_id=ctx.run_id, extra_meta={"derived_from": str(dem.id), "operation": self.id},
        )
        return [ds]


class HillshadeOp(_TerrainOp):
    id = "terrain.hillshade"
    title = "Hillshade"
    description = "Analytical hillshading (Horn gradients, Burrough & McDonnell illumination). Output uint8 1-255, 0 = nodata."
    Params = HillshadeParams
    out_dtype = "uint8"
    out_nodata = 0
    out_description = "hillshade"

    def compute_block(self, z, xres, yres, p):
        dzdx, dzdy = horn_gradients(z, xres, yres)
        hs = hillshade_from_gradients(dzdx, dzdy, p.azimuth, p.altitude, p.z_factor)
        return np.where(np.isnan(dzdx) | np.isnan(dzdy), np.nan, 1.0 + 254.0 * hs)


class SlopeOp(_TerrainOp):
    id = "terrain.slope"
    title = "Slope"
    description = "Slope from Horn (1981) gradients, in degrees or percent rise."
    Params = SlopeParams
    out_description = "slope"

    def compute_block(self, z, xres, yres, p):
        dzdx, dzdy = horn_gradients(z, xres, yres)
        s = slope_from_gradients(dzdx, dzdy, p.z_factor)
        return np.degrees(s) if p.units == "degrees" else np.tan(s) * 100.0


class AspectOp(_TerrainOp):
    id = "terrain.aspect"
    title = "Aspect"
    description = "Downslope azimuth in degrees clockwise from grid north (0-360). Flat cells are nodata."
    Params = AspectParams
    out_description = "aspect (deg from grid north)"

    def compute_block(self, z, xres, yres, p):
        dzdx, dzdy = horn_gradients(z, xres, yres)
        return aspect_from_gradients(dzdx, dzdy)
