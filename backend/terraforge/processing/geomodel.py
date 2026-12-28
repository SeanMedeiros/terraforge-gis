"""3-D implicit geological model operation (GemPy adapter)."""

from __future__ import annotations

import uuid

import numpy as np
from pyproj import CRS

from ..geology import model3d as m3
from ..models import Dataset, ProcessingRun
from ..services import geomodel as gm
from pydantic import BaseModel, Field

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


# ------------------------------------------------------------------ Monte Carlo uncertainty

REF_WELLMANN = ("Wellmann, J.F., Regenauer-Lieb, K. (2012). Uncertainties have a meaning: information entropy as a quality measure "
                "for 3-D geological models. Tectonophysics 526-529, 207-216.")
REF_SHANNON = "Shannon, C.E. (1948). A mathematical theory of communication. Bell System Technical Journal 27, 379-423."


class PointSigmaIn(BaseModel):
    source: str = Field("*", max_length=255, description="Source class (see the model's sources) or * for all others")
    sigma_z: float = Field(..., ge=0, le=5000, description="Vertical standard deviation (m)")
    sigma_xy: float = Field(0.0, ge=0, le=5000, description="Horizontal standard deviation (m)")


class OrientationSigmaIn(BaseModel):
    source: str = Field("*", max_length=255, description="Source class (see the model's sources) or * for all others")
    sigma_deg: float = Field(..., ge=0, le=45, description="Standard deviation of each tangent component of the pole (≈ dip SD)")


class UncertaintyParams(BaseModel):
    name: str = Field("", max_length=200, description="Name of the uncertainty result (default: from the model)")
    n_realizations: int = Field(30, ge=5, le=200, description="Number of Monte Carlo realisations")
    seed: int | None = Field(None, ge=0, le=2**31 - 1, description="Random seed (recorded; empty = new random seed)")
    points: list[PointSigmaIn] = Field(default_factory=lambda: [PointSigmaIn(source="*", sigma_z=10.0)], max_length=50,
                                       description="Position uncertainty of the contact points, per source")
    orientations: list[OrientationSigmaIn] = Field(default_factory=lambda: [OrientationSigmaIn(source="*", sigma_deg=5.0)], max_length=50,
                                                   description="Angular uncertainty of the orientations, per source")


def source_classes(p_src: list[str], o_src: list[str]) -> dict:
    from ..geology.uncertainty import source_class

    def count(labels):
        out: dict[str, int] = {}
        for lb in labels:
            c = source_class(lb)
            out[c] = out.get(c, 0) + 1
        return out

    return {"points": count(p_src), "orientations": count(o_src)}


class GeoModelUncertaintyOp(Operation):
    id = "geomodel.uncertainty"
    title = "3-D model uncertainty (Monte Carlo, information entropy)"
    category = "Geology / 3-D modelling"
    description = ("Recomputes a 3-D model many times with its interface points and orientations perturbed within stated standard "
                   "deviations; gives the probability of every unit per cell, the information entropy and unit volume ranges.")
    inputs = [InputSpec("model", "geomodel", "Computed 3-D geological model")]
    Params = UncertaintyParams
    output_kind = "geomodel_uncertainty"
    references = [REF_WELLMANN, REF_GEMPY, REF_SHANNON]
    limitations = [
        "Perturbations are independent Gaussian errors of each interface point (z, xy) and orientation; correlated errors "
        "(e.g. a systematic DEM offset) are not modelled.",
        "The stratigraphic pile, fault relations, model extent and topography are fixed.",
        "Realisations are draws from the stated input uncertainties, not a posterior conditioned on geophysics or other data.",
        "Cell probabilities carry a Monte Carlo error up to 0.5/sqrt(n).",
    ]

    def validate(self, inputs, params: UncertaintyParams) -> list[str]:
        if not any(p.sigma_z > 0 or p.sigma_xy > 0 for p in params.points) and not any(o.sigma_deg > 0 for o in params.orientations):
            raise OperationValidationError("All standard deviations are zero: the realisations would be identical to the model")
        try:
            _mi, ps, os_ = gm.stored_input(inputs["model"])
        except (m3.ModelError, OSError, KeyError) as exc:
            raise OperationValidationError(f"The model's stored constraints cannot be read: {exc}") from exc
        known = source_classes(ps, os_)
        for p in params.points:
            if p.source != "*" and p.source not in known["points"]:
                raise OperationValidationError(f"No interface points come from '{p.source}' (sources: {', '.join(known['points'])})")
        for o in params.orientations:
            if o.source != "*" and o.source not in known["orientations"]:
                raise OperationValidationError(f"No orientations come from '{o.source}' (sources: {', '.join(known['orientations'])})")
        res = inputs["model"].metadata_["geomodel"]["resolution"]
        est = params.n_realizations * (res[0] * res[1] * res[2]) / 64000 * 1.0
        return [f"{params.n_realizations} model computations; roughly {max(1, round(est / 60))} min at this resolution."]

    def execute(self, ctx: ExecContext, params: UncertaintyParams) -> list[Dataset]:
        import rasterio
        from rasterio.transform import from_origin

        from ..geology import uncertainty as U
        from ..services.importers import _dataset_dir, register_raster, write_cog
        from ..services.storage import rel_to_data

        model = ctx.inputs["model"]
        gmeta = model.metadata_["geomodel"]
        mi, ps, os_ = gm.stored_input(model)
        seed = params.seed if params.seed is not None else int(np.random.SeedSequence().generate_state(1)[0] % (2**31 - 1))
        spec = U.UncertaintySpec(params.n_realizations, seed,
                                 {p.source: (p.sigma_z, p.sigma_xy) for p in params.points},
                                 {o.source: o.sigma_deg for o in params.orientations})
        try:
            res = U.run(mi, spec, ps, os_, lambda f, m: ctx.progress(0.02 + 0.85 * f, m))
        except m3.ModelError as exc:
            raise OperationValidationError(str(exc)) from exc
        ctx.warnings.extend(res.warnings)
        stored = np.load(_model_file(model))["lith"]
        res.stats["reference_matches_stored_model"] = float((stored == res.reference).mean()) if stored.shape == res.reference.shape else None
        if res.stats["reference_matches_stored_model"] is not None and res.stats["reference_matches_stored_model"] < 0.995:
            ctx.warnings.append(f"The recomputed reference model agrees with the stored model in {100 * res.stats['reference_matches_stored_model']:.2f} % of cells "
                                "(stored constraints are rounded to 1 mm).")
        ctx.progress(0.9, "Writing results")
        uid = uuid.uuid4()
        d = _dataset_dir(uid)
        counts = np.rint(res.probability * res.stats["realizations"]).astype(np.uint16)
        np.savez_compressed(d / "uncertainty.npz", counts=counts, n=np.array(res.stats["realizations"]), entropy=res.entropy,
                            most_probable=res.most_probable, reference=res.reference, x=res.x, y=res.y, z=res.z)
        write_uncertainty_vti(d / "uncertainty.vti", res)
        units = {int(k): v for k, v in res.unit_ids.items()}
        x0, x1, y0, y1, z0, z1 = gmeta["extent"]
        crs = CRS.from_wkt(model.crs_wkt)
        name = params.name or f"{model.name} — uncertainty (n={res.stats['realizations']})"
        meta = {"uncertainty": {
            "model_id": str(model.id), "unit_ids": units, "colors": gmeta.get("colors", {}), "resolution": gmeta["resolution"],
            "extent": gmeta["extent"], "stats": res.stats, "seed": seed, "parameters": params.model_dump(),
            "sources": source_classes(ps, os_), "method": "Monte Carlo perturbation of the model constraints; Shannon entropy in bits",
            "warnings": list(ctx.warnings)}}
        ds = Dataset(id=uid, project_id=ctx.project.id, kind="geomodel_uncertainty", data_status="interpreted", name=name, source_format="derived",
                     crs_wkt=model.crs_wkt, crs_epsg=model.crs_epsg, crs_name=model.crs_name, crs_origin="inherited",
                     storage_path=rel_to_data(d / "uncertainty.npz"), produced_by_run_id=ctx.run_id, feature_count=int(res.entropy.size),
                     bounds_native=model.bounds_native, bounds_wgs84=model.bounds_wgs84, metadata_=meta)
        ctx.db.add(ds)
        ctx.db.flush()
        out = [ds]
        # entropy of the highest solid cell of every column: where the modelled geological map is uncertain
        if gmeta.get("geological_map_id") or mi.topography is not None:
            solid = res.reference > 0
            has = solid.any(axis=2)
            nz = solid.shape[2]
            top = nz - 1 - np.argmax(solid[:, :, ::-1], axis=2)
            surf = np.where(has, np.take_along_axis(np.nan_to_num(res.entropy, nan=0.0), top[:, :, None], axis=2)[:, :, 0], np.nan).T
            dx, dy = float(res.x[1] - res.x[0]), float(res.y[1] - res.y[0])
            rid = uuid.uuid4()
            rd = _dataset_dir(rid)
            tmp = rd / "work.tif"
            with rasterio.open(tmp, "w", driver="GTiff", width=surf.shape[1], height=surf.shape[0], count=1, dtype="float32", crs=crs.to_wkt(),
                               transform=from_origin(float(res.x[0] - dx / 2), float(res.y[-1] + dy / 2), dx, dy), nodata=float("nan")) as dst:
                dst.write(surf[::-1].astype("float32"), 1)
                dst.set_band_description(1, "Information entropy of the modelled surface geology (bits)")
            write_cog(tmp, rd / "data.tif")
            tmp.unlink()
            rds = Dataset(id=rid, project_id=ctx.project.id, kind="raster", data_status="interpreted", source_format="derived", crs_origin="inherited",
                          name=f"{name} — surface entropy (bits)")
            out.append(register_raster(ctx.db, ctx.project, rds, rd / "data.tif", operation=self.id, params=params.model_dump(), inputs=[str(model.id)],
                                       run_id=ctx.run_id, extra_meta={"derived_from": str(uid), "value_units": "bits",
                                                                      "note": f"0 = all {res.stats['realizations']} realisations agree; maximum log2({len(units)}) = {res.stats['max_entropy_bits']:.2f} bits"}))
            meta["uncertainty"]["surface_entropy_id"] = str(rid)
            ds.metadata_ = dict(meta)
        ctx.db.flush()
        return out


def _model_file(model: Dataset):
    from ..services.storage import abs_from_data

    return abs_from_data(model.storage_path)


def write_uncertainty_vti(path, res) -> None:
    """VTK ImageData with cell data: entropy (bits), most probable unit, reference unit and P(unit) per unit."""
    nx, ny, nz = res.entropy.shape
    dx, dy, dz = res.x[1] - res.x[0], res.y[1] - res.y[0], res.z[1] - res.z[0]
    o = (res.x[0] - dx / 2, res.y[0] - dy / 2, res.z[0] - dz / 2)

    def arr(f, name, a, typ, fmt):
        data = a.transpose(2, 1, 0).ravel()
        f.write(f'<DataArray type="{typ}" Name="{name}" format="ascii">\n')
        for i in range(0, len(data), 40):
            f.write(" ".join(fmt(v) for v in data[i:i + 40]) + "\n")
        f.write("</DataArray>\n")

    with open(path, "w") as f:
        f.write('<?xml version="1.0"?>\n<VTKFile type="ImageData" version="0.1" byte_order="LittleEndian">\n')
        f.write(f'<ImageData WholeExtent="0 {nx} 0 {ny} 0 {nz}" Origin="{o[0]} {o[1]} {o[2]}" Spacing="{dx} {dy} {dz}">\n')
        f.write(f'<Piece Extent="0 {nx} 0 {ny} 0 {nz}">\n<CellData Scalars="entropy">\n')
        arr(f, "entropy", np.nan_to_num(res.entropy, nan=-1.0), "Float32", lambda v: f"{v:.4f}")
        arr(f, "most_probable", res.most_probable, "Int16", lambda v: str(int(v)))
        arr(f, "reference", res.reference, "Int16", lambda v: str(int(v)))
        for k, u in res.unit_ids.items():
            arr(f, f"P_{u}".replace(" ", "_"), res.probability[k - 1], "Float32", lambda v: f"{v:.4f}")
        f.write("</CellData>\n</Piece>\n</ImageData>\n</VTKFile>\n")


GEOMODEL_OPS = [GeoModelOp, GeoModelUncertaintyOp]
