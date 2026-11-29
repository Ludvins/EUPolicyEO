"""Collect bounded Copernicus item evidence for a saved assessment."""

import re
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import quote

import httpx

from .geometry import boxes_overlap, interval_overlap, split_bbox
from .schemas import BBox, Constraints, Interval
from .settings import Config
from .sources import CDSE, Fetcher
from .storage import digest, json_bytes, read_json

PAGE_SIZE = 20
COVERAGE_SCOPE = (
    "Item checks use published footprints and reference dates. "
    "Check valid raster pixels and the reporting boundary before using the product."
)


def checkable_collection(identifier: str) -> bool:
    return re.fullmatch(r"cdse:[A-Za-z0-9_-]{1,160}", identifier) is not None


def _scoped_item(feature: dict, collection: str, bounds: BBox, scope: Constraints) -> dict:
    if (
        not isinstance(feature, dict)
        or feature.get("type") != "Feature"
        or feature.get("collection") != collection
    ):
        raise ValueError("Unexpected STAC item")
    identifier, bbox, props = (feature.get(key) for key in ("id", "bbox", "properties"))
    if (
        not isinstance(identifier, str)
        or identifier in {"", ".", ".."}
        or not isinstance(bbox, list)
        or len(bbox) not in (4, 6)
        or not all(type(value) in (int, float) for value in bbox)
        or not isinstance(props, dict)
    ):
        raise ValueError("Incomplete STAC item")
    parts = split_bbox(bbox)
    start, end = props.get("start_datetime"), props.get("end_datetime")
    if start is None and end is None:
        start = end = props.get("datetime")
    if not isinstance(start, str) or not isinstance(end, str):
        raise ValueError("Incomplete STAC observation dates")
    period = Interval(start=start, end=end)
    if (
        not any(boxes_overlap(bounds, part) for part in parts)
        or interval_overlap(period, scope.start, scope.end) is not True
    ):
        raise ValueError("Item envelope or dates lie outside the check")
    return {
        "id": identifier,
        "bbox_parts": parts,
        "start": period.start.isoformat(),
        "end": period.end.isoformat(),
        "source_url": f"{CDSE}/{collection}/items/{quote(identifier, safe='')}",
    }


def _covers_boundary(geometry: object, boundary: dict) -> bool:
    try:
        from shapely.errors import ShapelyError
        from shapely.geometry import shape
    except ImportError:
        return False

    if not isinstance(geometry, dict) or geometry.get("type") not in {"Polygon", "MultiPolygon"}:
        return False
    try:
        footprint = shape(geometry)
        if footprint.is_empty or not footprint.is_valid:
            return False
        west, south, east, north = footprint.bounds
        return (
            -180 <= west < east <= 180
            and -90 <= south < north <= 90
            and east - west < 180
            and footprint.covers(shape(boundary))
        )
    except (ShapelyError, KeyError, TypeError, ValueError, IndexError):
        return False


def check_copernicus_items(
    identifier: str, scope: Constraints, client: httpx.Client, *, boundary: dict | None = None
) -> dict:
    if not checkable_collection(identifier) or not (scope.bbox and scope.start and scope.end):
        raise ValueError("A Copernicus collection, bounds and both dates are required")
    collection = identifier.removeprefix("cdse:")
    iso_start = scope.start.astimezone(UTC).isoformat().replace("+00:00", "Z")
    iso_end = scope.end.astimezone(UTC).isoformat().replace("+00:00", "Z")
    items = {}
    full_coverage = set()
    limited = False
    cfg = Config(timeout_seconds=6, retries=0, source_budget_seconds=10)
    with TemporaryDirectory() as directory:
        fetcher = Fetcher(Path(directory), cfg, client)
        fetcher.deadline = monotonic() + cfg.source_budget_seconds
        for bounds in split_bbox(scope.bbox):
            path, _ = fetcher.fetch(
                "cdse",
                f"{CDSE}/{collection}/items",
                params={
                    "bbox": ",".join(map(str, bounds)),
                    "datetime": f"{iso_start}/{iso_end}",
                    "limit": PAGE_SIZE,
                },
            )
            payload = read_json(path)
            if (
                not isinstance(payload, dict)
                or payload.get("type") != "FeatureCollection"
                or not isinstance(payload.get("features"), list)
                or not isinstance(payload.get("links"), list)
            ):
                raise ValueError("Expected a STAC FeatureCollection")
            features = payload["features"]
            limited |= len(features) > PAGE_SIZE or any(
                isinstance(link, dict) and link.get("rel") == "next" for link in payload["links"]
            )
            for feature in features[:PAGE_SIZE]:
                try:
                    item = _scoped_item(feature, collection, bounds, scope)
                except ValueError:
                    limited = True
                    continue
                items[item["id"]] = item
                if (
                    boundary is not None
                    and datetime.fromisoformat(item["start"]) <= scope.start
                    and datetime.fromisoformat(item["end"]) >= scope.end
                    and _covers_boundary(feature.get("geometry"), boundary)
                ):
                    full_coverage.add(item["id"])
        pages = fetcher.pages

    verified_footprint = None
    if items:
        status = "overlap_found"
        noun = "item envelope overlaps" if len(items) == 1 else "item envelopes overlap"
        detail = f"{len(items)} Copernicus {noun} the selected area and observation period."
        if full_coverage and not limited:
            matched_item = min(full_coverage)
            verified_footprint = {
                "item_id": matched_item,
                "boundary_sha256": digest(json_bytes(boundary)),
            }
            detail = "A published Copernicus item footprint covers the entire study boundary for the selected reference period."
    elif limited:
        status = "inconclusive"
        detail = "The checked sample yielded no verifiable item overlap."
    else:
        status = "no_overlap_found"
        detail = "Copernicus returned no matching items for the selected area and dates."
    if limited:
        detail += " Additional or unverifiable items were omitted."
    return {
        "collection_id": identifier,
        "status": status,
        "detail": detail,
        "limitation": COVERAGE_SCOPE,
        "checked_at": pages[-1].retrieved_at.isoformat(),
        "scope": {"bbox": scope.bbox, "start": iso_start, "end": iso_end},
        "limited": limited,
        "verified_footprint": verified_footprint,
        "items": list(items.values()),
        "queries": [{"url": page.url, "sha256": page.sha256} for page in pages],
    }
