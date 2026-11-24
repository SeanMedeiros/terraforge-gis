import zipfile

import pytest

from terraforge.services.crs_service import parse_crs, search_crs, transform_coords
from terraforge.services.storage import StorageError, resolve_inside, safe_extract_zip, safe_filename


def test_utm_central_meridian_on_equator_reference():
    # By definition of UTM: lon = central meridian (zone 23: -45), lat = 0 -> E=500000, N=10,000,000 (south)
    xs, ys = transform_coords(parse_crs("EPSG:4326"), parse_crs("EPSG:31983"), [-45.0], [0.0])
    assert xs[0] == pytest.approx(500000.0, abs=1e-6)
    assert ys[0] == pytest.approx(10000000.0, abs=1e-6)


def test_web_mercator_reference_point():
    # Spherical Mercator closed form: x = R*lon, y = R*ln(tan(pi/4 + lat/2))
    import math

    R = 6378137.0
    lon, lat = 10.0, 50.0
    xs, ys = transform_coords(parse_crs("EPSG:4326"), parse_crs("EPSG:3857"), [lon], [lat])
    assert xs[0] == pytest.approx(R * math.radians(lon), abs=1e-6)
    assert ys[0] == pytest.approx(R * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)), abs=1e-6)


def test_axis_order_is_lon_lat():
    xs, ys = transform_coords(parse_crs("EPSG:4326"), parse_crs("EPSG:3857"), [-44.0], [-19.9])
    assert xs[0] < 0 and ys[0] < 0 and abs(xs[0]) > abs(ys[0])


def test_round_trip_sub_millimetre():
    src, dst = parse_crs("EPSG:31983"), parse_crs("EPSG:4326")
    lon, lat = transform_coords(src, dst, [612345.678], [7795432.1])
    x, y = transform_coords(dst, src, lon, lat)
    assert x[0] == pytest.approx(612345.678, abs=1e-6) and y[0] == pytest.approx(7795432.1, abs=1e-6)


def test_crs_search():
    r = search_crs("31983")
    assert any(i["code"] == "EPSG:31983" for i in r)
    r = search_crs("sirgas utm 23s")
    assert any("23S" in i["name"] for i in r)


def test_invalid_crs_rejected():
    with pytest.raises(ValueError):
        parse_crs("EPSG:99999999")


def test_safe_filename_strips_paths():
    assert safe_filename("../../etc/passwd") == "passwd"
    assert safe_filename("C:\\x\\evil name.shp") == "evil_name.shp"
    with pytest.raises(StorageError):
        safe_filename("..")


def test_resolve_inside_blocks_traversal(tmp_path):
    with pytest.raises(StorageError):
        resolve_inside(tmp_path, "../outside")
    assert resolve_inside(tmp_path, "a", "b") == tmp_path / "a" / "b"


def test_zip_traversal_is_neutralised(tmp_path):
    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../../evil.txt", "x")
        zf.writestr("ok/data.csv", "a,b\n1,2\n")
    dest = tmp_path / "out"
    files = safe_extract_zip(z, dest, 10_000)
    assert all(dest in f.parents for f in files)


def test_zip_bomb_limit(tmp_path):
    z = tmp_path / "big.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.bin", b"0" * 100_000)
    with pytest.raises(StorageError):
        safe_extract_zip(z, tmp_path / "o", 1000)
