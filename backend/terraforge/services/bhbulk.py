"""Bulk edits of drillhole data, and reverting a hole to an earlier revision.

Both build on :mod:`terraforge.services.bhedit` and keep its rules: values in the dataset's canonical units, original
files untouched, every changed hole gets a new revision in ``bh_edits`` with the complete before/after of what changed,
and the hole is desurveyed again with its map features replaced.

Bulk edit
---------
One rule over one target — the intervals of one (non-derived) table, or the collars — in all holes or a chosen list:
an optional condition on a field (``where``) and one action:

* ``set`` a field to a value; ``replace`` one value by another (exact match, e.g. a mistyped lithology code);
* ``scale`` (× factor) or ``offset`` (+ value) a numeric field — values that are not numbers are left alone and
  counted; ``scale`` can also change the unit recorded for an interval field (e.g. ppb → ppm with factor 0.001);
* ``clear`` a property; ``delete`` the matching intervals.

A preview lists, per hole, the rows that would change and the hole's current revision. Applying needs those
revisions back: if any hole was edited meanwhile, nothing is applied (optimistic concurrency). All holes are changed
in one transaction and recorded as one processing run (``borehole.bulk_edit``), with one ``bh_edits`` entry per hole.

Revert
------
The state of a hole at revision r is rebuilt from the current state by undoing, newest first, every later edit with
its recorded "before" (an update restores the parts it changed — collar, surveys, the interval tables it touched; a
deletion restores the whole hole; a creation removes it). The result is then saved as a *new* edit (an update, a
re-creation or a deletion) whose reason states the revision reverted to: the history is never rewritten. Derived
tables (composites, …) are not restored — they are marked stale, as after any edit; log curves deleted with a hole
cannot be restored (their count is reported).
"""

from __future__ import annotations

import math
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator
from pyproj import CRS
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import BoreholeCollar, BoreholeEdit, BoreholeInterval, Dataset, Project, utcnow
from ..principal import current_actor
from . import bhedit as E
from .boreholes import _counts
from .provenance import record_completed_run

COLLAR_NUMERIC = ("x", "y", "z", "total_depth", "azimuth", "dip")
MAX_HOLES = 5000


class Where(BaseModel):
    field: str = Field(..., min_length=1, max_length=128)
    op: Literal["eq", "ne", "lt", "le", "gt", "ge", "in", "empty", "not_empty"]
    value: Any = None


class Action(BaseModel):
    kind: Literal["set", "replace", "scale", "offset", "clear", "delete"]
    field: str | None = Field(None, max_length=128)
    value: Any = None
    old: Any = None
    factor: float | None = None
    unit: str | None = Field(None, max_length=32, description="scale: the field's new unit (interval tables)")

    @model_validator(mode="after")
    def _check(self):
        if self.kind != "delete" and not self.field:
            raise ValueError("this action needs a field")
        if self.kind == "scale" and (self.factor is None or not math.isfinite(self.factor) or self.factor == 0):
            raise ValueError("scale needs a non-zero finite factor")
        if self.kind == "offset" and not isinstance(self.value, (int, float)):
            raise ValueError("offset needs a numeric value")
        if self.kind == "replace" and self.old is None:
            raise ValueError("replace needs the old value")
        return self


class BulkIn(BaseModel):
    target: Literal["intervals", "collars"]
    table: str | None = None
    holes: list[str] | None = Field(None, max_length=MAX_HOLES, description="Holes to change (default: all)")
    where: Where | None = None
    action: Action
    reason: str = Field("", max_length=2000)
    base_revisions: dict[str, int] | None = Field(None, description="Apply: the revisions returned by the preview")

    @model_validator(mode="after")
    def _check(self):
        if self.target == "intervals" and not self.table:
            raise ValueError("intervals need a table")
        if self.target == "collars" and self.action.kind == "delete":
            raise ValueError("deleting collars is done hole by hole (Delete hole…)")
        if self.target == "collars" and self.action.unit:
            raise ValueError("collar fields have fixed units (metres, degrees)")
        return self


def _num(v) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(float(v)) else None
    return None


def _match(w: Where | None, v) -> bool:
    if w is None:
        return True
    if w.op == "empty":
        return v is None or v == "" or (isinstance(v, float) and math.isnan(v))
    if w.op == "not_empty":
        return not _match(Where(field=w.field, op="empty"), v)
    if w.op == "eq":
        return v == w.value or (_num(v) is not None and _num(w.value) is not None and _num(v) == _num(w.value))
    if w.op == "ne":
        return not _match(Where(field=w.field, op="eq", value=w.value), v)
    if w.op == "in":
        vals = w.value if isinstance(w.value, list) else [w.value]
        return any(_match(Where(field=w.field, op="eq", value=x), v) for x in vals)
    a, b = _num(v), _num(w.value)
    if a is None or b is None:
        return False
    return {"lt": a < b, "le": a <= b, "gt": a > b, "ge": a >= b}[w.op]


def _get(rec: dict, field: str, collar: bool):
    if collar and field in COLLAR_NUMERIC:
        return rec[field]
    if not collar and field in ("from", "to"):
        return rec[field]
    return (rec.get("properties") or {}).get(field)


def _transform(rec: dict, a: Action, collar: bool) -> tuple[dict | None, str]:
    """New record (None = delete) and a status: 'changed', 'same' or 'skipped' (non-numeric value for scale/offset)."""
    if a.kind == "delete":
        return None, "changed"
    f = a.field
    old = _get(rec, f, collar)
    if a.kind == "set":
        new = a.value
    elif a.kind == "replace":
        if not _match(Where(field=f, op="eq", value=a.old), old):
            return rec, "same"
        new = a.value
    elif a.kind in ("scale", "offset"):
        x = _num(old)
        if x is None:
            return rec, "skipped" if old is not None else "same"
        new = x * a.factor if a.kind == "scale" else x + float(a.value)
        new = float(f"{new:.12g}")
    else:  # clear
        if collar and f in COLLAR_NUMERIC:
            raise E.EditError(f"The collar's {f} cannot be cleared")
        if f not in (rec.get("properties") or {}):
            return rec, "same"
        props = {k: v for k, v in rec["properties"].items() if k != f}
        return {**rec, "properties": props}, "changed"
    if old == new and type(old) is type(new):
        return rec, "same"
    if (collar and f in COLLAR_NUMERIC) or (not collar and f in ("from", "to")):
        if _num(new) is None and not (collar and f in ("azimuth", "dip") and new is None):
            raise E.EditError(f"{f} must be a number")
        return {**rec, f: new}, "changed"
    return {**rec, "properties": {**(rec.get("properties") or {}), f: new}}, "changed"


def _holes(db: Session, ds: Dataset, names: list[str] | None) -> list[BoreholeCollar]:
    q = select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id)
    if names is not None:
        q = q.where(BoreholeCollar.hole_id.in_(names))
    cs = db.scalars(q.order_by(BoreholeCollar.hole_id)).all()
    if names is not None:
        missing = sorted(set(names) - {c.hole_id for c in cs})
        if missing:
            raise E.EditError(f"Unknown holes: {', '.join(missing[:10])}{' …' if len(missing) > 10 else ''}")
    return cs


def _plan(db: Session, ds: Dataset, body: BulkIn) -> tuple[list[dict], dict]:
    """Per changed hole: {hole, collar, revision, rows_before, rows_after, changed, examples}; totals."""
    tables_meta, _crs = E._require(ds)
    collar = body.target == "collars"
    if not collar:
        if body.table not in tables_meta:
            raise E.EditError(f"Unknown interval table {body.table!r}")
        if tables_meta[body.table].get("derived"):
            raise E.EditError(f"{body.table} is a derived table; edit its source table and run the operation again")
    plans, tot = [], {"holes_checked": 0, "holes_changed": 0, "rows_matched": 0, "rows_changed": 0, "rows_deleted": 0,
                      "rows_skipped_not_numeric": 0}
    for c in _holes(db, ds, body.holes):
        tot["holes_checked"] += 1
        if collar:
            rows = [E._snapshot(db, c, [], surveys=False)["collar"]]
        else:
            rows = E._snapshot(db, c, [body.table], surveys=False)["intervals"].get(body.table, [])
        new_rows, changed, examples = [], 0, []
        for r in rows:
            if not _match(body.where, _get(r, body.where.field, collar) if body.where else None):
                new_rows.append(r)
                continue
            tot["rows_matched"] += 1
            nr, st = _transform(r, body.action, collar)
            if st == "skipped":
                tot["rows_skipped_not_numeric"] += 1
            if nr is None:
                tot["rows_deleted"] += 1
            else:
                new_rows.append(nr)
            if st == "changed":
                changed += 1
                if len(examples) < 3:
                    examples.append({"before": r, "after": nr})
        if changed:
            tot["holes_changed"] += 1
            tot["rows_changed"] += changed
            plans.append({"hole": c.hole_id, "collar": c, "revision": E._revision(db, ds, c.hole_id), "rows_before": rows,
                          "rows_after": new_rows, "changed": changed, "examples": examples})
    return plans, tot


def preview(db: Session, ds: Dataset, body: BulkIn) -> dict:
    plans, tot = _plan(db, ds, body)
    db.rollback()
    return {**tot, "holes": [{"hole_id": p["hole"], "revision": p["revision"], "rows_changed": p["changed"],
                              "examples": p["examples"]} for p in plans[:500]],
            "base_revisions": {p["hole"]: p["revision"] for p in plans}}


def _update_meta(db: Session, ds: Dataset, results: dict[str, tuple[str, list[dict]]], changed_tables: set[str],
                 collar_changed: bool, n_edits: int) -> None:
    """Validation issues, stale derived tables and edit counters after edits of several holes (as bhedit._finish)."""
    meta = dict(ds.metadata_ or {})
    v = dict(meta.get("validation", {}))
    holes = set(results)
    all_issues = [i for i in v.get("issues", []) if i.get("hole_id") not in holes] + [i for _a, iss in results.values() for i in iss]
    v.update({"issues": all_issues[:5000], "counts": _counts(all_issues), "errors": sum(1 for i in all_issues if i["level"] == "error")})
    meta["validation"] = v
    created = sum(1 for a, _ in results.values() if a == "create")
    deleted = sum(1 for a, _ in results.values() if a == "delete")
    meta["holes"] = max(0, int(meta.get("holes", 0)) + created - deleted)
    tabs = dict(meta.get("tables", {}))
    for name, tm in tabs.items():
        d = tm.get("derived")
        if not d:
            continue
        sources = {d.get("source_table"), d.get("domain_table")} - {None}
        if (sources & changed_tables) or collar_changed or created:
            stale = [*d.get("stale_holes", [])]
            stale += [h for h in sorted(holes) if h not in stale]
            tabs[name] = {**tm, "derived": {**d, "stale_holes": stale}}
    meta["tables"] = tabs
    ed = dict(meta.get("edits", {}))
    ed.update({"count": int(ed.get("count", 0)) + n_edits, "last_at": utcnow().isoformat(), "last_by": current_actor()})
    meta["edits"] = ed
    ds.metadata_ = meta
    if ds.data_status == "raw":
        ds.data_status = "corrected"
    ds.feature_count = db.scalar(select(func.count()).select_from(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id))


def apply(db: Session, project: Project, ds: Dataset, body: BulkIn) -> dict:
    if len(body.reason.strip()) < 3:
        raise E.EditError("Give the reason for the change (kept in the history)")
    if body.base_revisions is None:
        raise E.EditError("Preview first: applying needs the revisions returned by the preview")
    tables_meta, crs = E._require(ds)
    # lock every collar of the dataset that may change, in a stable order
    db.scalars(select(BoreholeCollar.id).where(BoreholeCollar.dataset_id == ds.id).order_by(BoreholeCollar.id).with_for_update()).all()
    plans, tot = _plan(db, ds, body)
    expected = body.base_revisions
    now = {p["hole"]: p["revision"] for p in plans}
    if set(now) != set(expected) or any(expected[h] != r for h, r in now.items()):
        changed = sorted(h for h in set(now) | set(expected) if now.get(h) != expected.get(h))
        db.rollback()
        raise E.ConflictError(f"The data changed since the preview ({', '.join(changed[:10])}"
                              f"{' …' if len(changed) > 10 else ''}); preview again")
    if not plans:
        raise E.EditError("Nothing to change")
    collar = body.target == "collars"
    results: dict[str, tuple[str, list[dict]]] = {}
    updated: set[str] = set()
    edits = []
    for p in plans:
        c = p["collar"]
        if collar:
            k = p["rows_after"][0]
            try:
                ci = E.CollarIn(**k)
            except ValueError as exc:
                raise E.EditError(f"{p['hole']}: {exc}") from exc
            hb = E.HoleEditIn(reason=body.reason, base_revision=p["revision"], collar=ci)
            before, after = {"collar": p["rows_before"][0]}, None
        else:
            ivs = [E.IntervalIn(**{"from": r["from"], "to": r["to"], "properties": r["properties"]}) for r in p["rows_after"]]
            hb = E.HoleEditIn(reason=body.reason, base_revision=p["revision"], intervals={body.table: ivs})
            before, after = {"intervals": {body.table: p["rows_before"]}}, None
        E._apply(db, ds, c, hb, tables_meta)
        db.flush()
        issues, upd = E._refresh_hole(db, ds, c, crs)
        updated.update(upd)
        snap = E._snapshot(db, c, [] if collar else [body.table], surveys=False)
        after = {"collar": snap["collar"]} if collar else {"intervals": {body.table: snap["intervals"].get(body.table, [])}}
        results[p["hole"]] = ("update", issues)
        edits.append((p["hole"], p["revision"] + 1, before, after))
    if not collar and body.action.kind == "scale" and body.action.unit is not None:
        meta = dict(ds.metadata_ or {})
        tabs = dict(meta.get("tables", {}))
        t = dict(tabs[body.table])
        t["fields"] = [{**f, "unit": body.action.unit or None} if f["name"] == body.action.field else f for f in t.get("fields", [])]
        tabs[body.table] = t
        meta["tables"] = tabs
        ds.metadata_ = meta
    _update_meta(db, ds, results, {body.table} if not collar else set(), collar, len(edits))
    params = {"dataset_id": str(ds.id), "target": body.target, "table": body.table, "where": body.where.model_dump() if body.where else None,
              "action": body.action.model_dump(), "holes": body.holes, "reason": body.reason, **tot}
    issues_all = [i for _a, iss in results.values() for i in iss]
    run = record_completed_run(
        db, project_id=project.id, operation="borehole.bulk_edit", operation_version="1.0", parameters=params,
        inputs=[str(ds.id)], outputs=sorted(updated),
        warnings=[i["message"] for i in issues_all if i["level"] in ("error", "warning")][:50],
        message=f"Bulk edit of {len(edits)} holes ({tot['rows_changed']} {body.target} rows): {body.reason}")
    for hole, rev, before, after in edits:
        db.add(BoreholeEdit(dataset_id=ds.id, hole_id=hole, action="update", revision=rev, reason=f"Bulk edit: {body.reason}",
                            before=before, after=after, user_email=current_actor(), run_id=run.id))
    db.commit()
    return {**tot, "run_id": str(run.id), "holes": sorted(results), "updated_layers": sorted(updated),
            "issues": len(issues_all), "data_status": ds.data_status}


# ---------------------------------------------------------------------------------------------- revert


def _undo(state: dict | None, e: BoreholeEdit) -> dict | None:
    """State before edit ``e``, from the state after it."""
    if e.action == "create":
        return None
    if e.action == "delete":
        b = dict(e.before or {})
        b.pop("logs_deleted", None)
        return b
    if state is None:  # an update of a hole that no longer exists: cannot happen in a consistent history
        raise E.EditError(f"Inconsistent history for {e.hole_id} at revision {e.revision}")
    s = {"collar": dict(state["collar"]), "surveys": list(state.get("surveys", [])),
         "intervals": {k: list(v) for k, v in state.get("intervals", {}).items()}}
    b, a = e.before or {}, e.after or {}
    if "collar" in b:
        s["collar"] = b["collar"]
    if "surveys" in b:
        s["surveys"] = b["surveys"]
    for t in set((b.get("intervals") or {})) | set((a.get("intervals") or {})):
        s["intervals"][t] = list((b.get("intervals") or {}).get(t, []))
    return s


def state_at(db: Session, ds: Dataset, hole: str, revision: int) -> tuple[dict | None, int, int]:
    """(state of the hole at ``revision`` — None if it did not exist —, current revision, log curves lost)."""
    cur = E._revision(db, ds, hole)
    if revision < 0 or revision > cur:
        raise E.EditError(f"Hole {hole} has revisions 0–{cur}")
    c = db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id, BoreholeCollar.hole_id == hole)).first()
    state = E._snapshot(db, c) if c is not None else None
    lost = 0
    for e in db.scalars(select(BoreholeEdit).where(BoreholeEdit.dataset_id == ds.id, BoreholeEdit.hole_id == hole,
                                                   BoreholeEdit.revision > revision).order_by(BoreholeEdit.revision.desc())):
        if e.action == "delete":
            lost += int((e.before or {}).get("logs_deleted", 0))
        state = _undo(state, e)
    return state, cur, lost


def revert(db: Session, project: Project, ds: Dataset, hole: str, revision: int, reason: str, base_revision: int) -> dict:
    tables_meta, _crs = E._require(ds)
    if len(reason.strip()) < 3:
        raise E.EditError("Give the reason for the change (kept in the history)")
    E._lock_collar(db, ds, hole)
    cur = E._revision(db, ds, hole)
    if base_revision != cur:
        raise E.ConflictError(f"Hole {hole} was changed meanwhile (revision {cur}); reload and retry")
    if revision == cur:
        raise E.EditError(f"Hole {hole} is already at revision {cur}")
    target, cur, lost = state_at(db, ds, hole, revision)
    exists = db.scalar(select(BoreholeCollar.id).where(BoreholeCollar.dataset_id == ds.id, BoreholeCollar.hole_id == hole)) is not None
    why = f"Reverted to revision {revision}: {reason.strip()}"
    editable = {t for t, m in tables_meta.items() if not m.get("derived")}
    if target is None:
        if not exists:
            raise E.EditError(f"Hole {hole} does not exist at revision {revision} nor now")
        out = E.delete_hole(db, project, ds, hole, why, cur)
    else:
        coll = E.CollarIn(**target["collar"])
        surveys = [E.SurveyIn(**s) for s in target.get("surveys", [])]
        ivs = {t: [E.IntervalIn(**{"from": r["from"], "to": r["to"], "properties": r["properties"]}) for r in rows]
               for t, rows in target.get("intervals", {}).items() if t in editable}
        if not exists:
            out = E.create_hole(db, project, ds, E.HoleCreateIn(hole_id=hole, reason=why, collar=coll, surveys=surveys,
                                                                intervals=ivs))
        else:
            # only the parts that differ from the current state are written (and recorded)
            c = db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id, BoreholeCollar.hole_id == hole)).first()
            now = E._snapshot(db, c)
            ch_collar = coll if target["collar"] != now["collar"] else None
            ch_surveys = surveys if target.get("surveys", []) != now.get("surveys", []) else None
            ch_ivs = {t: ivs.get(t, []) for t in editable
                      if target.get("intervals", {}).get(t, []) != now.get("intervals", {}).get(t, [])}
            if ch_collar is None and ch_surveys is None and not ch_ivs:
                raise E.EditError(f"Hole {hole} is already in the state of revision {revision}")
            out = E.edit_hole(db, project, ds, hole, E.HoleEditIn(reason=why, base_revision=cur, collar=ch_collar,
                                                                  surveys=ch_surveys, intervals=ch_ivs or None))
    out["reverted_to"] = revision
    if lost:
        out["logs_not_restored"] = lost
    return out


__all__ = ["BulkIn", "Where", "Action", "preview", "apply", "state_at", "revert"]
