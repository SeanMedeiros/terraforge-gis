"""Geological object attribute schemas and validation.

A schema describes a geological object type: geometry, fields (type, unit,
range, domain, required) and *roles* (semantic meaning used by structural tools
and geological symbology, e.g. ``dip_direction``).  Built-in schemas are defined
here; projects can store customised copies (table ``geo_schemas``).

A dataset is *bound* to a schema through ``dataset.metadata.geology``:
``{schema_id, schema (snapshot), field_map {schema_field: dataset_field}}``.
The snapshot keeps the dataset self-describing even if the schema changes.
"""

from __future__ import annotations

import copy
import re
from datetime import date
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

FIELD_TYPES = ("string", "integer", "real", "boolean", "date")
GEOMETRIES = ("Point", "LineString", "Polygon")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

PLANAR_TYPES = ["bedding", "foliation", "cleavage", "joint", "fault_plane", "vein", "shear_plane", "axial_plane", "dyke", "contact_plane"]
LINEAR_TYPES = ["lineation", "fold_axis", "slickenline", "intersection_lineation", "mineral_lineation", "stretching_lineation"]
CERTAINTY = ["observed", "inferred", "approximate", "concealed", "unknown"]
AZ_REF = ["true_north", "magnetic_north", "grid_north"]

PATTERNS = ["none", "dots", "sand", "bricks", "dashes", "crosses", "vees", "waves", "diagonal", "circles", "grid"]


class FieldDef(BaseModel):
    name: str = Field(..., pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
    type: str
    label: str | None = None
    description: str | None = None
    required: bool = False
    unit: str | None = None
    min: float | None = None
    max: float | None = None
    domain: list[str] | None = None
    pattern: str | None = None  # regex for strings
    role: str | None = None

    @field_validator("type")
    @classmethod
    def _t(cls, v: str) -> str:
        if v not in FIELD_TYPES:
            raise ValueError(f"type must be one of {FIELD_TYPES}")
        return v

    @model_validator(mode="after")
    def _range(self):
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"{self.name}: min > max")
        if self.domain is not None and self.type not in ("string",):
            raise ValueError(f"{self.name}: domains are supported for string fields")
        return self


class Rule(BaseModel):
    """Conditional requirement: when ``field`` value is in ``in_``, ``require`` fields must be non-null."""

    field: str
    in_: list[str] = Field(..., alias="in")
    require: list[str]
    message: str | None = None

    model_config = {"populate_by_name": True}


class SchemaDef(BaseModel):
    id: str
    name: str
    object_type: str
    version: int = 1
    geometry: str
    description: str = ""
    fields: list[FieldDef]
    rules: list[Rule] = []
    orientation: dict | None = None  # {"kind": "planar|linear|mixed", "convention": "dip_direction/dip"}

    @field_validator("geometry")
    @classmethod
    def _g(cls, v: str) -> str:
        if v not in GEOMETRIES:
            raise ValueError(f"geometry must be one of {GEOMETRIES}")
        return v

    @model_validator(mode="after")
    def _unique(self):
        names = [f.name.lower() for f in self.fields]
        if len(names) != len(set(names)):
            raise ValueError("duplicate field names")
        known = set(f.name for f in self.fields)
        for r in self.rules:
            for n in [r.field, *r.require]:
                if n not in known:
                    raise ValueError(f"rule references unknown field {n}")
        return self

    def field(self, name: str) -> FieldDef | None:
        return next((f for f in self.fields if f.name == name), None)

    def by_role(self, role: str) -> FieldDef | None:
        return next((f for f in self.fields if f.role == role), None)


def F(name, type_, **kw) -> dict:
    return {"name": name, "type": type_, **kw}


AZ = {"min": 0, "max": 360, "unit": "degree"}
INC = {"min": 0, "max": 90, "unit": "degree"}
ORIGIN = F("data_origin", "string", description="Provenance of the record (e.g. field, compilation, SYNTHETIC)")

_BUILTIN: list[dict] = [
    {
        "id": "builtin:geological_unit", "name": "Geological unit", "object_type": "geological_unit", "geometry": "Polygon",
        "description": "Map unit polygon (lithostratigraphic or lithodemic unit).",
        "fields": [
            F("unit_code", "string", required=True, role="unit_code", label="Unit code"),
            F("unit_name", "string", label="Unit name"),
            F("lithology", "string", role="lithology", label="Main lithology"),
            F("lithology_secondary", "string"),
            F("stratigraphic_unit", "string", description="Group / formation / member"),
            F("age", "string", description="Chronostratigraphic age (e.g. Paleoproterozoic)"),
            F("age_min_ma", "real", min=0, unit="Ma"),
            F("age_max_ma", "real", min=0, unit="Ma"),
            F("color", "string", pattern=HEX.pattern, role="color", description="Display colour #RRGGBB"),
            F("pattern", "string", domain=PATTERNS, role="pattern", description="Lithological pattern fill"),
            F("description", "string"),
            ORIGIN,
        ],
    },
    {
        "id": "builtin:geological_contact", "name": "Geological contact", "object_type": "geological_contact", "geometry": "LineString",
        "fields": [
            F("contact_type", "string", domain=["depositional", "intrusive", "unconformity", "gradational", "tectonic", "unknown"]),
            F("certainty", "string", domain=CERTAINTY, role="certainty"),
            F("unit_left", "string", description="Unit on the left of the digitising direction"),
            F("unit_right", "string", description="Unit on the right of the digitising direction"),
            F("dip_direction", "real", role="dip_direction", **AZ),
            F("dip", "real", role="dip", **INC),
            F("notes", "string"),
            ORIGIN,
        ],
    },
    {
        "id": "builtin:fault", "name": "Fault", "object_type": "fault", "geometry": "LineString",
        "description": "Fault trace. Decorations (ticks/teeth) are drawn on the hanging-wall side, which is "
                       "the RIGHT side of the digitising direction unless hanging_wall_side says otherwise.",
        "fields": [
            F("fault_id", "string"),
            F("fault_type", "string", role="fault_type", domain=["normal", "reverse", "thrust", "strike_slip_dextral", "strike_slip_sinistral", "oblique", "unknown"]),
            F("certainty", "string", domain=CERTAINTY, role="certainty"),
            F("hanging_wall_side", "string", domain=["right", "left", "unknown"], role="hanging_wall_side"),
            F("dip_direction", "real", role="dip_direction", **AZ),
            F("dip", "real", role="dip", **INC),
            F("displacement_m", "real", min=0, unit="m"),
            F("notes", "string"),
            ORIGIN,
        ],
    },
    {
        "id": "builtin:fold_axis", "name": "Fold axial trace", "object_type": "fold_axis", "geometry": "LineString",
        "fields": [
            F("fold_type", "string", domain=["anticline", "syncline", "antiform", "synform", "monocline", "unknown"], role="fold_type"),
            F("generation", "string", description="Deformation phase (e.g. D2)"),
            F("trend", "real", role="trend", **AZ),
            F("plunge", "real", role="plunge", **INC),
            F("certainty", "string", domain=CERTAINTY, role="certainty"),
            F("notes", "string"),
            ORIGIN,
        ],
    },
    {
        "id": "builtin:shear_zone", "name": "Shear zone", "object_type": "shear_zone", "geometry": "LineString",
        "fields": [
            F("kinematics", "string", domain=["dextral", "sinistral", "normal", "reverse", "oblique", "unknown"]),
            F("width_m", "real", min=0, unit="m"),
            F("certainty", "string", domain=CERTAINTY, role="certainty"),
            F("notes", "string"),
            ORIGIN,
        ],
    },
    {
        "id": "builtin:structural_measurement", "name": "Structural measurement", "object_type": "structural_measurement", "geometry": "Point",
        "description": "Planar measurements use dip direction/dip; linear measurements use trend/plunge. Strike is never "
                       "stored without its convention (use the orientation converter for strike notations).",
        "orientation": {"kind": "mixed", "planar": "dip_direction/dip", "linear": "trend/plunge"},
        "fields": [
            F("station", "string", role="station"),
            F("structure_type", "string", required=True, role="structure_type", domain=PLANAR_TYPES + LINEAR_TYPES),
            F("dip_direction", "real", role="dip_direction", **AZ),
            F("dip", "real", role="dip", **INC),
            F("trend", "real", role="trend", **AZ),
            F("plunge", "real", role="plunge", **INC),
            F("azimuth_reference", "string", domain=AZ_REF, role="azimuth_reference"),
            F("magnetic_declination", "real", min=-180, max=180, unit="degree", role="declination",
              description="Declination applied (or to be applied) when azimuth_reference is magnetic_north; east positive"),
            F("facing", "string", domain=["upright", "overturned", "unknown"], role="facing",
              description="Younging of bedding: overturned beds are drawn with the overturned-bedding symbol"),
            F("quality", "string", domain=["good", "fair", "poor"]),
            F("date", "date"),
            F("observer", "string"),
            F("notes", "string"),
            ORIGIN,
        ],
        "rules": [
            {"field": "structure_type", "in": PLANAR_TYPES, "require": ["dip_direction", "dip"],
             "message": "Planar measurement requires dip_direction and dip"},
            {"field": "structure_type", "in": LINEAR_TYPES, "require": ["trend", "plunge"],
             "message": "Linear measurement requires trend and plunge"},
            {"field": "azimuth_reference", "in": ["magnetic_north"], "require": ["magnetic_declination"],
             "message": "Magnetic azimuths require the magnetic declination"},
        ],
    },
    {
        "id": "builtin:outcrop", "name": "Outcrop / observation station", "object_type": "outcrop", "geometry": "Point",
        "fields": [
            F("station", "string", required=True, role="station"), F("date", "date"), F("observer", "string"),
            F("lithology", "string", role="lithology"), F("description", "string"), F("photo_ref", "string"), ORIGIN,
        ],
    },
    {
        "id": "builtin:sample", "name": "Geological sample", "object_type": "sample", "geometry": "Point",
        "fields": [
            F("sample_id", "string", required=True), F("sample_type", "string", domain=["rock", "soil", "stream_sediment", "drill_core", "chip", "channel", "other"]),
            F("lithology", "string", role="lithology"), F("collected_by", "string"), F("date", "date"),
            F("analysis_requested", "string"), F("notes", "string"), ORIGIN,
        ],
    },
    {
        "id": "builtin:mineral_occurrence", "name": "Mineral occurrence", "object_type": "mineral_occurrence", "geometry": "Point",
        "fields": [
            F("name", "string"), F("commodity", "string", required=True, description="e.g. Au, Cu-Mo"),
            F("status", "string", domain=["showing", "prospect", "deposit", "mine", "abandoned_mine", "unknown"]),
            F("host_rock", "string"), F("mineralization_style", "string"), F("notes", "string"), ORIGIN,
        ],
    },
    {
        "id": "builtin:alteration_zone", "name": "Alteration zone", "object_type": "alteration_zone", "geometry": "Polygon",
        "fields": [
            F("alteration_type", "string", required=True, domain=["potassic", "phyllic", "argillic", "advanced_argillic", "propylitic", "silicification", "carbonatization", "chloritization", "sericitization", "other"]),
            F("intensity", "string", domain=["weak", "moderate", "strong"]), F("notes", "string"), ORIGIN,
        ],
    },
]

BUILTIN: dict[str, SchemaDef] = {d["id"]: SchemaDef.model_validate(d) for d in _BUILTIN}


def builtin_list() -> list[dict]:
    return [s.model_dump(by_alias=True) for s in BUILTIN.values()]


def schema_from_dict(d: dict) -> SchemaDef:
    return SchemaDef.model_validate(d)


# ---------------------------------------------------------------- validation


def _is_null(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


def check_value(f: FieldDef, v: Any) -> str | None:
    """Return an error message if ``v`` violates the field definition, else None. Nulls are accepted here."""
    if _is_null(v):
        return None
    if f.type in ("integer", "real"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return f"{f.name}: expected a number, got {v!r}"
        if f.type == "integer" and isinstance(v, float) and not v.is_integer():
            return f"{f.name}: expected an integer, got {v!r}"
        if f.min is not None and v < f.min:
            return f"{f.name}: {v} is below the minimum {f.min}{' ' + f.unit if f.unit else ''}"
        if f.max is not None and v > f.max:
            return f"{f.name}: {v} is above the maximum {f.max}{' ' + f.unit if f.unit else ''}"
    elif f.type == "boolean":
        if not isinstance(v, bool):
            return f"{f.name}: expected true/false, got {v!r}"
    elif f.type == "date":
        try:
            date.fromisoformat(str(v))
        except ValueError:
            return f"{f.name}: invalid ISO date {v!r}"
    else:
        s = str(v)
        if f.domain is not None and s not in f.domain:
            return f"{f.name}: {s!r} is not one of the allowed values ({', '.join(f.domain)})"
        if f.pattern and not re.match(f.pattern, s):
            return f"{f.name}: {s!r} does not match the required format"
    return None


def validate_record(schema: SchemaDef, field_map: dict[str, str], props: dict, check_required: bool = True) -> list[dict]:
    """Validate one record. ``field_map`` maps schema field -> dataset property name."""
    errs: list[dict] = []
    for f in schema.fields:
        col = field_map.get(f.name)
        if col is None:
            continue
        v = props.get(col)
        if check_required and f.required and _is_null(v):
            errs.append({"rule": "required", "field": f.name, "message": f"{f.name} is required"})
            continue
        m = check_value(f, v)
        if m:
            errs.append({"rule": "domain" if f.domain else "range" if (f.min is not None or f.max is not None) else "type",
                         "field": f.name, "message": m})
    if check_required:
        for r in schema.rules:
            col = field_map.get(r.field)
            if col is None:
                continue
            v = props.get(col)
            if not _is_null(v) and str(v) in r.in_:
                missing = [n for n in r.require if field_map.get(n) is None or _is_null(props.get(field_map[n]))]
                if missing:
                    errs.append({"rule": "conditional", "field": ",".join(missing),
                                 "message": (r.message or f"required when {r.field} is {v}") + f" (missing: {', '.join(missing)})"})
    return errs


def compatible(schema_type: str, dataset_type: str) -> bool:
    if schema_type == dataset_type:
        return True
    if schema_type == "real" and dataset_type == "integer":
        return True
    return schema_type == "string" and dataset_type in ("string", "integer", "real", "boolean", "date", "datetime")


def auto_field_map(schema: SchemaDef, dataset_fields: list[dict]) -> dict[str, str]:
    """Map schema fields to dataset fields with identical (case-insensitive) names."""
    by_lower = {f["name"].lower(): f["name"] for f in dataset_fields}
    return {f.name: by_lower[f.name.lower()] for f in schema.fields if f.name.lower() in by_lower}


def snapshot(schema: SchemaDef) -> dict:
    return copy.deepcopy(schema.model_dump(by_alias=True))
