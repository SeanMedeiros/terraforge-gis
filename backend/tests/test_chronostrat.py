"""ICS chronostratigraphic table and name matching."""

from terraforge.geology import chronostrat as cs


def test_table_is_complete_and_consistent():
    u = cs.units()
    assert len(u) == 178
    ranks = {r["rank"] for r in u}
    assert {"Eon", "Era", "Period", "Epoch", "Age"} <= ranks
    by_id = {r["id"]: r for r in u}
    for r in u:
        assert r["color"].startswith("#") and len(r["color"]) == 7
        if r["broader"]:
            b = by_id[r["broader"]]  # every parent exists and contains its child in time
            assert b["begin_ma"] >= r["begin_ma"] and b["end_ma"] <= r["end_ma"]
    # Spot values read from chart.ttl (v2026-06)
    assert by_id["Jurassic"]["color"] == "#34B2C9" and by_id["Jurassic"]["begin_ma"] == 201.4
    assert by_id["Holocene"]["color"] == "#FEEBD2" and by_id["Holocene"]["notation"] == "Q2"
    assert by_id["LowerJurassic"]["name_en"] == "Lower Jurassic" and by_id["LowerJurassic"]["notation"] == "J1"


def test_matching():
    m = lambda v: (cs.match(v) or {}).get("id")  # noqa: E731
    assert m("Jurassic") == m("jurassic period") == m("Jurássico") == m("JURASSICO") == "Jurassic"
    assert m("Early Jurassic") == m("Lower Jurassic") == m("J1") == "LowerJurassic"
    assert m("Neoproterozoic") == m("Neoproterozoico") == "Neoproterozoic"
    assert m("Toarciano") == "Toarcian"
    assert m("Paleoproterozoic granite") is None and m("") is None and m(None) is None
    assert m("j1") == "Aalenian"  # CCGM notations are case-sensitive: J1 = Lower Jurassic, j1 = Aalenian


def test_api(client):
    r = client.get("/api/geology/chronostratigraphy").json()
    assert r["version"] == "2026-06" and len(r["units"]) == 178
    r = client.post("/api/geology/chronostratigraphy/match", json={"values": ["Cretaceous", "X", "Late Cretaceous"]}).json()
    assert r["matches"]["Cretaceous"]["id"] == "Cretaceous" and r["matches"]["X"] is None
    assert r["matches"]["Late Cretaceous"]["id"] == "UpperCretaceous"
