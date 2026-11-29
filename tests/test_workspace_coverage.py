import httpx
import pytest

from eupolicyeo.schemas import Constraints
from eupolicyeo.workspace_coverage import check_copernicus_items

ITEM = {
    "type": "Feature",
    "collection": "canopy",
    "id": "tile-2024",
    "bbox": [178, -5, -178, 5],
    "properties": {
        "start_datetime": "2024-01-01T00:00:00Z",
        "end_datetime": "2024-12-31T23:59:59.999999Z",
    },
}


def check(bbox, respond):
    scope = Constraints(bbox=bbox, start="2024-06-01T00:00:00Z", end="2024-06-30T23:59:59Z")
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        return check_copernicus_items("cdse:canopy", scope, client)


def test_item_coverage_splits_crossing_bbox_and_deduplicates_items():
    requests = []

    def respond(request):
        assert request.url.host == "stac.dataspace.copernicus.eu"
        assert request.url.path == "/v1/collections/canopy/items"
        assert request.url.params["datetime"] == "2024-06-01T00:00:00Z/2024-06-30T23:59:59Z"
        assert request.url.params["limit"] == "20"
        requests.append(request.url.params["bbox"])
        return httpx.Response(
            200, json={"type": "FeatureCollection", "features": [ITEM], "links": []}
        )

    report = check((179, -3, -179, 3), respond)
    assert requests == ["179.0,-3.0,180,3.0", "-180,-3.0,-179.0,3.0"]
    assert report["status"] == "overlap_found" and not report["limited"]
    assert [item["id"] for item in report["items"]] == ["tile-2024"]
    assert len(report["queries"]) == 2
    assert "valid raster pixels" in report["limitation"]


@pytest.mark.parametrize(
    ("features", "links", "status"),
    [
        ([], [], "no_overlap_found"),
        ([], [{"rel": "next", "href": "https://example.org/other-page"}], "inconclusive"),
        ([ITEM], [], "inconclusive"),
        (
            [
                {
                    **ITEM,
                    "bbox": [10, 10, 12, 12],
                    "properties": {"datetime": "2023-01-01T00:00:00Z"},
                }
            ],
            [],
            "inconclusive",
        ),
    ],
)
def test_item_coverage_distinguishes_empty_pages_from_incomplete_evidence(features, links, status):
    def respond(_):
        return httpx.Response(
            200, json={"type": "FeatureCollection", "features": features, "links": links}
        )

    result = check((10, 10, 15, 15), respond)
    assert result["status"] == status and result["items"] == []
    assert result["limited"] == (status == "inconclusive")


@pytest.mark.parametrize(
    ("geometry_covers", "full_period", "limited", "expected"),
    [
        (True, True, False, True),
        (False, True, False, False),
        (True, False, False, False),
        (True, True, True, False),
    ],
)
def test_full_item_check_requires_polygon_containment_and_full_reference_period(
    geometry_covers,
    full_period,
    limited,
    expected,
):
    box = pytest.importorskip("shapely.geometry").box
    mapping = pytest.importorskip("shapely.geometry").mapping
    boundary = mapping(box(10, 10, 15, 15))
    scope = Constraints(
        bbox=(10, 10, 15, 15), start="2024-01-01T00:00:00Z", end="2024-12-31T23:59:59Z"
    )
    item = {
        **ITEM,
        "bbox": [9, 9, 16, 16],
        "geometry": mapping(box(9, 9, 16 if geometry_covers else 13, 16)),
        "properties": {
            **ITEM["properties"],
            "start_datetime": "2024-01-01T00:00:00Z" if full_period else "2024-02-01T00:00:00Z",
        },
    }

    def respond(_):
        links = [{"rel": "next"}] if limited else []
        return httpx.Response(
            200, json={"type": "FeatureCollection", "features": [item], "links": links}
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        report = check_copernicus_items("cdse:canopy", scope, client, boundary=boundary)
    assert report["status"] == "overlap_found"
    assert bool(report["verified_footprint"]) is expected
    if expected:
        assert report["verified_footprint"]["item_id"] == item["id"]
