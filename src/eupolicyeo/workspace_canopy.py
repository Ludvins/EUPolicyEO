"""Measure Copernicus Tree Cover Density inside an analyst-supplied boundary."""

import math
import re
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .storage import digest, file_hash, json_bytes

TREE_COVER_COLLECTION = "cdse:clms_vlcc_tree-cover-density_europe_10m_yearly_v1"
GRID_METRES = 10
OUTSIDE = 255
MAX_CELLS = 25_000_000
BOUNDARY_LIMIT = 2_000_000
PRODUCT_SPEC = (
    "https://land.copernicus.eu/en/technical-library/"
    "validation-report-tree-cover-density-2024/%40%40download/file"
)
METHOD = (
    "Project the GeoJSON boundary to EPSG:3035 and select native 10 m cells by their centres. "
    "Treat values 0–100 as canopy percentages and exclude outside-area code 255. "
    "For overlapping tiles, use the first valid value in item ID order. "
    "Multiply each valid cell's canopy fraction by its 100 m² area and sum. "
    "Calculate canopy percentage over valid cells and pixel coverage over all selected cells."
)


class Boundary(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    label: str = Field(min_length=1, max_length=160)
    source_url: str = Field("", max_length=2000)
    geometry: dict

    @model_validator(mode="after")
    def normalize(self):
        if self.source_url:
            url = urlsplit(self.source_url)
            if url.scheme != "https" or not url.hostname or url.username or url.password:
                raise ValueError("Use an HTTPS source link for the boundary.")
        self.geometry = _polygon(self.geometry)
        return self

    @property
    def bounds(self):
        from shapely.geometry import shape

        return shape(self.geometry).bounds


def _polygon(document: dict) -> dict:
    try:
        from shapely import force_2d, get_coordinates, normalize, union_all
        from shapely.errors import ShapelyError
        from shapely.geometry import mapping, shape
    except ImportError as exc:
        raise ValueError("Install the local geo extra to use GeoJSON boundaries.") from exc
    if len(json_bytes(document)) > BOUNDARY_LIMIT:
        raise ValueError("Boundary must be at most 2 MB.")
    geometry_type = document.get("type")
    if "crs" in document:
        raise ValueError("Export the GeoJSON in WGS 84 longitude and latitude.")
    if geometry_type == "FeatureCollection":
        features = document.get("features")
        if not isinstance(features, list) or any(
            not isinstance(feature, dict) or feature.get("type") != "Feature"
            for feature in features
        ):
            raise ValueError("The GeoJSON feature collection is invalid.")
        geometries = [feature.get("geometry") for feature in features]
    elif geometry_type == "Feature":
        geometries = [document.get("geometry")]
    else:
        geometries = [document]
    if not geometries or any(
        not isinstance(geometry, dict)
        or geometry.get("type") not in {"Polygon", "MultiPolygon"}
        or "crs" in geometry
        for geometry in geometries
    ):
        raise ValueError("Use a GeoJSON Polygon or MultiPolygon boundary.")
    try:
        polygons = [force_2d(shape(geometry)) for geometry in geometries]
        if any(polygon.is_empty or not polygon.is_valid for polygon in polygons):
            raise ValueError("Boundary polygons must be non-empty and topologically valid.")
        boundary = union_all(polygons)
    except (ShapelyError, TypeError, KeyError, IndexError) as exc:
        raise ValueError("The GeoJSON polygon coordinates are invalid.") from exc
    positions = get_coordinates(boundary)
    west, south, east, north = boundary.bounds
    if (
        not np.isfinite(positions).all()
        or not (-180 <= west < east <= 180 and -90 <= south < north <= 90)
        or east - west >= 180
    ):
        raise ValueError("Use valid WGS 84 coordinates for one local reporting boundary.")
    return mapping(normalize(boundary))


def canopy_baseline(boundary: Boundary, coverage: dict, directory: Path, year: int) -> dict:
    if (
        coverage.get("status") != "overlap_found"
        or coverage.get("limited")
        or not coverage.get("items")
    ):
        raise ValueError(
            "Run a complete Copernicus item check before calculating the canopy baseline."
        )
    import rasterio
    from rasterio.errors import RasterioError
    from rasterio.features import geometry_mask
    from rasterio.merge import merge
    from rasterio.warp import transform_bounds, transform_geom
    from shapely.geometry import shape

    try:
        projected = transform_geom("EPSG:4326", "EPSG:3035", boundary.geometry)
    except RasterioError as exc:
        raise ValueError("The boundary cannot be represented on the Copernicus grid.") from exc
    polygon = shape(projected)
    if polygon.is_empty or not polygon.is_valid or not math.isfinite(polygon.area):
        raise ValueError("The boundary cannot be represented on the Copernicus grid.")
    west, south, east, north = polygon.bounds
    bounds = (
        math.floor(west / GRID_METRES) * GRID_METRES,
        math.floor(south / GRID_METRES) * GRID_METRES,
        math.ceil(east / GRID_METRES) * GRID_METRES,
        math.ceil(north / GRID_METRES) * GRID_METRES,
    )
    if (bounds[2] - bounds[0]) * (bounds[3] - bounds[1]) > MAX_CELLS * GRID_METRES**2:
        raise ValueError("Use a smaller area for the local canopy calculation.")

    rasters = []
    with ExitStack() as stack:
        datasets = []
        for item in sorted(coverage["items"], key=lambda row: row["id"]):
            item_id = item["id"]
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,180}", item_id):
                raise ValueError("The Copernicus item ID cannot be used as a raster filename.")
            start = datetime.fromisoformat(item["start"]).astimezone(UTC)
            end = datetime.fromisoformat(item["end"]).astimezone(UTC)
            if (start.year, end.year) != (year, year):
                raise ValueError(
                    "The checked items must belong to the assessment's reference year."
                )
            path = directory / f"{item_id}.tif"
            if not path.is_file():
                raise FileNotFoundError(f"Add {path.name} to the workspace raster directory.")
            dataset = stack.enter_context(rasterio.open(path, driver="GTiff"))
            transform = dataset.transform
            if (
                dataset.crs is None
                or dataset.crs.to_epsg() != 3035
                or dataset.count != 1
                or dataset.dtypes[0] != "uint8"
                or (transform.a, transform.b, transform.d, transform.e) != (10, 0, 0, -10)
                or transform.c % GRID_METRES
                or transform.f % GRID_METRES
                or dataset.nodata not in (None, OUTSIDE)
            ):
                raise ValueError(f"{path.name} must use the native Copernicus 10 m byte grid.")
            observed = transform_bounds(dataset.crs, "EPSG:4326", *dataset.bounds)
            if len(item["bbox_parts"]) != 1 or any(
                abs(actual - expected) > 0.002
                for actual, expected in zip(observed, item["bbox_parts"][0], strict=True)
            ):
                raise ValueError(
                    f"{path.name} does not match the checked Copernicus item envelope."
                )
            datasets.append(dataset)
            rasters.append(
                {
                    "item_id": item_id,
                    "file": path.name,
                    "sha256": file_hash(path),
                    "source_url": item["source_url"],
                }
            )
        values, grid = merge(
            datasets, bounds=bounds, res=GRID_METRES, nodata=OUTSIDE, method="first"
        )
    inside = geometry_mask([projected], values.shape[1:], grid, invert=True)
    selected = values[0][inside]
    if not selected.size or np.any((selected > 100) & (selected != OUTSIDE)):
        raise ValueError("The selected cells do not match the Tree Cover Density coding.")
    valid = selected[selected <= 100]
    canopy_m2 = int(valid.sum(dtype=np.uint64))
    coverage_percent = 100 * valid.size / selected.size
    return {
        "year": year,
        "collection_id": TREE_COVER_COLLECTION,
        "boundary_sha256": digest(json_bytes(boundary.geometry)),
        "boundary_area_m2": polygon.area,
        "selected_cells": selected.size,
        "selected_area_m2": selected.size * GRID_METRES**2,
        "valid_cells": valid.size,
        "valid_area_m2": valid.size * GRID_METRES**2,
        "coverage_percent": coverage_percent,
        "canopy_area_m2": canopy_m2 if valid.size else None,
        "canopy_percent_valid_area": canopy_m2 / valid.size if valid.size else None,
        "rasters": rasters,
        "item_check_at": coverage.get("checked_at"),
        "method": METHOD,
        "product_spec": PRODUCT_SPEC,
        "limitations": (
            "The result applies to the supplied boundary. Pixel-centre selection approximates edge "
            "areas. Missing cells contribute to the coverage denominator and are excluded from the "
            "canopy percentage. No canopy is extrapolated to missing areas."
        ),
        "software": {"rasterio": rasterio.__version__, "gdal": rasterio.__gdal_version__},
    }
