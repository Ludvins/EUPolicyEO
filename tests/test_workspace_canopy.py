import json

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eupolicyeo.workspace import WorkspaceStore, install_workspace
from eupolicyeo.workspace_canopy import Boundary, canopy_baseline

rasterio = pytest.importorskip("rasterio")
warp = pytest.importorskip("rasterio.warp")
pytest.importorskip("shapely")


@pytest.fixture
def pilot(tmp_path):
    raster = tmp_path / "test-only-canopy.tif"
    data = np.array([[0, 100, 255], [25, 50, 75]], dtype="uint8")
    with rasterio.open(
        raster,
        "w",
        driver="GTiff",
        width=3,
        height=2,
        count=1,
        dtype="uint8",
        crs="EPSG:3035",
        transform=rasterio.transform.from_origin(2610000, 1930020, 10, 10),
        nodata=255,
    ) as output:
        output.write(data, 1)
        extent = list(warp.transform_bounds(output.crs, "EPSG:4326", *output.bounds))
    vertices = [
        (2610000, 1930000),
        (2610040, 1930000),
        (2610040, 1930020),
        (2610000, 1930020),
        (2610000, 1930000),
    ]
    x, y = map(list, zip(*vertices, strict=True))
    lon, lat = warp.transform("EPSG:3035", "EPSG:4326", x, y)
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [list(zip(lon, lat, strict=True))]},
            }
        ],
    }
    (tmp_path / "test-only-boundary.geojson").write_text(json.dumps(geojson), encoding="utf-8")
    boundary = Boundary(label="Test-only boundary", geometry=geojson)
    assert Boundary.model_validate(boundary.model_dump()).model_dump() == boundary.model_dump()
    coverage = {
        "status": "overlap_found",
        "limited": False,
        "items": [
            {
                "id": raster.stem,
                "bbox_parts": [extent],
                "start": "2024-01-01T00:00:00Z",
                "end": "2024-12-31T23:59:59Z",
                "source_url": "https://example.org/test-only-canopy",
            }
        ],
    }
    return boundary, coverage, tmp_path


def test_canopy_distinguishes_zero_density_and_missing_cells(pilot):
    result = canopy_baseline(*pilot, 2024)
    assert result["year"] == 2024
    assert result["selected_cells"] == 8
    assert result["valid_cells"] == 5
    assert result["valid_area_m2"] == 500
    assert result["coverage_percent"] == 62.5
    assert result["canopy_area_m2"] == 250
    assert result["canopy_percent_valid_area"] == 50
    (pilot[2] / "test-only-result.json").write_text(
        json.dumps({"canopy_baseline": result}), encoding="utf-8"
    )


def test_saved_canopy_baseline_is_included_in_an_existing_brief(pilot, tmp_path):
    boundary, coverage, rasters = pilot
    identifier, collection = "a" * 24, "cdse:clms_vlcc_tree-cover-density_europe_10m_yearly_v1"
    database = tmp_path / "assessments.sqlite3"
    app = FastAPI()
    install_workspace(app, database, rasters, loaded=None, search=None)
    store = WorkspaceStore(database)
    inputs = {
        "title": "Fixture canopy assessment",
        "bbox": boundary.bounds,
        "boundary": boundary.model_dump(mode="json"),
        "start": "2024-01-01T00:00:00Z",
        "end": "2024-12-31T23:59:59Z",
        "allow_context": False,
        "max_resolution_m": 10,
    }
    store.save(
        {
            "id": identifier,
            "version": {"snapshot_id": "fixture", "build_id": "fixture"},
            "inputs": inputs,
            "collections": [],
            "projects": [],
            "limitation": "Fixture input.",
            "evidence": {
                "requirement": {
                    "section_id": "20(1)(b)",
                    "parent_evidence": None,
                    "verbatim_evidence": "Canopy",
                },
                "section": {"provenance": {"source_url": "https://example.org/law"}},
            },
        }
    )
    store.save_coverage(
        identifier,
        {
            **coverage,
            "collection_id": collection,
            "detail": "Fixture overlap.",
            "title": "Fixture TCD",
            "limitation": "Fixture item.",
            "checked_at": "2024-12-31T23:59:59Z",
            "queries": [],
        },
    )
    store.save_brief(identifier, {"model": None, "claims": []})

    address = f"/workspace-api/assessments/{identifier}"
    with TestClient(app) as client:
        result = client.put(address + "/canopy-baseline").raise_for_status().json()
        assert result["canopy_area_m2"] == 250
        exported = client.get(address + "/export/json").raise_for_status().json()
        assert exported["inputs"]["boundary"]["geometry"]["type"] == "Polygon"
        assert exported["canopy_baseline"] == result == exported["brief"]["canopy_baseline"]
        markdown = client.get(address + "/export/md").raise_for_status().text
        assert "### 2024 canopy baseline" in markdown
        assert "62.50% (5 of 8 cells" in markdown
        assert "0.03 ha (50.00% of valid area)" in markdown
        assert "select native 10 m cells by their centres" in markdown


def test_canopy_rejects_incomplete_catalogue_and_wrong_year(pilot):
    boundary, coverage, path = pilot
    with pytest.raises(ValueError, match="complete Copernicus item check"):
        canopy_baseline(boundary, {**coverage, "limited": True}, path, 2024)
    with pytest.raises(ValueError, match="reference year"):
        canopy_baseline(boundary, coverage, path, 2023)
    with pytest.raises(FileNotFoundError, match="test-only-canopy.tif"):
        canopy_baseline(boundary, coverage, path / "missing", 2024)


def test_geojson_rejects_non_polygons_and_non_wgs84():
    with pytest.raises(ValueError, match="Polygon or MultiPolygon"):
        Boundary(label="Test", geometry={"type": "Point", "coordinates": [-9, 38]})
    with pytest.raises(ValueError, match="WGS 84"):
        Boundary(label="Test", geometry={"type": "Polygon", "coordinates": [], "crs": {}})
