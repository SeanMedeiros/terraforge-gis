"""Block models by ordinary co-kriging of two drillhole variables with a saved coregionalisation (LMC).

The data (table, primary and secondary fields, domain, below-detection handling, top-cuts) are those recorded with
the coregionalisation. Each variable uses all its own samples (heterotopic data allowed). The method is in
:mod:`terraforge.geology.coreg`.
"""

from __future__ import annotations

import math
import uuid
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field, model_validator
from pyproj import CRS

from ..geology import coreg as CR
from ..geology import kriging as K
from .base import ExecContext, InputSpec, Operation, OperationValidationError
from .blockmodel import MAX_BLOCKS, SearchIn, _grid, _variogram, block_centres, unit_at, write_block_vti

REF_GV = ("Goulard, M., Voltz, M. (1992). Linear coregionalization model: tools for estimation and choice of "
          "cross-variogram matrix. Mathematical Geology 24(3), 269–286.")
REF_WACK = "Wackernagel, H. (2003). Multivariate Geostatistics, 3rd ed. Springer."
REF_GOOV = "Goovaerts, P. (1997). Geostatistics for Natural Resources Evaluation, ch. 6. Oxford University Press."
REF_IS = "Isaaks, E.H., Srivastava, R.M. (1989). An Introduction to Applied Geostatistics, ch. 17. Oxford University Press."

MAX_ESTIMATED = 400_000


class CoKParams(BaseModel):
    name: str = Field(..., min_length=1, max_length=255, description="Name of the output block model")
    coregionalisation_id: str = Field(..., description="Saved linear model of coregionalisation (direct and cross variograms)")
    block_size: list[float] = Field(..., min_length=3, max_length=3, description="Block size along x, y, z (m)")
    extent: list[float] | None = Field(None, min_length=6, max_length=6, description="xmin xmax ymin ymax zmin zmax; default: data extent + padding")
    padding: float = Field(0.0, ge=0, description="Added around the data extent when no extent is given (m)")
    units: list[int] | None = Field(None, description="Geological-model unit ids the blocks must lie in (needs a model input)")
    method: Literal["ock", "sock"] = Field("ock", description="Traditional (Σλ2 = 0) or standardised ordinary co-kriging")
    search: SearchIn = Field(SearchIn(), description="Search neighbourhood: ellipsoid (default: the variogram ranges and rotation) and sample limits per block, hole and octant")
    secondary_max_samples: int = Field(16, ge=0, le=128, description="Secondary samples per block (same ellipsoid)")
    discretisation: list[int] = Field([3, 3, 2], min_length=3, max_length=3, description="Points per block along x, y, z for block averages")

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
        return self


class BlockModelCoKrigeOp(Operation):
    id = "blockmodel.cokrige"
    title = "Block model by co-kriging"
    category = "Geostatistics"
    description = ("Ordinary co-kriging of a primary drillhole variable with a correlated secondary one, using a saved "
                   "linear model of coregionalisation: estimate, co-kriging variance and the ordinary-kriging variance "
                   "with the same primary samples, so the gain from the secondary is visible per block.")
    version = "1.0"
    inputs = [InputSpec("boreholes", "boreholes", "Borehole dataset (source of the coregionalisation data)"),
              InputSpec("model", "geomodel", "3-D geological model to restrict the blocks to units (optional)", optional=True)]
    Params = CoKParams
    output_kind = "block_model"
    references = [REF_GV, REF_WACK, REF_GOOV, REF_IS]
    limitations = [
        "Two variables; ordinary co-kriging only (no simple, collocated or indicator co-kriging).",
        "Standardised co-kriging shifts the secondary by the difference of the global (not declustered) means.",
        "The secondary samples are searched with the primary's ellipsoid; their count is not a condition for estimation.",
        "Regular, non-rotated block model; domain restriction by the block centre (nearest geological-model cell).",
        "No co-kriging cross-validation.",
    ]

    def validate(self, inputs, params: CoKParams) -> list[str]:
        if params.units and inputs.get("model") is None:
            raise OperationValidationError("Unit restriction needs a 3-D geological model input")
        if inputs.get("model") is not None and not params.units:
            raise OperationValidationError("Choose the geological-model units the blocks must lie in")
        if params.extent is not None:
            e = params.extent
            n = math.prod(max(1, math.ceil((e[2 * i + 1] - e[2 * i]) / params.block_size[i])) for i in range(3))
            if n > MAX_BLOCKS:
                raise OperationValidationError(f"{n:,} blocks; at most {MAX_BLOCKS:,}")
        return []

    def execute(self, ctx: ExecContext, params: CoKParams) -> list:
        from ..models import Dataset
        from ..services.crs_service import transformer
        from ..services.grade_stats import StatsError
        from ..services.importers import _dataset_dir
        from ..services.provenance import software_version
        from ..services.storage import abs_from_data, rel_to_data
        from ..services.variography import load_pair

        db = ctx.db
        bh = ctx.inputs["boreholes"]
        gm = ctx.inputs.get("model")
        self.validate(ctx.inputs, params)
        vg = _variogram(db, ctx.project.id, params.coregionalisation_id)
        if vg.model.get("kind") != "lmc":
            raise OperationValidationError(f"{vg.name} is a single-variable variogram, not a coregionalisation")
        if vg.dataset_id is not None and vg.dataset_id != bh.id:
            raise OperationValidationError("The coregionalisation was computed on another borehole dataset")
        lmc = CR.LMC.from_dict(vg.model)
        errs = lmc.validate()
        if errs:
            raise OperationValidationError("The coregionalisation is not valid: " + "; ".join(errs))
        src = vg.source
        try:
            pd = load_pair(db, bh, table=src["table"], field=src["field"], secondary_field=src["secondary_field"],
                           domain_table=src.get("domain_table"), domain_field=src.get("domain_field"),
                           domain_value=src.get("domain_value"), bdl=src.get("bdl", "half"),
                           negative_is_bdl=src.get("negative_is_bdl", True), top_cut=src.get("top_cut"),
                           secondary_top_cut=src.get("secondary_top_cut"))
        except StatsError as exc:
            raise OperationValidationError(str(exc)) from exc
        p1, p2 = pd.primary, pd.secondary
        longest = max(range(len(lmc.types)), key=lambda s: max(lmc.ranges[s]))
        sp = params.search
        search = K.Search(tuple(sp.ranges) if sp.ranges else tuple(lmc.ranges[longest]),
                          azimuth=lmc.azimuth if sp.azimuth is None else sp.azimuth,
                          dip=lmc.dip if sp.dip is None else sp.dip, rake=lmc.rake if sp.rake is None else sp.rake,
                          min_samples=sp.min_samples, max_samples=sp.max_samples, max_per_hole=sp.max_per_hole,
                          max_per_octant=sp.max_per_octant, min_octants=sp.min_octants)
        try:
            search.validate()
        except ValueError as exc:
            raise OperationValidationError(str(exc)) from exc
        search2 = K.Search(search.ranges, search.azimuth, search.dip, search.rake, min_samples=1,
                           max_samples=max(params.secondary_max_samples, 1), max_per_hole=sp.max_per_hole)

        origin, shape = _grid(params, p1.xyz)
        nblk = math.prod(shape)
        if nblk > MAX_BLOCKS:
            raise OperationValidationError(f"{nblk:,} blocks; at most {MAX_BLOCKS:,}")
        centres = block_centres(origin, params.block_size, shape)
        domain = np.ones(nblk, bool)
        unit_ids = None
        if gm is not None:
            if gm.crs_wkt and bh.crs_wkt and not CRS.from_wkt(gm.crs_wkt).equals(CRS.from_wkt(bh.crs_wkt)):
                raise OperationValidationError("The geological model and the drillholes are in different CRSs")
            unit_ids = unit_at(np.load(abs_from_data(gm.storage_path)), centres)
            domain = np.isin(unit_ids, params.units)
            if not domain.any():
                raise OperationValidationError("No block centre lies in the chosen geological-model units")
        n_est = int(domain.sum())
        if n_est > MAX_ESTIMATED:
            raise OperationValidationError(f"{n_est:,} blocks to estimate; at most {MAX_ESTIMATED:,}")

        means = (float(p1.value.mean()), float(p2.value.mean()))
        x2, z2, h2 = p2.xyz, p2.value, p2.hole
        if params.secondary_max_samples == 0:  # primary only (ordinary kriging through the same code)
            x2, z2, h2 = x2[:0], z2[:0], h2[:0]
        ctx.progress(0.02, f"Co-kriging {n_est:,} blocks")
        if len(z2):
            r = CR.cokrige(p1.xyz, p1.value, p1.hole, x2, z2, h2, centres[domain], lmc, search, search2, params.method,
                           means, tuple(params.block_size), tuple(params.discretisation),
                           progress=lambda f: ctx.progress(0.02 + 0.9 * f, "Co-kriging"))
        else:
            ok = K.krige(p1.xyz, p1.value, p1.hole, centres[domain], lmc.direct(0), search,
                         block_size=tuple(params.block_size), nd=tuple(params.discretisation))
            z = np.zeros(n_est, np.int32)
            r = CR.CoKrigeResult(ok.estimate, ok.variance, ok.variance, np.where(np.isfinite(ok.estimate), 0.0, np.nan),
                                 ok.n_samples, z, ok.n_holes, ok.mean_dist, ok.block_variance, ok.failed, ok.too_few_octants)
        ok_ = np.isfinite(r.estimate)

        def full(vals, dtype=np.float32):
            a = np.full(nblk, np.nan if dtype == np.float32 else 0, dtype=dtype)
            a[domain] = vals
            return a

        with np.errstate(invalid="ignore", divide="ignore"):
            gain = np.where(r.ok_variance > 0, 1 - r.variance / r.ok_variance, np.nan)
        arrays = {"estimate": full(r.estimate), "cokriging_variance": full(r.variance), "ok_variance": full(r.ok_variance),
                  "variance_reduction": full(gain), "secondary_weight": full(r.weight_secondary),
                  "n_samples": full(r.n_primary, np.int32), "n_secondary": full(r.n_secondary, np.int32),
                  "n_holes": full(r.n_holes, np.int32), "mean_distance": full(r.mean_dist)}
        u = p1.summary.get("unit")
        fields = [("estimate", f"co-kriged {src['field']}"), ("cokriging_variance", "co-kriging variance"),
                  ("ok_variance", "ordinary-kriging variance with the same primary samples"),
                  ("variance_reduction", "variance reduction from the secondary (1 − co-kriging / kriging variance)"),
                  ("secondary_weight", "sum of the absolute secondary weights"),
                  ("n_samples", "number of primary samples used"), ("n_secondary", "number of secondary samples used"),
                  ("n_holes", "number of holes used (primary)"), ("mean_distance", "mean distance to the primary samples (m)")]
        arrays["in_domain"] = domain.astype(np.int32)
        fields.append(("in_domain", "block in the estimation domain"))
        if unit_ids is not None:
            arrays["model_unit"] = unit_ids.astype(np.int32)
            fields.append(("model_unit", "geological-model unit at the block centre"))

        g = gain[ok_]
        stats = {"blocks_total": nblk, "blocks_in_domain": n_est, "blocks_estimated": int(ok_.sum()),
                 "blocks_not_estimated": int((~ok_).sum()), "failed_systems": r.failed,
                 "blocks_too_few_octants": r.too_few_octants,
                 "estimate_mean": float(r.estimate[ok_].mean()) if ok_.any() else None,
                 "data_mean": means[0], "data_n": int(len(p1.value)), "secondary_mean": means[1],
                 "secondary_n": int(len(p2.value)), "isotopic_n": int(len(pd.iso1)), "correlation": pd.correlation,
                 "variance_reduction_mean": float(np.nanmean(g)) if ok_.any() else None,
                 "secondary_weight_mean": float(np.nanmean(r.weight_secondary[ok_])) if ok_.any() else None,
                 "block_variance": r.block_variance}
        warnings: list[str] = []
        few = stats["blocks_not_estimated"] - r.too_few_octants - r.failed
        if few > 0:
            warnings.append(f"{few:,} blocks in the domain have fewer than {search.min_samples} primary samples within the "
                            "search ellipsoid and are not estimated")
        if r.too_few_octants:
            warnings.append(f"{r.too_few_octants:,} blocks have primary samples in fewer than {search.min_octants} octants")
        if r.failed:
            warnings.append(f"{r.failed} co-kriging systems were singular and were skipped")
        if ok_.any() and stats["variance_reduction_mean"] is not None and stats["variance_reduction_mean"] < 0.01:
            warnings.append(f"The secondary reduces the estimation variance by {stats['variance_reduction_mean']:.1%} on "
                            "average: co-kriging adds almost nothing to kriging here (weak cross-correlation, or the "
                            "secondary is sampled where the primary already is)")
        if pd.correlation is not None and abs(pd.correlation) < 0.2:
            warnings.append(f"The correlation of the two variables at the {len(pd.iso1)} intervals with both is "
                            f"{pd.correlation:.2f}")
        if vg.fit and (vg.fit.get("stats") or {}).get("warnings"):
            warnings.append(f"The fit of {vg.name} had warnings: " + "; ".join(vg.fit["stats"]["warnings"]))
        ctx.warnings.extend(warnings)

        ranges = {}
        for name, _d in fields:
            if name == "in_domain":
                continue
            a = arrays[name][domain].astype(float)
            a = a[np.isfinite(a)]
            if a.size:
                lo, hi = (np.percentile(a, [2, 98]) if name == "estimate" else (a.min(), a.max()))
                ranges[name] = [float(lo), float(hi) if hi > lo else float(lo) + 1e-9]

        bid = uuid.uuid4()
        d = _dataset_dir(bid)
        np.savez_compressed(d / "blocks.npz", origin=np.array(origin), size=np.array(params.block_size), shape=np.array(shape), **arrays)
        np.savez_compressed(d / "samples.npz", xyz=p1.xyz, value=p1.value, hole=p1.hole, holes=np.array(p1.holes))
        write_block_vti(d / "blocks.vti", origin, params.block_size, shape, arrays)
        meta = {"block_model": {
            "origin": origin, "block_size": params.block_size, "shape": shape, "field": src["field"], "unit": u,
            "fields": [{"name": n, "description": desc} for n, desc in fields], "ranges": ranges, "stats": stats,
            "cross_validation": None, "warnings": warnings,
            "cokriging": {"secondary_field": src["secondary_field"], "secondary_unit": p2.summary.get("unit"),
                          "means": list(means), "secondary_max_samples": params.secondary_max_samples,
                          "correlation": lmc.correlation()},
            "source": {k: v for k, v in src.items() if k != "kind"} | {"borehole_dataset_id": str(bh.id)},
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
        lon, lat = transformer(crs, CRS.from_epsg(4326)).transform([x0, x1, x1, x0], [y0, y0, y1, y1])
        ds = Dataset(id=bid, project_id=ctx.project.id, kind="block_model", data_status="interpreted", name=params.name,
                     source_format="derived", crs_wkt=crs.to_wkt(), crs_epsg=crs.to_epsg(min_confidence=90), crs_name=crs.name,
                     crs_origin="inherited", storage_path=rel_to_data(d / "blocks.npz"), produced_by_run_id=ctx.run_id,
                     feature_count=int(ok_.sum()), bounds_native=[x0, y0, x1, y1],
                     bounds_wgs84=[min(lon), min(lat), max(lon), max(lat)], metadata_=meta)
        db.add(ds)
        db.flush()
        ctx.progress(1.0, f"{stats['blocks_estimated']:,} blocks estimated")
        return [ds]


COK_OPS = [BlockModelCoKrigeOp]
