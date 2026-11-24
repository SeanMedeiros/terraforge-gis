"""Reprojection (true coordinate transformation) of rasters and vectors."""

from __future__ import annotations

import uuid
from typing import Literal

import rasterio
from pydantic import BaseModel, Field
from pyproj import CRS
from rasterio.enums import Resampling
from rasterio.warp import calculate_default_transform, reproject

from ..models import Dataset
from ..services.crs_service import CRSError, parse_crs
from ..services.export import dataset_gdf
from ..services.importers import _dataset_dir, _finish_vector_derived, register_raster, write_cog
from ..services.storage import abs_from_data
from .base import ExecContext, InputSpec, Operation, OperationValidationError

PROJ_REF = "PROJ contributors (2024). PROJ coordinate transformation software library. https://proj.org"
GDAL_REF = "GDAL/OGR contributors. GDAL/OGR Geospatial Data Abstraction software Library. https://gdal.org"


class RasterReprojectParams(BaseModel):
    target_crs: str = Field(..., description="Target CRS (e.g. EPSG:31983)")
    resampling: Literal["nearest", "bilinear", "cubic", "average", "mode"] = Field(
        "bilinear", description="Resampling kernel (use nearest/mode for categorical rasters)"
    )
    resolution: float | None = Field(None, gt=0, description="Output pixel size in target CRS units (optional)")
    output_name: str | None = None


class RasterReprojectOp(Operation):
    id = "raster.reproject"
    title = "Reproject raster"
    category = "Raster / CRS"
    description = "Warp a raster into another CRS (GDAL warper with PROJ transformations)."
    inputs = [InputSpec("raster", "raster", "Raster to reproject")]
    Params = RasterReprojectParams
    output_kind = "raster"
    references = [GDAL_REF, PROJ_REF]
    limitations = [
        "Resampling alters values; use 'nearest' or 'mode' for categorical data.",
        "Datum transformations use the best PROJ pipeline available offline; grid-based shifts require PROJ grids installed.",
    ]

    def validate(self, inputs, params) -> list[str]:
        try:
            dst = parse_crs(params.target_crs)
        except CRSError as exc:
            raise OperationValidationError(str(exc)) from exc
        src = CRS.from_wkt(inputs["raster"].crs_wkt)
        w = []
        if src.equals(dst):
            w.append("Source and target CRS are identical; the output will only be resampled.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        src_ds = ctx.inputs["raster"]
        dst_crs = parse_crs(params.target_crs)
        out_id = uuid.uuid4()
        out_dir = _dataset_dir(out_id)
        tmp = out_dir / "work.tif"
        rs = Resampling[params.resampling]
        with rasterio.open(abs_from_data(src_ds.storage_path)) as src:
            kw = {"resolution": params.resolution} if params.resolution else {}
            transform, width, height = calculate_default_transform(
                src.crs, dst_crs.to_wkt(), src.width, src.height, *src.bounds, **kw
            )
            prof = src.profile.copy()
            prof.update(driver="GTiff", crs=dst_crs.to_wkt(), transform=transform, width=width, height=height,
                        compress="DEFLATE", tiled=True, blockxsize=256, blockysize=256, BIGTIFF="IF_SAFER")
            with rasterio.open(tmp, "w", **prof) as dst:
                for b in range(1, src.count + 1):
                    reproject(
                        source=rasterio.band(src, b),
                        destination=rasterio.band(dst, b),
                        src_transform=src.transform, src_crs=src.crs,
                        dst_transform=transform, dst_crs=dst_crs.to_wkt(),
                        resampling=rs, src_nodata=src.nodatavals[b - 1], dst_nodata=src.nodatavals[b - 1],
                    )
                    ctx.progress(b / src.count * 0.8, f"Warped band {b}/{src.count}")
                dst.descriptions = src.descriptions
        cog = out_dir / "data.tif"
        write_cog(tmp, cog)
        tmp.unlink()
        ds = Dataset(id=out_id, project_id=ctx.project.id, kind="raster", data_status=src_ds.data_status
                     if src_ds.data_status != "raw" else "processed",
                     name=params.output_name or f"{src_ds.name} [{dst_crs.to_string()}]", source_format="derived",
                     crs_origin="transformed")
        return [register_raster(ctx.db, ctx.project, ds, cog, operation=self.id, params=params.model_dump(),
                                inputs=[str(src_ds.id)], run_id=ctx.run_id, extra_meta={"derived_from": str(src_ds.id)})]


class VectorReprojectParams(BaseModel):
    target_crs: str = Field(..., description="Target CRS (e.g. EPSG:31983)")
    output_name: str | None = None


class VectorReprojectOp(Operation):
    id = "vector.reproject"
    title = "Reproject vector layer"
    category = "Vector / CRS"
    description = "Transform all feature coordinates into another CRS (PROJ). Attributes are preserved."
    inputs = [InputSpec("layer", "vector", "Vector layer")]
    Params = VectorReprojectParams
    output_kind = "vector"
    references = [PROJ_REF]
    limitations = ["Straight segments are transformed vertex by vertex (no densification)."]

    def validate(self, inputs, params) -> list[str]:
        try:
            dst = parse_crs(params.target_crs)
        except CRSError as exc:
            raise OperationValidationError(str(exc)) from exc
        if CRS.from_wkt(inputs["layer"].crs_wkt).equals(dst):
            raise OperationValidationError("The layer is already in the target CRS")
        return []

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        src_ds = ctx.inputs["layer"]
        dst_crs = parse_crs(params.target_crs)
        ctx.progress(0.1, "Transforming geometries")
        gdf = dataset_gdf(ctx.db, src_ds, dst_crs).drop(columns=["tf_fid"])
        ds = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector",
                     data_status="processed" if src_ds.data_status == "raw" else src_ds.data_status,
                     name=params.output_name or f"{src_ds.name} [{dst_crs.to_string()}]", source_format="derived")
        ds = _finish_vector_derived(ctx.db, ctx.project, ds, gdf, dst_crs, "transformed", ctx.run_id,
                                    {"derived_from": str(src_ds.id), "source_fields": (src_ds.metadata_ or {}).get("fields")})
        return [ds]
