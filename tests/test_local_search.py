from datetime import UTC, datetime

import numpy as np

from eupolicyeo.discovery import DiscoveryIndex
from eupolicyeo.local_cadence import documented_cadence, requested_cadence
from eupolicyeo.local_search import SelectiveHybrid
from eupolicyeo.local_translation import QueryTranslation
from eupolicyeo.schemas import EOCollection, Interval, Provenance, SearchDocument, SearchQuery


class FixedEncoder:
    def encode(self, texts):
        return np.ones((len(texts), 1), dtype=np.float32)

    def encode_query(self, text):
        return np.ones(1, dtype=np.float32)


def provenance(source, identifier):
    return Provenance(
        source=source,
        source_id=identifier,
        source_url=f"https://example.org/{identifier}",
        retrieved_at=datetime(2025, 2, 1, tzinfo=UTC),
        raw_sha256="0" * 64,
        snapshot_id="a" * 24,
    )


def test_hybrid_rejects_high_cosine_without_corresponding_source_evidence():
    doc = EOCollection(
        id="cdse:canopy",
        title="Annual tree canopy cover in Europe",
        description="Satellite estimates of canopy cover from 2018 onward.",
        provenance=provenance("cdse", "canopy"),
        intervals=[Interval(start="2018-01-01T00:00:00Z", ongoing=True)],
        bbox_parts=[(-15, 33, 32, 65)],
        spatial_resolution_m=10,
    )
    engine = SelectiveHybrid(DiscoveryIndex([doc], {}, FixedEncoder()))
    weak = SearchQuery(corpus="eo", query="Calibration of coastal tide gauges")
    assert engine.index.search(weak)["results"]
    rejected = engine.search(weak)
    assert rejected["status"] == "no_good_match"
    assert rejected["reason"] == "weak_evidence" and rejected["results"] == []

    exact = SearchQuery(corpus="eo", query="Annual tree canopy cover in Europe during 2024")
    result = engine.search(exact)
    candidate = result["results"][0]
    assert candidate["id"] == doc.id and candidate["compatibility"] == "compatible"
    assert "canopy" in candidate["evidence"]["matched_terms"]
    outside = engine.search(exact.model_copy(update={"bbox": (-145, 53, -137, 61)}))
    assert outside["status"] == "no_good_match"
    older = engine.search(
        exact.model_copy(update={"query": "Annual tree canopy cover in Europe during 2005"})
    )
    assert older["reason"] == "missing_scope_evidence"
    unavailable_grid = engine.search(
        exact.model_copy(update={"query": "Tree canopy cover in Europe at 20 m resolution"})
    )
    assert unavailable_grid["reason"] == "missing_grid_evidence"
    finer = engine.search(
        exact.model_copy(update={"query": "Tree canopy cover in Europe at 20 m or finer"})
    )
    assert [row["id"] for row in finer["results"]] == [doc.id]


def test_implicit_canopy_grid_excludes_the_coarser_product_from_matches():
    canopy = EOCollection(
        id="cdse:canopy-10m",
        title="Tree Cover Density 10 m Europe yearly",
        description="Annual maps of tree canopy cover as a percentage.",
        spatial_resolution_m=10,
        provenance=provenance("cdse", "canopy-10m"),
    )
    coarse = canopy.model_copy(
        update={
            "id": "cdse:canopy-100m",
            "title": "Tree Cover Density 100 m Europe yearly",
            "spatial_resolution_m": 100,
        }
    )
    engine = SelectiveHybrid(DiscoveryIndex([coarse, canopy], {}, FixedEncoder()))
    for query in (
        "Find annual 10 m tree cover density rasters for Europe",
        "Find annual 10-m tree-cover density maps for Europe",
        "Find annual 10 m canopy cover maps for Europe",
    ):
        response = engine.search(SearchQuery(corpus="eo", query=query))
        assert [row["id"] for row in response["results"]] == [canopy.id]
        assert any(
            criterion["name"] == "Grid spacing" and criterion["status"] == "meets"
            for criterion in response["results"][0]["criteria"]
        )


def test_localized_search_keeps_original_source_and_checks_grid_and_topic():
    canopy = EOCollection(
        id="cdse:canopy",
        title="Tree Cover Density 10 m Europe yearly COG",
        description="Annual maps of tree canopy cover as a percentage of each pixel.",
        spatial_resolution_m=10,
        provenance=provenance("cdse", "canopy"),
    )
    unrelated = canopy.model_copy(
        update={
            "id": "cdse:unrelated",
            "title": "Imperviousness Density 10 m Europe yearly COG",
            "description": "Measures the fraction of sealed ground in each pixel.",
        }
    )
    en = "I need annual Tree Cover Density in Europe at 10 m resolution in COG."
    index = DiscoveryIndex([unrelated, canopy], {}, FixedEncoder())
    engine = SelectiveHybrid(index, translate=lambda _: QueryTranslation("fr", en))
    out = engine.search(SearchQuery(corpus="eo", query="Requête française"))
    assert out["query_language"] == "fr" and out["interpreted_query"] == en
    assert [x["id"] for x in out["results"]] == [canopy.id]
    assert out["results"][0]["source_url"] == canopy.provenance.source_url
    blocked = SelectiveHybrid(index, translate=lambda _: QueryTranslation("fr", None))
    assert (
        blocked.search(SearchQuery(corpus="eo", query="Fragile"))["reason"]
        == "query_translation_unverified"
    )


def test_localized_project_requires_evidence_for_distinctive_phrase():
    project = SearchDocument(
        id="cordis:exact",
        title="Urban Nature Plans for Biodiversity",
        description="Develops Urban Nature Plans to integrate biodiversity in city decisions.",
        provenance=provenance("cordis", "exact"),
    )
    decoy = SearchDocument(
        id="cordis:decoy",
        title="Urban biodiversity decisions and plans",
        description="Studies biodiversity in city decisions and plans for protecting nature.",
        provenance=provenance("cordis", "decoy"),
    )
    query = SearchQuery(corpus="projects", query="Planes de naturaleza urbana")
    english = "Urban Nature Plans to integrate biodiversity in city decisions"
    engine = SelectiveHybrid(
        DiscoveryIndex([decoy, project], {}, FixedEncoder()),
        translate=lambda _: QueryTranslation("es", english),
    )
    results = engine.search(query)["results"]
    assert [row["id"] for row in results] == [project.id]


def test_localized_static_water_uses_delivered_grid_and_rejects_input_mask():
    water = EOCollection(
        id="cmr:water",
        title="Global Water Bodies Map v4.0",
        description="A static map of open water bodies has been produced. "
        "The product is delivered at 150 m at the equator. "
        "An ancillary preview was resampled to 300 m.",
        provenance=provenance("cmr", "water"),
    )
    decoy = water.model_copy(
        update={
            "id": "cmr:monthly",
            "title": "Global Monthly Water Bodies Inventory v4.0",
            "description": "Uses a static map of open water bodies as input. "
            "The monthly product is delivered at 150 m.",
        }
    )
    index = DiscoveryIndex([decoy, water], {}, FixedEncoder())

    def search(grid):
        engine = SelectiveHybrid(
            index,
            translate=lambda _: QueryTranslation(
                "fr", f"Static global map of open water surfaces at {grid} m resolution version 4.0"
            ),
        )
        return engine.search(SearchQuery(corpus="eo", query="Carte statique des eaux libres"))

    result = search(150)
    assert [row["id"] for row in result["results"]] == [water.id]
    grid = next(row for row in result["results"][0]["criteria"] if row["name"] == "Grid spacing")
    assert grid["field"] == "collection description" and grid["documented"] == "150 m"
    assert "delivered" in grid["excerpt"]
    assert not search(300)["results"]


def test_translated_ndvi_keeps_observations_and_reference_statistics_distinct():
    observations = EOCollection(
        id="cdse:ndvi",
        title="Normalized Difference Vegetation Index (NDVI) 1km NetCDF",
        description="Provides global NDVI every 10 days at 1 km resolution.",
        spatial_resolution_m=1000,
        provenance=provenance("cdse", "ndvi"),
    )
    statistics = observations.model_copy(
        update={
            "id": "cdse:ndvi-stats",
            "title": "NDVI Long-term Statistics 1km NetCDF",
            "description": "Provides reference statistics for ten-day NDVI at 1 km resolution.",
        }
    )
    index = DiscoveryIndex([statistics, observations], {}, FixedEncoder())
    for english, expected in (
        ("Standardized difference vegetation index, 1 km resolution, NetCDF", observations),
        ("Long-term statistics for NDVI, 1 km resolution, NetCDF", statistics),
    ):
        engine = SelectiveHybrid(
            index, translate=lambda _, text=english: QueryTranslation("fr", text)
        )
        result = engine.search(SearchQuery(corpus="eo", query="Indice de végétation"))
        assert [row["id"] for row in result["results"]] == [expected.id]
    engine = SelectiveHybrid(
        index,
        translate=lambda _: QueryTranslation(
            "fr",
            "Long-term statistics for NDVI in NetCDF with a resolution of 43 m and a rate of 10 days",
        ),
    )
    result = engine.search(SearchQuery(corpus="eo", query="Statistiques NDVI en 43 m"))
    assert not result["results"]
    assert result["reason"] == "missing_grid_evidence"


def test_translated_project_facets_cite_equivalent_methods_from_original_text():
    from eupolicyeo.local_project_facets import project_facet_evidence, requested_project_facets

    facets = requested_project_facets(
        "Which project combines thermal drone imagery and Copernicus data to support planning of buildings?",
        translated=True,
    )
    relevant = (
        "The project combines aerial imaging from drones equipped with thermal cameras and "
        "Copernicus data for planning of buildings."
    )
    decoy = (
        "The project uses Copernicus data. It tests drones and includes a study of thermal cameras."
    )
    match = project_facet_evidence("Building planning", relevant, facets, translated=True)[0]
    assert match.corroborated and match.excerpt == relevant
    assert not project_facet_evidence("Building planning", decoy, facets, translated=True)[
        0
    ].corroborated


def test_translated_project_focus_requires_the_documented_land_sea_interface():
    from eupolicyeo.local_project_focus import project_focus_checks, requested_project_focus

    requested = requested_project_focus(
        "Observations across the land–sea transition", translated=True
    )
    actual = (
        "The project develops a common strategy for observing the interface between land and sea."
    )
    evidence = project_focus_checks("Coastal observations", actual, requested)
    assert evidence[0]["excerpt"] == actual
    assert (
        project_focus_checks(
            "Land fluxes", "Studies the interface between land and air.", requested
        )
        is None
    )
    assert (
        project_focus_checks("Land fluxes", "The work excludes the land–sea interface.", requested)
        is None
    )


def test_grant_identifiers_and_catalogue_scope_have_distinct_no_match_reasons():
    doc = SearchDocument(
        id="cordis:12345",
        title="Wetland restoration",
        provenance=provenance("cordis", "12345"),
    )
    engine = SelectiveHybrid(DiscoveryIndex([doc], {}, FixedEncoder()))

    def search(query):
        return engine.search(SearchQuery(corpus="projects", query=query))

    assert search("Grant agreement number 12345")["results"][0]["evidence"]["field"] == "grant ID"
    assert search("Grant agreement number 99999")["reason"] == "grant_id_not_found"
    assert search("Wetland grants awarded in 2024")["reason"] == "award_date_unavailable"
    assert search("Biological observations on the surface of Jupiter")["reason"] == "out_of_scope"


def test_named_country_excludes_non_overlapping_products_and_world_placeholders():
    base = EOCollection(
        id="cdse:france",
        title="Tree height and vertical structure across France",
        provenance=provenance("cdse", "france"),
        bbox_parts=[(-5.2, 42, 8, 51.2)],
    )
    docs = [
        base.model_copy(
            update={
                "id": "cmr:new-england",
                "title": "Tree height and vertical structure in New England",
                "bbox_parts": [(-72, 40, -66, 47)],
            }
        ),
        base.model_copy(
            update={
                "id": "cmr:placeholder",
                "title": "Tree height and vertical structure at a field station",
                "bbox_parts": [(-180, -90, 180, 90)],
            }
        ),
        base.model_copy(
            update={
                "id": "cmr:swiss",
                "title": "Swiss national forest inventory of tree height",
                "bbox_parts": [(5.9, 45.8, 10.5, 47.8)],
            }
        ),
        base,
    ]
    engine = SelectiveHybrid(DiscoveryIndex(docs, {}, FixedEncoder()))
    result = engine.search(
        SearchQuery(corpus="eo", query="Tree height and vertical structure across France")
    )
    assert result["interpreted_area"] == "France"
    assert [row["id"] for row in result["results"]] == [base.id]


def test_similar_method_does_not_substitute_for_requested_measured_variable():
    shared = "Validation of satellite data and field measurements in coastal water"
    bathymetry = SearchDocument(
        id="cordis:1",
        title=shared,
        description="Maps sea-floor depth using satellite observations.",
        provenance=provenance("cordis", "1"),
    )
    fire = SearchDocument(
        id="cordis:2",
        title="Validation of satellite data for burned area",
        description="Validates burnt area with field measurements and satellite observations.",
        provenance=provenance("cordis", "2"),
    )
    engine = SelectiveHybrid(DiscoveryIndex([bathymetry, fire], {}, FixedEncoder()))
    result = engine.search(
        SearchQuery(
            corpus="projects",
            query="Validation of burned-area satellite data with field measurements",
        )
    )
    assert [row["id"] for row in result["results"]] == [fire.id]


def test_scoped_primary_measurement_survives_paraphrase_but_confidence_layer_does_not():
    canopy = EOCollection(
        id="cdse:cover",
        title="Tree Cover Density (TCD) Europe 10m yearly",
        description="Percent tree crown cover from satellite observations.",
        provenance=provenance("cdse", "cover"),
        bbox_parts=[(-25, 32, 40, 65)],
        intervals=[Interval(start="2018-01-01T00:00:00Z", ongoing=True)],
    )
    confidence = canopy.model_copy(
        update={
            "id": "cdse:confidence",
            "title": "Tree Cover Density Confidence Layer Europe 10m yearly",
        }
    )
    engine = SelectiveHybrid(DiscoveryIndex([confidence, canopy], {}, FixedEncoder()))
    result = engine.search(
        SearchQuery(
            corpus="eo",
            query="Fractional forest canopy cover for Portuguese municipalities for a 2024 baseline",
        )
    )
    assert result["interpreted_area"] == "Portugal"
    assert [row["id"] for row in result["results"]] == [canopy.id]


def test_project_with_related_methods_returns_supporting_evidence():
    forest = SearchDocument(
        id="cordis:forest",
        title="European forest condition",
        description="Combines remote sensing with field plots in a forest inventory.",
        provenance=provenance("cordis", "forest"),
    )
    bathymetry = SearchDocument(
        id="cordis:water",
        title="Mapping sea floor depth",
        description="Combines remote sensing with field measurements for shallow-water bathymetry.",
        provenance=provenance("cordis", "water"),
    )
    engine = SelectiveHybrid(DiscoveryIndex([bathymetry, forest], {}, FixedEncoder()))
    result = engine.search(
        SearchQuery(
            corpus="projects",
            query="Validate satellite forest biomass using repeated ground plots",
        )
    )
    assert [row["id"] for row in result["results"]] == [forest.id]
    known = result["results"][0]
    assert known["role"] == "supporting"
    assert "field sampling" in known["scope_note"]


def test_scoped_title_recognizes_equivalent_measurement_without_word_overlap():
    density = EOCollection(
        id="clms:density",
        title="Imperviousness Density (raster 10 m), Europe",
        provenance=provenance("clms", "density"),
        bbox_parts=[(-25, 32, 40, 65)],
        spatial_resolution_m=10,
    )
    unrelated = density.model_copy(
        update={"id": "cdse:cover", "title": "Urban Land Cover Map, Europe"}
    )
    outside_scope = density.model_copy(
        update={"id": "cmr:local", "bbox_parts": [(-73, 39, -66, 49)]}
    )
    engine = SelectiveHybrid(
        DiscoveryIndex([unrelated, outside_scope, density], {}, FixedEncoder())
    )
    request = SearchQuery(
        corpus="eo", query="Satellite maps of impervious surfaces in Spanish cities"
    )
    response = engine.search(request)
    assert response["interpreted_area"] == "Spain"
    assert [(row["id"], row["role"], row["evidence"]["field"]) for row in response["results"]] == [
        (density.id, "direct", "title")
    ]


def test_project_setting_does_not_substitute_for_a_requested_method():
    survey = SearchDocument(
        id="cordis:camera",
        title="Automatic identification of agricultural pest insects",
        description="Smart traps use cameras to identify insects.",
        provenance=provenance("cordis", "camera"),
    )
    control = survey.model_copy(
        update={
            "id": "cordis:manual",
            "description": "Technicians count and identify pests by hand on working farms.",
        }
    )
    engine = SelectiveHybrid(DiscoveryIndex([control, survey], {}, FixedEncoder()))
    request = SearchQuery(
        corpus="projects", query="Identify agricultural pest insects using cameras"
    )
    assert [row["id"] for row in engine.search(request)["results"]] == [survey.id]


def test_output_cadence_excludes_composites_and_unverified_input_frequency():
    hourly = EOCollection(
        id="cdse:hourly",
        title="Land Surface Temperature Global 3km hourly",
        provenance=provenance("cdse", "hourly"),
        spatial_resolution_m=3000,
    )
    other = [
        hourly.model_copy(
            update={
                "id": "cdse:composite",
                "title": "Land Surface Temperature Daily Cycle Global 3km 10-daily",
                "description": "Provides a statistical overview for each of the 24 hours of the day.",
            }
        ),
        hourly.model_copy(
            update={
                "id": "cdse:unknown",
                "title": "Land Surface Temperature Global 3km",
                "description": "Uses hourly input imagery to estimate land surface temperature.",
            }
        ),
    ]
    engine = SelectiveHybrid(DiscoveryIndex([*other, hourly], {}, FixedEncoder()))
    request = SearchQuery(
        corpus="eo", query="Land surface temperature at 3 km resolution each hour"
    )
    answer = engine.search(request)
    assert [row["id"] for row in answer["results"]] == [hourly.id]
    assert answer["results"][0]["evidence"]["cadence"]["text"] == hourly.title
    answer = engine.search(request.model_copy(update={"query": "Weekly land surface temperature"}))
    assert answer["status"] == "no_good_match"
    assert answer["reason"] == "missing_cadence_evidence"


def test_permanent_water_is_supporting_evidence_for_seasonal_extent():
    water = EOCollection(
        id="cdse:water",
        title="Regional Water Bodies",
        description="Provides monthly maps of permanent water body extent.",
        provenance=provenance("cdse", "water"),
    )
    engine = SelectiveHybrid(DiscoveryIndex([water], {}, FixedEncoder()))
    answer = engine.search(SearchQuery(corpus="eo", query="Map open-water extent across seasons"))
    result = answer["results"][0]
    assert result["role"] == "supporting"
    assert "Seasonal inundation" in result["scope_note"]
    assert "permanent water body extent" in result["evidence"]["text"]


def test_projects_with_both_requested_methods_lead_generic_topic_matches():
    topic = SearchDocument(
        id="cordis:generic",
        title="Forest monitoring and forest biomass",
        description="This project maps forest biomass using remote sensing.",
        provenance=provenance("cordis", "generic"),
    )
    method = topic.model_copy(
        update={
            "id": "cordis:methods",
            "title": "Forest monitoring at survey sites",
            "description": "This project combines field plots with remote sensing for forest monitoring.",
        }
    )
    engine = SelectiveHybrid(DiscoveryIndex([topic, method], {}, FixedEncoder()))
    answer = engine.search(
        SearchQuery(
            corpus="projects",
            query="Forest biomass validation using remote sensing and ground plots",
        )
    )
    assert [match["id"] for match in answer["results"]] == [method.id, topic.id]
    assert all(match["role"] == "supporting" for match in answer["results"])


def test_wetland_comparison_shows_both_kinds_of_evidence_before_variants():
    water = EOCollection(
        id="cdse:water-cog",
        title="Water occurrence maps, COG",
        description="Provides monthly maps of permanent water body extent.",
        provenance=provenance("cdse", "water-cog"),
    )
    variant = water.model_copy(
        update={"id": "cdse:water-nc", "title": "Water occurrence maps, NetCDF"}
    )
    classes = water.model_copy(
        update={
            "id": "cdse:land-cover",
            "title": "Land Cover Map",
            "description": "Maps land cover classes, e.g. grasslands and wetlands.",
        }
    )
    engine = SelectiveHybrid(DiscoveryIndex([variant, classes, water], {}, FixedEncoder()))
    answer = engine.search(
        SearchQuery(
            corpus="eo", query="Compare persistent wetlands with open-water occurrence", top_k=2
        )
    )
    notes = [row["scope_note"] for row in answer["results"]]
    assert any("wetland class" in note for note in notes)
    assert any("water occurrence" in note for note in notes)


def test_documented_measurement_preserves_exact_grid_and_product_version():
    product = EOCollection(
        id="cdse:v2",
        title="Lake Water Quality 100 m 10-daily V2",
        spatial_resolution_m=100,
        description="Provides chlorophyll-a and total suspended matter.",
        provenance=provenance("cdse", "v2"),
    )
    coarse = product.model_copy(update={"id": "cdse:300m", "spatial_resolution_m": 300})
    older = product.model_copy(
        update={"id": "cdse:v1", "title": "Lake Water Quality 100 m 10-daily V1"}
    )
    index = DiscoveryIndex([coarse, older, product], {}, FixedEncoder())
    answer = SelectiveHybrid(index).search(
        SearchQuery(
            corpus="eo",
            query="At 100 m with a ten-day output, find chlorophyll-a and suspended matter version two.",
        )
    )
    assert [row["id"] for row in answer["results"]] == [product.id]


def test_binned_mowing_events_cannot_prove_an_exact_total():
    product = EOCollection(
        id="cdse:counts",
        title="Grassland Mowing Events Europe 10 m yearly",
        spatial_resolution_m=10,
        description="The product maps the annual number of grassland mowing events (1, 2, 3, or 4+).",
        provenance=provenance("cdse", "counts"),
    )
    engine = SelectiveHybrid(DiscoveryIndex([product], {}, FixedEncoder()))
    answer = engine.search(
        SearchQuery(
            corpus="eo",
            query="Which 10 m European grassland maps give the exact total number of cuts?",
        )
    )
    row = answer["results"][0]
    assert row["role"] == "supporting"
    assert "four or more" in row["scope_note"]


def test_documented_edition_and_file_format_distinguish_matches_from_alternatives():
    product = EOCollection(
        id="cdse:base",
        title="River Water Levels Global 100 m daily",
        description="The version 4.2 product provides radar heights. Data are distributed in GeoTIFF format.",
        spatial_resolution_m=100,
        provenance=provenance("cdse", "base"),
    )
    alternate = product.model_copy(
        update={
            "id": "cdse:other",
            "title": "River Water Levels Global 300 m daily V3 (NetCDF)",
            "description": "The product uses GeoTIFF inputs.",
            "spatial_resolution_m": 300,
        }
    )
    query = SearchQuery(
        corpus="eo", query="Daily river water levels at 100 m resolution, version 4.2, GeoTIFF."
    )
    engine = SelectiveHybrid(DiscoveryIndex([product, alternate], {}, FixedEncoder()))
    response = engine.search(query)
    assert [row["id"] for row in response["results"]] == [product.id]
    exact = {row["name"]: row for row in response["results"][0]["criteria"]}
    assert exact["Product version"]["documented"] == "4.2"
    assert exact["Product version"]["excerpt"] in product.description
    assert exact["Output format"]["excerpt"] in product.description
    assert exact["Output cadence"]["status"] == "meets"
    alternative = response["alternatives"][0]
    assert alternative["id"] == alternate.id and alternative["role"] == "supporting"
    failures = {row["name"] for row in alternative["criteria"] if row["status"] == "misses"}
    assert failures == {"Grid spacing", "Product version", "Output format"}
    assert engine.search(query.model_copy(update={"strict_metadata": True}))["alternatives"] == []


def test_version_and_cadence_check_do_not_infer_evidence_from_an_input():
    product = EOCollection(
        id="cdse:base",
        title="Snow cover extent 20 m daily",
        description="It uses the version 6.1 product as an input. An earlier collection version 6.1 supplied observations.",
        spatial_resolution_m=20,
        provenance=provenance("cdse", "base"),
    )
    engine = SelectiveHybrid(DiscoveryIndex([product], {}, FixedEncoder()))
    response = engine.search(
        SearchQuery(corpus="eo", query="Daily snow cover extent, version 6.1, 20 m resolution")
    )
    assert (
        response["status"] == "no_good_match" and response["reason"] == "missing_version_evidence"
    )
    version = next(
        row for row in response["alternatives"][0]["criteria"] if row["name"] == "Product version"
    )
    assert version["status"] == "unknown" and version["excerpt"] is None
    rejected = engine.search(SearchQuery(corpus="eo", query="Daily reef submarine bathymetry"))
    assert rejected["reason"] == "weak_evidence"
    assert not rejected["results"] and not rejected["alternatives"]


def test_cordis_paraphrase_cites_objective_and_keeps_unverified_criteria_visible():
    project = SearchDocument(
        id="cordis:base",
        title="Understanding multi-year droughts",
        description="The objective examines the mechanisms behind multi-year droughts.",
        provenance=provenance("cordis", "base"),
    )
    other = project.model_copy(
        update={
            "id": "cordis:other",
            "title": "Seasonal drought hazards",
            "description": "The project assesses irrigation.",
        }
    )
    engine = SelectiveHybrid(DiscoveryIndex([project, other], {}, FixedEncoder()))
    result = engine.search(
        SearchQuery(
            corpus="projects",
            query="What processes explain persistent drought and use satellite imagery?",
        )
    )["results"]
    assert [(row["id"], row["role"]) for row in result] == [(project.id, "supporting")]
    criteria = {row["requested"]: row for row in result[0]["criteria"]}
    assert criteria["drought mechanisms"]["excerpt"] == project.description
    assert criteria["remote sensing"]["status"] == "unknown"


def test_point_series_requires_documented_layout_and_uses_sample_cadence():
    series = EOCollection(
        id="cdse:series",
        title="Global Soil Water Index Timeseries V4 (NetCDF)",
        description=(
            "Reformats the daily Soil Water Index 0.1° into a time series format for local analysis. "
            "The archive is updated every six months."
        ),
        provenance=provenance("cdse", "series"),
    )
    maps = series.model_copy(
        update={
            "id": "cdse:maps",
            "title": "Global Soil Water Index daily V4 (NetCDF)",
            "description": "Provides daily gridded maps of the Soil Water Index.",
        }
    )
    static = series.model_copy(
        update={
            "id": "cdse:static",
            "title": "Global Soil Water Index Static Layers V4 (NetCDF)",
            "description": "Provides masks used by the time series for local analysis.",
        }
    )
    engine = SelectiveHybrid(DiscoveryIndex([maps, series, static], {}, FixedEncoder()))
    response = engine.search(
        SearchQuery(
            corpus="eo",
            query="Find the global daily Soil Water Index in NetCDF V4 as a time series for local analysis.",
        )
    )
    assert [(row["id"], row["role"]) for row in response["results"]] == [(series.id, "direct")]
    verified = {check["name"]: check for check in response["results"][0]["criteria"]}
    assert verified["Data layout"]["status"] == "meets"
    assert verified["Output cadence"]["documented"] == "Every day"
    assert "Reformats" in verified["Output cadence"]["excerpt"]
    gaps = {
        row["id"]: {c["name"]: c["status"] for c in row["criteria"]}
        for row in response["alternatives"]
    }
    assert gaps[maps.id]["Data layout"] == "unknown"
    assert gaps[static.id]["Data layout"] == "misses"
    assert documented_cadence("Global series", "Update frequency is monthly.") is None


def test_input_mention_does_not_supply_requested_eo_output():
    unrelated = EOCollection(
        id="cdse:season",
        title="Snow Phenology Global Annual 20 m",
        description="Provides first and last snow dates derived from daily fractional snow cover.",
        spatial_resolution_m=20,
        provenance=provenance("cdse", "season"),
    )
    requested = unrelated.model_copy(
        update={
            "id": "cdse:fraction",
            "title": "Fractional Snow Cover Global Daily 20 m",
            "description": "Provides the fraction of a pixel covered by snow.",
        }
    )
    engine = SelectiveHybrid(DiscoveryIndex([unrelated, requested], {}, FixedEncoder()))
    response = engine.search(
        SearchQuery(corpus="eo", query="Global daily fractional snow cover at 20 m resolution.")
    )
    assert [row["id"] for row in response["results"]] == [requested.id]
    assert response["alternatives"] == []


def test_project_with_multiple_objective_cues_can_be_returned_as_supporting():
    class ModerateEncoder(FixedEncoder):
        def encode_query(self, text):
            return np.full(1, 0.56, dtype=np.float32)

    project = SearchDocument(
        id="cordis:coast",
        title="Migration of sandy shorelines",
        description="Wave effects on coastal morphology are investigated using satellite shoreline time series spanning decades.",
        provenance=provenance("cordis", "coast"),
    )
    control = project.model_copy(
        update={
            "id": "cordis:control",
            "title": "Sandy shorelines",
            "description": "A study of tourism, visitor spending, and local advertising.",
        }
    )
    engine = SelectiveHybrid(DiscoveryIndex([project, control], {}, ModerateEncoder()))
    request = SearchQuery(
        corpus="projects",
        query="Which grant investigates how waves and sea-level rise shift shorelines over decades using time series?",
    )
    results = engine.search(request)["results"]
    assert [(row["id"], row["role"]) for row in results] == [(project.id, "supporting")]
    assert results[0]["evidence"]["text"] == project.description


def test_temperature_statistics_require_output_window_grouping_and_grid():
    source = (
        "The minimum, median and maximum LST are calculated for each of the 24 hours of the day."
    )
    cycle = EOCollection(
        id="cdse:cycle",
        title="Land Surface Temperature Daily Cycle Global 3 km 10-daily V3 (NetCDF)",
        description=source,
        spatial_resolution_m=3000,
        provenance=provenance("cdse", "cycle"),
    )
    pooled = cycle.model_copy(
        update={
            "id": "cdse:pooled",
            "title": "Land Surface Temperature with Thermal Condition Index 3 km 10-daily V3 (NetCDF)",
            "description": "The minimum, median and maximum LST are calculated regardless of any specific hour of the day.",
        }
    )
    hourly = cycle.model_copy(
        update={
            "id": "cdse:hourly",
            "title": "Land Surface Temperature Global 3 km hourly V3 (NetCDF)",
            "description": "Provides hourly land surface temperature from sensor observations.",
        }
    )
    coarse = cycle.model_copy(
        update={
            "id": "cdse:coarse",
            "title": cycle.title.replace("3 km", "5 km"),
            "spatial_resolution_m": 5000,
        }
    )
    engine = SelectiveHybrid(DiscoveryIndex([cycle, pooled, hourly, coarse], {}, FixedEncoder()))
    response = engine.search(
        SearchQuery(
            corpus="eo",
            query="Which 3 km NetCDF product gives minimum, median and maximum LST for each hour of the day in a ten-day composite?",
        )
    )
    assert [(row["id"], row["role"]) for row in response["results"]] == [(cycle.id, "direct")]
    rows = response["results"][0]["criteria"]
    assert {item["requested"] for item in rows if item["name"] == "Temperature statistic"} == {
        "Minimum",
        "Median",
        "Maximum",
    }
    assert next(item for item in rows if item["requested"] == "Median")["excerpt"] == source
    assert response["interpreted_cadence"] == "Every 10 days"
    gaps = {
        row["id"]: {c["name"]: c["status"] for c in row["criteria"]}
        for row in response["alternatives"]
    }
    assert gaps[coarse.id]["Grid spacing"] == "misses"
    assert gaps[pooled.id]["Temperature grouping"] == "misses"
    assert gaps[hourly.id]["Output cadence"] == "misses"
    assert requested_cadence("one temperature raster per hour") == (1, "hour")
    raw = engine.search(
        SearchQuery(
            corpus="eo", query="Find one 3 km NetCDF land surface temperature raster per hour."
        )
    )
    assert [row["id"] for row in raw["results"]] == [hourly.id]


def test_project_citizen_science_requires_source_evidence_for_the_method():
    project = SearchDocument(
        id="cordis:citizen",
        title="Hyperautomation for citizen science",
        description="Citizen science observations support biodiversity monitoring and professional research.",
        provenance=provenance("cordis", "citizen"),
    )
    unrelated = project.model_copy(
        update={
            "id": "cordis:quality",
            "title": "Teaching research quality to citizens",
            "description": "Automating the observation of teaching quality for citizens in professional education and science.",
        }
    )
    engine = SelectiveHybrid(DiscoveryIndex([unrelated, project], {}, FixedEncoder()))
    response = engine.search(
        SearchQuery(
            corpus="projects",
            query="Find work automating biodiversity citizen science for use in professional research.",
        )
    )
    assert [row["id"] for row in response["results"]] == [project.id]
    assert any(
        c["requested"] == "citizen monitoring" and c["status"] == "meets"
        for c in response["results"][0]["criteria"]
    )


def test_project_subject_overlap_cannot_replace_a_requested_monitoring_activity():
    good = SearchDocument(
        id="cordis:monitor",
        title="Biodiversity policy for agricultural systems",
        description="The objective tests tools to monitor bird species and habitats on European farms.",
        provenance=provenance("cordis", "monitor"),
    )
    decoy = good.model_copy(
        update={
            "id": "cordis:trade",
            "title": "Agricultural policy for biodiversity in farm systems",
            "description": "Studies agricultural policy, trade and biodiversity in farm systems across Europe.",
        }
    )
    engine = SelectiveHybrid(DiscoveryIndex([decoy, good], {}, FixedEncoder()))
    result = engine.search(
        SearchQuery(
            corpus="projects",
            query="Biodiversity monitoring tools for European agricultural policy and farm systems.",
        )
    )
    assert [row["id"] for row in result["results"]] == [good.id]
    assert any(
        row["requested"] == "Biodiversity monitoring" and row["excerpt"] == good.description
        for row in result["results"][0]["criteria"]
    )


def test_ocean_twin_keeps_documented_marine_data_contributions():
    from eupolicyeo.local_project_focus import project_focus_checks, requested_project_focus

    focus = requested_project_focus("Biodiversity data for the European Digital Twin of the Ocean.")
    assert (
        project_focus_checks(
            "Digital twin for land species", "Predicts terrestrial biodiversity.", focus
        )
        is None
    )
    named = project_focus_checks("EDITO-Infra", "Provides ocean modelling infrastructure.", focus)
    assert named and named[0]["status"] == "meets"
    combined = requested_project_focus("Biodiversity monitoring for the Digital Twin of the Ocean.")
    infrastructure = project_focus_checks(
        "EDITO-Infra", "Provides infrastructure for ocean models.", combined
    )
    assert infrastructure is not None
    assert {row["requested"]: row["status"] for row in infrastructure} == {
        "Biodiversity monitoring": "unknown",
        "Digital Twin Ocean": "meets",
    }
    related = project_focus_checks(
        "Coastal observation metadata",
        "This project supports marine monitoring. It standardizes biodiversity metadata.",
        focus,
    )
    assert related is not None
    assert [(row["name"], row["status"]) for row in related] == [
        ("Project focus", "unknown"),
        ("Supporting contribution", "meets"),
    ]


def test_project_facets_return_source_clauses_and_leave_unproved_requirements_open():
    from eupolicyeo.local_project_facets import project_facet_evidence, requested_project_facets

    facets = requested_project_facets(
        "Which project brings together education providers and nature-based solutions practitioners "
        "and gives learners open access to training resources?"
    )
    evidence = project_facet_evidence(
        "Nature-Based Solutions education network",
        "It links NBS professionals with education providers. It provides free access to education resources.",
        facets,
    )
    assert [item.facet.kind for item in evidence] == ["Activity", "Deliverable"]
    assert all(item.corroborated and item.field == "project objective" for item in evidence)
    assert [item.row()["status"] for item in evidence] == ["meets", "unknown"]
    assert evidence[1].row()["excerpt"] == "It provides free access to education resources."

    facets = requested_project_facets(
        "Find a project assessing forest condition using airborne lidar in Portugal."
    )
    evidence = project_facet_evidence(
        "Forest condition assessment", "The project does not use airborne lidar.", facets
    )
    assert [item.facet.kind for item in evidence] == ["Activity", "Method", "Setting"]
    assert evidence[1].row()["status"] == "unknown"
    assert evidence[2].row()["excerpt"] is None

    method = (
        "The project combines field plot data (e.g. from forest inventories) with remote sensing."
    )
    facets = requested_project_facets(
        "Find research monitoring forest condition using remote sensing and field plots."
    )
    evidence = project_facet_evidence("Forest monitoring", method, facets)
    assert evidence[1].row()["status"] == "meets"
    assert evidence[1].row()["excerpt"] == method
