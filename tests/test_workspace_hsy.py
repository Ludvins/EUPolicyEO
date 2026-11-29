import pytest

from eupolicyeo.storage import file_hash, write_json
from eupolicyeo.workspace_hsy import FILES, HSY_WFS, NATIVE, measure_areas


def test_hsy_measurement_dissolves_overlap_and_requires_complete_archive(tmp_path):
    pytest.importorskip("rasterio")
    geometry = pytest.importorskip("shapely.geometry")
    x, y = 25500000, 6680000
    study = geometry.box(x, y, x + 100, y + 100)
    tree = geometry.mapping(geometry.box(x, y, x + 40, y + 100))
    water = geometry.mapping(geometry.box(x + 30, y, x + 80, y + 100))
    from urllib.parse import urlencode

    receipts = []
    for name in sorted(FILES):
        data = {
            "maanpeite_puusto_2_10m_2024.geojson": [tree, tree],
            "maanpeite_vesi_2024.geojson": [water],
        }.get(name, [])
        features = [{"type": "Feature", "properties": {}, "geometry": polygon} for polygon in data]
        count = len(features)
        source = tmp_path / name
        write_json(
            source,
            {
                "type": "FeatureCollection",
                "features": features,
                "numberMatched": count,
                "numberReturned": count,
                "totalFeatures": count,
                "crs": {"properties": {"name": NATIVE}},
            },
        )
        bbox = f"{x},{y},{x + 100},{y + 100},{NATIVE}"
        receipt = {
            "file": name,
            "features": count,
            "http_status": 200,
            "sha256": file_hash(source),
            "request_bbox": bbox,
            "url": HSY_WFS
            + "?"
            + urlencode(
                {
                    "typeName": "asuminen_ja_maankaytto:" + name.removesuffix(".geojson"),
                    "bbox": bbox,
                }
            ),
        }
        receipts.append(receipt)
    manifest = tmp_path / "hsy-files.json"
    write_json(manifest, receipts)
    result, _ = measure_areas(tmp_path, study)
    assert result["classified_coverage_percent"] == pytest.approx(80, abs=0.01)
    assert result["mapped_canopy_percent_of_classified_area"] == pytest.approx(50, abs=0.01)
    with pytest.raises(ValueError, match="full study boundary"):
        measure_areas(tmp_path, geometry.box(x, y, x + 101, y + 100))
    write_json(manifest, receipts[1:])
    with pytest.raises(ValueError, match="all 14 HSY"):
        measure_areas(tmp_path, study)
