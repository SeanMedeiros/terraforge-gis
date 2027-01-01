"""Registry of processing operations."""

from __future__ import annotations

from .base import Operation
from .blockmodel import BLOCKMODEL_OPS
from .indicator_bm import IK_OPS
from .uc_bm import UC_OPS
from .ik_support_bm import IK_SUPPORT_OPS
from .cck_bm import CCK_OPS
from .cokriging_bm import COK_OPS
from .boreholes import BOREHOLE_OPS
from .em import EM_OPS
from .gamma import GAMMA_OPS
from .horizons import HORIZON_OPS
from .timedepth import TIMEDEPTH_OPS
from .geomodel import GEOMODEL_OPS
from .pointcloud import POINTCLOUD_OPS
from .rasterops import RASTER_OPS
from .rastertools import RASTER_TOOL_OPS
from .geophysics import GEOPHYSICS_OPS
from .igrf import IGRF_OPS
from .microlevel import MICROLEVEL_OPS
from .lagheading import LAG_HEADING_OPS
from .drape import DRAPE_OPS
from .levelling import LEVELLING_OPS
from .reproject import RasterReprojectOp, VectorReprojectOp
from .terrain import AspectOp, HillshadeOp, SlopeOp

_OPS: dict[str, Operation] = {}


def register(op: Operation) -> None:
    if op.id in _OPS:
        raise ValueError(f"Duplicate operation id {op.id}")
    _OPS[op.id] = op


for _cls in (HillshadeOp, SlopeOp, AspectOp, RasterReprojectOp, VectorReprojectOp, *GEOPHYSICS_OPS, *LEVELLING_OPS, *IGRF_OPS, *MICROLEVEL_OPS, *LAG_HEADING_OPS, *DRAPE_OPS, *EM_OPS, *GAMMA_OPS, *HORIZON_OPS, *TIMEDEPTH_OPS, *GEOMODEL_OPS, *POINTCLOUD_OPS, *RASTER_OPS, *RASTER_TOOL_OPS, *BOREHOLE_OPS, *BLOCKMODEL_OPS, *IK_OPS, *COK_OPS, *UC_OPS, *IK_SUPPORT_OPS, *CCK_OPS):
    register(_cls())


def get_operation(op_id: str) -> Operation:
    try:
        return _OPS[op_id]
    except KeyError as exc:
        raise KeyError(f"Unknown operation {op_id}") from exc


def list_operations() -> list[dict]:
    return [op.describe() for op in _OPS.values()]
