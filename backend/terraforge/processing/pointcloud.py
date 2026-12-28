"""Point-cloud operations: ground classification (new LAZ) and rasterisation (DTM, DSM, CHM, density, intensity)."""

from __future__ import annotations

import uuid
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field

from .. import lidar as L
from ..models import Dataset
from .base import ExecContext, InputSpec, Operation, OperationValidationError

REF_ZHANG = ("Zhang, K. et al. (2003). A progressive morphological filter for removing nonground measurements from airborne LIDAR data. "
             "IEEE Transactions on Geoscience and Remote Sensing 41(4), 872-882.")
REF_LAS = "ASPRS (2019). LAS Specification 1.4 - R15."


def _need_cloud(ds: Dataset):
    if ds.kind != "pointcloud":
        raise OperationValidationError("Input must be a point cloud")
    return ds.metadata_["pointcloud"]


class GroundParams(BaseModel):
    remove_low_noise: bool = Field(True, description="Flag isolated low points (class 7) before filtering")
    low_noise_threshold_m: float = Field(1.0, gt=0, le=50, description="Metres below every one of the k nearest neighbours")
    low_noise_k: int = Field(32, ge=4, le=128, description="Number of nearest neighbours a low point is compared with")
    cell_m: float = Field(1.0, gt=0, le=50, description="Cell of the minimum surface; about the point spacing")
    max_window_m: float = Field(33.0, gt=1, le=500, description="Larger than the largest building or non-ground object")
    slope: float = Field(0.15, ge=0, le=5, description="Maximum terrain slope (rise/run) used for the height thresholds")
    dh0_m: float = Field(0.3, ge=0, le=10, description="Initial height threshold (m): dh = dh0 + slope × window growth × cell, at most dh_max")
    dh_max_m: float = Field(3.0, gt=0, le=100, description="Upper bound of the height threshold (> largest natural terrain step)")
    keep_existing_classes: bool = Field(False, description="Only reclassify points of class 0/1; keep others as delivered")
    output_name: str | None = None


class GroundOp(Operation):
    id = "pointcloud.classify_ground"
    title = "Classify ground (progressive morphological filter)"
    category = "Point clouds"
    description = "Low-noise removal and ground/non-ground classification (Zhang et al. 2003); writes a new LAZ copy (class 2 ground, 1 other, 7 low noise)."
    inputs = [InputSpec("cloud", "pointcloud", "LAS/LAZ point cloud (projected CRS)")]
    Params = GroundParams
    output_kind = "pointcloud"
    references = [REF_ZHANG, REF_LAS]
    limitations = [
        "Steep terrain with slopes above the stated slope, or cliffs higher than dh_max, can be misclassified as non-ground.",
        "Objects larger than the largest window (bridges, very large buildings) are not removed.",
        "Only ground, other and low noise are produced; vegetation/building separation is not performed.",
        "High noise (birds, clouds above the terrain) is not detected.",
    ]

    def validate(self, inputs, params) -> list[str]:
        pc = _need_cloud(inputs["cloud"])
        if params.dh_max_m < params.dh0_m:
            raise OperationValidationError("dh_max must be ≥ dh0")
        w = []
        dens = pc.get("density_per_m2")
        if dens and params.cell_m < 0.5 / np.sqrt(dens):
            w.append(f"Cell {params.cell_m:g} m is much smaller than the point spacing (~{1 / np.sqrt(dens):.2f} m): many empty cells are filled from neighbours.")
        return w

    def execute(self, ctx: ExecContext, params: GroundParams) -> list[Dataset]:
        from ..services import pointcloud as spc
        from ..services.importers import _dataset_dir
        from ..services.storage import rel_to_data

        src = ctx.inputs["cloud"]
        try:
            p = spc.read_points(src)
        except Exception as exc:  # noqa: BLE001
            raise OperationValidationError(str(exc)) from exc
        x, y, z, cls = p["x"], p["y"], p["z"], p["classification"].copy()
        target = np.isin(cls, [0, 1]) if params.keep_existing_classes else np.ones(len(z), bool)
        ctx.progress(0.1, "Low-noise outliers")
        low = L.low_outliers(x, y, z, k=params.low_noise_k, threshold=params.low_noise_threshold_m) if params.remove_low_noise else np.zeros(len(z), bool)
        usable = ~low & ~np.isin(cls, [7, 18])
        ctx.progress(0.4, "Progressive morphological filter")
        try:
            g, steps = L.pmf_ground(x[usable], y[usable], z[usable], cell=params.cell_m, max_window_m=params.max_window_m, slope=params.slope,
                                    dh0=params.dh0_m, dh_max=params.dh_max_m)
        except L.LidarError as exc:
            raise OperationValidationError(str(exc)) from exc
        ground = np.zeros(len(z), bool)
        ground[np.where(usable)[0][g]] = True
        new = cls.copy()
        new[target] = 1
        new[target & ground] = 2
        new[target & low] = 7
        ctx.progress(0.8, "Writing LAZ")
        out_id = uuid.uuid4()
        d = _dataset_dir(out_id)
        path = d / "classified.laz"
        spc.write_classified_copy(src, path, new)
        counts = {str(int(k)): int(v) for k, v in zip(*np.unique(new, return_counts=True))}
        pc = dict(src.metadata_["pointcloud"])
        rec = {"operation": self.id, "parameters": params.model_dump(), "run_id": str(ctx.run_id), "steps": steps,
               "n_low_noise": int((target & low).sum()), "n_ground": int((target & ground).sum())}
        ctx.warnings.append(f"{rec['n_ground']:,} ground and {rec['n_low_noise']:,} low-noise points of {len(z):,}.")
        # preview of the new dataset: same subset, new classes
        prev = np.load(_dir(src) / "preview.npz")
        keep = L.decimate_indices(len(z), spc.PREVIEW_MAX, seed=0)
        np.savez(d / "preview.npz", **{k: prev[k] for k in prev.files if k != "classification"}, classification=new[keep].astype(np.uint8))
        meta = {"pointcloud": {**pc, "classes": counts, "class_names": {k: L.CLASS_NAMES.get(int(k), "user/reserved") for k in counts},
                               "fraction_unclassified": round(sum(v for k, v in counts.items() if int(k) in (0, 1)) / len(z), 4),
                               "processing": list(pc.get("processing", [])) + [rec], "format": "LAZ"}, "derived_from": str(src.id)}
        nd = Dataset(id=out_id, project_id=ctx.project.id, kind="pointcloud", data_status="processed", source_format="LAZ",
                     name=params.output_name or f"{src.name} — ground classified", crs_wkt=src.crs_wkt, crs_epsg=src.crs_epsg, crs_name=src.crs_name,
                     crs_origin="inherited", storage_path=rel_to_data(path), feature_count=src.feature_count, bounds_native=src.bounds_native,
                     bounds_wgs84=src.bounds_wgs84, produced_by_run_id=ctx.run_id, metadata_=meta)
        ctx.db.add(nd)
        ctx.db.flush()
        return [nd]


def _dir(ds: Dataset):
    from ..services.importers import _dataset_dir

    return _dataset_dir(ds.id)


class RasterParams(BaseModel):
    product: Literal["dtm", "dsm", "chm", "density", "intensity"] = Field(..., description="dtm: bare earth from ground points; dsm: highest point; "
                                                                                           "chm: dsm − dtm; density: points per m²; intensity: mean intensity")
    resolution_m: float = Field(2.0, gt=0, le=1000, description="Cell size of the output raster (m)")
    method: Literal["tin", "idw"] = Field("tin", description="DTM interpolation of ground points")
    classes: list[int] | None = Field(None, description="Point classes used (default: dtm/chm ground [2]; dsm/density/intensity all except noise 7, 18)")
    max_gap_m: float | None = Field(None, gt=0, description="NoData farther than this from any point (default: 3 × resolution)")
    output_name: str | None = None


class RasterOp(Operation):
    id = "pointcloud.rasterize"
    title = "Point cloud to raster (DTM, DSM, CHM, density, intensity)"
    category = "Point clouds"
    description = "Grids a point cloud: TIN or IDW DTM from ground points, DSM (highest point), canopy/object height (DSM − DTM), density and intensity."
    inputs = [InputSpec("cloud", "pointcloud", "LAS/LAZ point cloud (projected CRS)")]
    Params = RasterParams
    output_kind = "raster"
    references = [REF_LAS, "Delaunay triangulation: Barber, C.B. et al. (1996). The Quickhull algorithm for convex hulls. ACM TOMS 22(4), 469-483."]
    limitations = ["No extrapolation: cells farther than max_gap from the selected points are NoData.",
                   "DTM quality depends on the ground classification of the input.",
                   "Heights keep the vertical datum of the file."]

    def validate(self, inputs, params) -> list[str]:
        pc = _need_cloud(inputs["cloud"])
        w = []
        cls = params.classes or ([2] if params.product in ("dtm", "chm") else None)
        if params.product in ("dtm", "chm") and cls == [2] and int(pc.get("classes", {}).get("2", 0)) == 0:
            raise OperationValidationError("The cloud has no ground points (class 2): run 'Classify ground' first, or choose the classes explicitly")
        if params.product == "intensity" and "intensity" not in pc.get("dimensions", []):
            raise OperationValidationError("The cloud has no intensity dimension")
        dens = pc.get("density_per_m2")
        if dens and params.resolution_m ** 2 * dens < 1:
            w.append(f"Resolution {params.resolution_m:g} m gives about {params.resolution_m ** 2 * dens:.2f} points per cell: many cells will be empty or interpolated.")
        return w

    def execute(self, ctx: ExecContext, params: RasterParams) -> list[Dataset]:
        import rasterio
        from rasterio.transform import from_origin

        from ..services import pointcloud as spc
        from ..services.importers import _dataset_dir, register_raster, write_cog

        src = ctx.inputs["cloud"]
        dims = ("x", "y", "z", "classification") + (("intensity",) if params.product == "intensity" else ())
        try:
            p = spc.read_points(src, dims)
        except Exception as exc:  # noqa: BLE001
            raise OperationValidationError(str(exc)) from exc
        cls = p["classification"]
        g = L.GridSpec.covering(p["x"], p["y"], params.resolution_m)
        gap = params.max_gap_m or 3 * params.resolution_m
        default_all = ~np.isin(cls, [7, 18])

        def pick(classes, default):
            return np.isin(cls, classes) if classes else default

        ctx.progress(0.2, f"Gridding ({params.product})")
        try:
            if params.product in ("dtm", "chm"):
                m = pick(params.classes, cls == 2)
                if m.sum() < 3:
                    raise OperationValidationError("Fewer than 3 points in the selected classes")
                dtm = L.interpolate_surface(p["x"][m], p["y"][m], p["z"][m], g, params.method, max_gap=gap)
                if params.product == "dtm":
                    out, units, desc = dtm, "m", f"DTM ({params.method.upper()}, classes {sorted(set(cls[m].tolist()))})"
                else:
                    dm = default_all
                    dsm = L.grid_stat(p["x"][dm], p["y"][dm], p["z"][dm], g, "max")
                    out, units, desc = np.clip(dsm - dtm, 0, None), "m", "Height above ground (DSM − DTM)"
            elif params.product == "dsm":
                m = pick(params.classes, default_all)
                out, units, desc = L.grid_stat(p["x"][m], p["y"][m], p["z"][m], g, "max"), "m", "DSM (highest point per cell)"
            elif params.product == "density":
                m = pick(params.classes, default_all)
                out, units, desc = L.grid_count(p["x"][m], p["y"][m], g) / params.resolution_m ** 2, "points/m²", "Point density"
                out = out.astype(float)
            else:
                m = pick(params.classes, default_all)
                out, units, desc = L.grid_stat(p["x"][m], p["y"][m], p["intensity"][m].astype(float), g, "mean"), "intensity (sensor units)", "Mean intensity"
        except L.LidarError as exc:
            raise OperationValidationError(str(exc)) from exc
        ctx.progress(0.85, "Writing raster")
        out_id = uuid.uuid4()
        d = _dataset_dir(out_id)
        tmp = d / "work.tif"
        with rasterio.open(tmp, "w", driver="GTiff", width=g.nx, height=g.ny, count=1, dtype="float32", crs=src.crs_wkt,
                           transform=from_origin(g.x0, g.y0 + g.ny * g.res, g.res, g.res), nodata=float("nan"), compress="DEFLATE", tiled=True,
                           blockxsize=256, blockysize=256) as dst:
            dst.write(out[::-1].astype("float32"), 1)  # rows north → south
            dst.set_band_description(1, desc)
        cog = d / "data.tif"
        write_cog(tmp, cog)
        tmp.unlink()
        n_empty = int(np.isnan(out).sum())
        if n_empty:
            ctx.warnings.append(f"{n_empty:,} of {out.size:,} cells are NoData (no points within {gap:g} m or outside the hull).")
        nd = Dataset(id=out_id, project_id=ctx.project.id, kind="raster", data_status="processed", source_format="derived", crs_origin="inherited",
                     name=params.output_name or f"{src.name} — {params.product.upper()} {params.resolution_m:g} m")
        return [register_raster(ctx.db, ctx.project, nd, cog, operation=self.id, params=params.model_dump(), inputs=[str(src.id)], run_id=ctx.run_id,
                                extra_meta={"derived_from": str(src.id), "pointcloud_product": {"product": params.product, "units": units, "description": desc,
                                                                                                "n_points_used": int(m.sum()), "max_gap_m": gap}})]


POINTCLOUD_OPS = [GroundOp, RasterOp]
