"""Calculate an Article 20 canopy pilot from archived Kauniainen and HSY inputs."""

import argparse
import json
from pathlib import Path

import rasterio
import shapely
from rasterio.warp import transform_geom
from shapely.geometry import shape

from eupolicyeo.storage import file_hash, read_json, write_json
from eupolicyeo.workspace_hsy import EQUAL_AREA, HSY, HSY_METHOD, NATIVE, measure_areas

PROVISION = "https://eur-lex.europa.eu/eli/reg/2024/1991/oj/eng#art_20"
NLS = (
    "https://www.maanmittauslaitos.fi/en/maps-and-spatial-data/datasets-and-interfaces/"
    "product-descriptions/division-administrative-areas-vector"
)
NLS_DOWNLOAD = "https://www.nic.funet.fi/pub/sci/geo/geodata/mml/hallintorajat_10k/2024/"
LICENCE = "https://creativecommons.org/licenses/by/4.0/"
METHOD = (
    "Clip the four HSY mapped tree-height bands and all land-cover classes to the detailed "
    "2024 Kauniainen municipality boundary. Dissolve polygons to count overlapping areas once. "
    "Measure the dissolved shapes in ETRS89 / LAEA Europe (EPSG:3035). Divide mapped canopy "
    "area by classified area to obtain the canopy share. Divide classified area by total "
    "municipal area to obtain coverage, including classified inland water."
)
LIMITATIONS = (
    "The 2024 HSY edition uses 2023 aerial imagery and point clouds. The public basic product "
    "clips tree crowns at roads and buildings and maps trees from 2 m in height. The result "
    "measures canopy represented by the published classes within classified area. Coverage "
    "describes geographic completeness. Local classification accuracy remains unverified. "
    "The municipal boundary is a pilot study boundary. The designated Article 14(4) reporting "
    "area remains unverified. A change estimate would require a second comparable observation."
)


def boundary_geometry(path: Path) -> dict:
    original = read_json(path)
    features = original["features"]
    if len(features) != 1 or features[0]["properties"]["NATCODE"] != "235":
        raise ValueError("Expected the official Kauniainen municipality feature (235).")
    if not original["crs"]["properties"]["name"].endswith("3067"):
        raise ValueError("The municipal boundary must use ETRS-TM35FIN (EPSG:3067).")
    return features[0]["geometry"]


def measure(inputs: Path) -> tuple[dict, dict]:
    manifest = inputs / "hsy-files.json"
    boundary_file = inputs / "kauniainen-2024-source.geojson"
    geometry = boundary_geometry(boundary_file)
    boundary = shape(transform_geom("EPSG:3067", NATIVE, geometry))
    areas, sources = measure_areas(inputs, boundary)

    nls_files = []
    for extension in ("shp", "shx", "dbf", "prj"):
        filename = f"SuomenKuntajako_2024_10k.{extension}"
        nls_files.append(
            {
                "file": filename,
                "url": NLS_DOWNLOAD + filename,
                "sha256": file_hash(inputs / filename),
            }
        )
    result = {
        "case": "Kauniainen municipal tree canopy pilot",
        "provision": "Article 20(1)(b)",
        "provision_url": PROVISION,
        "boundary_year": 2024,
        "land_cover_edition": 2024,
        "observation_year": 2023,
        **areas,
        "method": METHOD,
        "limitations": LIMITATIONS,
        "measurement_crs": EQUAL_AREA,
        "software": {"rasterio": rasterio.__version__, "shapely": shapely.__version__},
        "provenance": {
            "hsy_catalogue": HSY,
            "hsy_method": HSY_METHOD,
            "licence": LICENCE,
            "hsy_attribution": "Helsinki metropolitan area land cover dataset © HSY and municipalities in the region 2024. Background materials © National Land Survey of Finland 2024 and © Finnish Transport Agency, Digiroad 2024.",
            "hsy_sources_sha256": file_hash(manifest),
            "hsy_layers": sources,
            "boundary_catalogue": NLS,
            "boundary_selection": "NATCODE = '235'",
            "boundary_extract_sha256": file_hash(boundary_file),
            "boundary_files": nls_files,
        },
    }
    return result, transform_geom("EPSG:3067", "EPSG:4326", geometry)


def markdown(result: dict) -> str:
    canopy = result["mapped_tree_canopy_area_m2"] / 10_000
    classified = result["classified_area_m2"] / 10_000
    boundary = result["boundary_area_m2"] / 10_000
    unclassified = result["unclassified_area_m2"]
    verify = result.get("qgis_verification")
    verification = (
        f"QGIS {verify['qgis']} independently clipped and dissolved the original layers. The canopy-area difference was "
        f"{verify['differences_m2']['mapped_tree_canopy_area_m2']:.6f} m². Boundary, coverage and canopy areas agreed "
        f"within the declared {verify['tolerance_m2']:g} m² tolerance. See `qgis-verification.json`."
        if verify
        else "The independent QGIS run is recorded separately when available."
    )
    return f"""# Mapped tree canopy in Kauniainen, Finland

**{canopy:.2f} hectares of mapped tree canopy** covered **{result["mapped_canopy_percent_of_classified_area"]:.2f}%** of the classified municipal area.

This pilot measures the canopy component using the 2024 edition of the HSY land-cover data, derived from 2023 observations, and the 2024 National Land Survey boundary for municipality 235. [Article 20(1)(b)]({PROVISION})

| Coverage | Result |
| --- | ---: |
| Municipality | {boundary:.2f} ha |
| Classified land and inland water | {classified:.2f} ha |
| Unclassified within the boundary | {unclassified:.2f} m² |
| Classified share of the municipality | {result["classified_coverage_percent"]:.6f}% |

## Method and verification

{result["method"]} The canopy percentage uses classified area alone. Geometry validation identified {result["repaired_source_features"]} source features for GEOS linework repair before clipping.

{verification}

## Interpretation

{result["limitations"]}

## Sources

- Helsinki metropolitan area land cover dataset © HSY and municipalities in the region 2024. Background materials © National Land Survey of Finland 2024 and © Finnish Transport Agency, Digiroad 2024. [Dataset]({HSY}) · [Producer methodology]({HSY_METHOD})
- National Land Survey of Finland, 2024 division into administrative areas, 1:10,000. One municipal polygon was selected and reprojected. [Dataset]({NLS}) · [Archived download]({NLS_DOWNLOAD})

The JSON export records the exact input URLs, checksums, WFS feature counts, boundary selection and runtime versions. The repository provides the study boundary as WGS 84 GeoJSON. Data attribution follows [CC BY 4.0]({LICENCE}).

## Reproduce locally

From the project checkout, follow **Recompute Kauniainen** in `docs/deployment.md`. It starts with `web/workspace/cases/kauniainen/study-boundary.geojson`, downloads the 14 open HSY layers and repeats the measurement in the local workspace. The same instructions explain how to run the independent QGIS comparison and attach its receipt. In the completed example, open **Export → Evidence brief** to download the archived receipt.
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_dir", type=Path, help="Case directory with archived inputs/ files")
    parser.add_argument("--qgis-check", type=Path, help="Attach the matching QGIS verification")
    args = parser.parse_args()
    inputs = args.case_dir / "inputs"
    measurement = args.case_dir / "measurement.json"
    if args.qgis_check:
        result = read_json(measurement)
        verified = read_json(args.qgis_check)
        if not verified["agrees"] or verified["measurement_sha256"] != file_hash(measurement):
            raise ValueError("The QGIS verification does not match the local measurement.")
        provenance = result["provenance"]
        receipts = (
            provenance["hsy_layers"]
            + provenance["boundary_files"]
            + [
                {"file": "hsy-files.json", "sha256": provenance["hsy_sources_sha256"]},
                {
                    "file": "kauniainen-2024-source.geojson",
                    "sha256": provenance["boundary_extract_sha256"],
                },
            ]
        )
        if any(file_hash(inputs / row["file"]) != row["sha256"] for row in receipts):
            raise ValueError("The archived inputs changed after verification.")
        native = boundary_geometry(inputs / "kauniainen-2024-source.geojson")
        geometry = transform_geom("EPSG:3067", "EPSG:4326", native)
        result["limitations"] = LIMITATIONS
        result["qgis_verification"] = verified
    else:
        result, geometry = measure(inputs)
        write_json(measurement, result)
    write_json(args.case_dir / "canopy-assessment.json", result)
    write_json(
        args.case_dir / "kauniainen-boundary.geojson",
        {
            "type": "Feature",
            "properties": {"municipality": "Kauniainen", "code": "235"},
            "geometry": geometry,
        },
    )
    (args.case_dir / "canopy-assessment.md").write_text(markdown(result), encoding="utf-8")
    print(
        json.dumps(
            {
                key: result[key]
                for key in (
                    "mapped_tree_canopy_area_m2",
                    "classified_coverage_percent",
                    "mapped_canopy_percent_of_classified_area",
                )
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
