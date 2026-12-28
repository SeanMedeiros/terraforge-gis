"""docs/processing-operations.md is generated from the processing registry; it must match the code."""

import importlib.util
from pathlib import Path

from terraforge.processing.registry import list_operations

ROOT = Path(__file__).resolve().parents[2]


def _tool():
    spec = importlib.util.spec_from_file_location("docs_tool", ROOT / "scripts" / "docs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_operations_reference_is_current():
    expected = _tool().operations_markdown(list_operations())
    current = (ROOT / "docs" / "processing-operations.md").read_text(encoding="utf-8")
    assert current == expected, "docs/processing-operations.md is out of date: run python scripts/docs.py operations"


def test_every_parameter_is_described():
    missing = []
    for o in list_operations():
        schema = o["parameters_schema"]
        for scope, props in [(o["id"], schema.get("properties", {}))] + [(f"{o['id']}:{n}", d.get("properties", {})) for n, d in schema.get("$defs", {}).items()]:
            missing += [f"{scope}.{k}" for k, v in props.items() if k != "output_name" and not v.get("description")]
    assert not missing, missing
