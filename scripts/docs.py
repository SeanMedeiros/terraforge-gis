#!/usr/bin/env python3
"""Documentation tooling for TerraForge GIS.

    python scripts/docs.py toc      # regenerate the tables of contents between <!-- toc --> markers
    python scripts/docs.py check    # verify links, anchors, page headers, TOCs and the documentation index
    python scripts/docs.py changelog  # regenerate CHANGELOG.md from docs/releases/ and the git tags
    python scripts/docs.py operations # regenerate docs/processing-operations.md from the processing registry

`check` exits non-zero on any problem; CI runs it on every push.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SKIP_PARTS = {"node_modules", ".git", "dist", "target", "e2e-artifacts", ".venv", "venv"}
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$", re.MULTILINE)
FENCE = re.compile(r"^```.*?^```", re.DOTALL | re.MULTILINE)
TOC_START, TOC_END = "<!-- toc -->", "<!-- /toc -->"
HEADER_START, HEADER_END = "<!-- docs-header -->", "<!-- /docs-header -->"
TOC_MIN_LINES = 120  # pages longer than this carry a table of contents


def has_marker(text: str, marker: str) -> bool:
    """True when the marker stands on a line of its own (a marker quoted in prose does not count)."""
    return re.search(rf"^{re.escape(marker)}$", text, re.MULTILINE) is not None


def markdown_files() -> list[Path]:
    return sorted(p for p in ROOT.rglob("*.md") if not SKIP_PARTS.intersection(p.relative_to(ROOT).parts))


def guide_pages() -> list[Path]:
    """Pages that follow the documentation page standard (everything in docs/ except the release notes)."""
    return [p for p in markdown_files() if p.is_relative_to(DOCS) and "releases" not in p.relative_to(DOCS).parts]


def strip_code(text: str) -> str:
    return FENCE.sub("", text)


def slug(heading: str) -> str:
    """GitHub's heading anchor: lower case, punctuation removed, spaces to hyphens."""
    h = re.sub(r"<[^>]+>", "", heading).strip().lower()
    h = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", h)
    h = re.sub(r"[^\w\- ]", "", h, flags=re.UNICODE)
    return h.replace(" ", "-")


def anchors(text: str) -> set[str]:
    seen: dict[str, int] = {}
    out = set()
    for m in HEADING.finditer(strip_code(text)):
        s = slug(m.group(2))
        n = seen.get(s, 0)
        seen[s] = n + 1
        out.add(s if n == 0 else f"{s}-{n}")
    return out


def build_toc(text: str) -> str:
    lines = []
    body = re.split(rf"^{re.escape(TOC_END)}$", text, maxsplit=1, flags=re.MULTILINE)[-1] if has_marker(text, TOC_END) else text
    for m in HEADING.finditer(strip_code(body)):
        level, title = len(m.group(1)), m.group(2)
        if level == 2:
            lines.append(f"- [{re.sub(r'`', '', title)}](#{slug(title)})")
    return "\n".join(lines)


def cmd_toc() -> int:
    changed = 0
    for p in guide_pages():
        text = p.read_text(encoding="utf-8")
        if not has_marker(text, TOC_START):
            continue
        head, rest = re.split(rf"^{re.escape(TOC_START)}$", text, maxsplit=1, flags=re.MULTILINE)
        _, tail = re.split(rf"^{re.escape(TOC_END)}$", rest, maxsplit=1, flags=re.MULTILINE)
        new = f"{head}{TOC_START}\n**Contents**\n\n{build_toc(text)}\n{TOC_END}{tail}"
        if new != text:
            p.write_text(new, encoding="utf-8")
            changed += 1
    print(f"tables of contents updated: {changed}")
    return 0


def cmd_check() -> int:
    problems: list[str] = []
    files = markdown_files()
    texts = {p: p.read_text(encoding="utf-8", errors="replace") for p in files}
    anchor_sets = {p: anchors(t) for p, t in texts.items()}
    for p, text in texts.items():
        rel = p.relative_to(ROOT)
        for m in LINK.finditer(strip_code(text)):
            url = m.group(1)
            if re.match(r"^[a-z][a-z0-9+.-]*:", url):
                continue
            path, _, frag = url.partition("#")
            target = (p.parent / path).resolve() if path else p
            if not target.exists():
                problems.append(f"{rel}: broken link {url}")
            elif frag and target.suffix == ".md" and target in anchor_sets and frag.lower() not in anchor_sets[target]:
                problems.append(f"{rel}: missing anchor {url}")
    index = texts.get(DOCS / "README.md", "")
    for p in guide_pages():
        rel = p.relative_to(ROOT)
        text = texts[p]
        if not text.startswith("# "):
            problems.append(f"{rel}: must start with a level-1 title")
        if p != DOCS / "README.md":
            if not (has_marker(text, HEADER_START) and has_marker(text, HEADER_END)):
                problems.append(f"{rel}: missing the page header ({HEADER_START} … {HEADER_END})")
            if f"]({p.relative_to(DOCS).as_posix()})" not in index:
                problems.append(f"{rel}: not listed in docs/README.md")
        if text.count("\n") > TOC_MIN_LINES and p != DOCS / "README.md" and not has_marker(text, TOC_START):
            problems.append(f"{rel}: longer than {TOC_MIN_LINES} lines without a table of contents")
        if has_marker(text, TOC_START):
            current = re.split(rf"^{re.escape(TOC_END)}$", re.split(rf"^{re.escape(TOC_START)}$", text, maxsplit=1, flags=re.MULTILINE)[1], maxsplit=1, flags=re.MULTILINE)[0]
            if build_toc(text) not in current:
                problems.append(f"{rel}: table of contents out of date (run python scripts/docs.py toc)")
    for msg in problems:
        print(msg)
    print(f"{len(files)} Markdown files checked, {len(problems)} problem(s)")
    return 1 if problems else 0


def _tag_date(tag: str) -> str:
    try:
        return subprocess.run(["git", "log", "-1", "--format=%as", tag], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""


def _version_key(p: Path) -> tuple[int, ...]:
    return tuple(int(x) for x in p.stem.lstrip("v").split("."))


GENERIC_SECTIONS = {"Limits", "Also new", "Other changes", "Smaller additions"}


def cmd_changelog() -> int:
    notes = sorted((DOCS / "releases").glob("v*.md"), key=_version_key, reverse=True)
    out = ["# Changelog", "",
           "All notable changes to TerraForge GIS, newest first. Each entry summarises a release; the linked release notes",
           "give the details, the validation and the limits. Versions follow [Semantic Versioning](https://semver.org/);",
           "while the version is 0.x, minor versions may add features and patch versions fix defects. This file is generated",
           "by `python scripts/docs.py changelog` from `docs/releases/`.", ""]
    for p in notes:
        v = p.stem
        text = p.read_text(encoding="utf-8")
        date = _tag_date(v)
        body = text.split("\n## ", 1)[0]
        intro = next((blk.strip() for blk in body.split("\n\n") if blk.strip() and not blk.lstrip().startswith((">", "#", "!", "<"))), "")
        intro = re.sub(r"\s+", " ", intro).replace('" below', '" in the release notes')
        main = text.split("\n## Downloads", 1)[0]
        sections = [h for h in re.findall(r"^### (.+)$", main, re.MULTILINE) if h.strip() not in GENERIC_SECTIONS]
        if re.search(r"^## Fix(ed|es)\b", main, re.MULTILINE) and not any(h.lower().startswith("fix") for h in sections):
            sections.append("Fixes")
        out.append(f"## [{v[1:]}](docs/releases/{p.name}){' — ' + date if date else ''}")
        out.append("")
        if intro:
            out.append(intro)
            out.append("")
        for s in sections:
            out.append(f"- {s}")
        if sections:
            out.append("")
    (ROOT / "CHANGELOG.md").write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    print(f"CHANGELOG.md: {len(notes)} releases")
    return 0


OP_PAGES = {
    "terrain": "scientific/terrain-derivatives.md", "raster": "scientific/raster-tools.md", "vector": "scientific/crs-and-measurement.md",
    "borehole": "scientific/drillholes.md", "blockmodel": "scientific/kriging.md", "geomodel": "scientific/geomodel-3d.md",
    "geophysics": "scientific/magnetics.md", "magnetics": "scientific/magnetics.md", "potential": "scientific/magnetics.md",
    "gravity": "scientific/gravity.md", "resistivity": "scientific/resistivity-ip.md", "radiometrics": "scientific/radiometrics.md",
    "seismic": "scientific/seismic.md", "em": "scientific/electromagnetics.md", "pointcloud": "scientific/pointcloud.md",
}


def _md(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _ptype(spec: dict) -> str:
    if "enum" in spec:
        return " \\| ".join(f"`{v}`" for v in spec["enum"])
    if "anyOf" in spec:
        return " or ".join(_ptype(x) for x in spec["anyOf"] if x.get("type") != "null") or "any"
    if spec.get("type") == "array":
        return f"list of {_ptype(spec.get('items', {}))}"
    if "const" in spec:
        return f"`{spec['const']}`"
    if spec.get("type") == "object" and isinstance(spec.get("additionalProperties"), dict):
        return f"mapping to {_ptype(spec['additionalProperties'])}"
    return spec.get("type", spec.get("$ref", "object").rsplit("/", 1)[-1])


def _refs(props: dict, defs: dict, seen: list | None = None) -> list[str]:
    """Names of the nested models used by the parameters, in order of first use (recursively)."""
    seen = [] if seen is None else seen
    for v in props.values():
        for x in [v, v.get("items", {}), *v.get("anyOf", []), *[a.get("items", {}) for a in v.get("anyOf", [])]]:
            ref = x.get("$ref", "") if isinstance(x, dict) else ""
            name = ref.rsplit("/", 1)[-1]
            if name and name in defs and name not in seen:
                seen.append(name)
                _refs(defs[name].get("properties", {}), defs, seen)
    return seen


def _param_table(props: dict, required: set) -> list[str]:
    rows = ["| Parameter | Type | Default | Description |", "|---|---|---|---|"]
    for k, v in props.items():
        d = "*required*" if k in required else v.get("default", "—")
        if isinstance(d, dict):
            d = "see below"
        elif d not in ("*required*", "—", "see below"):
            d = "—" if d is None else f"`{json.dumps(d, ensure_ascii=False)}`"
        rows.append(f"| `{k}` | {_ptype(v)} | {_md(d)} | {_md(v.get('description', ''))} |")
    return rows + [""]


def operations_markdown(ops: list[dict]) -> str:
    cats: dict[str, list[dict]] = {}
    for o in sorted(ops, key=lambda o: (o["category"], o["title"])):
        cats.setdefault(o["category"], []).append(o)
    out = ["# Processing operations", "", HEADER_START, "[Documentation](README.md) › Reference", "",
           f"> All {len(ops)} operations of the processing toolbox, with their inputs, parameters, outputs, references and limitations. Generated from the processing registry by `python scripts/docs.py operations`; a test keeps it in step with the code.",
           HEADER_END, "", TOC_START, TOC_END, "",
           "Every run is asynchronous and recorded in the processing history with its parameters, the operation and software",
           "versions, its inputs and outputs, and any warning. Parameters are validated before a run; the same descriptions are",
           "shown in the toolbox and returned by `GET /api/processing/operations`.", ""]
    for cat, items in cats.items():
        out += [f"## {cat}", ""]
        for o in items:
            out += [f"### {o['title']}", "", f"`{o['id']}` · version {o['version']} · output: {o['output_kind']}", "", _md(o["description"]), ""]
            page = OP_PAGES.get(o["id"].split(".", 1)[0])
            if page:
                out += [f"Method and validation: [{page.split('/')[-1][:-3].replace('-', ' ')}]({page})", ""]
            if o["inputs"]:
                out += ["| Input | Kind | Required | Description |", "|---|---|---|---|"]
                out += [f"| `{i['name']}` | {i['kind']} | {'no' if i['optional'] else 'yes'} | {_md(i['description'])} |" for i in o["inputs"]]
                out.append("")
            schema = o.get("parameters_schema") or {}
            required = set(schema.get("required", []))
            props = {k: v for k, v in schema.get("properties", {}).items() if k != "output_name"}
            if props:
                out += _param_table(props, required)
                defs = schema.get("$defs", {})
                for name in _refs(props, defs):
                    sub = defs[name]
                    out += [f"*{name}* — {_md(sub.get('description', 'fields'))}:" if sub.get("description") else f"*{name}* fields:", ""]
                    out += _param_table(sub.get("properties", {}), set(sub.get("required", [])))
            if o.get("references"):
                out += ["References:", ""] + [f"- {_md(r)}" for r in o["references"]] + [""]
            if o.get("limitations"):
                out += ["Limitations:", ""] + [f"- {_md(r)}" for r in o["limitations"]] + [""]
    text = "\n".join(out).rstrip() + "\n"
    return text.replace(f"{TOC_START}\n{TOC_END}", f"{TOC_START}\n**Contents**\n\n{build_toc(text)}\n{TOC_END}")


def cmd_operations() -> int:
    sys.path.insert(0, str(ROOT / "backend"))
    from terraforge.processing.registry import list_operations

    ops = list_operations()
    (DOCS / "processing-operations.md").write_text(operations_markdown(ops), encoding="utf-8")
    print(f"docs/processing-operations.md: {len(ops)} operations")
    return 0


if __name__ == "__main__":
    commands = {"toc": cmd_toc, "check": cmd_check, "changelog": cmd_changelog, "operations": cmd_operations}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        print(__doc__)
        sys.exit(2)
    sys.exit(commands[sys.argv[1]]())
