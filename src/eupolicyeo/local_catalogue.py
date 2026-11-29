"""Local-only collection supplements from the publisher's registered DOI records."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .geometry import bboxes
from .schemas import EOCollection, Interval, Provenance
from .settings import artifacts
from .storage import digest, file_hash, read_json, write_bytes, write_json

_DOI = re.compile(r"10\.2909/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_MAX_BYTES = 2_000_000
_PUBLISHER = "Copernicus Land Monitoring Service"


def _root() -> Path:
    return artifacts() / "workspace" / "catalogue" / "clms"


def _url(doi: str) -> str:
    if not _DOI.fullmatch(doi):
        raise ValueError("Expected a registered EEA dataset DOI beginning with 10.2909")
    return "https://api.datacite.org/dois/" + doi


def _product_url(url: str) -> str:
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.netloc != "land.copernicus.eu"
        or not parts.path.startswith("/en/products/")
        or parts.query
        or parts.fragment
    ):
        raise ValueError("Expected a Copernicus Land Monitoring Service product page")
    return url


def _record(body: bytes, entry: dict, snapshot: str) -> EOCollection:
    attributes = json.loads(body)["data"]["attributes"]
    doi = entry["doi"]
    if (
        attributes["doi"].lower() != doi
        or attributes["publisher"] != _PUBLISHER
        or attributes["types"]["resourceTypeGeneral"] != "Dataset"
    ):
        raise ValueError("DOI metadata does not match the declared CLMS dataset")
    title = next(
        (item["title"] for item in attributes["titles"] if item.get("lang") in {"eng", "en"}),
        attributes["titles"][0]["title"],
    )
    description = next(
        (
            item["description"]
            for item in attributes.get("descriptions", [])
            if item["descriptionType"] == "Abstract"
        ),
        None,
    )
    flags: list[str] = ["local_provider_supplement"]
    values = [
        [
            box[key]
            for key in (
                "westBoundLongitude",
                "southBoundLatitude",
                "eastBoundLongitude",
                "northBoundLatitude",
            )
        ]
        for item in attributes.get("geoLocations", [])
        if (box := item.get("geoLocationBox"))
    ]
    spatial = bboxes(values, flags)
    resolution = re.search(r"\(raster (\d+(?:\.\d+)?)\s*m\)", title, re.I)
    years = set(re.findall(r"\breference year (20\d{2})\b", description or "", re.I))
    intervals: list[Interval] = []
    if len(years) == 1:
        year = int(years.pop())
        if str(year) in title:
            intervals.append(
                Interval(
                    start=datetime(year, 1, 1, tzinfo=UTC),
                    end=datetime(year, 12, 31, 23, 59, 59, tzinfo=UTC),
                )
            )
            flags.append("nominal_reference_year_only")
    return EOCollection(
        id="clms:" + doi,
        title=title,
        description=description,
        provider=_PUBLISHER,
        keywords=[row["subject"] for row in attributes.get("subjects", []) if row.get("subject")],
        bbox_parts=spatial,
        spatial_resolution_m=float(resolution[1]) if resolution else None,
        intervals=intervals,
        access_urls=["https://doi.org/" + doi, _url(doi)],
        metadata_quality_flags=flags,
        provenance=Provenance(
            source="clms",
            source_id=doi,
            source_url=_product_url(entry["product_url"]),
            retrieved_at=entry["retrieved_at"],
            raw_sha256=entry["sha256"],
            snapshot_id=snapshot,
            revision=attributes.get("updated"),
        ),
    )


def import_clms(dois: list[str], product_url: str) -> dict:
    if not 1 <= len(dois) <= 20:
        raise ValueError("Supply from one to twenty dataset DOIs")
    product_url = _product_url(product_url)
    root = _root()
    manifest = root / "manifest.json"
    previous = read_json(manifest) if manifest.exists() else {"records": {}}
    records = dict(previous["records"])
    captured = []
    with httpx.Client(timeout=15, follow_redirects=False) as client:
        for doi in sorted({item.strip().lower() for item in dois}):
            url = _url(doi)
            with client.stream(
                "GET", url, headers={"Accept": "application/vnd.api+json"}
            ) as response:
                response.raise_for_status()
                if "json" not in response.headers.get("content-type", ""):
                    raise ValueError("DataCite did not return JSON metadata")
                body = bytearray()
                for block in response.iter_bytes():
                    body.extend(block)
                    if len(body) > _MAX_BYTES:
                        raise ValueError("DataCite metadata exceeded the download budget")
                entry = {
                    "doi": doi,
                    "metadata_url": url,
                    "product_url": product_url,
                    "retrieved_at": datetime.now(UTC).isoformat(),
                    "sha256": digest(bytes(body)),
                    "status": response.status_code,
                }
            candidate = _record(bytes(body), entry, "local-capture")
            existing = previous["records"].get(doi, {})
            if (
                existing.get("sha256") == entry["sha256"]
                and existing.get("product_url") == product_url
            ):
                entry = previous["records"][doi]
            target = root / (entry["sha256"] + ".json")
            if not target.exists():
                # Keep the exact response bytes for provenance and replay.
                write_bytes(target, bytes(body))
            records[doi] = entry
            captured.append({"id": candidate.id, "title": candidate.title, **entry})
    write_json(manifest, {"schema_version": 1, "records": records})
    return {"records": captured, "total": len(records)}


def local_collections(snapshot: str) -> list[EOCollection]:
    root = _root()
    manifest = root / "manifest.json"
    if not manifest.exists():
        return []
    report = read_json(manifest)
    if report.get("schema_version") != 1:
        raise ValueError("Unsupported local CLMS manifest")
    result = []
    for doi, entry in sorted(report["records"].items()):
        sha = entry["sha256"]
        if not re.fullmatch(r"[0-9a-f]{64}", sha) or entry["metadata_url"] != _url(doi):
            raise ValueError("Invalid provenance in local CLMS manifest")
        path = root / (sha + ".json")
        if path.is_symlink() or file_hash(path) != sha:
            raise ValueError("Archived CLMS DOI response failed its checksum")
        result.append(_record(path.read_bytes(), entry, snapshot))
    return result
