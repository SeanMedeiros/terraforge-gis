"""Block models by collocated co-kriging: drillhole grades (primary) with a secondary variable known everywhere — a
raster (e.g. a geophysical grid, sampled at the block centres) or a field of another block model (on its grid).
The method is in :mod:`terraforge.geology.collocated`.
"""

from __future__ import annotations

import math
import uuid

import numpy as np
from pydantic import Field
from pyproj import CRS

from ..geology import collocated as CC
from ..geology import kriging as K
from ..geology import variography as V
from ..models import Dataset
from .base import ExecContext, InputSpec, Operation, OperationValidationError
from .blockmodel import MAX_BLOCKS, MAX_ESTIMATED, BlockModelParams, _grid, _variogram, block_centres, unit_at, write_block_vti

REF_XU = ("Xu, W., Tran, T.T., Srivastava, R.M., Journel, A.G. (1992). Integrating seismic data in reservoir modeling: "
          "the collocated cokriging alternative. SPE 24742.")
REF_AJ = ("Almeida, A.S., Journel, A.G. (1994). Joint simulation of multiple variables with a Markov-type "
          "coregionalization model. Mathematical Geology 26(5), 565–588.")
REF_GOOV = "Goovaerts, P. (1997). Geostatistics for Natural Resources Evaluation, ch. 6. Oxford University Press."
REF_IS = "Isaaks, E.H., Srivastava, R.M. (1989). An Introduction to Applied Geostatistics, ch. 17. Oxford University Press."

FIELDS = [
    ("estimate", "collocated co-kriging estimate"),
    ("kriging_variance", "co-kriging variance (block support)"),
    ("secondary", "secondary value used for the block"),
    ("secondary_weight", "weight of the secondary value"),
    ("weight_sum", "sum of the primary weights"),
    ("n_samples", "number of primary samples used"),
    ("n_holes", "number of holes used"),
    ("mean_distance", "mean Euclidean distance to the samples (m)"),
]


class CCKParams(BlockModelParams):
    secondary_field: str | None = Field(None, description="Field of the secondary block model")
    secondary_band: int = Field(1, ge=1, description="Band of the secondary raster")
    rho: float | None = Field(None, gt=-1, lt=1, description="Correlation of primary and secondary; default: from the "
                              "collocated pairs at the samples")
    cross_validation: bool = Field(False, description="Leave-one-out cross-validation at the samples, reported with the model")


def _grid_of(meta: dict):
    return [float(v) for v in meta["origin"]], [float(v) for v in meta["block_size"]], [int(v) for v in meta["shape"]]


def block_index(origin, size, shape, pts: np.ndarray) -> np.ndarray:
    """Flat (x-fastest) index of the block containing each point; −1 outside the grid."""
    ijk = [np.floor((pts[:, a] - origin[a]) / size[a]).astype(int) for a in range(3)]
    inside = np.all([(ijk[a] >= 0) & (ijk[a] < shape[a]) for a in range(3)], axis=0)
    flat = ijk[0] + shape[0] * (ijk[1] + shape[1] * ijk[2])
    return np.where(inside, flat, -1)


def sample_raster(path, band: int, xy: np.ndarray, crs_points: CRS) -> np.ndarray:
    """Raster values at points (NaN outside or at NoData), reprojecting the points when the CRSs differ."""
    import rasterio

    with rasterio.open(path) as src:
        if band > src.count:
            raise OperationValidationError(f"The raster has {src.count} band(s); band {band} does not exist")
        x, y = xy[:, 0], xy[:, 1]
        if src.crs is not None and not CRS.from_user_input(src.crs.to_wkt()).equals(crs_points):
            from ..services.crs_service import transformer

            x, y = transformer(crs_points, CRS.from_user_input(src.crs.to_wkt())).transform(x, y)
        vals = np.array([v[0] for v in src.sample(zip(np.asarray(x), np.asarray(y)), indexes=band, masked=True)], dtype=object)
        out = np.array([np.nan if (v is np.ma.masked or np.ma.is_masked(v)) else float(v) for v in vals], dtype=float)
    return out


class BlockModelCCKOp(Operation):
    id = "blockmodel.cck"
    title = "Block model by collocated co-kriging"
    category = "Geostatistics"
    description = ("Kriging of drillhole grades helped by a secondary variable known everywhere — a raster (e.g. a "
                   "geophysical grid) or a field of another block model — using only the secondary value at each block "
                   "(Markov model 1: cross-covariance proportional to the primary covariance).")
    version = "1.0"
    inputs = [InputSpec("boreholes", "boreholes", "Borehole dataset (source of the variogram data)"),
              InputSpec("secondary_raster", "raster", "Secondary raster, sampled at the block centres", optional=True),
              InputSpec("secondary_model", "block_model", "Secondary block model (its grid is used)", optional=True),
              InputSpec("model", "geomodel", "3-D geological model to restrict the blocks to units (optional)", optional=True)]
    Params = CCKParams
    output_kind = "block_model"
    references = [REF_XU, REF_AJ, REF_GOOV, REF_IS]
    limitations = [
        ("Markov model 1: the secondary value at the block screens the others; when the secondary is much smoother than "
         "the grades its influence is over-stated (Markov model 2 not implemented)."),
        "One correlation for the whole domain; a raster gives every block of a column the same secondary value.",
        ("Ordinary collocated co-kriging rescales the secondary to the primary mean (the secondary then also informs "
         "the mean)."),
        "No cross-validation.",
    ]

    def validate(self, inputs, params: CCKParams) -> list[str]:
        warns: list[str] = []
        r, m = inputs.get("secondary_raster"), inputs.get("secondary_model")
        if (r is None) == (m is None):
            raise OperationValidationError("Give exactly one secondary: a raster or a block model")
        if m is not None:
            meta = (m.metadata_ or {}).get("block_model") or {}
            fields = [f["name"] for f in meta.get("fields") or [{"name": "estimate"}]]
            if not params.secondary_field:
                raise OperationValidationError("Choose the field of the secondary block model")
            if params.secondary_field not in fields:
                raise OperationValidationError(f"The secondary block model has no field '{params.secondary_field}'")
            if params.extent is not None or params.padding:
                warns.append("The grid of the secondary block model is used; the extent and padding are ignored")
            if [float(v) for v in meta.get("block_size", [])] != [float(v) for v in params.block_size]:
                warns.append(f"The blocks take the size of the secondary block model ({' × '.join(f'{v:g}' for v in meta['block_size'])} m)")
        if params.units and inputs.get("model") is None:
            raise OperationValidationError("Unit restriction needs a 3-D geological model input")
        if inputs.get("model") is not None and not params.units:
            raise OperationValidationError("Choose the geological-model units the blocks must lie in")
        return warns

    def execute(self, ctx: ExecContext, params: CCKParams) -> list[Dataset]:
        from ..services.importers import _dataset_dir
        from ..services.provenance import software_version
        from ..services.storage import abs_from_data, rel_to_data
        from ..services.variography import load_points

        db = ctx.db
        bh = ctx.inputs["boreholes"]
        sr, sm, gm = ctx.inputs.get("secondary_raster"), ctx.inputs.get("secondary_model"), ctx.inputs.get("model")
        self.validate(ctx.inputs, params)
        warnings: list[str] = []
        vg = _variogram(db, ctx.project.id, params.variogram_id)
        if vg.dataset_id is not None and vg.dataset_id != bh.id:
            raise OperationValidationError("The variogram was computed on another borehole dataset")
        src = vg.source
        if src.get("indicator_threshold") is not None or vg.model.get("kind") == "lmc":
            raise OperationValidationError("Choose a variogram of the primary grades (not of indicators, not a coregionalisation)")
        try:
            pd = load_points(db, bh, table=src["table"], field=src["field"], domain_table=src.get("domain_table"),
                             domain_field=src.get("domain_field"), domain_value=src.get("domain_value"), bdl=src.get("bdl", "half"),
                             negative_is_bdl=src.get("negative_is_bdl", True), top_cut=src.get("top_cut"))
        except ValueError as exc:
            raise OperationValidationError(str(exc)) from exc
        crs = CRS.from_wkt(bh.crs_wkt)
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

        # grid, secondary at the blocks and at the samples
        if sm is not None:
            if sm.crs_wkt and not CRS.from_wkt(sm.crs_wkt).equals(crs):
                raise OperationValidationError("The secondary block model and the drillholes are in different CRSs")
            smeta = sm.metadata_["block_model"]
            origin, size, shape = _grid_of(smeta)
            sb = np.load(abs_from_data(sm.storage_path))
            ysec = sb[params.secondary_field].astype(float).ravel()
            idx = block_index(origin, size, shape, pd.xyz)
            y_data = np.where(idx >= 0, ysec[np.clip(idx, 0, None)], np.nan)
            support = "block"
            sec_desc = {"kind": "block_model", "id": str(sm.id), "name": sm.name, "field": params.secondary_field}
        else:
            origin, shape = _grid(params, pd.xyz)
            size = [float(v) for v in params.block_size]
            support = "point"
            sec_desc = {"kind": "raster", "id": str(sr.id), "name": sr.name, "band": params.secondary_band}
        nblk = math.prod(shape)
        if nblk > MAX_BLOCKS:
            raise OperationValidationError(f"{nblk:,} blocks; at most {MAX_BLOCKS:,} — use larger blocks or a smaller extent")
        centres = block_centres(origin, size, shape)
        if sr is not None:
            path = abs_from_data(sr.storage_path)
            ysec = sample_raster(path, params.secondary_band, centres[:, :2], crs)
            y_data = sample_raster(path, params.secondary_band, pd.xyz[:, :2], crs)
        domain = np.isfinite(ysec)
        if sm is not None and "in_domain" in sb.files:
            domain &= sb["in_domain"].ravel().astype(bool)
        unit_ids = None
        if gm is not None:
            if gm.crs_wkt and not CRS.from_wkt(gm.crs_wkt).equals(crs):
                raise OperationValidationError("The geological model and the drillholes are in different CRSs")
            unit_ids = unit_at(np.load(abs_from_data(gm.storage_path)), centres)
            domain &= np.isin(unit_ids, params.units)
        n_est = int(domain.sum())
        if n_est == 0:
            raise OperationValidationError("No block has a secondary value (and lies in the chosen units)")
        if n_est > MAX_ESTIMATED:
            raise OperationValidationError(f"{n_est:,} blocks to estimate; at most {MAX_ESTIMATED:,}")

        w = pd.length.copy() if pd.length is not None and np.all(pd.length > 0) else np.ones(len(pd.value))
        dec = None
        if params.decluster:
            from ..geology.declustering import decluster

            d = decluster(pd.xyz, pd.value, lengths=w, cell_size=params.decluster_cell)
            w = w * d.weights
            dec = {"cell_size": d.cell_size, "mean": d.mean, "naive_mean": d.naive_mean,
                   "chosen": "searched" if params.decluster_cell is None else "given"}
        try:
            ps = CC.pair_statistics(pd.value, y_data, w)
        except ValueError as exc:
            raise OperationValidationError(f"Secondary at the samples: {exc}") from exc
        missing = int((~np.isfinite(y_data)).sum())
        if missing:
            warnings.append(f"{missing} of {len(y_data)} samples have no secondary value and are left out of the correlation")
        rho = params.rho if params.rho is not None else ps["rho"]
        if abs(rho) >= 0.98:
            raise OperationValidationError(f"The correlation {rho:.3f} is too close to ±1 for co-kriging")
        if abs(ps["rho"]) < 0.2 and params.rho is None:
            warnings.append(f"The primary and the secondary are weakly correlated (ρ = {ps['rho']:.2f}): the secondary will "
                            "change the estimates little")
        mean_z = params.sk_mean if params.sk_mean is not None else (dec["mean"] if dec else ps["mean_z"])
        method = "sck" if params.method == "sk" else "ock"

        ctx.progress(0.05, f"Collocated co-kriging of {n_est:,} blocks from {len(pd.value)} samples")
        r = CC.collocated_krige(pd.xyz, pd.value, pd.hole, centres[domain], ysec[domain], model, search, rho, ps["var_y"],
                                mean_z, ps["mean_y"], method, support, tuple(size), tuple(params.discretisation),
                                progress=lambda f: ctx.progress(0.05 + 0.85 * f, "Co-kriging"))
        arrays: dict[str, np.ndarray] = {}
        for name, vals, dtype in [("estimate", r.estimate, np.float32), ("kriging_variance", r.variance, np.float32),
                                  ("secondary", ysec[domain], np.float32), ("secondary_weight", r.secondary_weight, np.float32),
                                  ("weight_sum", r.weight_sum, np.float32), ("n_samples", r.n_samples, np.int32),
                                  ("n_holes", r.n_holes, np.int32), ("mean_distance", r.mean_dist, np.float32)]:
            full = np.full(nblk, np.nan if dtype == np.float32 else 0, dtype=dtype)
            full[domain] = vals
            arrays[name] = full
        arrays["in_domain"] = domain.astype(np.int32)
        if unit_ids is not None:
            arrays["model_unit"] = unit_ids.astype(np.int32)
        est = arrays["estimate"][domain]
        okm = np.isfinite(est)
        few = int((~okm).sum()) - r.failed - r.too_few_octants
        if few > 0:
            warnings.append(f"{few:,} blocks have fewer than {search.min_samples} samples within the search ellipsoid and are "
                            "not estimated")
        if r.failed:
            warnings.append(f"{r.failed} co-kriging systems were singular and were skipped")
        ctx.warnings.extend(warnings)
        stats = {
            "blocks_total": nblk, "blocks_in_domain": n_est, "blocks_estimated": int(okm.sum()),
            "blocks_not_estimated": int((~okm).sum()), "failed_systems": r.failed,
            "estimate_mean": float(est[okm].mean()) if okm.any() else None,
            "estimate_variance": float(est[okm].var()) if okm.any() else None,
            "data_mean": float(pd.value.mean()), "data_variance": float(pd.value.var()), "data_n": len(pd.value),
            "block_variance": r.block_variance, "declustering": dec, "blocks_too_few_octants": r.too_few_octants,
            "secondary_weight_mean": float(np.nanmean(arrays["secondary_weight"][domain])) if okm.any() else None,
        }
        ranges = {}
        for name in ("estimate", "kriging_variance", "secondary", "secondary_weight", "n_samples", "mean_distance"):
            a = arrays[name][domain].astype(float)
            a = a[np.isfinite(a)]
            if a.size:
                lo, hi = np.percentile(a, [2, 98]) if name in ("estimate", "secondary") else (a.min(), a.max())
                ranges[name] = [float(lo), float(hi) if hi > lo else float(lo) + 1e-9]

        bid = uuid.uuid4()
        dd = _dataset_dir(bid)
        np.savez_compressed(dd / "blocks.npz", origin=np.array(origin), size=np.array(size), shape=np.array(shape), **arrays)
        np.savez_compressed(dd / "samples.npz", xyz=pd.xyz, value=pd.value, hole=pd.hole, holes=np.array(pd.holes), secondary=y_data)
        write_block_vti(dd / "blocks.vti", origin, size, shape, arrays)
        meta = {"block_model": {
            "origin": origin, "block_size": size, "shape": shape, "field": src["field"], "unit": pd.summary.get("unit"),
            "fields": [{"name": n, "description": desc} for n, desc in FIELDS] + [{"name": "in_domain", "description": "block in the estimation domain"}],
            "ranges": ranges, "stats": stats, "cross_validation": None, "warnings": warnings,
            "source": {**src, "borehole_dataset_id": str(bh.id)},
            "variogram": {"id": str(vg.id), "name": vg.name, "version": vg.version, "model": vg.model},
            "search": {"ranges": list(search.ranges), "azimuth": search.azimuth, "dip": search.dip, "rake": search.rake,
                       "min_samples": search.min_samples, "max_samples": search.max_samples, "max_per_hole": search.max_per_hole,
                       "max_per_octant": search.max_per_octant, "min_octants": search.min_octants},
            "method": method, "discretisation": params.discretisation,
            "collocated": {"secondary": sec_desc, "support": support, "rho": rho, "rho_source": "given" if params.rho is not None else "pairs",
                           "rho_pairs": ps["rho"], "b": CC.markov_b(rho, ps["var_y"], model), "n_pairs": ps["n"],
                           "mean_z": mean_z, "mean_y": ps["mean_y"], "var_y": ps["var_y"], "var_z_pairs": ps["var_z"]},
            "geomodel": {"id": str(gm.id), "units": params.units} if gm is not None else None,
            "software_version": software_version(),
        }}
        x0, y0 = origin[0], origin[1]
        x1, y1 = x0 + shape[0] * size[0], y0 + shape[1] * size[1]
        from ..services.crs_service import transformer

        lon, lat = transformer(crs, CRS.from_epsg(4326)).transform([x0, x1, x1, x0], [y0, y0, y1, y1])
        ds = Dataset(id=bid, project_id=ctx.project.id, kind="block_model", data_status="interpreted", name=params.name,
                     source_format="derived", crs_wkt=crs.to_wkt(), crs_epsg=crs.to_epsg(min_confidence=90), crs_name=crs.name,
                     crs_origin="inherited", storage_path=rel_to_data(dd / "blocks.npz"), produced_by_run_id=ctx.run_id,
                     feature_count=int(okm.sum()), bounds_native=[x0, y0, x1, y1],
                     bounds_wgs84=[min(lon), min(lat), max(lon), max(lat)], metadata_=meta)
        db.add(ds)
        db.flush()
        ctx.progress(1.0, f"{stats['blocks_estimated']:,} blocks estimated (ρ = {rho:.2f})")
        return [ds]


CCK_OPS = [BlockModelCCKOp]
