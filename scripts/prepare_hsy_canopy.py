"""Archive the public HSY 2024 vector layers for a WGS 84 study boundary."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx
from rasterio.warp import transform_geom
from shapely.geometry import shape

from eupolicyeo.storage import file_hash, read_json, write_json
from eupolicyeo.workspace_canopy import Boundary
from eupolicyeo.workspace_hsy import FILES, HSY_WFS, NATIVE

MAX_LAYER_BYTES = 256 * 1024**2


def fetch_layer(client, inputs: Path, name: str, bbox: str) -> dict:
    params = {
        "service": "WFS",
        "version": "1.0.0",
        "request": "GetFeature",
        "typeName": "asuminen_ja_maankaytto:" + name.removesuffix(".geojson"),
        "srsName": NATIVE,
        "bbox": bbox,
        "outputFormat": "application/json",
    }
    destination = inputs / name
    receipt_path = inputs / (name + ".receipt.json")
    request = client.build_request("GET", HSY_WFS, params=params)
    if destination.is_file() and receipt_path.is_file():
        receipt = read_json(receipt_path)
        if receipt["url"] == str(request.url) and receipt["sha256"] == file_hash(destination):
            return receipt
    with NamedTemporaryFile(dir=inputs, delete=False) as stream:
        staged = Path(stream.name)
        try:
            with client.stream("GET", HSY_WFS, params=params) as response:
                response.raise_for_status()
                size = 0
                for block in response.iter_bytes():
                    size += len(block)
                    if size > MAX_LAYER_BYTES:
                        raise ValueError(
                            f"{name} exceeds the archive limit. Prepare a smaller study area."
                        )
                    stream.write(block)
            stream.close()
            layer = json.loads(staged.read_bytes())
            counts = {
                key: layer[key] for key in ("totalFeatures", "numberMatched", "numberReturned")
            }
            count = len(layer["features"])
            if layer["type"] != "FeatureCollection" or any(
                value != count for value in counts.values()
            ):
                raise ValueError(f"HSY returned incomplete records for {name}.")
            receipt = {
                "layer": params["typeName"],
                "file": name,
                "url": str(request.url),
                "request_bbox": bbox,
                "features": count,
                "source_counts": counts,
                "bytes": size,
                "sha256": file_hash(staged),
                "http_status": response.status_code,
                "accessed_utc": datetime.now(UTC).isoformat(),
            }
            staged.replace(destination)
            write_json(receipt_path, receipt)
            print(f"{name}: HTTP {response.status_code}, {count:,} features", flush=True)
            return receipt
        finally:
            stream.close()
            staged.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boundary", type=Path)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    boundary = Boundary(label=args.boundary.stem, geometry=read_json(args.boundary))
    west, south, east, north = shape(transform_geom("EPSG:4326", NATIVE, boundary.geometry)).bounds
    bbox = ",".join(
        map(
            str,
            [
                math.floor(west) - 10,
                math.floor(south) - 10,
                math.ceil(east) + 10,
                math.ceil(north) + 10,
                NATIVE,
            ],
        )
    )
    inputs = args.archive / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    manifest = inputs / "hsy-files.json"
    if manifest.is_file() and any(row["request_bbox"] != bbox for row in read_json(manifest)):
        parser.error("Choose a new archive directory for a different study area.")
    with httpx.Client(timeout=120, headers={"User-Agent": "EUPolicyEO-canopy"}) as client:
        with ThreadPoolExecutor(max_workers=3) as pool:
            rows = list(
                pool.map(lambda name: fetch_layer(client, inputs, name, bbox), sorted(FILES))
            )
    write_json(manifest, rows)


if __name__ == "__main__":
    main()
