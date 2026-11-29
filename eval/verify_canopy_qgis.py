"""Recompute a single-tile EUPolicyEO canopy result using QGIS Processing."""

import argparse
import json
import math
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boundary", type=Path)
    parser.add_argument("raster", type=Path)
    parser.add_argument("--compare", type=Path, help="Workspace JSON export to compare")
    args = parser.parse_args()
    from osgeo import gdal
    from qgis.core import (
        Qgis,
        QgsApplication,
        QgsCoordinateReferenceSystem,
        QgsRasterLayer,
        QgsVectorLayer,
    )

    QgsApplication.setPrefixPath("/usr", True)
    qgis = QgsApplication([], False)
    qgis.initQgis()
    sys.path.insert(0, "/usr/share/qgis/python/plugins")
    import processing
    from processing.core.Processing import Processing

    Processing.initialize()
    boundary = QgsVectorLayer(str(args.boundary), "Boundary", "ogr")
    raster = QgsRasterLayer(str(args.raster), "Canopy")
    if not boundary.isValid() or not raster.isValid() or raster.crs().authid() != "EPSG:3035":
        parser.error("Provide valid boundary and native EPSG:3035 raster files.")
    if (raster.rasterUnitsPerPixelX(), raster.rasterUnitsPerPixelY()) != (10, 10):
        parser.error("Provide the native 10 m raster.")

    reprojected = processing.run(
        "native:reprojectlayer",
        {
            "INPUT": boundary,
            "TARGET_CRS": QgsCoordinateReferenceSystem("EPSG:3035"),
            "OUTPUT": "memory:",
        },
    )["OUTPUT"]
    region = processing.run("native:dissolve", {"INPUT": reprojected, "OUTPUT": "memory:"})[
        "OUTPUT"
    ]
    histogram = processing.run(
        "native:zonalhistogram",
        {
            "INPUT_RASTER": raster,
            "RASTER_BAND": 1,
            "INPUT_VECTOR": region,
            "COLUMN_PREFIX": "dn_",
            "OUTPUT": "memory:",
        },
    )["OUTPUT"]
    features = list(histogram.getFeatures())
    if len(features) != 1:
        parser.error("The dissolved boundary must yield one histogram.")
    feature = features[0]
    counts = {
        int(field.name()[3:]): int(feature[field.name()])
        for field in histogram.fields()
        if field.name().startswith("dn_")
        and field.name()[3:].isdigit()
        and int(field.name()[3:]) <= 100
    }

    extent = region.extent()
    west = math.floor(extent.xMinimum() / 10) * 10
    east = math.ceil(extent.xMaximum() / 10) * 10
    south = math.floor(extent.yMinimum() / 10) * 10
    north = math.ceil(extent.yMaximum() / 10) * 10
    with TemporaryDirectory() as temporary:
        mask = processing.run(
            "gdal:rasterize",
            {
                "INPUT": region,
                "BURN": 1,
                "UNITS": 1,
                "WIDTH": 10,
                "HEIGHT": 10,
                "EXTENT": f"{west},{east},{south},{north} [EPSG:3035]",
                "NODATA": 0,
                "DATA_TYPE": 0,
                "OUTPUT": str(Path(temporary) / "boundary-mask.tif"),
            },
        )["OUTPUT"]
        dataset = gdal.Open(mask)
        selected = int(dataset.ReadAsArray().sum())
        dataset = None
    if not selected:
        parser.error("The boundary contains no selected cell centres.")

    valid = sum(counts.values())
    canopy = sum(value * count for value, count in counts.items())
    result = {
        "qgis": Qgis.QGIS_VERSION,
        "method": "native:zonalhistogram and gdal:rasterize on the native 10 m grid",
        "selected_cells": selected,
        "valid_cells": valid,
        "coverage_percent": 100 * valid / selected,
        "canopy_area_m2": canopy if valid else None,
        "canopy_percent_valid_area": canopy / valid if valid else None,
    }
    if args.compare:
        expected = json.loads(args.compare.read_text(encoding="utf-8"))["canopy_baseline"]
        keys = ("selected_cells", "valid_cells", "canopy_area_m2")
        result["agrees_with_workspace"] = all(result[key] == expected[key] for key in keys)
    print(json.dumps(result, indent=2))
    if result.get("agrees_with_workspace") is False:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
