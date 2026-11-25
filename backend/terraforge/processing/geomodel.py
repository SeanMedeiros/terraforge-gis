"""3-D implicit geological model operation (GemPy adapter)."""

from __future__ import annotations

import uuid

import numpy as np
from pyproj import CRS

from ..geology import model3d as m3
from ..models import Dataset, ProcessingRun
from ..services import geomodel as gm
from .base import ExecContext, InputSpec, Operation, OperationValidationError

REF_LAJ = "Lajaunie, C., Courrioux, G., Manuel, L. (1997). Foliation fields and 3D cartography in geology. Mathematical Geology 29(4), 571-584."
REF_GEMPY = ("de la Varga, M., Schaaf, A., Wellmann, F. (2019). GemPy 1.0: open-source stochastic geological modeling and inversion. "
             "Geoscientific Model Development 12, 1-32.")
REF_MC = "Lewiner, T. et al. (2003). Efficient implementation of Marching Cubes' cases with topological guarantees. J. Graphics Tools 8(2), 1-15."

ASSUMPTIONS = [
    "Interface points mark the BASE of the named unit; the stratigraphic pile and series relations are as defined by the user.",
    "Mapped contacts and traces take their elevation from the DEM (bilinear).",
    "Orientations are upright unless an overturned flag is given; true-north azimuths are converted to grid azimuths (meridian convergence).",
    "Faults are infinite and offset every stratigraphic series below them in the pile.",
    "The model is a deterministic interpolation: uncertainty is not quantified, and geometry away from data is controlled by the kriging drift.",
]


class GeoModelOp(Operation):
    id = "geomodel.compute"
    title = "3-D geological model (implicit, GemPy)"
    category = "Geology / 3-D modelling"
    description = ("Implicit potential-field model of a stratigraphic pile (with faults and unconformities) from mapped contacts, "
                   "drillhole contacts, section interpretations and structural measurements; lithology block, surfaces and a geological map.")
    inputs = [InputSpec("dem", "raster", "Topography (DEM, projected CRS): model CRS, elevations of mapped data, air above ground")]
    Params = gm.GeoModelSpec
    output_kind = "geomodel"
    references = [REF_LAJ, REF_GEMPY, REF_MC]
    limitations = ASSUMPTIONS + [
        "Interpolation only: no stochastic simulation, no uncertainty volumes, no geophysical inversion.",
        "Intrusions, dykes and finite faults are not represented specifically.",
        f"At most {m3.MAX_AXIS} cells per axis and {m3.MAX_CELLS:,} cells.",
    ]

    def validate(self, inputs, params) -> list[str]:
        try:
            gm._model_crs(inputs["dem"])
            m3.check_input(m3.ModelInput(extent=tuple(params.extent), resolution=tuple(params.resolution), basement=params.basement,
                                         series=[m3.Series(s.name, s.kind, "fault" if s.kind == "fault" else s.relation, s.units) for s in params.series],
                                         points={"x": [], "y": [], "z": [], "surface": []},
                                         orientations={"x": [], "y": [], "z": [], "gx": [], "gy": [], "gz": [], "surface": []}))
        except m3.ModelError as exc:
            msg = str(exc)
            if "interface point" not in msg and "orientation" not in msg:  # data checks need the database: done at run time and in preview
                raise OperationValidationError(msg) from exc
        return ["Data constraints are collected when the job runs; use the preview to check them first."]

    def execute(self, ctx: ExecContext, params: gm.GeoModelSpec) -> list[Dataset]:
        from shapely.geometry import shape

        import geopandas as gpd
        from rasterio import features
        from rasterio.transform import from_origin

        from ..services.crs_service import transformer
        from ..services.importers import _dataset_dir, _finish_vector_derived
        from ..services.storage import rel_to_data

        dem = ctx.inputs["dem"]
        try:
            c, topo = gm.collect(ctx.db, ctx.project, dem, params, ctx.progress)
            mi = c.as_input(params, topo)
            res = m3.compute(mi, lambda f, m: ctx.progress(0.15 + 0.7 * f, m))
        except m3.ModelError as exc:
            raise OperationValidationError(str(exc)) from exc
        ctx.warnings.extend(c.warnings + res.warnings)
        run = ctx.db.get(ProcessingRun, ctx.run_id)
        run.input_dataset_ids = sorted(i for i in c.inputs if ":" not in i)
        ctx.progress(0.9, "Writing model")
        crs = CRS.from_wkt(dem.crs_wkt)
        colors = gm.default_colors(params)
        units = {int(k): v for k, v in res.unit_ids.items()}
        mid = uuid.uuid4()
        d = _dataset_dir(mid)
        np.savez_compressed(d / "model.npz", lith=res.lith.astype(np.int16), x=res.x, y=res.y, z=res.z,
                            topo=res.topo_on_grid if res.topo_on_grid is not None else np.array([]),
                            **{f"field_{i}": f for i, f in enumerate(res.scalar_fields.values())})
        (d / "surfaces.json").write_text(gm.dumps(gm.surfaces_json(res)))
        (d / "inputs.json").write_text(gm.dumps(c.table() | {"crs_wkt": crs.to_wkt(), "units": units, "spec": params.model_dump()}))
        m3.write_vti(d / "model.vti", res)
        m3.write_obj(d / "surfaces.obj", res.surfaces)
        x0, x1, y0, y1, z0, z1 = params.extent
        lon, lat = transformer(crs, CRS.from_epsg(4326)).transform([x0, x1, x1, x0], [y0, y0, y1, y1])
        counts = {int(k): int(v) for k, v in zip(*np.unique(res.lith, return_counts=True))}
        summary = c.summary(params)
        meta = {"geomodel": {
            "spec": params.model_dump(), "unit_ids": units, "colors": colors, "air_id": 0, "extent": params.extent, "resolution": params.resolution,
            "cell_size": [float(res.x[1] - res.x[0]), float(res.y[1] - res.y[0]), float(res.z[1] - res.z[0])],
            "constraints": summary, "cell_counts": counts, "warnings": c.warnings + res.warnings, "assumptions": ASSUMPTIONS,
            "engine": {"name": "GemPy (dense grid, universal co-kriging)", **res.versions}, "dem_id": str(dem.id),
            "surfaces": [{"name": s["name"], "series": s["series"], "kind": s["kind"], "n_vertices": len(s["vertices"]), "n_faces": len(s["faces"])}
                         for s in res.surfaces],
            "data_status": "interpreted"}}
        ds = Dataset(id=mid, project_id=ctx.project.id, kind="geomodel", data_status="interpreted", name=params.name, source_format="derived",
                     crs_wkt=crs.to_wkt(), crs_epsg=crs.to_epsg(min_confidence=90), crs_name=crs.name, crs_origin="inherited",
                     storage_path=rel_to_data(d / "model.npz"), produced_by_run_id=ctx.run_id, feature_count=int(res.lith.size),
                     bounds_native=[x0, y0, x1, y1], bounds_wgs84=[min(lon), min(lat), max(lon), max(lat)], metadata_=meta)
        ctx.db.add(ds)
        ctx.db.flush()
        out = [ds]
        if res.geological_map is not None:
            dx, dy = float(res.x[1] - res.x[0]), float(res.y[1] - res.y[0])
            arr = res.geological_map[::-1].astype(np.int32)  # north-up rows
            tr = from_origin(float(res.x[0] - dx / 2), float(res.y[-1] + dy / 2), dx, dy)
            recs = [{"geometry": shape(g), "unit_id": int(v)} for g, v in features.shapes(arr, mask=arr > 0, transform=tr)]
            if recs:
                gdf = gpd.GeoDataFrame(recs, geometry="geometry", crs=crs).dissolve(by="unit_id", as_index=False)
                gdf["unit"] = [units.get(int(i), "?") for i in gdf.unit_id]
                gdf["color"] = [colors.get(u, "#999999") for u in gdf.unit]
                gdf["data_status"] = "interpreted"
                gdf["model"] = params.name
                gdf = gdf[["unit", "unit_id", "color", "data_status", "model", "geometry"]]
                md = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="interpreted",
                             name=f"{params.name} — geological map (model)", source_format="derived")
                out.append(_finish_vector_derived(ctx.db, ctx.project, md, gdf, crs, "inherited", ctx.run_id,
                                                  {"derived_from": str(ds.id), "geomodel_map": {"model_id": str(ds.id), "cell_size": [dx, dy],
                                                                                                "note": "Unit of the highest model cell below the topography; resolution = model cell size."}}))
                meta["geomodel"]["geological_map_id"] = str(out[-1].id)
                ds.metadata_ = dict(meta)
        ctx.db.flush()
        return out


GEOMODEL_OPS = [GeoModelOp]
