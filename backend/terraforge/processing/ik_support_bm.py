"""Change of support of an indicator-kriging block model: recoverable SMU proportions from the panels' local
distributions by affine correction (:mod:`terraforge.geology.ik_support`)."""

from __future__ import annotations

import math
import shutil
import uuid
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field, model_validator

from ..geology import ik_support as IS
from ..geology import kriging as K
from ..geology import variography as V
from .base import ExecContext, InputSpec, Operation, OperationValidationError
from .blockmodel import _variogram, write_block_vti
from .indicator_bm import SAME_DATA

REF_JH = "Journel, A.G., Huijbregts, C.J. (1978). Mining Geostatistics. Academic Press."
REF_IS = "Isaaks, E.H., Srivastava, R.M. (1989). An Introduction to Applied Geostatistics, ch. 19. Oxford University Press."
REF_GSLIB = ("Deutsch, C.V., Journel, A.G. (1998). GSLIB: Geostatistical Software Library and User's Guide, 2nd ed. "
             "(program postik). Oxford University Press.")

MAX_CUTOFFS = 12


class IKSupportParams(BaseModel):
    name: str = Field(..., min_length=1, max_length=255, description="Name of the output block model")
    variogram_id: str = Field(..., description="Variogram of the grades (not of indicators), for the dispersion variances")
    smu_size: list[float] = Field(..., min_length=3, max_length=3, description="Selective mining unit size along x, y, z (m)")
    smu_discretisation: list[int] = Field([4, 4, 2], min_length=3, max_length=3, description="Points per SMU along x, y, z for the dispersion variance")
    cutoffs: list[float] | None = Field(None, min_length=1, max_length=MAX_CUTOFFS,
                                        description="SMU cut-offs; default: the model's thresholds")
    method: Literal["affine"] = Field("affine", description="Change-of-support method (affine correction)")

    @model_validator(mode="after")
    def _check(self):
        if any(b <= 0 for b in self.smu_size):
            raise ValueError("SMU sizes must be > 0")
        if any(n < 1 or n > 10 for n in self.smu_discretisation) or math.prod(self.smu_discretisation) > 400:
            raise ValueError("SMU discretisation: 1–10 points per axis, at most 400 in total")
        c = self.cutoffs
        if c is not None and any(b <= a for a, b in zip(c, c[1:])):
            raise ValueError("cut-offs must be strictly increasing")
        return self


def _ik_meta(ds) -> dict:
    meta = (ds.metadata_ or {}).get("block_model")
    if not meta:
        raise OperationValidationError("The input is not a block model")
    if meta.get("smu_support"):
        raise OperationValidationError("The input is already corrected to SMU support")
    if not meta.get("indicator"):
        raise OperationValidationError("The input must be an indicator-kriging block model (for a model kriged from the "
                                       "grades, use uniform conditioning)")
    return meta


class BlockModelIKSupportOp(Operation):
    id = "blockmodel.ik_support"
    title = "Change of support of indicator distributions"
    category = "Geostatistics"
    description = ("Recoverable resources of selective mining units within each panel of an indicator-kriging model: "
                   "each panel's local distribution is corrected to SMU support (affine correction, variance factor "
                   "from the dispersion variances of a grade variogram).")
    version = "1.0"
    inputs = [InputSpec("ik_model", "block_model", "Block model by indicator kriging (the panels)")]
    Params = IKSupportParams
    output_kind = "block_model"
    references = [REF_JH, REF_IS, REF_GSLIB]
    limitations = [
        "Affine correction: the local distribution keeps its shape, only its spread shrinks; for skewed distributions "
        "and small SMUs the low-grade proportion is under-stated (indirect lognormal correction not implemented).",
        "One variance factor f for all panels, from a stationary grade variogram.",
        "Ideal selection on true SMU grades: no information effect.",
        "Proportions within each panel, not the location of the ore SMUs.",
        "Within-class distributions are those of the data: with gaps in a sparse upper tail, proportions above cut-offs "
        "inside a gap do not change with the support.",
    ]

    def validate(self, inputs, params: IKSupportParams) -> list[str]:
        ds = inputs.get("ik_model")
        warns: list[str] = []
        if ds is None:
            return warns
        meta = _ik_meta(ds)
        panel = meta["block_size"]
        if any(v > p + 1e-9 for v, p in zip(params.smu_size, panel)):
            raise OperationValidationError(f"The SMU ({' × '.join(f'{v:g}' for v in params.smu_size)} m) must not be larger "
                                           f"than the panels ({' × '.join(f'{p:g}' for p in panel)} m) along any axis")
        if math.prod(p / v for v, p in zip(params.smu_size, panel)) < 4:
            warns.append("A panel holds fewer than 4 SMUs: the correction is meant for panels much larger than the SMU")
        return warns

    def execute(self, ctx: ExecContext, params: IKSupportParams) -> list:
        from pyproj import CRS

        from ..models import Dataset
        from ..services.importers import _dataset_dir
        from ..services.provenance import software_version
        from ..services.storage import abs_from_data, rel_to_data
        from ..services.variography import load_points

        db = ctx.db
        ikm = ctx.inputs["ik_model"]
        self.validate(ctx.inputs, params)  # raises; its warnings are recorded by the job runner
        warnings: list[str] = []
        meta = _ik_meta(ikm)
        ind = meta["indicator"]
        src = meta["source"]
        t = np.asarray(ind["thresholds"], float)
        vg = _variogram(db, ctx.project.id, params.variogram_id)
        if vg.model.get("kind") == "lmc":
            raise OperationValidationError(f"{vg.name} is a coregionalisation, not a variogram")
        if vg.source.get("indicator_threshold") is not None:
            raise OperationValidationError(f"{vg.name} is a variogram of indicators; the dispersion variances need a variogram "
                                           "of the grades")
        diff = [k for k in SAME_DATA if (vg.source.get(k) or None) != (src.get(k) or None)]
        if str(vg.dataset_id) != src.get("borehole_dataset_id") or diff:
            raise OperationValidationError(f"{vg.name} describes other data than the indicator model "
                                           f"({', '.join(diff) if diff else 'another borehole dataset'})")
        bh = db.get(Dataset, uuid.UUID(src["borehole_dataset_id"]))
        if bh is None or bh.project_id != ctx.project.id:
            raise OperationValidationError("The borehole dataset of the indicator model is no longer in the project")
        try:
            pd = load_points(db, bh, table=src["table"], field=src["field"], domain_table=src.get("domain_table"),
                             domain_field=src.get("domain_field"), domain_value=src.get("domain_value"),
                             bdl=src.get("bdl", "half"), negative_is_bdl=src.get("negative_is_bdl", True), top_cut=src.get("top_cut"))
        except ValueError as exc:
            raise OperationValidationError(str(exc)) from exc
        # the same weights as the indicator kriging: interval length × declustering (with the cell it used)
        w = pd.length.copy() if pd.length is not None and np.all(pd.length > 0) else np.ones(len(pd.value))
        dec = (meta.get("stats") or {}).get("declustering")
        if dec:
            from ..geology.declustering import decluster

            w = w * decluster(pd.xyz, pd.value, lengths=w, cell_size=dec["cell_size"]).weights
        try:
            tables = IS.class_tables(pd.value, t, w)
        except ValueError as exc:
            raise OperationValidationError(str(exc)) from exc
        if not np.allclose(tables.means, ind["class_means"], rtol=1e-6, atol=1e-9):
            raise OperationValidationError("The drillhole data have changed since the indicator model was made (its class "
                                           "means are not reproduced): run the indicator kriging again")

        model = V.Model.from_dict(vg.model)
        panel = [float(v) for v in meta["block_size"]]
        gV = float(model.sill - K.block_variance(model, K.discretisation(tuple(panel), tuple(meta.get("discretisation") or [3, 3, 2]))))
        gv = float(model.sill - K.block_variance(model, K.discretisation(tuple(params.smu_size), tuple(params.smu_discretisation))))
        try:
            f = IS.variance_factor(gV, gv)
        except ValueError as exc:
            raise OperationValidationError(str(exc)) from exc
        if f < 0.05:
            warnings.append(f"The variance factor is {f:.3f}: SMUs are nearly as smooth as the panel, and the affine correction "
                            "reduces each local distribution almost to its mean")

        b = np.load(abs_from_data(ikm.storage_path))
        nblk = int(np.prod(b["shape"]))
        P = np.stack([b[f"p_above_{k + 1}"].astype(float) for k in range(len(t))], axis=1)
        ok = np.isfinite(P).all(axis=1) & np.isfinite(b["estimate"].astype(float))
        n_est = int(ok.sum())
        if n_est < 1:
            raise OperationValidationError("The indicator model has no estimated panels")
        F = 1.0 - P[ok]
        cutoffs = list(params.cutoffs) if params.cutoffs is not None else [float(v) for v in t]
        ctx.progress(0.2, f"Change of support of {n_est:,} local distributions")
        res = IS.affine_support(F, tables, f, cutoffs)
        point = IS.affine_support(F, tables, 1.0, cutoffs)
        ctx.warnings.extend(warnings)

        unit = meta.get("unit")
        arrays: dict[str, np.ndarray] = {}
        fields: list[tuple[str, str]] = []

        def put(name, vals, desc):
            a = np.full(nblk, np.nan, np.float32)
            a[ok] = vals
            arrays[name] = a
            fields.append((name, desc))

        put("estimate", res.mean, "E-type estimate of the panel")
        put("local_variance_smu", res.variance_smu, "variance of the SMU grades within the panel")
        for j, c in enumerate(cutoffs):
            cs = f"{c:.4g}"
            put(f"tonnage_{j + 1}", res.tonnage[:, j], f"proportion of the panel in SMUs above {cs}")
            put(f"grade_{j + 1}", res.grade[:, j], f"mean grade of the SMUs above {cs}")
            put(f"metal_{j + 1}", res.metal[:, j], f"metal of the SMUs above {cs} per unit of panel tonnage")
        arrays["in_domain"] = (b["in_domain"] if "in_domain" in b.files else ok).astype(np.int32)
        ranges = {}
        for name, _d in fields:
            a = arrays[name].astype(float)
            a = a[np.isfinite(a)]
            if a.size:
                lo, hi = (0.0, 1.0) if name.startswith("tonnage_") else tuple(np.percentile(a, [2, 98]))
                ranges[name] = [float(lo), float(hi) if hi > lo else float(lo) + 1e-9]

        pvol = float(np.prod(panel))

        def curve(r):
            out = []
            for j, c in enumerate(cutoffs):
                tj, qj = float(r.tonnage[:, j].mean()), float(r.metal[:, j].mean())
                out.append({"cutoff": float(c), "tonnage": tj, "metal": qj, "grade": qj / tj if tj > 1e-12 else None,
                            "volume": tj * n_est * pvol})
            return out

        stats = {"blocks_total": nblk, "blocks_in_domain": int(arrays["in_domain"].sum()), "blocks_estimated": n_est,
                 "blocks_not_estimated": int(arrays["in_domain"].sum()) - n_est, "estimate_mean": float(res.mean.mean()),
                 "data_n": int(len(pd.value))}
        sm = {"method": params.method, "f": f, "gamma_bar_panel": gV, "gamma_bar_smu": gv, "cutoffs": cutoffs,
              "smu_size": params.smu_size, "smu_discretisation": params.smu_discretisation, "panel_size": panel,
              "smu_per_panel": float(np.prod(panel) / np.prod(params.smu_size)), "curve": curve(res), "point_curve": curve(point),
              "variogram": {"id": str(vg.id), "name": vg.name, "version": vg.version, "model": vg.model},
              "ik_model": {"id": str(ikm.id), "name": ikm.name}}

        bid = uuid.uuid4()
        d = _dataset_dir(bid)
        np.savez_compressed(d / "blocks.npz", origin=b["origin"], size=b["size"], shape=b["shape"], **arrays)
        samples = abs_from_data(ikm.storage_path).parent / "samples.npz"
        if samples.exists():
            shutil.copy(samples, d / "samples.npz")
        origin = [float(v) for v in b["origin"]]
        shape = [int(v) for v in b["shape"]]
        write_block_vti(d / "blocks.vti", origin, panel, shape, arrays)
        new_meta = {"block_model": {
            "origin": origin, "block_size": panel, "shape": shape, "field": meta.get("field"), "unit": unit,
            "fields": [{"name": n, "description": desc} for n, desc in fields] + [{"name": "in_domain", "description": "panel in the estimation domain"}],
            "ranges": ranges, "stats": stats, "cross_validation": None, "warnings": warnings, "smu_support": sm,
            "source": src, "variogram": {"id": str(vg.id), "name": vg.name, "version": vg.version, "model": vg.model},
            "method": "ik_support", "discretisation": meta.get("discretisation"), "geomodel": meta.get("geomodel"),
            "software_version": software_version(),
        }}
        crs = CRS.from_wkt(ikm.crs_wkt)
        ds = Dataset(id=bid, project_id=ctx.project.id, kind="block_model", data_status="interpreted", name=params.name,
                     source_format="derived", crs_wkt=ikm.crs_wkt, crs_epsg=ikm.crs_epsg, crs_name=crs.name, crs_origin="inherited",
                     storage_path=rel_to_data(d / "blocks.npz"), produced_by_run_id=ctx.run_id, feature_count=n_est,
                     bounds_native=ikm.bounds_native, bounds_wgs84=ikm.bounds_wgs84, metadata_=new_meta)
        db.add(ds)
        db.flush()
        ctx.progress(1.0, f"{n_est:,} panels corrected to SMU support (f = {f:.3f})")
        return [ds]


IK_SUPPORT_OPS = [BlockModelIKSupportOp]
