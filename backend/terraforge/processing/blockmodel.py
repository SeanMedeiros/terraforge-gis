"""Block models: ordinary/simple kriging of drillhole data into a regular block model.

The data (table, field, domain, value handling, top-cut) are those recorded with the saved variogram model, so the
estimate is consistent with the variography it relies on. Blocks can be restricted to units of a 3-D geological
model (block centre in a model cell of those units, nearest-cell lookup).
"""

from __future__ import annotations

import math
import uuid
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field, model_validator
from pyproj import CRS
from sqlalchemy.orm import Session

from ..geology import kriging as K
from ..geology import variography as V
from ..models import Dataset, VariogramModel
from .base import ExecContext, InputSpec, Operation, OperationValidationError

REF_JH = "Journel, A.G., Huijbregts, C.J. (1978). Mining Geostatistics, ch. V. Academic Press."
REF_GSLIB = "Deutsch, C.V., Journel, A.G. (1998). GSLIB: Geostatistical Software Library, 2nd ed. (kt3d). Oxford University Press."
REF_VANN = "Vann, J., Jackson, S., Bertoli, O. (2003). Quantitative kriging neighbourhood analysis. 5th Int. Mining Geology Conf., AusIMM."

MAX_BLOCKS = 2_000_000
MAX_ESTIMATED = 400_000
FIELDS = [  # name, description
    ("estimate", "kriged estimate"),
    ("kriging_variance", "kriging variance (block support)"),
    ("slope", "slope of regression of the true block value on the estimate"),
    ("efficiency", "kriging efficiency (C̄(V,V) − σ²K)/C̄(V,V)"),
    ("n_samples", "number of samples used"),
    ("n_holes", "number of holes used"),
    ("mean_distance", "mean Euclidean distance to the samples (m)"),
    ("weight_sum", "sum of the kriging weights"),
]


class SearchIn(BaseModel):
    ranges: list[float] | None = Field(None, min_length=3, max_length=3, description="Search ellipsoid (m); default: variogram ranges")
    azimuth: float | None = Field(None, description="Rotation of the ellipsoid: azimuth (degrees); default: the variogram's")
    dip: float | None = Field(None, description="Rotation of the ellipsoid: dip (degrees); default: the variogram's")
    rake: float | None = Field(None, description="Rotation of the ellipsoid: rake (degrees); default: the variogram's")
    min_samples: int = Field(4, ge=1, le=200, description="Blocks with fewer samples in the ellipsoid are not estimated")
    max_samples: int = Field(24, ge=1, le=200, description="At most this many nearest samples per block")
    max_per_hole: int | None = Field(4, ge=1, le=200, description="At most this many samples from one drillhole (empty: no limit)")
    max_per_octant: int | None = Field(None, ge=1, le=200, description="Octant search: at most this many samples per octant")
    min_octants: int = Field(0, ge=0, le=8, description="Estimate only blocks whose samples occupy at least this many octants")


class BlockModelParams(BaseModel):
    name: str = Field(..., min_length=1, max_length=255, description="Name of the output block model")
    variogram_id: str = Field(..., description="Saved variogram model (version) used for kriging")
    block_size: list[float] = Field(..., min_length=3, max_length=3, description="Block size along x, y, z (m)")
    extent: list[float] | None = Field(None, min_length=6, max_length=6, description="xmin xmax ymin ymax zmin zmax; default: data extent + padding")
    padding: float = Field(0.0, ge=0, description="Added around the data extent when no extent is given (m)")
    units: list[int] | None = Field(None, description="Geological-model unit ids the blocks must lie in (needs a model input)")
    method: Literal["ok", "sk"] = Field("ok", description="ok: ordinary kriging; sk: simple kriging with a known mean")
    sk_mean: float | None = Field(None, description="Mean for simple kriging (default: the data mean, declustered when "
                                  "declustering is on)")
    decluster: bool = Field(False, description="Report the declustered mean (cell declustering) and use it for simple kriging")
    decluster_cell: float | None = Field(None, gt=0, description="Declustering cell size (m); empty: searched for the minimum mean")
    search: SearchIn = Field(SearchIn(), description="Search neighbourhood: ellipsoid (default: the variogram ranges and rotation) and sample limits per block, hole and octant")
    discretisation: list[int] = Field([3, 3, 2], min_length=3, max_length=3, description="Points per block along x, y, z for block averages")
    cross_validation: bool = Field(True, description="Leave-one-out cross-validation at the samples, reported with the model")

    @model_validator(mode="after")
    def _check(self):
        if any(b <= 0 for b in self.block_size):
            raise ValueError("block sizes must be > 0")
        if any(n < 1 or n > 10 for n in self.discretisation) or math.prod(self.discretisation) > 216:
            raise ValueError("discretisation: 1–10 points per axis, at most 216 in total")
        if self.extent is not None:
            e = self.extent
            if not (e[0] < e[1] and e[2] < e[3] and e[4] < e[5]):
                raise ValueError("extent must be xmin < xmax, ymin < ymax, zmin < zmax")
        if self.search.min_samples > self.search.max_samples:
            raise ValueError("min_samples must not exceed max_samples")
        if self.search.ranges is not None and any(r <= 0 for r in self.search.ranges):
            raise ValueError("search ranges must be > 0")
        return self


def _variogram(db: Session, project_id, vid: str) -> VariogramModel:
    try:
        v = db.get(VariogramModel, uuid.UUID(vid))
    except ValueError:
        v = None
    if v is None or v.project_id != project_id:
        raise OperationValidationError("Variogram model not found in this project")
    return v


def _grid(params: BlockModelParams, xyz: np.ndarray | None):
    if params.extent is not None:
        e = params.extent
    else:
        if xyz is None:
            raise OperationValidationError("No extent given and no data to derive it from")
        lo, hi = xyz.min(axis=0) - params.padding, xyz.max(axis=0) + params.padding
        e = [lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]]
    bs = params.block_size
    shape = [max(1, int(math.ceil((e[2 * i + 1] - e[2 * i]) / bs[i] - 1e-9))) for i in range(3)]
    origin = [e[2 * i] for i in range(3)]
    return origin, shape


def block_centres(origin, size, shape) -> np.ndarray:
    """(n, 3) centres in x-fastest order (matches VTK ImageData cell order)."""
    ax = [origin[i] + (np.arange(shape[i]) + 0.5) * size[i] for i in range(3)]
    Z, Y, X = np.meshgrid(ax[2], ax[1], ax[0], indexing="ij")
    return np.column_stack([X.ravel(), Y.ravel(), Z.ravel()])


def unit_at(model_npz, pts: np.ndarray) -> np.ndarray:
    """Geological-model unit id at points (nearest model cell; −1 outside the model extent)."""
    lith, gx, gy, gz = model_npz["lith"], model_npz["x"], model_npz["y"], model_npz["z"]
    out = np.full(len(pts), -1, dtype=np.int32)
    idx = []
    inside = np.ones(len(pts), bool)
    for a, g in enumerate((gx, gy, gz)):
        d = g[1] - g[0] if len(g) > 1 else 1.0
        i = np.rint((pts[:, a] - g[0]) / d).astype(int)
        inside &= (pts[:, a] >= g[0] - d / 2) & (pts[:, a] <= g[-1] + d / 2)
        idx.append(np.clip(i, 0, len(g) - 1))
    out[inside] = lith[idx[0][inside], idx[1][inside], idx[2][inside]]
    return out


def write_block_vti(path, origin, size, shape, arrays: dict[str, np.ndarray]) -> None:
    """VTK XML ImageData with one cell array per field (x fastest); NaN = no value."""
    nx, ny, nz = shape
    with open(path, "w") as f:
        f.write('<?xml version="1.0"?>\n<VTKFile type="ImageData" version="0.1" byte_order="LittleEndian">\n')
        f.write(f'<ImageData WholeExtent="0 {nx} 0 {ny} 0 {nz}" Origin="{origin[0]} {origin[1]} {origin[2]}" '
                f'Spacing="{size[0]} {size[1]} {size[2]}">\n<Piece Extent="0 {nx} 0 {ny} 0 {nz}">\n<CellData>\n')
        for name, a in arrays.items():
            t = "Float32" if a.dtype.kind == "f" else "Int32"
            f.write(f'<DataArray type="{t}" Name="{name}" format="ascii">\n')
            for i in range(0, len(a), 30):
                f.write(" ".join(("nan" if not np.isfinite(v) else f"{v:.6g}") if t == "Float32" else str(int(v)) for v in a[i:i + 30]) + "\n")
            f.write("</DataArray>\n")
        f.write("</CellData>\n</Piece>\n</ImageData>\n</VTKFile>\n")


class BlockModelKrigeOp(Operation):
    id = "blockmodel.krige"
    title = "Block model by kriging"
    category = "Geostatistics"
    description = ("Ordinary or simple kriging of drillhole composites into a regular block model with a saved variogram "
                   "model, anisotropic search and block discretisation; kriging variance, slope of regression, kriging "
                   "efficiency and cross-validation.")
    version = "1.0"
    inputs = [InputSpec("boreholes", "boreholes", "Borehole dataset (source of the variogram data)"),
              InputSpec("model", "geomodel", "3-D geological model to restrict the blocks to units (optional)", optional=True)]
    Params = BlockModelParams
    output_kind = "block_model"
    references = [REF_JH, REF_GSLIB, REF_VANN]
    limitations = [
        "Regular, non-rotated block model; no sub-blocking. Domain restriction by the block centre (nearest model cell).",
        "Hard domain boundaries only through the data selection of the variogram (samples of one domain).",
        "Kriging smooths: the grade-tonnage curve of estimates is not that of the true blocks.",
    ]

    def validate(self, inputs, params: BlockModelParams) -> list[str]:
        warns = []
        if params.units and inputs.get("model") is None:
            raise OperationValidationError("Unit restriction needs a 3-D geological model input")
        if inputs.get("model") is not None and not params.units:
            raise OperationValidationError("Choose the geological-model units the blocks must lie in")
        if params.method == "sk" and params.sk_mean is None:
            warns.append("Simple kriging mean not given: the data mean will be used (not declustered)")
        if params.extent is not None:
            e = params.extent
            n = math.prod(max(1, math.ceil((e[2 * i + 1] - e[2 * i]) / params.block_size[i])) for i in range(3))
            if n > MAX_BLOCKS:
                raise OperationValidationError(f"{n:,} blocks; at most {MAX_BLOCKS:,} — use larger blocks or a smaller extent")
        return warns

    def execute(self, ctx: ExecContext, params: BlockModelParams) -> list[Dataset]:
        from ..services.importers import _dataset_dir
        from ..services.provenance import software_version
        from ..services.storage import abs_from_data, rel_to_data
        from ..services.variography import load_points

        db = ctx.db
        bh = ctx.inputs["boreholes"]
        gm = ctx.inputs.get("model")
        self.validate(ctx.inputs, params)
        vg = _variogram(db, ctx.project.id, params.variogram_id)
        if vg.dataset_id is not None and vg.dataset_id != bh.id:
            raise OperationValidationError("The variogram was computed on another borehole dataset")
        src = vg.source
        if src.get("indicator_threshold") is not None:
            raise OperationValidationError("This is an indicator variogram: use “Block model by indicator kriging”")
        if vg.model.get("kind") == "lmc":
            raise OperationValidationError("This is a coregionalisation: use “Block model by co-kriging”")
        try:
            pd = load_points(db, bh, table=src["table"], field=src["field"], domain_table=src.get("domain_table"),
                             domain_field=src.get("domain_field"), domain_value=src.get("domain_value"), bdl=src.get("bdl", "half"),
                             negative_is_bdl=src.get("negative_is_bdl", True), top_cut=src.get("top_cut"))
        except ValueError as exc:
            raise OperationValidationError(str(exc)) from exc
        model = V.Model.from_dict(vg.model)
        longest = max(model.structures, key=lambda s: max(s.ranges))
        sp = params.search
        search = K.Search(tuple(sp.ranges) if sp.ranges else tuple(longest.ranges),
                          azimuth=model.azimuth if sp.azimuth is None else sp.azimuth,
                          dip=model.dip if sp.dip is None else sp.dip, rake=model.rake if sp.rake is None else sp.rake,
                          min_samples=sp.min_samples, max_samples=sp.max_samples, max_per_hole=sp.max_per_hole,
                          max_per_octant=sp.max_per_octant, min_octants=sp.min_octants)
        try:
            search.validate()
        except ValueError as exc:
            raise OperationValidationError(str(exc)) from exc
        origin, shape = _grid(params, pd.xyz)
        nblk = math.prod(shape)
        if nblk > MAX_BLOCKS:
            raise OperationValidationError(f"{nblk:,} blocks; at most {MAX_BLOCKS:,} — use larger blocks or a smaller extent")
        centres = block_centres(origin, params.block_size, shape)
        domain = np.ones(nblk, bool)
        unit_ids = None
        if gm is not None:
            if gm.crs_wkt and bh.crs_wkt and not CRS.from_wkt(gm.crs_wkt).equals(CRS.from_wkt(bh.crs_wkt)):
                raise OperationValidationError("The geological model and the drillholes are in different CRSs")
            npz = np.load(abs_from_data(gm.storage_path))
            unit_ids = unit_at(npz, centres)
            domain = np.isin(unit_ids, params.units)
            if not domain.any():
                raise OperationValidationError("No block centre lies in the chosen geological-model units")
        n_est = int(domain.sum())
        if n_est > MAX_ESTIMATED:
            raise OperationValidationError(f"{n_est:,} blocks to estimate; at most {MAX_ESTIMATED:,}")
        dec = None
        if params.decluster:
            from ..geology.declustering import decluster

            try:
                d = decluster(pd.xyz, pd.value, lengths=pd.length, cell_size=params.decluster_cell)
            except ValueError as exc:
                raise OperationValidationError(f"Declustering: {exc}") from exc
            dec = {"cell_size": d.cell_size, "mean": d.mean, "naive_mean": d.naive_mean,
                   "chosen": "searched" if params.decluster_cell is None else "given"}
        sk_mean = (params.sk_mean if params.sk_mean is not None
                   else dec["mean"] if dec else float(pd.value.mean()))
        ctx.progress(0.02, f"Kriging {n_est:,} blocks from {len(pd.value)} samples")
        r = K.krige(pd.xyz, pd.value, pd.hole, centres[domain], model, search, params.method, sk_mean,
                    tuple(params.block_size), tuple(params.discretisation),
                    progress=lambda f: ctx.progress(0.02 + 0.8 * f, "Kriging"))
        arrays: dict[str, np.ndarray] = {}
        for name, vals, dtype in [("estimate", r.estimate, np.float32), ("kriging_variance", r.variance, np.float32),
                                  ("slope", r.slope, np.float32), ("efficiency", r.efficiency, np.float32),
                                  ("n_samples", r.n_samples, np.int32), ("n_holes", r.n_holes, np.int32),
                                  ("mean_distance", r.mean_dist, np.float32), ("weight_sum", r.weight_sum, np.float32)]:
            full = np.full(nblk, np.nan if dtype == np.float32 else 0, dtype=dtype)
            full[domain] = vals
            arrays[name] = full
        arrays["in_domain"] = domain.astype(np.int32)
        if unit_ids is not None:
            arrays["model_unit"] = unit_ids.astype(np.int32)

        cv = None
        if params.cross_validation:
            ctx.progress(0.85, "Cross-validation (leave one out)")
            cv = K.cross_validate(pd.xyz, pd.value, pd.hole, model, search, params.method, sk_mean)["summary"]

        est = arrays["estimate"][domain]
        okm = np.isfinite(est)
        stats = {
            "blocks_total": nblk, "blocks_in_domain": n_est, "blocks_estimated": int(okm.sum()),
            "blocks_not_estimated": int((~okm).sum()), "failed_systems": r.failed,
            "estimate_mean": float(est[okm].mean()) if okm.any() else None,
            "estimate_variance": float(est[okm].var()) if okm.any() else None,
            "data_mean": float(pd.value.mean()), "data_variance": float(pd.value.var()), "data_n": int(len(pd.value)),
            "block_variance": r.block_variance, "sk_mean": sk_mean if params.method == "sk" else None,
            "declustering": dec, "blocks_too_few_octants": r.too_few_octants,
            "slope_mean": float(np.nanmean(arrays["slope"][domain])) if okm.any() else None,
            "slope_below_0_8": float(np.nanmean(arrays["slope"][domain][okm] < 0.8)) if okm.any() else None,
            "efficiency_mean": float(np.nanmean(arrays["efficiency"][domain])) if okm.any() else None,
        }
        warnings = []
        few = stats["blocks_not_estimated"] - r.too_few_octants - r.failed
        if few > 0:
            warnings.append(f"{few:,} blocks in the domain have fewer than {search.min_samples} samples "
                            "within the search ellipsoid and are not estimated")
        if stats["slope_below_0_8"] and stats["slope_below_0_8"] > 0.5:
            warnings.append(f"{stats['slope_below_0_8']:.0%} of the estimated blocks have a slope of regression below 0.8 "
                            "(conditionally biased); consider larger blocks or a wider search")
        if r.too_few_octants:
            warnings.append(f"{r.too_few_octants:,} blocks have samples in fewer than {search.min_octants} octants and are "
                            "not estimated")
        if r.failed:
            warnings.append(f"{r.failed} kriging systems were singular (duplicate sample locations?) and were skipped")
        if vg.fit and vg.fit.get("warnings"):
            warnings.append("The variogram fit had warnings: " + "; ".join(vg.fit["warnings"]))
        ctx.warnings.extend(warnings)

        # ranges for display (2nd–98th percentile of the estimates)
        ranges = {}
        for name in ("estimate", "kriging_variance", "slope", "efficiency", "n_samples", "mean_distance"):
            a = arrays[name][domain].astype(float)
            a = a[np.isfinite(a)]
            if a.size:
                lo, hi = (np.percentile(a, [2, 98]) if name == "estimate" else (a.min(), a.max()))
                ranges[name] = [float(lo), float(hi) if hi > lo else float(lo) + 1e-9]

        bid = uuid.uuid4()
        d = _dataset_dir(bid)
        np.savez_compressed(d / "blocks.npz", origin=np.array(origin), size=np.array(params.block_size), shape=np.array(shape), **arrays)
        np.savez_compressed(d / "samples.npz", xyz=pd.xyz, value=pd.value, hole=pd.hole, holes=np.array(pd.holes))
        write_block_vti(d / "blocks.vti", origin, params.block_size, shape, arrays)
        unit = pd.summary.get("unit")
        meta = {"block_model": {
            "origin": origin, "block_size": params.block_size, "shape": shape, "field": src["field"], "unit": unit,
            "fields": [{"name": n, "description": desc} for n, desc in FIELDS] + [{"name": "in_domain", "description": "block in the estimation domain"}]
                      + ([{"name": "model_unit", "description": "geological-model unit at the block centre"}] if unit_ids is not None else []),
            "ranges": ranges, "stats": stats, "cross_validation": cv, "warnings": warnings,
            "source": {**src, "borehole_dataset_id": str(bh.id)},
            "variogram": {"id": str(vg.id), "name": vg.name, "version": vg.version, "model": vg.model},
            "search": {"ranges": list(search.ranges), "azimuth": search.azimuth, "dip": search.dip, "rake": search.rake,
                       "min_samples": search.min_samples, "max_samples": search.max_samples, "max_per_hole": search.max_per_hole,
                       "max_per_octant": search.max_per_octant, "min_octants": search.min_octants},
            "method": params.method, "discretisation": params.discretisation,
            "geomodel": {"id": str(gm.id), "units": params.units} if gm is not None else None,
            "software_version": software_version(),
        }}
        x0, y0 = origin[0], origin[1]
        x1, y1 = x0 + shape[0] * params.block_size[0], y0 + shape[1] * params.block_size[1]
        crs = CRS.from_wkt(bh.crs_wkt)
        from ..services.crs_service import transformer

        lon, lat = transformer(crs, CRS.from_epsg(4326)).transform([x0, x1, x1, x0], [y0, y0, y1, y1])
        ds = Dataset(id=bid, project_id=ctx.project.id, kind="block_model", data_status="interpreted", name=params.name,
                     source_format="derived", crs_wkt=crs.to_wkt(), crs_epsg=crs.to_epsg(min_confidence=90), crs_name=crs.name,
                     crs_origin="inherited", storage_path=rel_to_data(d / "blocks.npz"), produced_by_run_id=ctx.run_id,
                     feature_count=int(okm.sum()), bounds_native=[x0, y0, x1, y1],
                     bounds_wgs84=[min(lon), min(lat), max(lon), max(lat)], metadata_=meta)
        db.add(ds)
        db.flush()
        ctx.progress(1.0, f"{stats['blocks_estimated']:,} blocks estimated")
        return [ds]


BLOCKMODEL_OPS = [BlockModelKrigeOp]
