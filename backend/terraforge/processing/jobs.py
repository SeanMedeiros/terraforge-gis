"""Asynchronous job runner.

Jobs run in a bounded thread pool inside the API process.  Status, progress,
warnings and errors are persisted in ``processing_runs`` so the UI can poll
them and so the record survives restarts.  On start-up, runs left in
``queued``/``running`` state by a previous process are marked
``interrupted`` (never silently re-run).

This is adequate for single-node / workstation deployments.  A distributed
queue (e.g. Celery/RQ) can replace ``JobRunner`` behind the same interface.
"""

from __future__ import annotations

import logging
import shutil
import tempfile
import threading
import traceback
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import update
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import session_factory
from ..models import Dataset, ProcessingRun, Project, utcnow
from ..principal import current_actor
from ..services.provenance import library_versions, software_version
from .base import ExecContext, OperationValidationError
from .registry import get_operation

log = logging.getLogger("terraforge.jobs")


class JobRunner:
    def __init__(self, workers: int | None = None):
        self._pool = ThreadPoolExecutor(max_workers=workers or get_settings().job_workers, thread_name_prefix="tf-job")
        self._futures: dict[uuid.UUID, Future] = {}
        self._lock = threading.Lock()

    def mark_interrupted(self) -> int:
        with session_factory()() as db:
            res = db.execute(
                update(ProcessingRun)
                .where(ProcessingRun.status.in_(["queued", "running"]))
                .values(status="interrupted", error="Server restarted before completion", finished_at=utcnow())
            )
            db.commit()
            return res.rowcount or 0

    def prepare(
        self, db: Session, project: Project, op_id: str, inputs: dict[str, str], params: dict
    ) -> tuple[ProcessingRun, list[str]]:
        """Validate a request and create a queued run.  Raises on invalid configuration."""
        op = get_operation(op_id)
        try:
            p = op.Params.model_validate(params)
        except ValidationError as exc:
            raise OperationValidationError(exc.errors(include_url=False).__repr__()) from exc
        resolved: dict[str, Dataset] = {}
        for spec in op.inputs:
            did = inputs.get(spec.name)
            if not did:
                if spec.optional:
                    continue
                raise OperationValidationError(f"Missing input '{spec.name}'")
            ds = db.get(Dataset, uuid.UUID(did))
            if ds is None or ds.project_id != project.id:
                raise OperationValidationError(f"Input dataset {did} not found in project")
            if ds.kind != spec.kind:
                raise OperationValidationError(f"Input '{spec.name}' must be a {spec.kind} dataset")
            resolved[spec.name] = ds
        warnings = op.validate(resolved, p)
        run = ProcessingRun(
            project_id=project.id,
            operation=op.id,
            operation_version=op.version,
            software_version=software_version(),
            library_versions=library_versions(),
            parameters={"inputs": inputs, **p.model_dump()},
            input_dataset_ids=[str(d.id) for d in resolved.values()],
            output_dataset_ids=[],
            status="queued",
            warnings=warnings,
            submitted_by=current_actor(),
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run, warnings

    def submit(self, run_id: uuid.UUID) -> None:
        fut = self._pool.submit(self._execute, run_id)
        with self._lock:
            self._futures[run_id] = fut

    def run_sync(self, run_id: uuid.UUID) -> None:
        self._execute(run_id)

    def _execute(self, run_id: uuid.UUID) -> None:
        work = Path(tempfile.mkdtemp(prefix="tf-job-"))
        db = session_factory()()
        try:
            run = db.get(ProcessingRun, run_id)
            if run is None:
                return
            run.status = "running"
            run.started_at = utcnow()
            db.commit()
            op = get_operation(run.operation)
            params = op.Params.model_validate({k: v for k, v in run.parameters.items() if k != "inputs"})
            project = db.get(Project, run.project_id)
            inputs = {k: db.get(Dataset, uuid.UUID(v)) for k, v in run.parameters["inputs"].items()}

            def progress(frac: float, msg: str) -> None:
                with session_factory()() as s2:
                    s2.execute(
                        update(ProcessingRun).where(ProcessingRun.id == run_id).values(progress=float(frac), message=msg)
                    )
                    s2.commit()

            ctx = ExecContext(db=db, project=project, run_id=run_id, inputs=inputs, work_dir=work, progress=progress)
            outputs = op.execute(ctx, params)
            run = db.get(ProcessingRun, run_id)
            db.refresh(run)
            run.output_dataset_ids = [str(o.id) for o in outputs]
            run.warnings = list(run.warnings or []) + ctx.warnings
            run.status = "succeeded"
            run.progress = 1.0
            run.message = f"Created {len(outputs)} dataset(s)"
            run.finished_at = utcnow()
            db.commit()
        except Exception as exc:  # record every failure
            db.rollback()
            log.exception("Job %s failed", run_id)
            with session_factory()() as s2:
                # Remove partially registered outputs of the failed run
                for orphan in s2.query(Dataset).filter(Dataset.produced_by_run_id == run_id).all():
                    s2.delete(orphan)
                s2.execute(
                    update(ProcessingRun)
                    .where(ProcessingRun.id == run_id)
                    .values(status="failed", error=f"{exc}\n\n{traceback.format_exc(limit=5)}", finished_at=utcnow())
                )
                s2.commit()
        finally:
            db.close()
            shutil.rmtree(work, ignore_errors=True)
            with self._lock:
                self._futures.pop(run_id, None)

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


_runner: JobRunner | None = None


def get_runner() -> JobRunner:
    global _runner
    if _runner is None:
        _runner = JobRunner()
    return _runner


def shutdown_runner() -> None:
    global _runner
    if _runner is not None:
        _runner.shutdown()
        _runner = None
