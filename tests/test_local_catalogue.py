from pathlib import Path

import httpx
import pytest

from eupolicyeo.local_catalogue import import_clms, local_collections
from eupolicyeo.storage import file_hash

DOI = "10.2909/12345678-1234-1234-1234-123456789abc"
LANDING = "https://land.copernicus.eu/en/products/test"


def test_doi_metadata_round_trip_preserves_bytes_and_nominal_reference_year(monkeypatch, tmp_path):
    monkeypatch.setenv("EUPOLICYEO_ARTIFACTS", str(tmp_path))
    raw = {
        "data": {
            "attributes": {
                "doi": DOI,
                "publisher": "Copernicus Land Monitoring Service",
                "types": {"resourceTypeGeneral": "Dataset"},
                "titles": [{"title": "Example 2024 (raster 10 m), Europe", "lang": "eng"}],
                "descriptions": [
                    {
                        "descriptionType": "Abstract",
                        "description": "Example measurement for reference year 2024.",
                    }
                ],
                "dates": [{"date": "2026", "dateType": "Issued"}],
                "geoLocations": [
                    {
                        "geoLocationBox": {
                            "westBoundLongitude": -10,
                            "southBoundLatitude": 30,
                            "eastBoundLongitude": 25,
                            "northBoundLatitude": 70,
                        }
                    }
                ],
            }
        },
    }

    def response(request):
        assert str(request.url) == "https://api.datacite.org/dois/" + DOI
        return httpx.Response(200, json=raw)

    create = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **options: create(transport=httpx.MockTransport(response), **options),
    )
    result = import_clms([DOI], LANDING)
    capture = result["records"][0]
    row = local_collections("example-snapshot")[0]
    assert row.id == "clms:" + DOI
    assert row.provenance.source_url == LANDING
    assert row.spatial_resolution_m == 10
    assert row.intervals[0].start.year == row.intervals[0].end.year == 2024
    path = Path(tmp_path) / "workspace" / "catalogue" / "clms" / (capture["sha256"] + ".json")
    assert file_hash(path) == row.provenance.raw_sha256
    assert import_clms([DOI], LANDING) == result
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="checksum"):
        local_collections("example-snapshot")
