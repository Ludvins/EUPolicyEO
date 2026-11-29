from contextlib import nullcontext

import pytest

from eupolicyeo.generation import GenerationError
from eupolicyeo.workspace_brief import (
    BriefSelection,
    brief_needs_refresh,
    build_measured_canopy_brief,
    build_workspace_brief,
)


def record():
    provider = "https://example.org/catalogue"
    return {
        "id": "a" * 24,
        "version": {"snapshot_id": "b" * 24},
        "evidence": {
            "requirement": {"verbatim_evidence": "tree canopy cover"},
            "section": {"article": "20", "provenance": {"source_url": "https://example.org/law"}},
        },
        "collections": [
            {
                "overall": "partial",
                "candidate": {
                    "title": "Tree Cover Density",
                    "id": "cdse:canopy",
                    "evidence_use": {
                        "role": "direct_measurement",
                        "note": "Maps tree crown cover.",
                        "source_url": provider,
                    },
                },
                "criteria": [
                    {
                        "status": "partial",
                        "detail": "Valid pixels need checking.",
                        "source_url": provider,
                    }
                ],
            }
        ],
        "limitation": "Assessment uses catalogue metadata.",
    }


class Model:
    identity = {"name": "test-model"}

    def __init__(self, gap="p1g1"):
        self.gap = gap

    def generate(self, system, prompt, schema, *, options):
        assert options["num_predict"] == 160
        assert schema.model_json_schema()["properties"]["findings"]["items"]["const"] == "p1"
        return BriefSelection(findings=["p1"], gaps=[self.gap]), {"wall_seconds": 1}


def test_brief_returns_only_assessment_text_and_urls():
    answer = build_workspace_brief(record(), lambda: nullcontext(Model()))
    assert answer["status"] == "draft"
    assert [row["text"] for row in answer["claims"]] == [
        "tree canopy cover",
        "Direct measurement. Maps tree crown cover.",
        "Valid pixels need checking.",
        "Assessment uses catalogue metadata.",
    ]
    assert answer["claims"][1]["url"] == "https://example.org/catalogue"


def test_brief_rejects_unknown_or_wrong_role_ids():
    for invalid in ("invented", "law", "p1"):
        with pytest.raises(GenerationError, match="invalid evidence ID"):
            build_workspace_brief(record(), lambda: nullcontext(Model(invalid)))


def test_brief_keeps_direct_measurement_conditional_when_area_is_unknown():
    assessment = record()
    row = assessment["collections"][0]
    row["overall"] = "unknown"
    row["criteria"][0].update(name="Area", status="unknown")
    brief = build_workspace_brief(assessment, lambda: nullcontext(Model("gap-scope")))
    assert brief["claims"][1]["text"].startswith("Potential direct measurement")
    assert "p1g1" in {claim["id"] for claim in brief["claims"]}
    row["criteria"][0]["name"] = "Spatial resolution"
    assert build_workspace_brief(assessment, open_model=None)["status"] == "insufficient_evidence"


def test_canopy_brief_cites_the_verified_item_and_tracks_measurement_status():
    assessment = record()
    assessment["evidence"]["section"].update(paragraph="1", point="b")
    assessment["inputs"] = {"boundary": {"label": "Municipal study boundary"}}
    item = {
        "id": "tile-2024",
        "start": "2024-01-01T00:00:00Z",
        "end": "2024-12-31T23:59:59Z",
        "source_url": "https://example.org/catalogue/items/tile-2024",
    }
    report = {"items": [item], "verified_footprint": {"item_id": item["id"]}}
    assessment["copernicus_coverage"] = {"cdse:canopy": report}
    assessment["collections"][0].update(overall="meets", criteria=[])

    def draft():
        return build_workspace_brief(assessment, lambda: nullcontext(Model("gap-scope")))

    brief = draft()
    claim = next(row for row in brief["claims"] if row["kind"] == "coverage")
    assert claim["url"] == item["source_url"]
    assert "full study boundary" in claim["text"]
    assert "2024-01-01 through 2024-12-31" in claim["text"]
    gap = next(row for row in brief["claims"] if row["id"] == "gap-scope")
    assert "Valid raster pixels remain unverified" in gap["text"]
    assert "No canopy area was calculated" in gap["text"]
    assert gap["url"] is None
    boundary = next(row for row in brief["claims"] if row["id"] == "gap-reporting-boundary")
    assert "Article 14(4) urban ecosystem reporting boundary remains unverified" in boundary["text"]
    assert boundary["url"] == "https://example.org/law"
    assert not brief_needs_refresh(assessment, brief)

    assessment["canopy_baseline"] = {"canopy_area_m2": 0, "coverage_percent": 91.2}
    assert brief_needs_refresh(assessment, brief)
    measured = next(row["text"] for row in draft()["claims"] if row["id"] == "gap-scope")
    assert "91.20% valid-pixel coverage" in measured
    assert "No canopy area was calculated" not in measured

    report["verified_footprint"] = None
    assert all(row["kind"] != "coverage" for row in draft()["claims"])


def test_measured_brief_attaches_coverage_and_qgis_sources_to_selected_canopy():
    case = {
        "provision": "Article 20(1)(b)",
        "provision_url": "https://example.org/law",
        "mapped_tree_canopy_area_m2": 12_500,
        "mapped_canopy_percent_of_classified_area": 25,
        "classified_coverage_percent": 99.5,
        "unclassified_area_m2": 51.25,
        "boundary_year": 2024,
        "land_cover_edition": 2024,
        "observation_year": 2023,
        "qgis_verification": {
            "qgis": "Test version",
            "agrees": True,
            "differences_m2": {"classified_area_m2": 0.5},
            "tolerance_m2": 1,
        },
        "limitations": "Study boundary used for this pilot.",
    }

    class MeasuredModel(Model):
        def generate(self, system, prompt, schema, *, options):
            return schema(findings=["canopy"], gaps=["gap-scope"]), {}

    def model():
        return nullcontext(MeasuredModel())

    brief = build_measured_canopy_brief(case, model)
    claims = {claim["kind"]: claim for claim in brief["claims"]}
    assert "1.25 ha" in claims["contribution"]["text"]
    assert "2023 observations" in claims["contribution"]["text"]
    assert "99.500000%" in claims["coverage"]["text"]
    assert claims["coverage"]["url"] == claims["contribution"]["url"] == "canopy-assessment.json"
    assert claims["verification"]["url"] == "qgis-verification.json"
    case["qgis_verification"]["differences_m2"]["classified_area_m2"] = 1.5
    with pytest.raises(ValueError, match="QGIS agreement"):
        build_measured_canopy_brief(case, model)


def test_habitat_proxy_remains_conditional_and_requires_a_trend_evidence_gap():
    assessment = record()
    assessment["inputs"] = {"allow_context": True}
    assessment["evidence"]["section"].update(paragraph="1", point="a")
    row = assessment["collections"][0]
    row["overall"] = "unknown"
    row["candidate"]["evidence_use"]["role"] = "supporting_context"
    row["criteria"][0].update(name="Area", status="unknown")
    row["criteria"].append(
        {
            "name": "Contribution",
            "status": "partial",
            "source_url": "https://example.org/catalogue",
            "detail": "Maps tree crown cover.",
        }
    )
    brief = build_workspace_brief(assessment, lambda: nullcontext(Model("gap-scope")))
    assert brief["claims"][1]["text"].startswith("Supporting context with unresolved criteria")
    assert not any(claim["id"] == "p1g2" for claim in brief["claims"])
    assert any(
        "comparable times" in claim["text"] for claim in brief["claims"] if claim["kind"] == "gap"
    )
