"""Seismic horizons → point layer (two-way time per trace, with trace positions)."""

from __future__ import annotations

import uuid

import geopandas as gpd
from pydantic import BaseModel, Field
from pyproj import CRS
from sqlalchemy import select

from ..models import Dataset, SeismicHorizon
from .base import ExecContext, InputSpec, Operation, OperationValidationError


class HorizonExportParams(BaseModel):
    horizon: str = Field(..., min_length=1, max_length=255, description="Name of the horizon on the line")
    output_name: str | None = None


class HorizonExportOp(Operation):
    id = "seismic.horizon_export"
    title = "Seismic horizon → points (two-way time)"
    category = "Geophysics / Seismic"
    description = ("Writes the picks of an interpreted horizon as a point layer: one point per picked trace at the CDP position, with "
                   "TWT_MS (two-way time), trace, CDP, distance along the line, pick kind (seed, manual, auto) and tracking similarity. "
                   "The layer is marked as interpreted and records the horizon version it was made from.")
    version = "1.0"
    inputs = [InputSpec("line", "seismic", "2-D seismic line with the horizon")]
    Params = HorizonExportParams
    output_kind = "vector"
    references = ["Dorn, G.A. (1998). Modern 3-D seismic interpretation. The Leading Edge 17(9), 1262–1272. doi:10.1190/1.1438121"]
    limitations = ["Times stay in two-way time (ms): no depth conversion.",
                   "Points sit at the CDP positions of the line; picks are interpretations, not measurements."]

    def validate(self, inputs, params) -> list[str]:
        return []

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        from ..services.horizons import as_table
        from ..services.importers import _finish_vector_derived

        src = ctx.inputs["line"]
        h = ctx.db.scalar(select(SeismicHorizon).where(SeismicHorizon.dataset_id == src.id, SeismicHorizon.name == params.horizon))
        if h is None:
            raise OperationValidationError(f"No horizon named '{params.horizon}' on {src.name}")
        df = as_table(src, h)
        if df.empty:
            raise OperationValidationError(f"Horizon '{h.name}' has no picks")
        df.insert(0, "HORIZON", h.name)
        crs = CRS.from_wkt(src.crs_wkt)
        gdf = gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df.X, df.Y), crs=crs)
        if df.PICK.eq("auto").any():
            ctx.warnings.append(f"{int(df.PICK.eq('auto').sum())} of {len(df)} picks were auto-tracked; check them against the section.")
        nd = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="interpreted",
                     name=params.output_name or f"{h.name} — {src.name} (TWT)", source_format="derived")
        meta = {"derived_from": str(src.id), "seismic_horizon": {"id": str(h.id), "name": h.name, "version": h.version, "event": h.event,
                                                                  "units": "ms two-way time", "tracking": h.settings or {}}}
        nd = _finish_vector_derived(ctx.db, ctx.project, nd, gdf, crs, "inherited", ctx.run_id, meta)
        return [nd]


HORIZON_OPS = (HorizonExportOp,)
