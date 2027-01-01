"""Seismic horizons: storage, editing and tracking on a 2-D seismic dataset (interpretation, kept apart from traces)."""

from __future__ import annotations

import re
import uuid

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import __version__
from ..geophysics import horizons as hz
from ..geophysics import seismic as sm
from ..models import Dataset, SeismicHorizon, utcnow
from .seismic import _path, read_traces

MAX_HORIZONS = 200
COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")


class HorizonIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    colour: str = Field("#e8590c", pattern=COLOUR.pattern)
    event: str = Field("peak", pattern="^(peak|trough|zero_pos|zero_neg)$")
    notes: str = Field("", max_length=4000)


class HorizonPatch(BaseModel):
    base_version: int
    name: str | None = Field(None, min_length=1, max_length=255)
    colour: str | None = Field(None, pattern=COLOUR.pattern)
    notes: str | None = Field(None, max_length=4000)


class SeedIn(BaseModel):
    trace: int = Field(..., ge=0)
    t_ms: float = Field(..., ge=0)


class TrackIn(BaseModel):
    base_version: int
    seeds: list[SeedIn] = Field(default_factory=list, max_length=500, description="New seeds (trace, time); existing seeds and manual picks are kept")
    low: float | None = Field(10.0, gt=0, description="Band-pass low cut (Hz) applied before tracking; null = none")
    high: float | None = Field(60.0, gt=0, description="Band-pass high cut (Hz); null = none")
    search_ms: float = Field(8.0, gt=0, le=100, description="Search window ± around the time on the previous trace (ms)")
    corr_half_ms: float = Field(20.0, gt=0, le=200, description="Half length of the correlation window (ms)")
    min_corr: float = Field(0.5, gt=0, le=1, description="Minimum normalised cross-correlation to accept a pick")
    max_amp_ratio: float | None = Field(3.0, ge=1, le=100, description="Peaks/troughs: maximum amplitude ratio between neighbouring picks; null = no check")
    retrack: bool = Field(False, description="Remove the existing auto picks first (seeds and manual picks stay)")


class EditOp(BaseModel):
    op: str = Field(..., pattern="^(manual|erase|clear_auto)$")
    trace: int | None = Field(None, ge=0)
    t_ms: float | None = Field(None, ge=0)
    snap: bool = Field(True, description="manual: move to the nearest event of the horizon's type within ±search_ms")
    search_ms: float = Field(8.0, gt=0, le=100)
    trace_to: int | None = Field(None, ge=0, description="erase: last trace of the range (inclusive)")
    only_auto: bool = Field(False, description="erase: keep seeds and manual picks")


class EditIn(BaseModel):
    base_version: int
    ops: list[EditOp] = Field(..., min_length=1, max_length=2000)


class HorizonConflict(Exception):
    pass


def horizon_out(h: SeismicHorizon) -> dict:
    p = h.picks or {}
    n = len(p.get("trace", []))
    kinds = p.get("kind", [])
    return {"id": str(h.id), "dataset_id": str(h.dataset_id), "name": h.name, "colour": h.colour, "event": h.event, "notes": h.notes,
            "version": h.version, "picks": p, "settings": h.settings or {}, "n_picks": n,
            "n_seeds": sum(k == "seed" for k in kinds), "n_manual": sum(k == "manual" for k in kinds),
            "data_status": "interpreted", "created_by": h.created_by,
            "created_at": h.created_at.isoformat() if h.created_at else None, "updated_at": h.updated_at.isoformat() if h.updated_at else None}


def list_horizons(db: Session, ds: Dataset) -> list[SeismicHorizon]:
    return list(db.scalars(select(SeismicHorizon).where(SeismicHorizon.dataset_id == ds.id).order_by(SeismicHorizon.name)))


def _dt(ds: Dataset) -> float:
    return ds.metadata_["seismic"]["dt_ms"] / 1000.0


def create(db: Session, ds: Dataset, body: HorizonIn, user: str | None) -> SeismicHorizon:
    if len(list_horizons(db, ds)) >= MAX_HORIZONS:
        raise ValueError(f"At most {MAX_HORIZONS} horizons per line")
    if db.scalar(select(SeismicHorizon).where(SeismicHorizon.dataset_id == ds.id, SeismicHorizon.name == body.name)):
        raise ValueError(f"A horizon named '{body.name}' already exists on this line")
    h = SeismicHorizon(id=uuid.uuid4(), project_id=ds.project_id, dataset_id=ds.id, name=body.name, colour=body.colour, event=body.event,
                       notes=body.notes, picks={"trace": [], "t_ms": [], "kind": [], "corr": []}, settings={}, version=1, created_by=user)
    db.add(h)
    db.commit()
    db.refresh(h)
    return h


def _check(h: SeismicHorizon, base: int) -> None:
    if base != h.version:
        raise HorizonConflict(f"The horizon was changed elsewhere (version {h.version}); reload before editing")


def _to_picks(h: SeismicHorizon) -> dict[int, hz.Pick]:
    p = h.picks or {}
    return {int(tr): hz.Pick(t / 1000.0, k, c) for tr, t, k, c in zip(p.get("trace", []), p.get("t_ms", []), p.get("kind", []), p.get("corr", []))}


def _store(h: SeismicHorizon, picks: dict[int, hz.Pick]) -> None:
    tr = sorted(picks)
    h.picks = {"trace": tr, "t_ms": [round(picks[i].t * 1000.0, 3) for i in tr], "kind": [picks[i].kind for i in tr],
               "corr": [picks[i].corr for i in tr]}
    h.version += 1
    h.updated_at = utcnow()


def patch(db: Session, h: SeismicHorizon, body: HorizonPatch) -> SeismicHorizon:
    _check(h, body.base_version)
    if body.name and body.name != h.name:
        if db.scalar(select(SeismicHorizon).where(SeismicHorizon.dataset_id == h.dataset_id, SeismicHorizon.name == body.name)):
            raise ValueError(f"A horizon named '{body.name}' already exists on this line")
        h.name = body.name
    if body.colour:
        h.colour = body.colour
    if body.notes is not None:
        h.notes = body.notes
    h.version += 1
    h.updated_at = utcnow()
    db.commit()
    db.refresh(h)
    return h


def _data(ds: Dataset, low: float | None, high: float | None) -> np.ndarray:
    a = read_traces(_path(ds)).astype(float)
    if low or high:
        a = sm.bandpass(a, _dt(ds), low, high)
    return a


def track(db: Session, ds: Dataset, h: SeismicHorizon, body: TrackIn) -> tuple[SeismicHorizon, list[str]]:
    _check(h, body.base_version)
    dt = _dt(ds)
    try:
        data = _data(ds, body.low, body.high)
    except sm.SeismicError as exc:
        raise ValueError(str(exc)) from exc
    ntr = data.shape[0]
    locked = {k: v for k, v in _to_picks(h).items() if v.kind in ("seed", "manual")} if body.retrack else _to_picks(h)
    for s in body.seeds:
        if s.trace >= ntr:
            raise ValueError(f"Seed trace {s.trace} outside 0–{ntr - 1}")
    seeds = {s.trace: s.t_ms / 1000.0 for s in body.seeds}
    if not seeds and not any(p.kind in ("seed", "manual") for p in locked.values()):
        raise ValueError("Add at least one seed")
    for tr in seeds:
        locked.pop(tr, None)  # a new seed replaces what was on that trace
    try:
        picks, notes = hz.track(data, dt, seeds, event=h.event, search=body.search_ms / 1000.0, corr_half=body.corr_half_ms / 1000.0,
                                min_corr=body.min_corr, max_amp_ratio=body.max_amp_ratio, locked=locked)
    except hz.HorizonError as exc:
        raise ValueError(str(exc)) from exc
    _store(h, picks)
    h.settings = body.model_dump(exclude={"base_version", "seeds", "retrack"}) | {"software_version": __version__, "tracked_at": utcnow().isoformat()}
    db.commit()
    db.refresh(h)
    return h, notes


def edit(db: Session, ds: Dataset, h: SeismicHorizon, body: EditIn) -> tuple[SeismicHorizon, list[str]]:
    _check(h, body.base_version)
    picks = _to_picks(h)
    ntr = ds.metadata_["seismic"]["n_traces"]
    ns = ds.metadata_["seismic"]["n_samples"]
    dt = _dt(ds)
    notes: list[str] = []
    data = None
    for o in body.ops:
        if o.op == "manual":
            if o.trace is None or o.t_ms is None:
                raise ValueError("A manual pick needs a trace and a time")
            if o.trace >= ntr or o.t_ms / 1000.0 > (ns - 1) * dt:
                raise ValueError(f"Manual pick outside the section (trace {o.trace}, {o.t_ms} ms)")
            t = o.t_ms / 1000.0
            if o.snap:
                if data is None:
                    data = read_traces(_path(ds)).astype(float)
                t2 = hz.snap(data[o.trace], dt, t, h.event, o.search_ms / 1000.0)
                if t2 is None:
                    notes.append(f"Trace {o.trace}: no {h.event} within ±{o.search_ms:g} ms of {o.t_ms:.1f} ms; picked where clicked.")
                else:
                    t = t2
            picks[o.trace] = hz.Pick(t, "manual")
        elif o.op == "erase":
            if o.trace is None:
                raise ValueError("Erase needs a first trace")
            a, b = sorted((o.trace, o.trace_to if o.trace_to is not None else o.trace))
            for tr in [k for k in picks if a <= k <= b]:
                if not o.only_auto or picks[tr].kind == "auto":
                    del picks[tr]
        else:  # clear_auto
            picks = {k: v for k, v in picks.items() if v.kind != "auto"}
    _store(h, picks)
    db.commit()
    db.refresh(h)
    return h, notes


def as_table(ds: Dataset, h: SeismicHorizon) -> pd.DataFrame:
    """Picks with trace positions (x, y, distance, CDP) from the line geometry."""
    from .importers import _dataset_dir

    t = pd.read_csv(_dataset_dir(ds.id) / "traces.csv")
    p = h.picks or {}
    tr = np.asarray(p.get("trace", []), int)
    df = pd.DataFrame({"TRACE": tr, "CDP": t.cdp.to_numpy()[tr] if len(tr) else [], "X": t.x.to_numpy()[tr] if len(tr) else [],
                       "Y": t.y.to_numpy()[tr] if len(tr) else [], "DIST_M": t.distance_m.to_numpy()[tr] if len(tr) else [],
                       "TWT_MS": p.get("t_ms", []), "PICK": p.get("kind", []), "CORR": p.get("corr", [])})
    return df
