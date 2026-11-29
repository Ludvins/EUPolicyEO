"""Local, source-linked assessments and their immutable saved evidence."""

import csv
import io
import json
import logging
import math
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Literal
from urllib.parse import quote, urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .generation import GenerationError, Ollama
from .geometry import compatibility
from .legal_search import article20_profile
from .local_index import LocalIndexes
from .local_search import SelectiveHybrid
from .local_translation import TranslationUnavailable, load_local_translator
from .schemas import (
    Constraints,
    Corpus,
    EOCollection,
    EvidenceUse,
    RankedCandidate,
    RecommendationQuery,
    SearchQuery,
)
from .settings import artifacts
from .storage import digest, json_bytes, read_json
from .suitability import PROVIDER_CHECKS, sampled_items
from .workspace_brief import brief_needs_refresh, build_workspace_brief
from .workspace_canopy import TREE_COVER_COLLECTION, Boundary, canopy_baseline
from .workspace_coverage import check_copernicus_items, checkable_collection
from .workspace_hsy import AREA_FIELDS, OBSERVATION_YEAR, measure_hsy

Status = Literal["meets", "partial", "fails", "unknown"]
PRIORITY = ("fails", "unknown", "partial", "meets")
LOG = logging.getLogger(__name__)
HABITAT_SECTION = "32024R1991:eng:20:1:a"
_HABITAT_CONTEXT = {
    "cdse:clms_urban-atlas_land-cover-use-change_europe_V010ha_vector_static_v01": EvidenceUse(
        role="supporting_context",
        note="Maps land-cover and land-use transitions from 2018 to 2021 in covered European functional urban areas. Compare the transitions with Annex habitat inventories and condition observations.",
        source_url="https://stac.dataspace.copernicus.eu/v1/collections/clms_urban-atlas_land-cover-use-change_europe_V010ha_vector_static_v01",
    ),
    "cmr:C1214155224-SCIOPS": EvidenceUse(
        role="supporting_context",
        note="Uses CORINE land-cover classes to assess vegetation-related susceptibility to desertification. The record does not establish repeated observations of habitat condition.",
        source_url="https://cmr.earthdata.nasa.gov/search/collections.umm_json?concept_id=C1214155224-SCIOPS",
    ),
}


class AssessmentInput(RecommendationQuery):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=120)
    allow_context: bool = False
    max_resolution_m: float | None = Field(None, gt=0, allow_inf_nan=False)
    boundary: Boundary | None = None
    top_k: int = Field(10, ge=1, le=20)

    @model_validator(mode="after")
    def use_boundary_bounds(self):
        if self.boundary:
            self.bbox = self.boundary.bounds
        return self


class SaveInput(BaseModel, extra="forbid"):
    assessment_id: str = Field(pattern=r"^[0-9a-f]{24}$")
    inputs: AssessmentInput


class HsyCanopyInput(BaseModel, extra="forbid"):
    archive: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,100}$")


class HsyQgisReceipt(BaseModel, extra="forbid", allow_inf_nan=False):
    qgis: str = Field(min_length=1, max_length=120)
    method: str = Field(min_length=1, max_length=1000)
    measurement_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    areas_m2: dict[str, float]
    differences_m2: dict[str, float]
    tolerance_m2: Literal[1.0]
    agrees: bool


class ProjectReviewInput(BaseModel, extra="forbid", str_strip_whitespace=True):
    query: str = Field(min_length=1, max_length=2000)
    index_id: str = Field(min_length=1, max_length=128)
    evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    note: str = Field("", max_length=1000)


class Criterion(BaseModel):
    name: str
    status: Status
    detail: str
    source_url: str


def screen(
    result: RankedCandidate,
    collection: EOCollection,
    inputs: AssessmentInput,
    provider_checks: dict,
    *,
    habitat: bool = False,
) -> dict:
    source = collection.provenance.source_url
    use = result.evidence_use
    contribution: Status = "unknown"
    detail = "The indexed record has no source-checked measurement or supporting role for this provision."
    if use and use.role == "direct_measurement":
        contribution, detail = "meets", use.note
    elif use and use.role == "supporting_context":
        contribution = "meets" if inputs.allow_context and not habitat else "partial"
        detail = f"Supporting context. {use.note}"
    checks = [
        Criterion(
            name="Contribution",
            status=contribution,
            detail=detail,
            source_url=use.source_url if use else source,
        )
    ]
    if inputs.max_resolution_m is not None:
        resolution = collection.spatial_resolution_m
        status: Status = "unknown"
        detail = "The catalogue has no usable grid spacing in metres."
        if resolution is not None:
            status = "meets" if resolution <= inputs.max_resolution_m else "fails"
            detail = (
                f"{resolution:g} m grid spacing against a maximum of {inputs.max_resolution_m:g} m."
            )
        checks.append(
            Criterion(name="Spatial resolution", status=status, detail=detail, source_url=source)
        )
    observations = [
        row
        for row in sampled_items(
            collection.id, inputs.bbox, provider_checks, reuse_intersections=True
        )
        if (not inputs.start or inputs.start <= datetime(row["year"], 1, 1, tzinfo=UTC))
        and (not inputs.end or inputs.end >= datetime(row["year"], 12, 31, 23, 59, 59, tzinfo=UTC))
    ]
    if inputs.bbox:
        spatial = compatibility(collection, Constraints(bbox=inputs.bbox))
        if spatial == "compatible" and (-180, -90, 180, 90) in (collection.bbox_parts or []):
            spatial = "unknown"
        status, detail = {
            "compatible": (
                "partial",
                "Catalogue bounds intersect the area. Check observation footprints for coverage.",
            ),
            "incompatible": ("fails", "Catalogue bounds lie outside the selected area."),
            "unknown": (
                "unknown",
                "The catalogue does not establish coverage of the selected area.",
            ),
        }[spatial]
        observation_source = source
        if observations and spatial != "incompatible":
            observed = sum(len(row["items"]) for row in observations)
            status, detail = (
                "partial",
                (
                    f"{observed} sampled STAC item envelopes intersect the assessment area. "
                    "Check valid pixels and coverage of the reporting boundaries."
                ),
            )
            observation_source = observations[-1]["url"]
        checks.append(
            Criterion(name="Area", status=status, detail=detail, source_url=observation_source)
        )
    if inputs.start or inputs.end:
        status, detail = {
            "compatible": (
                "partial",
                "Catalogue dates overlap. Individual observations and cadence still need checking.",
            ),
            "incompatible": (
                "fails",
                "The documented observation intervals are outside these dates.",
            ),
            "unknown": ("unknown", "The catalogue does not establish overlap with these dates."),
        }[compatibility(collection, Constraints(start=inputs.start, end=inputs.end))]
        checks.append(Criterion(name="Dates", status=status, detail=detail, source_url=source))
    statuses = {check.status for check in checks}
    return {
        "candidate": result.model_dump(mode="json"),
        "overall": next(status for status in PRIORITY if status in statuses),
        "criteria": [criterion.model_dump(mode="json") for criterion in checks],
        "observation_sample": (
            {"captured_at": provider_checks["captured_at"], "years": observations}
            if observations
            else None
        ),
    }


def apply_item_coverage(record: dict, coverage: dict) -> None:
    for row in record["collections"]:
        report = coverage.get(row["candidate"]["id"])
        if not report or not (footprint := report.get("verified_footprint")):
            continue
        item = next(item for item in report["items"] if item["id"] == footprint["item_id"])
        details = {
            "Area": "The published Copernicus item footprint contains the full study boundary. Valid pixels require a raster check.",
            "Dates": "The item’s published reference period contains the full selected date range.",
        }
        for criterion in row["criteria"]:
            if criterion["name"] in details:
                criterion.update(
                    status="meets", detail=details[criterion["name"]], source_url=item["source_url"]
                )
        statuses = {criterion["status"] for criterion in row["criteria"]}
        row["overall"] = next(status for status in PRIORITY if status in statuses)
        row["coverage_level"] = "item_footprint"
    record["collections"].sort(key=lambda row: -PRIORITY.index(row["overall"]))


class WorkspaceStore:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS assessments (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, saved_at TEXT NOT NULL,
                    snapshot_id TEXT NOT NULL, body TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS briefs (
                    assessment_id TEXT PRIMARY KEY, body TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS reviewed_projects (
                    assessment_id TEXT NOT NULL REFERENCES assessments(id),
                    project_id TEXT NOT NULL, pinned_at TEXT NOT NULL, body TEXT NOT NULL,
                    PRIMARY KEY (assessment_id, project_id)
                )"""
            )

            db.execute(
                """CREATE TABLE IF NOT EXISTS copernicus_coverage (
                    assessment_id TEXT NOT NULL REFERENCES assessments(id),
                    collection_id TEXT NOT NULL, body TEXT NOT NULL,
                    PRIMARY KEY (assessment_id, collection_id)
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS canopy_baselines (
                    assessment_id TEXT PRIMARY KEY REFERENCES assessments(id), body TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS hsy_canopy (
                    assessment_id TEXT PRIMARY KEY REFERENCES assessments(id),
                    body TEXT NOT NULL, verification TEXT
                )"""
            )

    def get(self, identifier: str) -> dict:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT body, saved_at FROM assessments WHERE id = ?", (identifier,)
            ).fetchone()
            if row is None:
                raise HTTPException(404, "Saved assessment not found.")
            brief = db.execute(
                "SELECT body FROM briefs WHERE assessment_id = ?", (identifier,)
            ).fetchone()
            projects = [
                {**json.loads(body), "pinned_at": pinned_at}
                for body, pinned_at in db.execute(
                    """SELECT body, pinned_at FROM reviewed_projects WHERE assessment_id = ?
                    ORDER BY pinned_at, project_id""",
                    (identifier,),
                )
            ]
            coverage = {
                collection: json.loads(body)
                for collection, body in db.execute(
                    """SELECT collection_id, body FROM copernicus_coverage
                    WHERE assessment_id = ? ORDER BY collection_id""",
                    (identifier,),
                )
            }
            baseline = db.execute(
                "SELECT body FROM canopy_baselines WHERE assessment_id = ?", (identifier,)
            ).fetchone()
            hsy = db.execute(
                "SELECT body, verification FROM hsy_canopy WHERE assessment_id = ?", (identifier,)
            ).fetchone()
        result = {**json.loads(row[0]), "saved_at": row[1], "reviewed_projects": projects}
        additional = {}
        if coverage:
            additional["copernicus_coverage"] = coverage
            apply_item_coverage(result, coverage)
        if baseline:
            additional["canopy_baseline"] = json.loads(baseline[0])
        if hsy:
            additional["hsy_canopy"] = json.loads(hsy[0])
            if hsy[1]:
                additional["hsy_canopy"]["qgis_verification"] = json.loads(hsy[1])
        result.update(additional)
        if brief:
            saved_brief = {**json.loads(brief[0]), "reviewed_projects": projects, **additional}
            if saved_brief.get("protocol") and brief_needs_refresh(result, saved_brief):
                saved_brief["needs_refresh"] = True
            result["brief"] = saved_brief
        return result

    def save_canopy_baseline(self, identifier: str, baseline: dict) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute(
                """INSERT INTO canopy_baselines VALUES (?, ?)
                ON CONFLICT(assessment_id) DO UPDATE SET body = excluded.body""",
                (identifier, json_bytes(baseline).decode("utf-8")),
            )

    def save_hsy_canopy(self, identifier: str, result: dict) -> dict:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute(
                """INSERT INTO hsy_canopy (assessment_id, body) VALUES (?, ?)
                ON CONFLICT(assessment_id) DO UPDATE SET
                    verification = CASE WHEN hsy_canopy.body = excluded.body THEN hsy_canopy.verification END,
                    body = excluded.body""",
                (identifier, json_bytes(result).decode()),
            )
        return self.get(identifier)["hsy_canopy"]

    def save_hsy_verification(self, identifier: str, measurement: dict, receipt: dict) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            updated = db.execute(
                "UPDATE hsy_canopy SET verification = ? WHERE assessment_id = ? AND body = ?",
                (json_bytes(receipt).decode(), identifier, json_bytes(measurement).decode()),
            )
            if updated.rowcount != 1:
                raise HTTPException(
                    409, "The source measurement changed. Verify its current export."
                )

    def save_coverage(self, identifier: str, report: dict) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute(
                """INSERT INTO copernicus_coverage VALUES (?, ?, ?)
                ON CONFLICT(assessment_id, collection_id) DO UPDATE SET body = excluded.body""",
                (identifier, report["collection_id"], json_bytes(report).decode("utf-8")),
            )

    def pin_project(self, identifier: str, project: dict) -> dict:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute(
                """INSERT INTO reviewed_projects VALUES (?, ?, ?, ?)
                ON CONFLICT(assessment_id, project_id) DO UPDATE SET body = excluded.body""",
                (
                    identifier,
                    project["id"],
                    datetime.now(UTC).isoformat(),
                    json_bytes(project).decode(),
                ),
            )
        return self.get(identifier)

    def unpin_project(self, identifier: str, project_id: str) -> dict:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "DELETE FROM reviewed_projects WHERE assessment_id = ? AND project_id = ?",
                (identifier, project_id),
            )
        return self.get(identifier)

    def save_brief(self, identifier: str, brief: dict) -> dict:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                """INSERT INTO briefs VALUES (?, ?)
                ON CONFLICT(assessment_id) DO UPDATE SET body = excluded.body""",
                (identifier, json_bytes(brief).decode("utf-8")),
            )
        return self.get(identifier)["brief"]

    def save(self, record: dict) -> dict:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                """INSERT INTO assessments VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO NOTHING""",
                (
                    record["id"],
                    record["inputs"]["title"],
                    datetime.now(UTC).isoformat(),
                    record["version"]["snapshot_id"],
                    json_bytes(record).decode("utf-8"),
                ),
            )
        return self.get(record["id"])

    def recent(self) -> list[dict]:
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return [
                dict(row)
                for row in db.execute(
                    """SELECT id, title, saved_at, snapshot_id FROM assessments
                ORDER BY saved_at DESC LIMIT 100"""
                )
            ]


def _csv(record: dict) -> str:
    out = io.StringIO()
    table = csv.writer(out)

    def write(*cells: str):
        table.writerow(
            "'" + value
            if value.lstrip().startswith(("=", "+", "-", "@"))
            or value.startswith(("\t", "\r", "\n"))
            else value
            for value in cells
        )

    write("Collection", "Overall", "Criterion", "Status", "Evidence", "Source")
    for item in record["collections"]:
        for criterion in item["criteria"]:
            write(
                item["candidate"]["title"],
                item["overall"],
                criterion["name"],
                criterion["status"],
                criterion["detail"],
                criterion["source_url"],
            )
    return out.getvalue()


def _md(text: str) -> str:
    return re.sub(r"([\\`*_{}\[\]<>#|!])", r"\\\1", " ".join(text.split()))


def _link(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return ""
    return " [Source](<" + quote(url, safe=":/?&=#%@+;,~!$'()*[]") + ">)"


def _project_citation(result: dict) -> dict:
    evidence = result["evidence"]
    excerpts = [(evidence["field"], evidence["text"])]
    excerpts.extend(
        (criterion["field"], criterion["excerpt"])
        for criterion in result["criteria"]
        if criterion["field"] and criterion["excerpt"]
    )
    return {
        **{key: result[key] for key in ("id", "title", "source_url")},
        "excerpts": [{"field": field, "text": text} for field, text in dict.fromkeys(excerpts)],
    }


def _markdown(record: dict) -> str:
    inputs, evidence, version = (record[key] for key in ("inputs", "evidence", "version"))
    req = evidence["requirement"]
    lines = [
        "# " + _md(inputs["title"]),
        "",
        f"Assessment `{record['id']}` · Snapshot `{version['snapshot_id']}` · Build `{version['build_id']}`",
        "",
        "## Legal evidence",
        "",
        f"**{_md(req['section_id'])}**" + _link(evidence["section"]["provenance"]["source_url"]),
        "",
        "> " + _md(req["verbatim_evidence"]),
    ]
    if req["parent_evidence"]:
        lines.extend(["", "Lead-in", "", "> " + _md(req["parent_evidence"])])
    lines.extend(["", "## Analyst criteria", ""])
    if inputs["bbox"]:
        lines.append("- Bounds (west, south, east, north) " + ", ".join(map(str, inputs["bbox"])))
    if boundary := inputs.get("boundary"):
        lines.append("- Boundary " + _md(boundary["label"]) + _link(boundary["source_url"]))
    if inputs["start"] or inputs["end"]:
        lines.append(f"- Dates {inputs['start'] or 'open'} to {inputs['end'] or 'open'}")
    if inputs["max_resolution_m"]:
        lines.append(f"- Maximum grid spacing {inputs['max_resolution_m']:g} m")
    lines.extend(
        [
            "- Contribution "
            + (
                "supporting context allowed"
                if inputs["allow_context"]
                else "direct measurement required"
            ),
            "",
            "## EO products",
            "",
        ]
    )
    for row in record["collections"]:
        candidate = row["candidate"]
        rating = row["overall"].title()
        if row.get("coverage_level") == "item_footprint" and row["overall"] == "meets":
            rating = "Meets at item level"
        lines.extend(
            [
                f"### {_md(candidate['title'])}",
                "",
                f"**{rating}**" + _link(candidate["source_url"]),
                "",
            ]
        )
        lines.extend(
            f"- {criterion['name']} · {criterion['status'].title()} · {_md(criterion['detail'])}"
            + _link(criterion["source_url"])
            for criterion in row["criteria"]
        )
        lines.append("")
    if not record["collections"]:
        lines.extend(["No EO collections were returned.", ""])
    lines.extend(["## Research projects", "", "Search leads for review.", ""])
    for project in record["projects"]:
        lines.append(
            f"- {_md(project['title'])} · {_md(project['evidence'])}" + _link(project["source_url"])
        )
    if not record["projects"]:
        lines.append("No research projects were returned.")
    lines.extend(["", _md(record["limitation"]), ""])
    if brief := record.get("brief"):
        lines.extend(["## Evidence brief", ""])
        if brief["model"]:
            lines.extend([f"Drafted locally with {_md(brief['model']['name'])}.", ""])
        if brief.get("needs_refresh"):
            lines.extend(
                [
                    "This draft reflects earlier assessment evidence. Refresh it in the workspace.",
                    "",
                ]
            )
        for label, kind in (
            ("Monitoring requirement", "requirement"),
            ("Product evidence", "contribution"),
            ("Verified coverage", "coverage"),
            ("Independent verification", "verification"),
            ("Evidence gaps", "gap"),
        ):
            claims = [row for row in brief["claims"] if row["kind"] == kind]
            if claims:
                lines.extend([f"### {label}", ""])
                lines.extend(
                    f"- **{_md(row['title'])}** · {_md(row['text'])}"
                    + (
                        _link(row["url"])
                        if row["url"] and not row["url"].startswith("/")
                        else " (see the HSY measurement in this export)"
                        if row["url"]
                        else " (assessment record)"
                    )
                    for row in claims
                )
                lines.append("")
    if coverage := record.get("copernicus_coverage"):
        level = "###" if record.get("brief") else "##"
        lines.extend([f"{level} Copernicus item coverage", ""])
        lines.extend([next(iter(coverage.values()))["limitation"], ""])
        for report in coverage.values():
            lines.extend(
                [
                    f"**{_md(report['title'])}**",
                    "",
                    report["detail"],
                    "",
                    f"Checked {report['checked_at']}.",
                    "",
                ]
            )
            if footprint := report.get("verified_footprint"):
                lines.extend(
                    [
                        f"- Verified footprint item **{_md(footprint['item_id'])}**",
                        f"- Study boundary geometry · SHA-256 `{footprint['boundary_sha256']}`",
                        "",
                    ]
                )
            for item in report["items"]:
                bounds = " / ".join(", ".join(map(str, part)) for part in item["bbox_parts"])
                lines.append(
                    f"- **{_md(item['id'])}** · {item['start']} to {item['end']}"
                    f" · Envelope {bounds}" + _link(item["source_url"])
                )
            for query in report["queries"]:
                lines.append(
                    f"- STAC item query · SHA-256 `{query['sha256']}`" + _link(query["url"])
                )
            lines.append("")
    if baseline := record.get("canopy_baseline"):
        level = "###" if record.get("brief") else "##"
        lines.extend([f"{level} {baseline['year']} canopy baseline", ""])
        lines.append(
            f"- Boundary area {baseline['boundary_area_m2'] / 10_000:,.2f} ha "
            f"with {baseline['selected_area_m2'] / 10_000:,.2f} ha represented by selected cells"
        )
        lines.append(
            f"- Valid-pixel coverage {baseline['coverage_percent']:.2f}% "
            f"({baseline['valid_cells']:,} of {baseline['selected_cells']:,} cells, "
            f"{baseline['valid_area_m2'] / 10_000:,.2f} ha of valid area)"
        )
        if baseline["canopy_area_m2"] is None:
            lines.append("- No valid cells for a canopy estimate.")
        else:
            lines.append(
                f"- Canopy {baseline['canopy_area_m2'] / 10_000:,.2f} ha "
                f"({baseline['canopy_percent_valid_area']:.2f}% of valid area)"
            )
        lines.extend(
            [
                f"- Boundary geometry SHA-256 `{baseline['boundary_sha256']}`",
                "- " + baseline["method"] + _link(baseline["product_spec"]),
                "- " + baseline["limitations"],
                f"- Rasterio {baseline['software']['rasterio']} · GDAL {baseline['software']['gdal']}",
            ]
        )
        for raster in baseline["rasters"]:
            lines.append(
                f"- {_md(raster['file'])} · SHA-256 `{raster['sha256']}`"
                + _link(raster["source_url"])
            )
        lines.append("")
    if hsy := record.get("hsy_canopy"):
        provenance = hsy["provenance"]
        lines.extend(
            [
                "## HSY mapped canopy",
                "",
                f"**{hsy['mapped_tree_canopy_area_m2'] / 10_000:,.2f} ha mapped canopy** "
                f"({hsy['mapped_canopy_percent_of_classified_area']:.2f}% of classified area).",
                "",
                f"- {hsy['classified_coverage_percent']:.6f}% classified coverage · "
                f"{hsy['classified_area_m2'] / 10_000:,.2f} ha classified of "
                f"{hsy['boundary_area_m2'] / 10_000:,.2f} ha in the study area · "
                f"{hsy['unclassified_area_m2']:,.2f} m² unclassified.",
                f"- {hsy['observation_year']} observations · {hsy['land_cover_edition']} HSY edition"
                + _link(provenance["hsy_catalogue"]),
                "- " + hsy["method"],
                "- " + hsy["limitations"],
                f"- Boundary geometry SHA-256 `{hsy['boundary_sha256']}`"
                + (
                    _link(provenance["boundary_catalogue"])
                    if provenance["boundary_catalogue"]
                    else ""
                ),
                f"- HSY input manifest SHA-256 `{provenance['hsy_sources_sha256']}`",
                "- " + provenance["hsy_attribution"] + _link(provenance["hsy_method"]),
                "",
            ]
        )
        if qgis := hsy.get("qgis_verification"):
            status = "agrees within tolerance" if qgis["agrees"] else "exceeds tolerance"
            lines.extend(
                [
                    "### Independent QGIS check",
                    "",
                    f"QGIS {_md(qgis['qgis'])} {status}. The largest area difference was "
                    f"{max(qgis['differences_m2'].values()):.8f} m² against a {qgis['tolerance_m2']:g} m² tolerance.",
                    "",
                    f"- {_md(qgis['method'])}",
                    f"- Measurement SHA-256 `{qgis['measurement_sha256']}`",
                    "",
                ]
            )
        lines.extend(["### HSY input layers", ""])
        lines.extend(
            f"- {_md(layer['file'])} · {layer['features']:,} features · SHA-256 `{layer['sha256']}`"
            + _link(layer["url"])
            for layer in provenance["hsy_layers"]
        )
        lines.append("")
    if projects := record.get("reviewed_projects"):
        lines.extend(
            [
                ("###" if record.get("brief") else "##") + " Reviewed CORDIS findings",
                "",
                "Research evidence selected by the analyst.",
                "",
            ]
        )
        for project in projects:
            lines.extend(
                [
                    f"**{_md(project['title'])}** · `{project['id']}`"
                    + _link(project["source_url"]),
                    "",
                ]
            )
            for excerpt in project["excerpts"]:
                lines.extend([f"*{_md(excerpt['field'])}*", "", "> " + _md(excerpt["text"]), ""])
            if project["note"]:
                lines.extend(["**Analyst note** " + _md(project["note"]), ""])
    return "\n".join(lines)


def install_workspace(
    app: FastAPI,
    db_path: Path,
    raster_dir: Path,
    loaded,
    search,
    open_model=Ollama,
    *,
    hsy_root: Path | None = None,
) -> None:
    store = WorkspaceStore(db_path)
    provider_checks = read_json(PROVIDER_CHECKS)
    generation_lock = Lock()
    hsy_lock = Lock()
    hsy_root = (hsy_root or artifacts() / "workspace" / "hsy-archives").resolve()
    translator = load_local_translator(artifacts() / "translation")

    @lru_cache(maxsize=1)
    def indexes(snapshot: str) -> LocalIndexes:
        return LocalIndexes(snapshot)

    @lru_cache(maxsize=2)
    def hybrid(snapshot: str, corpus: Corpus) -> SelectiveHybrid:
        index = indexes(snapshot).get(corpus)
        return (
            SelectiveHybrid(index, translate=translator) if translator else SelectiveHybrid(index)
        )

    def available_hybrid(snapshot_id: str, corpus: Corpus) -> SelectiveHybrid:
        try:
            return hybrid(snapshot_id, corpus)
        except (OSError, ValueError) as exc:
            LOG.exception("Local hybrid index unavailable")
            raise HTTPException(
                503,
                "Hybrid search needs the normalized snapshot and the pinned MiniLM encoder. Check the local setup guide.",
            ) from exc

    def run_hybrid(engine: SelectiveHybrid, query: SearchQuery) -> dict:
        try:
            return engine.search(query)
        except TranslationUnavailable as exc:
            raise HTTPException(
                503, "The offline translation model is unavailable. Check the local setup guide."
            ) from exc

    @app.post("/workspace-api/search")
    def search_evidence(body: SearchQuery):
        version, _ = loaded()
        engine = available_hybrid(version.snapshot_id, body.corpus)
        response = run_hybrid(engine, body)
        if body.corpus == "projects":
            for result in response["results"]:
                if result["id"].startswith("cordis:"):
                    result["evidence_sha256"] = digest(json_bytes(_project_citation(result)))
        return {
            **response,
            "snapshot_id": version.snapshot_id,
            "index_id": engine.index.manifest["id"],
        }

    def active_requirement(bundle, req):
        built_in = article20_profile(bundle.sections[req.section_id])
        profile = req.search_profile or built_in
        if req.section_id == HABITAT_SECTION and profile is not None and built_in is not None:
            profile = profile.model_copy(
                update={
                    "record_evidence": {
                        **built_in.record_evidence,
                        **profile.record_evidence,
                        **_HABITAT_CONTEXT,
                    },
                }
            )
        return req.model_copy(update={"search_profile": profile})

    @app.get("/workspace-api/requirements")
    def requirements():
        _, bundle = loaded()
        return [
            bundle.evidence(active_requirement(bundle, req))
            for req in bundle.requirements.values()
            if (bundle.sections[req.section_id].celex, bundle.sections[req.section_id].article)
            == ("32024R1991", "20")
        ]

    def assess(inputs: AssessmentInput) -> dict:
        version, bundle = loaded()
        req = bundle.requirements.get(inputs.requirement_id)
        if req is None:
            raise HTTPException(404, "This provision is absent from the active snapshot.")
        req = active_requirement(bundle, req)
        habitat = req.section_id == HABITAT_SECTION
        scoped_habitat = (
            habitat
            and req.search_profile is not None
            and bool(req.search_profile.record_evidence.keys() & bundle.collections.keys())
        )
        query = SearchQuery(
            query=req.query[:2000],
            corpus="eo",
            top_k=inputs.top_k,
            bbox=inputs.bbox,
            start=inputs.start,
            end=inputs.end,
            strict_metadata=inputs.strict_metadata,
        )
        collections = [
            screen(
                candidate,
                bundle.collections[candidate.id],
                inputs,
                provider_checks,
                habitat=habitat,
            )
            for candidate in search(bundle, query, profile=req.search_profile)
            if not scoped_habitat or candidate.evidence_use is not None
        ]
        collections.sort(key=lambda row: -PRIORITY.index(row["overall"]))
        projects = search(
            bundle,
            SearchQuery(query=query.query, corpus="projects", top_k=inputs.top_k),
            profile=req.search_profile,
        )
        saved_inputs = inputs.model_dump(mode="json")
        if inputs.boundary is None:
            saved_inputs.pop("boundary")
        payload = {
            "schema_version": 1,
            "version": version.model_dump(mode="json"),
            "inputs": saved_inputs,
            "evidence": {
                key: value.model_dump(mode="json") if value is not None else None
                for key, value in bundle.evidence(req).items()
            },
            "collections": collections,
            "projects": [project.model_dump(mode="json") for project in projects],
            "limitation": "Results screen catalogue metadata. Confirm individual observations and local indicator accuracy before using results for reporting.",
        }
        return {"id": digest(json_bytes(payload))[:24], **payload}

    @app.post("/workspace-api/preview")
    def preview(inputs: AssessmentInput):
        return assess(inputs)

    @app.post("/workspace-api/assessments")
    def save(body: SaveInput):
        # Recompute on the server and reject previews from another data or engine version.
        record = assess(body.inputs)
        if body.assessment_id != record["id"]:
            raise HTTPException(
                409, "The active data or results changed. Run the assessment again."
            )
        return store.save(record)

    @app.get("/workspace-api/assessments")
    def recent():
        return store.recent()

    @app.get("/workspace-api/assessments/{identifier}")
    def saved(identifier: str):
        return store.get(identifier)

    @app.get("/workspace-api/hsy-archives")
    def hsy_archives():
        return (
            sorted(
                child.name
                for child in hsy_root.iterdir()
                if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,100}", child.name)
                and child.resolve().is_relative_to(hsy_root)
                and (child / "inputs" / "hsy-files.json").is_file()
            )
            if hsy_root.is_dir()
            else []
        )

    @app.put("/workspace-api/assessments/{identifier}/hsy-canopy")
    def calculate_hsy(identifier: str, body: HsyCanopyInput):
        record = store.get(identifier)
        inputs = record["inputs"]
        section = record["evidence"]["section"]
        if (section["article"], section.get("paragraph"), section.get("point")) != ("20", "1", "b"):
            raise HTTPException(422, "Choose Article 20(1)(b) for the HSY canopy measurement.")
        if not inputs.get("boundary"):
            raise HTTPException(422, "Save an assessment with a GeoJSON study boundary.")
        if (inputs.get("start") and inputs["start"][:10] > f"{OBSERVATION_YEAR}-01-01") or (
            inputs.get("end") and inputs["end"][:10] < f"{OBSERVATION_YEAR}-12-31"
        ):
            raise HTTPException(
                422,
                "Include the full 2023 observation year when setting dates for the HSY 2024 edition.",
            )
        source = (hsy_root / body.archive / "inputs").resolve()
        if not source.is_relative_to(hsy_root) or not (source / "hsy-files.json").is_file():
            raise HTTPException(404, "The requested local HSY archive is unavailable.")
        if not hsy_lock.acquire(blocking=False):
            raise HTTPException(
                429, "Another HSY canopy calculation is running. Try again when it finishes."
            )
        try:
            result = measure_hsy(Boundary.model_validate(inputs["boundary"]), source, body.archive)
            return store.save_hsy_canopy(identifier, result)
        except ImportError as exc:
            raise HTTPException(503, "Install the local geo extra to measure HSY canopy.") from exc
        except (ValueError, OSError, KeyError, TypeError) as exc:
            raise HTTPException(422, f"The HSY measurement could not complete. {exc}") from exc
        finally:
            hsy_lock.release()

    @app.put("/workspace-api/assessments/{identifier}/hsy-canopy/qgis")
    def attach_hsy_check(identifier: str, body: HsyQgisReceipt):
        record = store.get(identifier)
        if "hsy_canopy" not in record:
            raise HTTPException(409, "Calculate HSY canopy before attaching a QGIS check.")
        measurement = {
            key: value for key, value in record["hsy_canopy"].items() if key != "qgis_verification"
        }
        if body.measurement_sha256 != digest(json_bytes(measurement)):
            raise HTTPException(409, "The QGIS receipt refers to a different measurement.")
        expected_fields = set(AREA_FIELDS)
        if body.areas_m2.keys() != expected_fields or body.differences_m2.keys() != expected_fields:
            raise HTTPException(422, "The QGIS receipt must compare all three areas.")
        differences = {key: abs(body.areas_m2[key] - measurement[key]) for key in AREA_FIELDS}
        if any(
            body.areas_m2[key] < 0
            or not math.isclose(value, body.differences_m2[key], abs_tol=1e-9)
            for key, value in differences.items()
        ) or body.agrees != all(delta <= body.tolerance_m2 for delta in differences.values()):
            raise HTTPException(
                422, "The QGIS receipt does not match the reported area differences."
            )
        store.save_hsy_verification(identifier, measurement, body.model_dump())
        return body

    @app.put("/workspace-api/assessments/{identifier}/canopy-baseline")
    def calculate_canopy(identifier: str):
        record = store.get(identifier)
        inputs = record["inputs"]
        if not inputs.get("boundary"):
            raise HTTPException(422, "Save a GeoJSON boundary and select one full calendar year.")
        scope = Constraints.model_validate({key: inputs.get(key) for key in ("start", "end")})
        start = scope.start.astimezone(UTC).date() if scope.start else None
        end = scope.end.astimezone(UTC).date() if scope.end else None
        if (
            not start
            or not end
            or start.year != end.year
            or (start.month, start.day) != (1, 1)
            or (end.month, end.day) != (12, 31)
        ):
            raise HTTPException(422, "Save a GeoJSON boundary and select one full calendar year.")
        coverage = record.get("copernicus_coverage", {}).get(TREE_COVER_COLLECTION)
        if not coverage:
            raise HTTPException(
                409, "Check Copernicus items for the 10 m Tree Cover Density product first."
            )
        try:
            boundary = Boundary.model_validate(inputs["boundary"])
            baseline = canopy_baseline(boundary, coverage, raster_dir, start.year)
        except ImportError as exc:
            raise HTTPException(
                503, "Install the local geo extra to calculate a canopy baseline."
            ) from exc
        except FileNotFoundError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, OSError) as exc:
            raise HTTPException(422, str(exc)) from exc
        store.save_canopy_baseline(identifier, baseline)
        return baseline

    @app.put("/workspace-api/assessments/{identifier}/copernicus-coverage/{collection_id}")
    def check_coverage(identifier: str, collection_id: str):
        record = store.get(identifier)
        candidate = next(
            (
                row["candidate"]
                for row in record["collections"]
                if row["candidate"]["id"] == collection_id
            ),
            None,
        )
        if (
            not candidate
            or candidate["source"] != "cdse"
            or not checkable_collection(collection_id)
        ):
            raise HTTPException(404, "Copernicus collection not found in this assessment.")
        scope = Constraints.model_validate(
            {key: record["inputs"].get(key) for key in ("bbox", "start", "end")}
        )
        if not (scope.bbox and scope.start and scope.end):
            raise HTTPException(
                422, "Set assessment bounds and both dates to check Copernicus items."
            )
        boundary = record["inputs"].get("boundary")
        try:
            with httpx.Client(follow_redirects=False) as client:
                report = check_copernicus_items(
                    collection_id,
                    scope,
                    client,
                    boundary=boundary["geometry"] if boundary else None,
                )
        except (httpx.HTTPError, OSError, ValueError) as exc:
            LOG.warning("Copernicus item check failed for %s: %s", collection_id, exc)
            raise HTTPException(
                503, "Copernicus could not complete the item check. Try again shortly."
            ) from exc
        report["title"] = candidate["title"]
        store.save_coverage(identifier, report)
        return report

    @app.put("/workspace-api/assessments/{identifier}/reviewed-projects/{project_id}")
    def pin_reviewed_project(identifier: str, project_id: str, body: ProjectReviewInput):
        record = store.get(identifier)
        snapshot_id = record["version"]["snapshot_id"]
        engine = available_hybrid(snapshot_id, "projects")
        if engine.index.manifest["id"] != body.index_id:
            raise HTTPException(
                409,
                "This search used a different catalogue index. Run the search again for this assessment.",
            )
        query = SearchQuery(query=body.query, corpus="projects", top_k=50)
        result = next(
            (item for item in run_hybrid(engine, query)["results"] if item["id"] == project_id),
            None,
        )
        if result is None or not project_id.startswith("cordis:"):
            raise HTTPException(409, "This CORDIS result is no longer available for the search.")
        citation = _project_citation(result)
        if digest(json_bytes(citation)) != body.evidence_sha256:
            raise HTTPException(
                409,
                "The source excerpts changed. Run the search again and review the updated result.",
            )
        return store.pin_project(
            identifier,
            {
                **citation,
                **body.model_dump(),
                "snapshot_id": snapshot_id,
            },
        )

    @app.delete("/workspace-api/assessments/{identifier}/reviewed-projects/{project_id}")
    def unpin_reviewed_project(identifier: str, project_id: str):
        return store.unpin_project(identifier, project_id)

    @app.post("/workspace-api/assessments/{identifier}/brief")
    def draft_brief(identifier: str):
        record = store.get(identifier)
        if (brief := record.get("brief")) and not brief.get("needs_refresh"):
            return brief
        if not generation_lock.acquire(blocking=False):
            raise HTTPException(
                429, "The local model is drafting another brief. Try again shortly."
            )
        try:
            record = store.get(identifier)
            if (brief := record.get("brief")) and not brief.get("needs_refresh"):
                return brief
            try:
                brief = build_workspace_brief(record, open_model)
            except (GenerationError, ValueError) as exc:
                LOG.warning("Could not build workspace brief: %s", exc)
                raise HTTPException(
                    503,
                    "The local evidence brief could not be drafted. Check the configured Ollama model and try again.",
                ) from exc
            return store.save_brief(identifier, brief)
        finally:
            generation_lock.release()

    @app.get("/workspace-api/assessments/{identifier}/export/{kind}")
    def export(identifier: str, kind: Literal["json", "csv", "md"]):
        record = store.get(identifier)
        extension = kind
        if kind == "json":
            content, media = json_bytes(record), "application/json"
        elif kind == "csv":
            content, media = _csv(record), "text/csv"
        else:
            content, media = _markdown(record), "text/markdown"
        return Response(
            content=content,
            media_type=media,
            headers={
                "Content-Disposition": f'attachment; filename="assessment-{record["id"]}.{extension}"'
            },
        )
