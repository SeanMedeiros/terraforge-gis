"""Drillhole processing operations: downhole compositing.

The composites are written as a new, *derived* interval table of the same borehole dataset (so they appear in hole
details, strip logs, sections and 3-D model inputs) and as a derived interval map layer. The sample table is never
modified. Derived tables are read-only in the drillhole editor; when their source intervals are edited the affected
holes are listed as stale until the operation is run again.
"""

from __future__ import annotations

import math
import statistics
import uuid
from typing import Literal

import geopandas as gpd
from pydantic import BaseModel, Field, model_validator
from pyproj import CRS
from sqlalchemy import delete, insert, select, text

from ..geology import compositing as C
from ..geology.drillholes import DesurveyError, desurvey
from ..models import BoreholeCollar, BoreholeInterval, BoreholeSurvey, Dataset, utcnow
from ..services.boreholes import interval_record
from ..services.importers import _fields_schema, _finish_vector_derived, _insert_features
from .base import ExecContext, InputSpec, Operation, OperationValidationError

REF_SINCLAIR = "Sinclair, A.J., Blackwell, G.H. (2002). Applied Mineral Inventory Estimation, ch. 5 (compositing). Cambridge University Press."
REF_ROSSI = "Rossi, M.E., Deutsch, C.V. (2014). Mineral Resource Estimation, §2.5 (compositing) and §4 (outliers and capping). Springer."

NAME = r"^[A-Za-z_][A-Za-z0-9_]{0,62}$"


class FieldIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=128, description="Field of the sample table")
    top_cut: float | None = Field(None, gt=0, description="Cap applied to sample values before compositing")


class CompositeParams(BaseModel):
    table: str = Field(..., description="Sample (assay) interval table")
    output_table: str = Field(..., pattern=NAME, description="Name of the new derived interval table")
    fields: list[FieldIn] = Field(..., min_length=1, max_length=50, description="Fields to composite, each with an optional top-cut")
    method: Literal["length", "domain"] = Field("length", description="length: fixed-length composites; domain: one composite per domain run")
    length: float = Field(2.0, gt=0, le=1000, description="Composite length (m), method=length")
    residual: Literal["merge_short", "discard_short", "keep", "best_fit"] = Field(
        "merge_short", description="Last piece of a run shorter than the length: merge_short (added to the previous composite when shorter than "
                                   "min_residual_fraction × length), discard_short, keep, or best_fit (equal composites of length R/n)")
    min_residual_fraction: float = Field(0.5, ge=0, le=1, description="Fraction f of the composite length used by merge_short and discard_short")
    start: Literal["first_sample", "collar"] = Field("first_sample", description="Fixed-length composites start at the first sample or at the collar")
    domain_table: str | None = Field(None, description="Interval table holding the domains; composites never cross a domain boundary")
    domain_field: str | None = Field(None, description="Categorical field of the domain table (e.g. UNIT)")
    domain_values: list[str] | None = Field(None, max_length=500, description="Composite only these domain values (default: all)")
    weighting: Literal["length", "length_density"] = Field("length", description="Weights: sample length, or length × density (mass)")
    density_field: str | None = Field(None, description="Density field of the sample table (length × density weighting)")
    default_density: float | None = Field(None, gt=0, le=25, description="Density used for samples without one (t/m³)")
    min_coverage: float = Field(0.5, ge=0, le=1, description="Minimum sampled fraction of a composite for a value")
    unsampled: Literal["missing", "zero"] = Field("missing", description="Unsampled core: missing (does not dilute) or zero grade")
    bdl: Literal["half", "dl", "zero", "missing"] = Field("half", description="Values below detection: DL/2, DL, zero, or missing")
    negative_is_bdl: bool = Field(True, description="Read negative numbers as below detection (−DL means <DL)")
    replace: bool = Field(False, description="Replace an existing derived table of the same name")

    @model_validator(mode="after")
    def _check(self):
        if (self.domain_table is None) != (self.domain_field is None):
            raise ValueError("domain_table and domain_field go together")
        if self.method == "domain" and self.domain_table is None:
            raise ValueError("method 'domain' needs a domain table and field")
        if self.weighting == "length_density" and not (self.density_field or self.default_density):
            raise ValueError("length × density weighting needs a density field or a default density")
        if len({f.name for f in self.fields}) != len(self.fields):
            raise ValueError("fields must be unique")
        return self


def _field_names(meta: dict, table: str) -> set[str]:
    return {f["name"] for f in meta.get("tables", {}).get(table, {}).get("fields", [])}


class BoreholeCompositeOp(Operation):
    id = "borehole.composite"
    title = "Downhole compositing"
    category = "Drillholes"
    description = ("Composites sample intervals (assays) to fixed length or per domain, length- or mass-weighted, with "
                   "detection-limit handling, top-cutting, coverage threshold and an accumulation balance.")
    version = "1.0"
    inputs = [InputSpec("boreholes", "boreholes", "Borehole dataset")]
    Params = CompositeParams
    output_kind = "vector"
    references = [REF_SINCLAIR, REF_ROSSI]
    limitations = [
        "Unsampled core is missing by default; treating it as zero grade is an explicit option.",
        "Values above an upper detection limit ('>x') are used as x and counted: they are lower bounds.",
        "Top-cuts are applied to samples before compositing; choosing the cap is the user's decision (no automatic outlier analysis).",
        "Composites are recomputed only on request; editing the sample or domain table marks the affected holes stale.",
    ]

    def validate(self, inputs, params: CompositeParams) -> list[str]:
        ds = inputs["boreholes"]
        meta = ds.metadata_ or {}
        tables = meta.get("tables", {})
        if params.table not in tables:
            raise OperationValidationError(f"Unknown table {params.table!r} (tables: {', '.join(tables) or 'none'})")
        if tables[params.table].get("derived"):
            raise OperationValidationError(f"{params.table} is itself a derived table; composite the original samples")
        names = _field_names(meta, params.table)
        missing = [f.name for f in params.fields if f.name not in names]
        if missing:
            raise OperationValidationError(f"Fields not in {params.table}: {', '.join(missing)}")
        if params.domain_table is not None:
            if params.domain_table not in tables:
                raise OperationValidationError(f"Unknown domain table {params.domain_table!r}")
            if params.domain_field not in _field_names(meta, params.domain_table):
                raise OperationValidationError(f"Field {params.domain_field!r} not in {params.domain_table}")
        if params.density_field is not None and params.density_field not in names:
            raise OperationValidationError(f"Density field {params.density_field!r} not in {params.table}")
        if params.output_table in tables:
            if not tables[params.output_table].get("derived"):
                raise OperationValidationError(f"{params.output_table} is an original table and cannot be overwritten")
            if not params.replace:
                raise OperationValidationError(f"Table {params.output_table} exists; choose another name or replace it")
        warns = []
        if params.unsampled == "zero":
            warns.append("Unsampled lengths are treated as zero grade (dilution); use only where unsampled core is known to be barren")
        if params.min_coverage < 0.5:
            warns.append(f"Composites with only {params.min_coverage:.0%} sampled length will carry values")
        if params.weighting == "length" and params.density_field:
            warns.append("A density field is given but weighting is by length only")
        if params.output_table in tables:
            warns.append(f"The derived table {params.output_table} and its map layer will be replaced")
        return warns

    def execute(self, ctx: ExecContext, params: CompositeParams) -> list[Dataset]:
        db = ctx.db
        ds = ctx.inputs["boreholes"]
        self.validate({"boreholes": ds}, params)
        meta = dict(ds.metadata_ or {})
        tables = dict(meta.get("tables", {}))
        crs = CRS.from_wkt(ds.crs_wkt)
        opt = C.Options(
            fields=[f.name for f in params.fields], method=params.method, length=params.length, residual=params.residual,
            min_residual_fraction=params.min_residual_fraction, start=params.start, min_coverage=params.min_coverage,
            unsampled=params.unsampled, bdl=params.bdl, negative_is_bdl=params.negative_is_bdl,
            top_cut={f.name: f.top_cut for f in params.fields if f.top_cut is not None}, weighting=params.weighting,
            density_field=params.density_field, default_density=params.default_density, domain_values=params.domain_values,
        )
        collars = db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id).order_by(BoreholeCollar.hole_id)).all()
        stats = {f: C.FieldStats() for f in opt.fields}
        out_rows: list[tuple[BoreholeCollar, dict]] = []
        skipped: list[str] = []
        discarded_total = 0.0
        density_defaulted = 0
        lengths: list[float] = []
        for k, c in enumerate(collars):
            rows = db.scalars(select(BoreholeInterval).where(BoreholeInterval.collar_id == c.id, BoreholeInterval.table_name == params.table)
                              .order_by(BoreholeInterval.depth_from)).all()
            samples, raw = [], []
            for r in rows:
                props = r.properties or {}
                vals = {f: C.parse_value(props.get(f), opt, opt.top_cut.get(f)) for f in opt.fields}
                rho = None
                if params.weighting == "length_density":
                    if params.density_field:
                        pd_ = C.parse_value(props.get(params.density_field), C.Options(fields=[], negative_is_bdl=False), None)
                        rho = pd_.value if pd_.value is not None and pd_.value > 0 and pd_.raw_flag == "" else None
                    if rho is None and params.default_density is not None:
                        rho = params.default_density
                        density_defaulted += 1
                samples.append(C.Sample(r.depth_from, r.depth_to, vals, rho))
                raw.append(props)
                lengths.append(r.depth_to - r.depth_from)
            domains = None
            if params.domain_table is not None:
                domains = [(d.depth_from, d.depth_to, (d.properties or {}).get(params.domain_field)) for d in db.scalars(
                    select(BoreholeInterval).where(BoreholeInterval.collar_id == c.id, BoreholeInterval.table_name == params.domain_table))]
            if not samples:
                continue
            try:
                res = C.composite_hole(c.hole_id, samples, raw, domains, opt, c.total_depth, stats)
            except C.CompositeError as exc:
                skipped.append(str(exc))
                continue
            discarded_total += res.discarded_length
            out_rows.extend((c, rec) for rec in res.composites)
            if k % 20 == 0:
                ctx.progress(0.7 * (k + 1) / max(1, len(collars)), f"Compositing {c.hole_id}")
        if not out_rows:
            raise OperationValidationError("No composites were produced (no samples in the selected table/domains)")

        # ---------------- store the derived interval table
        by_hole: dict[int, list[dict]] = {}
        for c, rec in out_rows:
            by_hole.setdefault(c.id, []).append(rec)
        if params.output_table in tables:
            db.execute(delete(BoreholeInterval).where(
                BoreholeInterval.table_name == params.output_table,
                BoreholeInterval.collar_id.in_(select(BoreholeCollar.id).where(BoreholeCollar.dataset_id == ds.id))))
        batch = [{"collar_id": c.id, "table_name": params.output_table, "depth_from": rec["from"], "depth_to": rec["to"],
                  "properties": {k: v for k, v in rec.items() if k not in ("hole_id", "from", "to")}} for c, rec in out_rows]
        for i in range(0, len(batch), 5000):
            db.execute(insert(BoreholeInterval.__table__), batch[i : i + 5000])
        src_fields = {f["name"]: f for f in tables[params.table].get("fields", [])}
        fields_meta = [{"name": "length", "type": "real", "unit": "m"}]
        if params.domain_table is not None:
            fields_meta.append({"name": "domain", "type": "string", "unit": None})
        for f in opt.fields:
            fields_meta.append({"name": f, "type": "real", "unit": src_fields.get(f, {}).get("unit")})
            fields_meta.append({"name": f"{f}_cov", "type": "real", "unit": "fraction"})
        fields_meta.append({"name": "n_samples", "type": "integer", "unit": None})

        summary = C.summarize(stats)
        med = statistics.median(lengths) if lengths else None
        warnings: list[str] = []
        if skipped:
            warnings.append(f"{len(skipped)} hole(s) not composited because of overlapping samples: " + "; ".join(skipped[:10]))
        if discarded_total > 0:
            warnings.append(f"{discarded_total:.4g} m of short residuals discarded in total")
        if params.method == "length" and med and params.length < med - 1e-9:
            warnings.append(f"Composite length {params.length:g} m is shorter than the median sample length {med:.3g} m: "
                            "samples are split, which adds no information and makes composites correlated")
        if density_defaulted:
            warnings.append(f"Default density {params.default_density:g} used for {density_defaulted} sample(s) without a valid density")
        for f, s in summary.items():
            if s["composites_low_coverage"]:
                warnings.append(f"{f}: {s['composites_low_coverage']} composite(s) below {params.min_coverage:.0%} coverage carry no value")
            if s["invalid"]:
                warnings.append(f"{f}: {s['invalid']} sample value(s) are not numbers and were treated as missing")
            if s["above_limit"]:
                warnings.append(f"{f}: {s['above_limit']} value(s) above an upper detection limit used as the limit (lower bounds)")
        ctx.warnings.extend(warnings)

        derived_info = {
            "operation": self.id, "operation_version": self.version, "run_id": str(ctx.run_id), "created_at": utcnow().isoformat(),
            "source_table": params.table, "domain_table": params.domain_table, "domain_field": params.domain_field,
            "parameters": params.model_dump(), "stale_holes": [],
        }
        tables[params.output_table] = {"fields": fields_meta, "full_coverage": False, "source_file": None, "rows": len(batch),
                                       "derived": derived_info}
        meta["tables"] = tables
        comp_meta = dict(meta.get("composites", {}))
        comp_meta[params.output_table] = {
            "summary": summary, "holes": len(by_hole), "composites": len(batch), "skipped_holes": skipped,
            "discarded_residual_m": discarded_total, "median_sample_length_m": med, "warnings": warnings,
        }
        meta["composites"] = comp_meta
        ds.metadata_ = meta
        db.flush()

        # ---------------- derived interval map layer
        ctx.progress(0.75, "Building the map layer")
        recs, geoms = [], []
        for c in collars:
            comps = by_hole.get(c.id)
            if not comps:
                continue
            surveys = [(s.depth, s.azimuth, s.dip) for s in db.scalars(
                select(BoreholeSurvey).where(BoreholeSurvey.collar_id == c.id).order_by(BoreholeSurvey.depth))]
            try:
                dv = desurvey((c.x, c.y, c.z), surveys, c.total_depth,
                              default_orientation=(c.azimuth, c.dip) if c.azimuth is not None and c.dip is not None else None)
            except DesurveyError:
                continue
            for rec in comps:
                props = {k: v for k, v in rec.items() if k not in ("hole_id", "from", "to")}
                r = interval_record(c.hole_id, rec["from"], rec["to"], props, dv, c.total_depth)
                if r is not None:
                    recs.append(r[0])
                    geoms.append(r[1])
        gdf = gpd.GeoDataFrame(recs, geometry=geoms, crs=crs)
        for f in opt.fields:  # keep numeric dtype even when the first values are null
            if f in gdf.columns:
                gdf[f] = gdf[f].astype(float)
        der = dict(meta.get("derived", {}))
        ivs = dict(der.get("intervals", {}))
        layer = None
        old_id = ivs.get(params.output_table)
        if old_id:
            layer = db.get(Dataset, uuid.UUID(old_id))
        extra = {"borehole_dataset": str(ds.id), "role": "intervals", "table": params.output_table, "derived_table": True}
        if layer is not None:
            db.execute(text("DELETE FROM features WHERE dataset_id = :d"), {"d": str(layer.id)})
            st = _insert_features(db, layer, gdf, crs)
            layer.feature_count = int(len(gdf))
            layer.bounds_wgs84 = st["bounds_wgs84"]
            tb = gdf.total_bounds
            layer.bounds_native = [float(x) for x in tb] if len(gdf) and all(math.isfinite(x) for x in tb) else None
            layer.produced_by_run_id = ctx.run_id
            lm = dict(layer.metadata_ or {})
            lm.update(extra)
            lm["fields"] = _fields_schema(gdf)
            layer.metadata_ = lm
        else:
            layer = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="processed",
                            name=f"{ds.name} — {params.output_table}", source_format="derived")
            layer = _finish_vector_derived(db, ctx.project, layer, gdf, crs, "inherited", ctx.run_id, extra)
            ivs[params.output_table] = str(layer.id)
            der["intervals"] = ivs
            meta = dict(ds.metadata_ or {})
            meta["derived"] = der
            ds.metadata_ = meta
        db.commit()
        db.refresh(layer)
        ctx.progress(1.0, f"{len(batch)} composites in {len(by_hole)} holes")
        return [layer]


BOREHOLE_OPS = [BoreholeCompositeOp]
