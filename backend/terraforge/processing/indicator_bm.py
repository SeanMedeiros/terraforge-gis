"""Block models by indicator kriging (multiple-indicator or median-indicator).

The data (table, field, domain, below-detection handling, top-cut) are those recorded with the saved variogram
models, which must all describe the same data. With one variogram per threshold this is multiple-indicator kriging;
with a single variogram (normally the median-indicator variogram) median-indicator kriging. The method is in
:mod:`terraforge.geology.indicator`.
"""

from __future__ import annotations

import math
import uuid
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field, model_validator
from pyproj import CRS

from ..geology import indicator as IK
from ..geology import kriging as K
from ..geology import variography as V
from .base import ExecContext, InputSpec, Operation, OperationValidationError
from .blockmodel import MAX_BLOCKS, SearchIn, _grid, _variogram, block_centres, unit_at, write_block_vti

REF_JOURNEL = "Journel, A.G. (1983). Nonparametric estimation of spatial distributions. Mathematical Geology 15(3), 445–468."
REF_GSLIB = ("Deutsch, C.V., Journel, A.G. (1998). GSLIB: Geostatistical Software Library, 2nd ed. (ik3d, postik; "
             "order relations §V.1.6). Oxford University Press.")
REF_GOOV = "Goovaerts, P. (1997). Geostatistics for Natural Resources Evaluation, ch. 7. Oxford University Press."

MAX_WORK = 4_000_000  # estimated blocks × variogram models
SAME_DATA = ("table", "field", "domain_table", "domain_field", "domain_value", "bdl", "negative_is_bdl", "top_cut")


class IKParams(BaseModel):
    name: str = Field(..., min_length=1, max_length=255, description="Name of the output block model")
    variogram_ids: list[str] = Field(..., min_length=1, max_length=30,
                                     description="One indicator variogram per threshold (MIK), or one for all (median IK)")
    thresholds: list[float] | None = Field(None, max_length=30, description="Cut-offs t_1 < … < t_K; default: the "
                                           "thresholds of the indicator variograms (one per threshold)")
    block_size: list[float] = Field(..., min_length=3, max_length=3, description="Block size along x, y, z (m)")
    extent: list[float] | None = Field(None, min_length=6, max_length=6, description="xmin xmax ymin ymax zmin zmax; default: data extent + padding")
    padding: float = Field(0.0, ge=0, description="Added around the data extent when no extent is given (m)")
    units: list[int] | None = Field(None, description="Geological-model unit ids the blocks must lie in (needs a model input)")
    method: Literal["ok", "sk"] = Field("ok", description="Ordinary, or simple with the global (declustered) proportions")
    decluster: bool = Field(False, description="Cell-declustering weights for the global proportions and class means")
    decluster_cell: float | None = Field(None, gt=0, description="Declustering cell size (m); empty: searched for the minimum mean")
    search: SearchIn = Field(SearchIn(), description="Search neighbourhood: ellipsoid (default: the variogram ranges and rotation) and sample limits per block, hole and octant")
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
        if self.thresholds is not None:
            t = self.thresholds
            if len(t) < 1 or any(b <= a for a, b in zip(t, t[1:])):
                raise ValueError("thresholds must be strictly increasing")
        return self


def _fmt(t: float) -> str:
    return f"{t:.4g}"


class BlockModelIKOp(Operation):
    id = "blockmodel.ik"
    title = "Block model by indicator kriging"
    category = "Geostatistics"
    description = ("Multiple-indicator or median-indicator kriging of drillhole composites into a regular block model: "
                   "the proportion of each block above every cut-off, the E-type estimate and the local variance, with "
                   "order-relation corrections reported per block.")
    version = "1.0"
    inputs = [InputSpec("boreholes", "boreholes", "Borehole dataset (source of the variogram data)"),
              InputSpec("model", "geomodel", "3-D geological model to restrict the blocks to units (optional)", optional=True)]
    Params = IKParams
    output_kind = "block_model"
    references = [REF_JOURNEL, REF_GSLIB, REF_GOOV]
    limitations = [
        "The proportions above cut-off are those of point-support values within each block (indicator covariances "
        "averaged over the block), not of selective mining units: no change of support of the local distributions.",
        "Within each class the local distribution is the global distribution of the data in that class (tails "
        "included); the E-type and the grades above cut-off depend on these class means.",
        "Regular, non-rotated block model; domain restriction by the block centre (nearest geological-model cell).",
        "No indicator cross-validation; no soft (prior-probability) data.",
    ]

    def validate(self, inputs, params: IKParams) -> list[str]:
        if params.units and inputs.get("model") is None:
            raise OperationValidationError("Unit restriction needs a 3-D geological model input")
        if inputs.get("model") is not None and not params.units:
            raise OperationValidationError("Choose the geological-model units the blocks must lie in")
        if params.thresholds is not None and len(params.variogram_ids) not in (1, len(params.thresholds)):
            raise OperationValidationError(f"{len(params.variogram_ids)} variograms for {len(params.thresholds)} thresholds: "
                                           "give one variogram per threshold, or a single one for all")
        if params.extent is not None:
            e = params.extent
            n = math.prod(max(1, math.ceil((e[2 * i + 1] - e[2 * i]) / params.block_size[i])) for i in range(3))
            if n > MAX_BLOCKS:
                raise OperationValidationError(f"{n:,} blocks; at most {MAX_BLOCKS:,}")
        return []

    def execute(self, ctx: ExecContext, params: IKParams) -> list:
        from ..models import Dataset
        from ..services.crs_service import transformer
        from ..services.importers import _dataset_dir
        from ..services.provenance import software_version
        from ..services.storage import abs_from_data, rel_to_data
        from ..services.variography import load_points

        db = ctx.db
        bh = ctx.inputs["boreholes"]
        gm = ctx.inputs.get("model")
        self.validate(ctx.inputs, params)
        vgs = [_variogram(db, ctx.project.id, v) for v in params.variogram_ids]
        warnings: list[str] = []
        src = vgs[0].source
        for vg in vgs:
            if vg.model.get("kind") == "lmc":
                raise OperationValidationError(f"{vg.name} is a coregionalisation, not a variogram")
            if vg.dataset_id is not None and vg.dataset_id != bh.id:
                raise OperationValidationError(f"Variogram {vg.name} was computed on another borehole dataset")
            diff = [k for k in SAME_DATA if (vg.source.get(k) or None) != (src.get(k) or None)]
            if diff:
                raise OperationValidationError(f"Variogram {vg.name} describes other data than {vgs[0].name} "
                                               f"({', '.join(diff)} differ)")
        vthr = [vg.source.get("indicator_threshold") for vg in vgs]
        if params.thresholds is not None:
            thresholds = list(params.thresholds)
        elif len(vgs) > 1 and all(t is not None for t in vthr):
            thresholds = sorted(vthr)
            vgs = [vg for _, vg in sorted(zip(vthr, vgs), key=lambda p: p[0])]
            vthr = sorted(vthr)
        else:
            raise OperationValidationError("Give the thresholds (they are taken from the variograms only when there is "
                                           "one indicator variogram per threshold)")
        if len(vgs) not in (1, len(thresholds)):
            raise OperationValidationError("Give one variogram per threshold, or a single one for all")
        for k, (vg, tv) in enumerate(zip(vgs, vthr)):
            if tv is None:
                warnings.append(f"{vg.name} v{vg.version} is a variogram of the grades, not of indicators: its shape is "
                                "used for the indicators" + (" (the sill does not change the weights)" if len(vgs) == 1 else ""))
            elif len(vgs) > 1 and not math.isclose(tv, thresholds[k], rel_tol=1e-6, abs_tol=1e-12):
                warnings.append(f"{vg.name} v{vg.version} was computed at threshold {_fmt(tv)}, used for {_fmt(thresholds[k])}")
        try:
            pd = load_points(db, bh, table=src["table"], field=src["field"], domain_table=src.get("domain_table"),
                             domain_field=src.get("domain_field"), domain_value=src.get("domain_value"),
                             bdl=src.get("bdl", "half"), negative_is_bdl=src.get("negative_is_bdl", True),
                             top_cut=src.get("top_cut"))
            t = IK.check_thresholds(pd.value, thresholds)
        except ValueError as exc:
            raise OperationValidationError(str(exc)) from exc
        models = [V.Model.from_dict(vg.model) for vg in vgs]
        longest = max((s for m in models for s in m.structures), key=lambda s: max(s.ranges))
        m0 = models[0]
        sp = params.search
        search = K.Search(tuple(sp.ranges) if sp.ranges else tuple(longest.ranges),
                          azimuth=m0.azimuth if sp.azimuth is None else sp.azimuth,
                          dip=m0.dip if sp.dip is None else sp.dip, rake=m0.rake if sp.rake is None else sp.rake,
                          min_samples=sp.min_samples, max_samples=sp.max_samples, max_per_hole=sp.max_per_hole,
                          max_per_octant=sp.max_per_octant, min_octants=sp.min_octants)
        try:
            search.validate()
        except ValueError as exc:
            raise OperationValidationError(str(exc)) from exc

        origin, shape = _grid(params, pd.xyz)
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
        if n_est * len(models) > MAX_WORK:
            raise OperationValidationError(f"{n_est:,} blocks × {len(models)} variograms; at most {MAX_WORK:,} — use larger "
                                           "blocks, a smaller domain or fewer thresholds")

        w = pd.length.copy() if pd.length is not None and np.all(pd.length > 0) else np.ones(len(pd.value))
        dec = None
        if params.decluster:
            from ..geology.declustering import decluster

            try:
                d = decluster(pd.xyz, pd.value, lengths=w, cell_size=params.decluster_cell)
            except ValueError as exc:
                raise OperationValidationError(f"Declustering: {exc}") from exc
            w = w * d.weights
            dec = {"cell_size": d.cell_size, "mean": d.mean, "naive_mean": d.naive_mean,
                   "chosen": "searched" if params.decluster_cell is None else "given"}
        gF = IK.global_cdf(pd.value, t, w)
        cm, cv, cn = IK.class_stats(pd.value, t, w)

        ctx.progress(0.02, f"Indicator kriging of {n_est:,} blocks at {len(t)} thresholds")
        r = IK.ik(pd.xyz, pd.value, pd.hole, centres[domain], t, models, search, params.method, gF,
                  tuple(params.block_size), tuple(params.discretisation),
                  progress=lambda f: ctx.progress(0.02 + 0.9 * f, "Indicator kriging"))
        ok = np.isfinite(r.cdf).all(axis=1)
        e, lv = IK.etype(np.where(ok[:, None], r.cdf, 0.0), cm, cv)
        e[~ok], lv[~ok] = np.nan, np.nan
        prop, grade = IK.above(np.where(ok[:, None], r.cdf, 0.0), cm)

        def full(vals, dtype=np.float32):
            a = np.full(nblk, np.nan if dtype == np.float32 else 0, dtype=dtype)
            a[domain] = vals
            return a

        unit = pd.summary.get("unit")
        u = f" {unit}" if unit else ""
        arrays: dict[str, np.ndarray] = {"estimate": full(e), "local_variance": full(lv)}
        fields = [("estimate", "E-type estimate (mean of the local distribution)"),
                  ("local_variance", "variance of the local distribution")]
        for k, tk in enumerate(t):
            pk = np.where(ok, prop[:, k], np.nan)
            arrays[f"p_above_{k + 1}"] = full(pk)
            fields.append((f"p_above_{k + 1}", f"proportion of the block above {_fmt(tk)}{u}"))
        arrays["cdf_correction"] = full(r.correction)
        arrays["n_samples"] = full(r.n_samples, np.int32)
        arrays["n_holes"] = full(r.n_holes, np.int32)
        arrays["mean_distance"] = full(r.mean_dist)
        fields += [("cdf_correction", "largest order-relation correction of the kriged proportions"),
                   ("n_samples", "number of samples used"), ("n_holes", "number of holes used"),
                   ("mean_distance", "mean Euclidean distance to the samples (m)")]
        arrays["in_domain"] = domain.astype(np.int32)
        fields.append(("in_domain", "block in the estimation domain"))
        if unit_ids is not None:
            arrays["model_unit"] = unit_ids.astype(np.int32)
            fields.append(("model_unit", "geological-model unit at the block centre"))

        bvol = float(np.prod(params.block_size))
        curve = []
        for k, tk in enumerate(t):
            pk, gk = prop[ok, k], grade[ok, k]
            frac = float(pk.mean()) if ok.any() else None
            has = pk > 1e-12
            curve.append({"cutoff": float(tk), "fraction": frac, "volume": (frac or 0) * bvol * int(ok.sum()),
                          "mean_above": float((pk[has] * gk[has]).sum() / pk[has].sum()) if has.any() else None})
        corr = r.correction[ok]
        stats = {"blocks_total": nblk, "blocks_in_domain": n_est, "blocks_estimated": int(ok.sum()),
                 "blocks_not_estimated": int((~ok).sum()), "failed_systems": r.failed,
                 "blocks_too_few_octants": r.too_few_octants,
                 "estimate_mean": float(e[ok].mean()) if ok.any() else None,
                 "data_mean": float((w * pd.value).sum() / w.sum()), "data_mean_unweighted": float(pd.value.mean()),
                 "data_n": int(len(pd.value)), "declustering": dec,
                 "blocks_corrected": int((corr > 1e-6).sum()), "correction_mean": float(corr.mean()) if ok.any() else None,
                 "correction_max": float(corr.max()) if ok.any() else None}
        ind = {"variant": "median" if len(models) == 1 else "multiple", "thresholds": t.tolist(),
               "global_cdf": gF.tolist(), "class_means": cm.tolist(), "class_variances": cv.tolist(),
               "class_counts": cn.tolist(), "curve": curve,
               "weights": "length × declustering" if dec else "interval length"}
        few = stats["blocks_not_estimated"] - r.too_few_octants - r.failed
        if few > 0:
            warnings.append(f"{few:,} blocks in the domain have fewer than {search.min_samples} samples within the search "
                            "ellipsoid and are not estimated")
        if r.too_few_octants:
            warnings.append(f"{r.too_few_octants:,} blocks have samples in fewer than {search.min_octants} octants")
        if r.failed:
            warnings.append(f"{r.failed} kriging systems were singular and were skipped")
        if ok.any() and stats["blocks_corrected"] / ok.sum() > 0.2 and stats["correction_mean"] > 0.01:
            warnings.append(f"Order relations were corrected in {stats['blocks_corrected'] / ok.sum():.0%} of the blocks "
                            f"(mean correction {stats['correction_mean']:.3f}): check that the indicator variograms vary "
                            "smoothly from one threshold to the next")
        top_w = float(1 - gF[-1])
        if top_w > 0.1 and cm[-1] > 2 * t[-1]:
            warnings.append(f"The class above the last threshold ({_fmt(t[-1])}{u}) holds {top_w:.0%} of the data with a mean of "
                            f"{_fmt(cm[-1])}{u}, {cm[-1] / t[-1]:.1f} × the threshold: every block gets that mean for its part "
                            "above the threshold, wherever the high grades are. Add thresholds in the upper tail (e.g. at the "
                            "90th, 95th and 97.5th percentiles) so the top class is small")
        empty = [j for j in range(1, len(t)) if cn[j] == 0]
        if empty:
            warnings.append(f"{len(empty)} class(es) between thresholds hold no data; their mean is the midpoint")
        for vg in vgs:
            if vg.fit and vg.fit.get("warnings"):
                warnings.append(f"The fit of {vg.name} had warnings: " + "; ".join(vg.fit["warnings"]))
        ctx.warnings.extend(warnings)

        ranges = {}
        for name, _desc in fields:
            if name == "in_domain":
                continue
            a = arrays[name][domain].astype(float)
            a = a[np.isfinite(a)]
            if a.size:
                lo, hi = (np.percentile(a, [2, 98]) if name == "estimate" else (a.min(), a.max()))
                if name.startswith("p_above_"):
                    lo, hi = 0.0, 1.0
                ranges[name] = [float(lo), float(hi) if hi > lo else float(lo) + 1e-9]

        bid = uuid.uuid4()
        d = _dataset_dir(bid)
        np.savez_compressed(d / "blocks.npz", origin=np.array(origin), size=np.array(params.block_size), shape=np.array(shape), **arrays)
        np.savez_compressed(d / "samples.npz", xyz=pd.xyz, value=pd.value, hole=pd.hole, holes=np.array(pd.holes))
        write_block_vti(d / "blocks.vti", origin, params.block_size, shape, arrays)
        meta = {"block_model": {
            "origin": origin, "block_size": params.block_size, "shape": shape, "field": src["field"], "unit": unit,
            "fields": [{"name": n, "description": desc} for n, desc in fields], "ranges": ranges, "stats": stats,
            "cross_validation": None, "warnings": warnings, "indicator": ind,
            "source": {k: v for k, v in src.items() if k != "indicator_threshold"} | {"borehole_dataset_id": str(bh.id)},
            "variogram": {"id": str(vgs[0].id), "name": vgs[0].name, "version": vgs[0].version, "model": vgs[0].model},
            "variograms": [{"id": str(vg.id), "name": vg.name, "version": vg.version, "threshold": vg.source.get("indicator_threshold"),
                            "model": vg.model} for vg in vgs],
            "search": {"ranges": list(search.ranges), "azimuth": search.azimuth, "dip": search.dip, "rake": search.rake,
                       "min_samples": search.min_samples, "max_samples": search.max_samples, "max_per_hole": search.max_per_hole,
                       "max_per_octant": search.max_per_octant, "min_octants": search.min_octants},
            "method": f"ik_{params.method}", "discretisation": params.discretisation,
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
                     feature_count=int(ok.sum()), bounds_native=[x0, y0, x1, y1],
                     bounds_wgs84=[min(lon), min(lat), max(lon), max(lat)], metadata_=meta)
        db.add(ds)
        db.flush()
        ctx.progress(1.0, f"{stats['blocks_estimated']:,} blocks estimated")
        return [ds]


IK_OPS = [BlockModelIKOp]
