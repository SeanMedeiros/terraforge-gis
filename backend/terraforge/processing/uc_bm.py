"""Local change of support by uniform conditioning of a kriged panel model.

The input is a block model made by ordinary kriging (“Block model by kriging”): its blocks are the *panels*. For each
panel the operation gives the expected proportion of selective mining units (SMUs) above each cut-off, their metal and
their mean grade, conditional on the panel estimate (:mod:`terraforge.geology.uc`). The data and the variogram model
are those recorded with the panel model, so the anamorphosis, the SMU variance and the panel estimates are consistent.
"""

from __future__ import annotations

import math
import shutil
import uuid
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field, model_validator

from ..geology import kriging as K
from ..geology import support as S
from ..geology import uc as UC
from ..geology import variography as V
from .base import ExecContext, InputSpec, Operation, OperationValidationError
from .blockmodel import write_block_vti

REF_RIV = "Rivoirard, J. (1994). Introduction to Disjunctive Kriging and Non-Linear Geostatistics. Oxford University Press."
REF_CD = "Chilès, J.-P., Delfiner, P. (2012). Geostatistics: Modeling Spatial Uncertainty, 2nd ed., ch. 6. Wiley."
REF_REM = ("Remacre, A.Z. (1989). Uniform conditioning versus indicator kriging. In Armstrong, M. (ed.), Geostatistics, "
           "vol. 4. Kluwer.")
REF_ND = ("Neufeld, C., Deutsch, C.V. (2005). Calculating recoverable reserves with uniform conditioning. Proc. IAMG'05, "
          "vol. 2, 1065–1070.")

MAX_CUTOFFS = 12
MAX_PANELS = 200_000


class UCParams(BaseModel):
    name: str = Field(..., min_length=1, max_length=255, description="Name of the output block model")
    smu_size: list[float] = Field(..., min_length=3, max_length=3, description="Selective mining unit size (m)")
    smu_discretisation: list[int] = Field([4, 4, 2], min_length=3, max_length=3, description="Points per SMU along x, y, z for the dispersion variance")
    cutoffs: list[float] = Field(..., min_length=1, max_length=MAX_CUTOFFS, description="Grade cut-offs of the recoverable tonnage, grade and metal (increasing)")
    decluster: bool = Field(True, description="Cell-declustering weights for the anamorphosis")
    decluster_cell: float | None = Field(None, gt=0, le=1e6, description="Declustering cell size (m); empty: searched for the minimum mean")
    variance: Literal["data", "sill"] = Field("data", description="Point variance: (declustered) data variance or the "
                                              "variogram's total sill")
    panel_variance: Literal["experimental", "kriging"] = Field(
        "experimental", description="Var(Z*_V): variance of the panel estimates, or Var(Z_V) − mean kriging variance")
    hermite_terms: int = Field(100, ge=10, le=300, description="Number of Hermite polynomials in the Gaussian anamorphosis")

    @model_validator(mode="after")
    def _check(self):
        if any(b <= 0 for b in self.smu_size):
            raise ValueError("SMU sizes must be > 0")
        if any(n < 1 or n > 10 for n in self.smu_discretisation) or math.prod(self.smu_discretisation) > 400:
            raise ValueError("SMU discretisation: 1–10 points per axis, at most 400 in total")
        c = self.cutoffs
        if any(b <= a for a, b in zip(c, c[1:])):
            raise ValueError("cut-offs must be strictly increasing")
        return self


def _panel_meta(ds) -> dict:
    meta = (ds.metadata_ or {}).get("block_model")
    if not meta:
        raise OperationValidationError("The input is not a block model")
    if meta.get("indicator"):
        raise OperationValidationError("Uniform conditioning needs panels kriged from the grades, not an indicator-kriging model")
    if meta.get("cokriging"):
        raise OperationValidationError("Uniform conditioning needs panels estimated by kriging of one variable, not co-kriging")
    if meta.get("collocated"):
        raise OperationValidationError("Uniform conditioning needs panels kriged from the grades alone, not by collocated co-kriging")
    if meta.get("smu_support"):
        raise OperationValidationError("The input is an indicator model corrected to SMU support, not a kriged panel model")
    if meta.get("uc"):
        raise OperationValidationError("The input is already a uniform-conditioning model: choose the kriged panel model")
    return meta


class BlockModelUCOp(Operation):
    id = "blockmodel.uc"
    title = "Uniform conditioning (local change of support)"
    category = "Geostatistics"
    description = ("Recoverable resources of selective mining units within each kriged panel: proportion of SMUs above "
                   "each cut-off, their metal and mean grade, conditional on the panel estimate (discrete Gaussian model).")
    version = "1.0"
    inputs = [InputSpec("panels", "block_model", "Block model by ordinary kriging (the panels)")]
    Params = UCParams
    output_kind = "block_model"
    references = [REF_RIV, REF_CD, REF_REM, REF_ND]
    limitations = [
        "Ideal selection on true SMU grades: no information effect (future grade-control data are not modelled).",
        "Assumes conditionally unbiased panel estimates (slope of regression ≈ 1); large panels and a wide search help.",
        "One discrete Gaussian model for the whole domain: stationary anamorphosis, bi-Gaussian SMU–panel relation.",
        "Gives proportions within each panel, not the location of the ore SMUs (no localisation).",
        "Tonnages are fractions of the panel volume at constant density; no density model.",
    ]

    def validate(self, inputs, params: UCParams) -> list[str]:
        pm = inputs.get("panels")
        warns: list[str] = []
        if pm is None:
            return warns
        meta = _panel_meta(pm)
        panel = meta["block_size"]
        if any(v > p + 1e-9 for v, p in zip(params.smu_size, panel)):
            raise OperationValidationError(f"The SMU ({' × '.join(f'{v:g}' for v in params.smu_size)} m) must not be larger "
                                           f"than the panels ({' × '.join(f'{p:g}' for p in panel)} m) along any axis")
        ratio = [p / v for v, p in zip(params.smu_size, panel)]
        if any(abs(q - round(q)) > 1e-6 for q in ratio):
            warns.append("The panels are not a whole number of SMUs along every axis; the result still holds for SMUs "
                         "located uniformly within the panel")
        if meta.get("method") == "sk":
            warns.append("The panels were estimated by simple kriging: uniform conditioning assumes ordinary kriging "
                         "(conditionally unbiased panel estimates)")
        slope = (meta.get("stats") or {}).get("slope_mean")
        if slope is not None and slope < 0.9:
            warns.append(f"The mean slope of regression of the panels is {slope:.2f}: the estimates are conditionally "
                         "biased and uniform conditioning will be biased too; use larger panels or a wider search")
        if math.prod(ratio) < 4:
            warns.append("A panel holds fewer than 4 SMUs: uniform conditioning is meant for panels much larger than the SMU")
        return warns

    def execute(self, ctx: ExecContext, params: UCParams) -> list:
        from pyproj import CRS

        from ..models import Dataset
        from ..services.importers import _dataset_dir
        from ..services.provenance import software_version
        from ..services.storage import abs_from_data, rel_to_data
        from ..services.variography import load_points

        db = ctx.db
        pm = ctx.inputs["panels"]
        self.validate(ctx.inputs, params)  # raises; its warnings are recorded by the job runner
        warnings: list[str] = []
        meta = _panel_meta(pm)
        src = meta["source"]
        bh = db.get(Dataset, uuid.UUID(src["borehole_dataset_id"])) if src.get("borehole_dataset_id") else None
        if bh is None or bh.project_id != ctx.project.id:
            raise OperationValidationError("The borehole dataset the panels were kriged from is no longer in the project")
        model = V.Model.from_dict(meta["variogram"]["model"])  # the model the panels were kriged with
        try:
            pd = load_points(db, bh, table=src["table"], field=src["field"], domain_table=src.get("domain_table"),
                             domain_field=src.get("domain_field"), domain_value=src.get("domain_value"),
                             bdl=src.get("bdl", "half"), negative_is_bdl=src.get("negative_is_bdl", True), top_cut=src.get("top_cut"))
        except ValueError as exc:
            raise OperationValidationError(str(exc)) from exc
        z = pd.value
        if len(z) < 10:
            raise OperationValidationError(f"{len(z)} samples; at least 10 are needed")
        w = pd.length.copy()
        dec = None
        if params.decluster:
            from ..geology.declustering import decluster

            try:
                d = decluster(pd.xyz, z, lengths=w, cell_size=params.decluster_cell)
            except ValueError as exc:
                raise OperationValidationError(f"Declustering: {exc}") from exc
            w = w * d.weights
            dec = {"cell_size": d.cell_size, "mean": d.mean, "naive_mean": d.naive_mean,
                   "chosen": "searched" if params.decluster_cell is None else "given"}
        ctx.progress(0.05, "Gaussian anamorphosis")
        try:
            an = S.anamorphosis(z, w, params.hermite_terms)
        except S.SupportError as exc:
            raise OperationValidationError(str(exc)) from exc
        pv = an.variance if params.variance == "data" else model.sill
        gbar_v = float(model.sill - K.block_variance(model, K.discretisation(tuple(params.smu_size), tuple(params.smu_discretisation))))
        panel = [float(v) for v in meta["block_size"]]
        gbar_V = float(model.sill - K.block_variance(model, K.discretisation(tuple(panel), tuple(meta.get("discretisation") or [3, 3, 2]))))
        var_v, var_V = pv - gbar_v, pv - gbar_V
        if var_v <= 0 or var_V <= 0:
            raise OperationValidationError(f"γ̄ within the {'SMU' if var_v <= 0 else 'panel'} is not below the point variance "
                                           f"{pv:.4g}: the variogram's sill does not match the data, or the block is larger "
                                           "than the variogram's range of variation")
        r = S.support_coefficient(an, var_v)
        r_V = S.support_coefficient(an, var_V)

        b = np.load(abs_from_data(pm.storage_path))
        est_all = b["estimate"].astype(float)
        ok = np.isfinite(est_all)
        n_pan = int(ok.sum())
        if n_pan < 2:
            raise OperationValidationError("The panel model has fewer than 2 estimated panels")
        if n_pan > MAX_PANELS:
            raise OperationValidationError(f"{n_pan:,} estimated panels; at most {MAX_PANELS:,}")
        est = est_all[ok]
        if params.panel_variance == "experimental":
            var_star = float(est.var())
        else:
            kv = b["kriging_variance"].astype(float)[ok]
            var_star = float(var_V - np.nanmean(kv))
        if var_star <= 0:
            raise OperationValidationError(f"Var(Z*_V) = {var_star:.4g} is not positive: the panel kriging variances exceed the "
                                           "variance of true panels. Use the experimental variance of the estimates.")
        s = S.support_coefficient(an, var_star)
        if s > r:
            raise OperationValidationError(f"The panel estimates vary more than the SMUs (s = {s:.3f} > r = {r:.3f}): check the "
                                           "SMU size, the variogram, or use the kriging-based panel variance")
        if s > r_V + 1e-6:
            warnings.append(f"The panel estimates vary more than true panels would (s = {s:.3f} > r_V = {r_V:.3f}): the "
                            "kriging is not smoothing as expected; results are less reliable")
        if an.captured < 0.95:
            warnings.append(f"The Hermite expansion captures {an.captured:.0%} of the point variance (very skewed data): "
                            "the upper tail is under-represented. Consider a top-cut.")
        if r >= 1.0:
            warnings.append("The SMU variance is not below the variance the Hermite expansion represents: r is capped at 1 "
                            "(check that the variogram sill matches the data variance)")
        if model.sill > 0 and abs(model.sill / an.variance - 1) > 0.2:
            warnings.append(f"The variogram's total sill ({model.sill:.4g}) differs from the {'declustered ' if dec else ''}"
                            f"data variance ({an.variance:.4g}) by more than 20 %")

        ctx.progress(0.2, f"Uniform conditioning of {n_pan:,} panels")
        res = UC.uniform_conditioning(an, r, s, est, params.cutoffs)
        if res.clipped_low or res.clipped_high:
            warnings.append(f"{res.clipped_low + res.clipped_high:,} panel estimates lie outside the range of the panel "
                            "anamorphosis and were set to its end values")
        ctx.warnings.extend(warnings)

        unit = meta.get("unit")
        nblk = est_all.size
        arrays: dict[str, np.ndarray] = {}
        fields: list[tuple[str, str]] = [("estimate", "panel estimate (ordinary kriging)"),
                                         ("y_star", "Gaussian value of the panel estimate")]
        full = np.full(nblk, np.nan, np.float32)
        full[ok] = est
        arrays["estimate"] = full
        full = np.full(nblk, np.nan, np.float32)
        full[ok] = res.y_star
        arrays["y_star"] = full
        for j, c in enumerate(params.cutoffs):
            cs = f"{c:.4g}"
            for key, vals, desc in [("tonnage", res.tonnage[:, j], f"proportion of the panel in SMUs ≥ {cs}"),
                                    ("grade", res.grade[:, j], f"mean grade of the SMUs ≥ {cs}"),
                                    ("metal", res.metal[:, j], f"metal of the SMUs ≥ {cs} per unit of panel tonnage")]:
                name = f"{key}_{j + 1}"
                full = np.full(nblk, np.nan, np.float32)
                full[ok] = vals
                arrays[name] = full
                fields.append((name, desc))
        arrays["in_domain"] = (b["in_domain"] if "in_domain" in b.files else ok).astype(np.int32)

        ranges = {}
        for name, _d in fields:
            a = arrays[name].astype(float)
            a = a[np.isfinite(a)]
            if not a.size:
                continue
            lo, hi = (0.0, 1.0) if name.startswith("tonnage_") else tuple(np.percentile(a, [2, 98]))
            ranges[name] = [float(lo), float(hi) if hi > lo else float(lo) + 1e-9]

        curve = UC.global_curve(res, params.cutoffs)
        panel_vol = float(np.prod(panel))
        for row in curve:
            row["volume"] = row["tonnage"] * n_pan * panel_vol
        global_dgm = S.tonnage_curve(S.block_phi(an, r), params.cutoffs)
        stats = {
            "blocks_total": nblk, "blocks_in_domain": int(arrays["in_domain"].sum()), "blocks_estimated": n_pan,
            "blocks_not_estimated": int(arrays["in_domain"].sum()) - n_pan,
            "estimate_mean": float(est.mean()), "estimate_variance": float(est.var()),
            "data_mean": float(z.mean()), "data_variance": float(z.var()), "data_n": int(len(z)),
        }
        uc_meta = {
            "cutoffs": list(params.cutoffs), "smu_size": params.smu_size, "smu_discretisation": params.smu_discretisation,
            "panel_size": panel, "smu_per_panel": float(np.prod(panel) / np.prod(params.smu_size)),
            "point_mean": an.mean, "point_variance": an.variance, "variance_used": pv, "variance_source": params.variance,
            "gamma_bar_smu": gbar_v, "gamma_bar_panel": gbar_V, "var_smu": var_v, "var_panel": var_V,
            "var_panel_estimates": var_star, "panel_variance_source": params.panel_variance,
            "r": r, "r_panel": r_V, "s": s, "rho": res.rho, "hermite_terms": params.hermite_terms,
            "variance_captured": an.captured, "clipped_low": res.clipped_low, "clipped_high": res.clipped_high,
            "curve": curve, "global_dgm": global_dgm, "declustering": dec,
            "panel_model": {"id": str(pm.id), "name": pm.name},
        }

        bid = uuid.uuid4()
        d = _dataset_dir(bid)
        np.savez_compressed(d / "blocks.npz", origin=b["origin"], size=b["size"], shape=b["shape"], **arrays)
        samples = abs_from_data(pm.storage_path).parent / "samples.npz"
        if samples.exists():
            shutil.copy(samples, d / "samples.npz")
        origin = [float(v) for v in b["origin"]]
        shape = [int(v) for v in b["shape"]]
        write_block_vti(d / "blocks.vti", origin, panel, shape, arrays)
        new_meta = {"block_model": {
            "origin": origin, "block_size": panel, "shape": shape, "field": meta.get("field"), "unit": unit,
            "fields": [{"name": n, "description": desc} for n, desc in fields] + [{"name": "in_domain", "description": "panel in the estimation domain"}],
            "ranges": ranges, "stats": stats, "cross_validation": None, "warnings": warnings, "uc": uc_meta,
            "source": src, "variogram": meta["variogram"], "method": "uc", "discretisation": meta.get("discretisation"),
            "geomodel": meta.get("geomodel"), "software_version": software_version(),
        }}
        crs = CRS.from_wkt(pm.crs_wkt)
        ds = Dataset(id=bid, project_id=ctx.project.id, kind="block_model", data_status="interpreted", name=params.name,
                     source_format="derived", crs_wkt=pm.crs_wkt, crs_epsg=pm.crs_epsg, crs_name=crs.name, crs_origin="inherited",
                     storage_path=rel_to_data(d / "blocks.npz"), produced_by_run_id=ctx.run_id, feature_count=n_pan,
                     bounds_native=pm.bounds_native, bounds_wgs84=pm.bounds_wgs84, metadata_=new_meta)
        db.add(ds)
        db.flush()
        ctx.progress(1.0, f"{n_pan:,} panels conditioned at {len(params.cutoffs)} cut-offs")
        return [ds]


UC_OPS = [BlockModelUCOp]
