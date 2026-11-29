"""Independently verify HSY canopy areas using QGIS Processing."""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

AREA_FIELDS = ("boundary_area_m2", "classified_area_m2", "mapped_tree_canopy_area_m2")
TOLERANCE_M2 = 1.0


def sha256(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def digest(value) -> str:
    contents = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
    return hashlib.sha256(contents.encode()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_dir", type=Path)
    parser.add_argument(
        "--assessment", type=Path, help="Use the boundary and result from a workspace JSON export"
    )
    parser.add_argument("--output", type=Path, help="Write the receipt to this path")
    parser.add_argument(
        "--areas-only", action="store_true", help="Record independent QGIS areas before comparing"
    )
    args = parser.parse_args()
    case = args.case_dir
    measurement_file = case / "measurement.json"
    assessment = json.loads(args.assessment.read_bytes()) if args.assessment else None
    measurement = (
        assessment.get("hsy_canopy") if assessment else json.loads(measurement_file.read_bytes())
    )
    if assessment and not measurement and not args.areas_only:
        raise ValueError("Export the calculated workspace assessment before verifying.")
    inputs = case / "inputs"

    from qgis.core import Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsVectorLayer

    QgsApplication.setPrefixPath("/usr", True)
    app = QgsApplication([], False)
    app.initQgis()
    sys.path.insert(0, "/usr/share/qgis/python/plugins")
    import processing
    from processing.core.Processing import Processing
    from qgis.core import QgsCoordinateTransform, QgsGeometry, QgsProject

    Processing.initialize()
    native = QgsCoordinateReferenceSystem("EPSG:3879")
    with TemporaryDirectory() as scratch:
        if assessment:
            study_geometry = assessment["inputs"]["boundary"]["geometry"]
            study_boundary = Path(scratch) / "boundary.geojson"
            study_boundary.write_text(
                json.dumps(
                    {
                        "type": "Feature",
                        "properties": {},
                        "geometry": study_geometry,
                    }
                ),
                encoding="utf-8",
            )
            source_boundary = QgsVectorLayer(str(study_boundary), "Saved study boundary", "ogr")
            if not source_boundary.isValid() or source_boundary.crs().authid() != "EPSG:4326":
                raise ValueError("Could not open the saved WGS 84 study boundary in QGIS.")
        else:
            original = QgsVectorLayer(
                str(inputs / "SuomenKuntajako_2024_10k.shp"), "Municipalities", "ogr"
            )
            if not original.isValid() or original.crs().authid() != "EPSG:3067":
                raise ValueError(
                    "Could not open the original Finnish municipal boundaries in QGIS."
                )
            source_boundary = processing.run(
                "native:extractbyexpression",
                {
                    "INPUT": original,
                    "EXPRESSION": "\"NATCODE\" = '235'",
                    "OUTPUT": "memory:",
                },
            )["OUTPUT"]
        boundary = processing.run(
            "native:reprojectlayer",
            {
                "INPUT": source_boundary,
                "TARGET_CRS": native,
                "OUTPUT": "memory:",
            },
        )["OUTPUT"]
    if boundary.featureCount() != 1:
        raise ValueError("Municipal selection must contain one feature.")

    provenance = measurement["provenance"] if measurement else {}
    for row in provenance.get("boundary_files", []):
        if sha256(inputs / row["file"]) != row["sha256"]:
            raise ValueError(f"Boundary source hash mismatch for {row['file']}.")
    manifest = inputs / "hsy-files.json"
    manifest_hash = sha256(manifest)
    if measurement and manifest_hash != provenance["hsy_sources_sha256"]:
        raise ValueError("Land-cover manifest does not match the local measurement.")
    if assessment and measurement and digest(study_geometry) != measurement["boundary_sha256"]:
        raise ValueError("The workspace measurement refers to a different study boundary.")

    trees, classes = [], []
    for row in json.loads(manifest.read_bytes()):
        source = inputs / row["file"]
        if sha256(source) != row["sha256"]:
            raise ValueError(f"Land-cover source hash mismatch for {source.name}.")
        if not row["features"]:
            continue
        layer = QgsVectorLayer(str(source), source.stem, "ogr")
        if not layer.isValid() or layer.crs() != native or layer.featureCount() != row["features"]:
            raise ValueError(f"QGIS could not verify CRS and feature count for {source.name}.")
        fixed = processing.run(
            "native:fixgeometries",
            {
                "INPUT": layer,
                "METHOD": 0,
                "OUTPUT": "memory:",
            },
        )["OUTPUT"]
        clipped = processing.run(
            "native:clip",
            {
                "INPUT": fixed,
                "OVERLAY": boundary,
                "OUTPUT": "memory:",
            },
        )["OUTPUT"]
        if clipped.featureCount() == 0:
            continue
        dissolved = processing.run(
            "native:dissolve",
            {
                "INPUT": clipped,
                "FIELD": [],
                "OUTPUT": "memory:",
            },
        )["OUTPUT"]
        geometry = next(dissolved.getFeatures()).geometry()
        classes.append(geometry)
        if source.name.startswith("maanpeite_puusto_"):
            trees.append(geometry)

    transform = QgsCoordinateTransform(
        native, QgsCoordinateReferenceSystem("EPSG:3035"), QgsProject.instance()
    )

    def square_metres(geometry):
        if geometry.isEmpty():
            return 0.0
        if int(geometry.transform(transform)) != 0:
            raise ValueError("QGIS could not project the analysis geometry.")
        return geometry.area()

    areas = {
        "boundary_area_m2": square_metres(next(boundary.getFeatures()).geometry()),
        "classified_area_m2": square_metres(QgsGeometry.unaryUnion(classes)),
        "mapped_tree_canopy_area_m2": square_metres(QgsGeometry.unaryUnion(trees)),
    }
    result = {
        "qgis": Qgis.QGIS_VERSION,
        "method": (
            ("" if assessment else "native:extractbyexpression, ")
            + "native:reprojectlayer, native:fixgeometries (linework), native:clip, native:dissolve and QgsGeometry.area in EPSG:3035"
        ),
        "areas_m2": areas,
    }
    if args.areas_only:
        result["hsy_sources_sha256"] = manifest_hash
        if assessment:
            result["boundary_sha256"] = digest(study_geometry)
    else:
        differences = {key: abs(areas[key] - measurement[key]) for key in AREA_FIELDS}
        result.update(
            measurement_sha256=digest(
                {key: value for key, value in measurement.items() if key != "qgis_verification"}
            )
            if assessment
            else sha256(measurement_file),
            differences_m2=differences,
            tolerance_m2=TOLERANCE_M2,
            agrees=all(delta <= TOLERANCE_M2 for delta in differences.values()),
        )
    output = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    path = args.output or case / (
        "qgis-areas.json" if args.areas_only else "qgis-verification.json"
    )
    path.write_text(output, encoding="utf-8")
    print(output, end="")
    return 0 if args.areas_only or result["agrees"] else 1


if __name__ == "__main__":
    sys.exit(main())
