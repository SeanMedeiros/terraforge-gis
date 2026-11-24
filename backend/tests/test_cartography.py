import math

import pytest
from pyproj import Transformer

from terraforge.api.cartography import nice_interval

BOUNDS = (-45.4, -20.2, -44.6, -19.6)  # spans the UTM 23S central meridian (-45)


@pytest.mark.parametrize("span,expected", [(10000, 2000), (7300, 2000), (1.0, 0.2), (430, 100), (26000, 5000)])
def test_nice_interval(span, expected):
    assert nice_interval(span) == pytest.approx(expected)


def test_utm_grid_lines_are_exact_easting_northing(client):
    r = client.post("/api/cartography/grid", json={"crs": "EPSG:31983", "bounds_wgs84": BOUNDS, "interval": 10000})
    assert r.status_code == 200, r.text
    g = r.json()
    assert g["interval"] == 10000 and g["crs"]["units"] == "metre"
    to_utm = Transformer.from_crs("EPSG:4326", "EPSG:31983", always_xy=True)
    xs = [line for line in g["lines"] if line["axis"] == "x"]
    ys = [line for line in g["lines"] if line["axis"] == "y"]
    assert xs and ys
    for line in xs + ys:
        assert line["value"] % 10000 == 0
        for lon, lat in line["coords"][::8]:
            x, y = to_utm.transform(lon, lat)
            assert (x if line["axis"] == "x" else y) == pytest.approx(line["value"], abs=1e-3)
    # The 500 000 m easting line is the central meridian (-45 deg) everywhere
    cm = next(line for line in xs if line["value"] == 500000)
    assert all(abs(lon + 45) < 1e-8 for lon, _ in cm["coords"])


def test_convergence_and_scale_factor(client):
    # Central meridian: convergence 0, scale factor k0 = 0.9996
    p = client.post("/api/cartography/projection-properties", json={"crs": "EPSG:31983", "lon": -45, "lat": -20}).json()
    assert p["meridian_convergence_deg"] == pytest.approx(0, abs=1e-9)
    assert p["point_scale_factor"] == pytest.approx(0.9996, abs=1e-9)
    # 1 deg east of the CM at 20 S: |gamma| ~ dlambda * sin(phi) (first-order TM formula)
    p = client.post("/api/cartography/projection-properties", json={"crs": "EPSG:31983", "lon": -44, "lat": -20}).json()
    assert abs(p["meridian_convergence_deg"]) == pytest.approx(math.sin(math.radians(20)), rel=0.01)


def test_geographic_graticule(client):
    g = client.post("/api/cartography/grid", json={"crs": "EPSG:4326", "bounds_wgs84": BOUNDS}).json()
    assert g["centre"]["meridian_convergence_deg"] == 0.0
    for line in g["lines"]:
        idx = 0 if line["axis"] == "x" else 1
        assert all(abs(c[idx] - line["value"]) < 1e-9 for c in line["coords"])


def test_grid_rejects_bad_input(client):
    assert client.post("/api/cartography/grid", json={"crs": "EPSG:31983", "bounds_wgs84": [1, 2, 0, 3]}).status_code == 422
    assert client.post("/api/cartography/grid", json={"crs": "EPSG:31983", "bounds_wgs84": BOUNDS, "interval": 1}).status_code == 422
