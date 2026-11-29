"""Prepare and measure the HSY 2024 vector canopy product."""

import math
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .storage import digest, file_hash, json_bytes, read_json
from .workspace_canopy import Boundary

NATIVE = "EPSG:3879"
EQUAL_AREA = "EPSG:3035"
HSY = "https://www.hsy.fi/en/environmental-information/open-data/avoin-data---sivut/helsinki-region-land-cover-dataset/"
HSY_WFS = "https://kartta.hsy.fi/geoserver/wfs"
HSY_METHOD = (
    "https://avoidatastr.blob.core.windows.net/avoindata/AvoinData/9_Kartat/"
    "Maanpeiteaineisto/2024/HSMPA2024-menetelmakuvaus.pdf"
)
TREES = frozenset({"puusto_2_10m", "puusto_10_15m", "puusto_15_20m", "puusto_yli20m"})
OTHER = frozenset(
    {
        "avokalliot",
        "merialue",
        "muu_avoin_matala_kasvillisuus",
        "muu_vetta_lapaisematon_pinta",
        "paallystamaton_tie",
        "paallystetty_tie",
        "paljas_maa",
        "pellot",
        "rakennus",
        "vesi",
    }
)
FILES = {f"maanpeite_{name}_2024.geojson" for name in TREES | OTHER}
OBSERVATION_YEAR = 2023
LAND_COVER_EDITION = 2024
PROVISION_URL = "https://eur-lex.europa.eu/eli/reg/2024/1991/oj/eng#art_20"
HSY_ATTRIBUTION = (
    "Helsinki metropolitan area land cover dataset © HSY and municipalities in the region 2024. "
    "Background materials © National Land Survey of Finland 2024 and © Finnish Transport Agency, Digiroad 2024."
)
AREA_FIELDS = ("boundary_area_m2", "classified_area_m2", "mapped_tree_canopy_area_m2")
METHOD = (
    "In EPSG:3879, clip all 14 HSY land-cover classes to the study polygon and dissolve overlaps. "
    "Dissolve the four tree-height classes for the canopy numerator. Measure all areas in ETRS89 / LAEA Europe "
    "(EPSG:3035). Divide canopy area by classified area and classified area by study area. Classified water "
    "contributes to coverage."
)
LIMITATIONS = (
    "The 2024 HSY edition uses 2023 observations. The basic product clips crowns at roads and buildings and "
    "maps trees from 2 m. The classified-coverage result measures geographic completeness. Local "
    "classification accuracy and the study polygon’s status as the Article 14(4) reporting boundary remain "
    "unverified. The analysis estimates mapped canopy for one observation year."
)


def _layer_bounds(row: dict) -> tuple[float, float, float, float]:
    url = urlsplit(row["url"])
    params = parse_qs(url.query)
    if (
        url.scheme != "https"
        or url.netloc != "kartta.hsy.fi"
        or url.path != "/geoserver/wfs"
        or params.get("bbox") != [row["request_bbox"]]
        or params.get("typeName")
        != ["asuminen_ja_maankaytto:" + row["file"].removesuffix(".geojson")]
    ):
        raise ValueError(f"Unexpected HSY WFS provenance for {row['file']}.")
    west, south, east, north, crs = row["request_bbox"].split(",")
    if crs != NATIVE:
        raise ValueError("HSY archives must use EPSG:3879 request bounds.")
    return float(west), float(south), float(east), float(north)


def measure_areas(inputs: Path, boundary) -> tuple[dict, list[dict]]:
    import numpy as np
    import shapely
    from rasterio.warp import transform_geom
    from shapely.geometry import mapping, shape

    sources = read_json(inputs / "hsy-files.json")
    if len(sources) != len(FILES) or {row["file"] for row in sources} != FILES:
        raise ValueError("The source archive must contain all 14 HSY 2024 land-cover classes.")
    if boundary.is_empty or not boundary.is_valid:
        raise ValueError("The projected study polygon must be valid and non-empty.")
    west, south, east, north = boundary.bounds
    for row in sources:
        x0, y0, x1, y1 = _layer_bounds(row)
        if not (x0 <= west < east <= x1 and y0 <= south < north <= y1):
            raise ValueError("Every HSY layer request must contain the full study boundary.")

    coverage_parts, canopy_parts = [], []
    repaired = 0
    for row in sources:
        path = inputs / row["file"]
        if row["http_status"] != 200 or file_hash(path) != row["sha256"]:
            raise ValueError(f"Source receipt does not match {path.name}.")
        layer = read_json(path)
        features = layer["features"]
        count = len(features)
        if (
            layer["type"] != "FeatureCollection"
            or any(
                layer.get(key) != count
                for key in ("numberMatched", "numberReturned", "totalFeatures")
            )
            or row["features"] != count
        ):
            raise ValueError(f"Feature count mismatch for {path.name}.")
        if not features:
            continue
        if not layer["crs"]["properties"]["name"].endswith("3879"):
            raise ValueError(f"Unexpected native CRS for {path.name}.")
        shapes = np.asarray([shape(feature["geometry"]) for feature in features])
        if not all(polygon.geom_type in {"Polygon", "MultiPolygon"} for polygon in shapes):
            raise ValueError(f"Expected polygon features in {path.name}.")
        invalid = ~shapely.is_valid(shapes)
        repaired += int(invalid.sum())
        shapes[invalid] = shapely.make_valid(shapes[invalid])
        clipped = shapely.intersection(shapes, boundary)
        # Boundary touches have zero area and do not contribute.
        polygons = shapely.union_all(clipped[shapely.area(clipped) > 0])
        coverage_parts.append(polygons)
        if path.name.removeprefix("maanpeite_").removesuffix("_2024.geojson") in TREES:
            canopy_parts.append(polygons)

    def area(polygon):
        return (
            shape(transform_geom(NATIVE, EQUAL_AREA, mapping(polygon))).area
            if not polygon.is_empty
            else 0.0
        )

    boundary_area = area(boundary)
    classified_area = area(shapely.union_all(coverage_parts))
    canopy_area = area(shapely.union_all(canopy_parts))
    if (
        not all(math.isfinite(value) for value in (boundary_area, classified_area, canopy_area))
        or not 0 <= canopy_area <= classified_area <= boundary_area + 0.1
        or not classified_area
    ):
        raise ValueError(
            "No usable classified area was found, or the calculated areas are inconsistent."
        )

    return {
        "boundary_area_m2": boundary_area,
        "classified_area_m2": classified_area,
        "unclassified_area_m2": max(0.0, boundary_area - classified_area),
        "mapped_tree_canopy_area_m2": canopy_area,
        "classified_coverage_percent": min(100.0, 100 * classified_area / boundary_area),
        "mapped_canopy_percent_of_classified_area": 100 * canopy_area / classified_area,
        "repaired_source_features": repaired,
        "measurement_crs": EQUAL_AREA,
    }, sources


def measure_hsy(boundary: Boundary, inputs: Path, archive: str) -> dict:
    import rasterio
    import shapely
    from rasterio.warp import transform_geom
    from shapely.geometry import shape

    native = shape(transform_geom("EPSG:4326", NATIVE, boundary.geometry))
    areas, sources = measure_areas(inputs, native)
    return {
        **areas,
        "archive": archive,
        "case": boundary.label,
        "provision": "Article 20(1)(b)",
        "provision_url": PROVISION_URL,
        "observation_year": OBSERVATION_YEAR,
        "land_cover_edition": LAND_COVER_EDITION,
        "boundary_sha256": digest(json_bytes(boundary.geometry)),
        "method": METHOD,
        "limitations": LIMITATIONS,
        "software": {"rasterio": rasterio.__version__, "shapely": shapely.__version__},
        "provenance": {
            "hsy_catalogue": HSY,
            "hsy_method": HSY_METHOD,
            "hsy_attribution": HSY_ATTRIBUTION,
            "licence": "https://creativecommons.org/licenses/by/4.0/",
            "hsy_sources_sha256": file_hash(inputs / "hsy-files.json"),
            "hsy_layers": sources,
            "boundary_catalogue": boundary.source_url,
        },
    }
