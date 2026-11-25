"""Processing operation contract.

Every operation is a reusable component that declares its inputs, parameters
(a Pydantic model -> JSON schema for the UI), validation rules, scientific
references and version.  Execution happens in the job runner and is recorded
in ``processing_runs`` together with parameters and library versions.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..models import Dataset, Project


class OperationValidationError(ValueError):
    pass


@dataclass
class InputSpec:
    name: str
    kind: str  # "raster" | "vector"
    description: str
    geometry_types: list[str] | None = None
    optional: bool = False


@dataclass
class ExecContext:
    db: Session
    project: Project
    run_id: uuid.UUID
    inputs: dict[str, Dataset]
    work_dir: Path
    progress: Callable[[float, str], None]
    warnings: list[str] = field(default_factory=list)


class Operation:
    id: ClassVar[str]
    title: ClassVar[str]
    category: ClassVar[str]
    description: ClassVar[str]
    version: ClassVar[str] = "1.0"
    inputs: ClassVar[list[InputSpec]]
    Params: ClassVar[type[BaseModel]]
    output_kind: ClassVar[str]
    references: ClassVar[list[str]] = []
    limitations: ClassVar[list[str]] = []

    def validate(self, inputs: dict[str, Dataset], params: BaseModel) -> list[str]:
        """Raise OperationValidationError for invalid configurations; return warnings."""
        return []

    def execute(self, ctx: ExecContext, params: BaseModel) -> list[Dataset]:
        raise NotImplementedError

    @classmethod
    def describe(cls) -> dict:
        return {
            "id": cls.id,
            "title": cls.title,
            "category": cls.category,
            "description": cls.description,
            "version": cls.version,
            "inputs": [i.__dict__ for i in cls.inputs],
            "parameters_schema": cls.Params.model_json_schema(),
            "output_kind": cls.output_kind,
            "references": cls.references,
            "limitations": cls.limitations,
        }
