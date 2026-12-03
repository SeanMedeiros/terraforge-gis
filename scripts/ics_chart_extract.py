"""Extract the International Chronostratigraphic Chart (ICS) units and their CGMW colours from the ICS linked-data
release (https://github.com/i-c-stratigraphy/chart, file chart.ttl, CC BY 4.0) into the CSV shipped with TerraForge:

    pip install rdflib
    python scripts/ics_chart_extract.py path/to/chart.ttl > backend/terraforge/geology/data/ics_chart.csv

Columns: id (ICS identifier), name_en, name_pt_br, rank, broader, begin_ma, end_ma, color (#RRGGBB), notation (CCGM
short code), order. Epochs without an English label in the source get one split from the identifier
("LowerJurassic" -> "Lower Jurassic").
"""
import csv, sys, rdflib
from rdflib.namespace import SKOS, RDF
g = rdflib.Graph(); g.parse(sys.argv[1], format="turtle")
SCHEMA = rdflib.Namespace("https://schema.org/")
SCHEMA2 = rdflib.Namespace("http://schema.org/")
TIME = rdflib.Namespace("http://www.w3.org/2006/time#")
GTS = None
rows = []
for c in g.subjects(RDF.type, SKOS.Concept):
    col = g.value(c, SCHEMA.color) or g.value(c, SCHEMA2.color)
    if col is None: continue
    def lab(lang):
        for l in g.objects(c, SKOS.prefLabel):
            if getattr(l, "language", None) == lang: return str(l)
        return ""
    rank = next((str(o).rsplit("/", 1)[-1] for p, o in g.predicate_objects(c) if str(p).endswith("/rank") or str(p).endswith("#rank")), "")
    br = g.value(c, SKOS.broader)
    def mya(pred):
        b = g.value(c, pred)
        if b is None: return ""
        v = next((o for p, o in g.predicate_objects(b) if str(p).endswith("inMYA")), None)
        return str(v) if v is not None else ""
    notation = next((str(o) for o in g.objects(c, SKOS.notation)), "")
    order = next((str(o) for p, o in g.predicate_objects(c) if str(p).endswith("#order")), "")
    import re as _re
    cid = str(c).rsplit("/", 1)[-1]
    rows.append({"id": cid, "name_en": lab("en") or _re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", cid), "name_pt_br": lab("pt-br"), "rank": rank,
                 "broader": str(br).rsplit("/", 1)[-1] if br else "", "begin_ma": mya(TIME.hasBeginning),
                 "end_ma": mya(TIME.hasEnd), "color": str(col).upper(), "notation": notation, "order": order})
rows.sort(key=lambda r: (-(float(r["begin_ma"]) if r["begin_ma"] else 0), r["rank"]))
w = csv.DictWriter(sys.stdout, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
print(len(rows), file=sys.stderr)
