"""Selective hybrid search over the archived workstation catalogues."""

import math
import re
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from .discovery import DiscoveryIndex
from .geometry import compatibility
from .local_cadence import cadence_label, documented_cadence, requested_cadence
from .local_checks import (
    NDVI_OUTPUT,
    NDVI_PRODUCT,
    NEAR_REAL_TIME,
    STATIC_WATER_OUTPUT,
    EvidenceCheck,
    check,
    coverage_check,
    described_outputs,
    edition_check,
    format_check,
    formats,
    grid_check,
    layout_check,
    measurements,
    near_real_time_check,
    project_topics,
    requested_coverage,
    requested_layout,
    requests_static_water,
    static_water_statement,
    translated_eo_wording,
    version,
)
from .local_evidence import (
    concepts,
    eo_support_rules,
    interpret_query,
    requested_methods,
    requested_subjects,
    required_project_topic,
    supporting_methods,
)
from .local_project_facets import (
    project_facet_evidence,
    requested_project_facets,
    translated_project_wording,
)
from .local_project_focus import project_focus_checks, requested_project_focus
from .local_temperature import BY_HOUR, requested_temperature, temperature_checks
from .local_translation import QueryTranslation, source_instruments
from .retrieval import QUERY_FILLER, evidence_forms, evidence_term, tokenize
from .schemas import Constraints, EOCollection, SearchQuery
from .storage import read_json

POLICY = "multilingual-source-evidence-v20"
_FILLER = QUERY_FILLER | frozenset(
    "any available based direct data do does evidence find fund funded get help how "
    "identify include need new of provide provides result results see suitable support "
    "tell use uses useful what where when who year each every mapped resolution across over within".split()
)
_CONCEPT = {
    "burnt": "burned",
    "canopies": "canopy",
    "crown": "canopy",
    "crowns": "canopy",
    "digitised": "digitized",
    "grasslands": "grassland",
    "meadow": "grassland",
    "meadows": "grassland",
    "modelling": "modeling",
    "mown": "mowing",
    "mowed": "mowing",
}
_NUMBER_WORDS = {"one": 1, "five": 5, "ten": 10, "twenty": 20, "thirty": 30, "hundred": 100}
_DISTANCE = re.compile(
    r"(?<!\w)(\d+(?:[.,]\d+)?|one|five|ten|twenty|thirty|hundred)"
    r"\s*-?\s*(kilomet(?:re|er)s?|met(?:re|er)s?|km|m)\b",
    re.I,
)
_CUT_GRASS = re.compile(r"\bgrass\s+(?:(?:was|is|were)\s+)?cut\b", re.I)
_YEAR = r"(?:1[5-9]\d{2}|20\d{2}|21\d{2})"
_PERIOD = re.compile(
    rf"\b(?:in|during|for|from|since|between|through|covering)\s+(?:a\s+)?({_YEAR})\b"
    rf"(?:\s*(?:–|-|to|and|through)\s*({_YEAR})\b)?",
    re.I,
)
_NON_TERRESTRIAL = re.compile(
    r"\b(?:asteroids?|exoplanets?|interplanetary|lunar surface|martian surface|"
    r"(?:surface|atmosphere|orbit) of (?:the moon|mars|jupiter|saturn|venus|mercury))\b",
    re.I,
)
_AWARD_DATE = re.compile(
    rf"\b(?:awarded|grant award(?:ed)?|grant award date)\s+(?:(?:in|on|before|after|during)\s+)?{_YEAR}\b",
    re.I,
)
_GRANT_ID = re.compile(r"\bgrant\s+(?:agreement\s+)?(?:id|identifier|number)\b", re.I)
_GRANT_NUMBER = re.compile(r"\s*(?:[:#=]|is)?\s*(\d+)\b")
_ID_FORMAT = re.compile(
    r"\b(?:letters? only|only letters?|alphabetic|consist(?:s|ing)? (?:entirely|only) of)\b", re.I
)
_AUXILIARY = re.compile(r"\b(?:confidence|uncertainty|quality flag|error estimate)\b", re.I)
_PROCESSING_LEVEL = re.compile(r"\b(?:processing level|level|L)[ -]*([1-4][ABC]?)\b", re.I)
_CONTRASTS = frozenset({"net primary production", "gross primary production"})
_COUNTRY_ALIASES = {
    "CHE": ("swiss",),
    "CZE": ("czech republic",),
    "DEU": ("german",),
    "ESP": ("spanish", "españa"),
    "FRA": ("french",),
    "GBR": ("uk", "britain", "british"),
    "GRC": ("greek",),
    "IRL": ("irish",),
    "ITA": ("italian",),
    "NLD": ("dutch",),
    "POL": ("polish",),
    "PRT": ("portuguese",),
    "SWE": ("swedish",),
}
_REGIONS = read_json(Path(__file__).with_name("local_regions.json"))["regions"]
_AREA_NAMES = {
    alias: code
    for code, (name, _) in _REGIONS.items()
    for alias in (name.casefold(), *_COUNTRY_ALIASES.get(code, ()))
}
_AREA_PATTERN = re.compile(
    r"(?<!\w)(?:"
    + "|".join(map(re.escape, sorted(_AREA_NAMES, key=len, reverse=True)))
    + r")(?!\w)"
)
_GLOBAL_BOX = (-180, -90, 180, 90)
_MESSAGES = {
    "query_translation_unverified": "The English search could not preserve the original constraints. Try rephrasing or search in English.",
    "out_of_scope": "This archive covers Earth observation and terrestrial environmental research.",
    "award_date_unavailable": "The indexed grant records give project dates. They do not establish grant award dates.",
    "grant_id_not_found": "No archived CORDIS record has the requested numeric grant identifier.",
    "satellite_dates_unavailable": "Satellite observations are unavailable for the requested period.",
    "missing_scope_evidence": "The catalogue does not establish a match for the requested area or dates.",
    "missing_grid_evidence": "The catalogue does not document the requested grid spacing.",
    "missing_cadence_evidence": "The catalogue does not establish the requested product output cadence.",
    "missing_version_evidence": "The catalogue does not establish a match in the requested product version.",
    "missing_format_evidence": "The catalogue does not establish the requested output format for a relevant product.",
    "missing_output_evidence": "The catalogue does not establish all requested outputs for a relevant product.",
    "weak_evidence": "The available records do not provide enough evidence for the requested measurement or method.",
}
_CHECK_REASONS = {
    "Data layout": "missing_output_evidence",
    "Declared coverage": "missing_scope_evidence",
    "Grid spacing": "missing_grid_evidence",
    "Output cadence": "missing_cadence_evidence",
    "Product version": "missing_version_evidence",
    "Output format": "missing_format_evidence",
    "Delivery mode": "missing_output_evidence",
    "Temperature grouping": "missing_output_evidence",
    "Temperature statistic": "missing_output_evidence",
    "Temperature index": "missing_output_evidence",
    "Processing level": "missing_output_evidence",
}
_PROJECT_FILLER = (
    "cordis eu european grant project research funded aims approach work use using how study "
    "combine develop examine investigates looking locate linked early jointly"
)
_TRANSLATION_FILLER = (
    "look looking search want need please give contain contains make find show available map maps raster "
    "global worldwide Europe European project projects grant work dataset complete daily monthly annual "
    "annually yearly resolution product version edition delivery grid spatial format data level "
    "using use used based between from days day year years research combine includes together across "
    "global scope region period time scientific estimate estimates images study earth observation "
    "available characterize analysis methods initiative observing cloud optimized much per am investigate "
    "investigating measuring practical extent depth area provided solution solutions conditions"
)


def _metres(match: re.Match[str]) -> float:
    amount, unit = match.groups()
    distance = _NUMBER_WORDS.get(amount.lower())
    if distance is None:
        distance = float(amount.replace(",", "."))
    return distance * 1000 if unit.lower().startswith(("kilo", "km")) else distance


def _grid_request(query: str, *, localized: bool = False) -> tuple[float, bool] | None:
    scales = list(_DISTANCE.finditer(query))
    if len(scales) != 1:
        return None
    mark = scales[0]
    before = query[: mark.start()].casefold()
    after = query[mark.end() :].lstrip().casefold()
    grid_after = re.sub(
        r"^(?:\(?\s*(?:netcdf(?:[- ]?4)?|cog|geotiff|laea|utm|cloud[ -]optimized geotiff)\b[\s,)]+)+",
        "",
        after,
    )
    maximum = bool(
        re.search(r"(?:at most|up to|no coarser than|maximum)\s*$", before)
    ) or after.startswith("or finer")
    raster_context = formats(before) or re.search(
        r"\b(?:maps?|mapped|imagery|rasters?|ground|spatial|gridded)\b", before
    )
    at_distance = re.search(r"\bat\s+(?:exactly\s+)?$", before)
    translated_grid = localized and (
        re.search(
            r"\b(?:resolution|grid(?: spacing| size)?)\s+(?:of|at|is)\s+(?:exactly\s+)?$", before
        )
        or re.match(r"(?:in|of) (?:spatial )?resolution\b", after)
        or (
            bool(raster_context or formats(query))
            and (
                re.match(r"(?:global (?:maps?|rasters?)|every\b|daily\b|monthly\b|yearly\b)", after)
                or (at_distance and re.match(r"(?:[,.;?!]|and\b|in\b|$)", after))
            )
        )
    )
    explicit = (
        maximum
        or grid_after != after
        or re.match(
            r"(?:spatial\s+)?(?:resolution|grids?|pixels?|rasters?|(?:satellite )?products?|maps?|archives?|datasets?)\b",
            grid_after,
        )
        or re.match(r"-?\s*(?:tree[ -]cover[ -]density|canopy[ -]cover)\b", grid_after)
        or (raster_context and at_distance)
        or (at_distance and re.match(r"with\s", after))
        or (not after.strip(".?!") and before.rstrip().endswith(","))
        or translated_grid
    )
    return (_metres(mark), maximum) if explicit else None


@lru_cache(maxsize=4096)
def anchors(text: str) -> frozenset[str]:
    normalized = _DISTANCE.sub(
        lambda match: f"{_metres(match):g}".replace(".", "p") + "m",
        _CUT_GRASS.sub("grassland mowing", text),
    )
    return frozenset(
        evidence_term(_CONCEPT.get(term, term))
        for term in tokenize(normalized)
        if term not in _FILLER and len(term) > 1
    )


def _query_region(query: str) -> str | None:
    places = {_AREA_NAMES[place] for place in _AREA_PATTERN.findall(query.casefold())}
    return next(iter(places)) if len(places) == 1 else None


def _regional_evidence(collection: EOCollection, area: Constraints, region: str) -> bool:
    title = collection.title.casefold()
    declared = {_AREA_NAMES[name] for name in _AREA_PATTERN.findall(title)}
    broad = bool(re.search(r"\b(?:global|worldwide|europe|european)\b", title))
    if declared and region not in declared and not broad:
        return False
    parts = collection.bbox_parts or []
    if parts and _GLOBAL_BOX not in parts:
        return compatibility(collection, area) == "compatible"
    return region in declared or broad


def _scope_checks(
    doc: EOCollection, area: Constraints, dates: Constraints, region: str | None
) -> list[EvidenceCheck]:
    rows = []
    if area.bbox:
        area_name = _REGIONS[region][0] if region else ", ".join(f"{v:g}" for v in area.bbox)
        title_scope = region is not None and (not doc.bbox_parts or _GLOBAL_BOX in doc.bbox_parts)
        documented = (
            "The title names regional or wider coverage"
            if title_scope
            else "Catalogue extent intersects the requested area"
        )
        rows.append(
            check(
                "Geographic scope",
                area_name,
                documented,
                "title" if title_scope else "catalogue extent",
                doc.title if title_scope else None,
            )
        )
    if dates.start or dates.end:
        first = dates.start.date().isoformat() if dates.start else "Any start"
        last = dates.end.date().isoformat() if dates.end else "Any end"
        periods = [
            (
                f"{row.start.date().isoformat() if row.start else 'Start unavailable'} to "
                f"{row.end.date().isoformat() if row.end else 'ongoing' if row.ongoing else 'end unavailable'}"
            )
            for row in doc.intervals
        ]
        rows.append(
            check(
                "Observation period overlap",
                f"{first} to {last}",
                ", ".join(periods),
                "catalogue temporal extent",
            )
        )
    return rows


class SelectiveHybrid:
    def __init__(
        self,
        index: DiscoveryIndex,
        translate: Callable[[str], QueryTranslation | None] | None = None,
    ):
        self.index = index
        self.translate = translate
        self.forms = evidence_forms(index.lexical)
        self.passages_for = defaultdict(list)
        for i, row in enumerate(index.passages):
            self.passages_for[row.record].append(i)
        self.cadence = {
            i: evidence
            for i, row in enumerate(index.docs)
            if isinstance(row, EOCollection)
            and (evidence := documented_cadence(row.title, row.description or ""))
        }

    def search(self, request: SearchQuery) -> dict:
        translation = self.translate(request.query) if self.translate else None
        if translation is None:
            return self._search(request)
        if translation.english is None:
            output = self._response([], "query_translation_unverified", 0)
        else:
            output = self._search(
                request.model_copy(update={"query": translation.english}), localized=True
            )
            output.setdefault("interpreted_query", translation.english)
        return {**output, "query_language": translation.language}

    def _search(self, request: SearchQuery, *, localized: bool = False) -> dict:
        index = self.index
        original_query = request.query
        query = interpret_query(original_query)
        translated_eo = localized and request.corpus == "eo"
        if translated_eo:
            query = translated_eo_wording(query)
        if query != original_query:
            request = request.model_copy(update={"query": query})
        reason = None
        dates = _PERIOD.search(query)
        grant_id = _GRANT_ID.search(query) if request.corpus == "projects" else None
        exact_grant = _GRANT_NUMBER.match(query[grant_id.end() :]) if grant_id else None
        if _NON_TERRESTRIAL.search(query):
            reason = "out_of_scope"
        elif request.corpus == "projects" and _AWARD_DATE.search(query):
            reason = "award_date_unavailable"
        elif (
            grant_id
            and not exact_grant
            and _ID_FORMAT.search(query)
            and re.search(r"\b(?:letters?|alphabetic)\b", query, re.I)
            and not re.search(r"\b(?:digits?|numbers?)\b", query, re.I)
        ):
            reason = "grant_id_not_found"
        elif (
            request.corpus == "eo"
            and dates
            and int(dates[2] or dates[1]) < 1957
            and re.search(r"\bsatellites?\b", query, re.I)
        ):
            reason = "satellite_dates_unavailable"
        if reason:
            return self._response([], reason, 0)

        if exact_grant:
            for doc in index.docs:
                if doc.provenance.source_id == exact_grant[1]:
                    return self._response(
                        [
                            {
                                "id": doc.id,
                                "title": doc.title,
                                "source_url": doc.provenance.source_url,
                                "compatibility": "not_requested",
                                "rank_score": None,
                                "role": "direct",
                                "scope_note": "Matches the requested grant identifier.",
                                "criteria": [
                                    check(
                                        "Grant identifier",
                                        exact_grant[1],
                                        doc.provenance.source_id,
                                        "grant ID",
                                        doc.provenance.source_id,
                                    )
                                ],
                                "evidence": {
                                    "field": "grant ID",
                                    "text": exact_grant[1],
                                    "matched_terms": [],
                                },
                            }
                        ],
                        None,
                        1,
                    )
            return self._response([], "grant_id_not_found", 0)

        if request.corpus == "eo" and dates and not (request.start or request.end):
            first, last = sorted((int(dates[1]), int(dates[2] or dates[1])))
            request = request.model_copy(
                update={
                    "start": datetime(first, 1, 1, tzinfo=UTC),
                    "end": datetime(last, 12, 31, 23, 59, 59, tzinfo=UTC),
                }
            )
        date_scope = Constraints(start=request.start, end=request.end)
        region = _query_region(query) if request.corpus == "eo" else None
        inferred_area = region if not request.bbox else None
        area_scope = Constraints(
            bbox=request.bbox or (_REGIONS[region][1] if inferred_area else None)
        )
        has_scope = bool(area_scope.bbox or request.start or request.end)
        eligible = set()
        for i, doc in enumerate(index.docs):
            if isinstance(doc, EOCollection) and has_scope:
                if inferred_area and not _regional_evidence(doc, area_scope, inferred_area):
                    continue
                if request.bbox and compatibility(doc, area_scope) != "compatible":
                    continue
                if (request.start or request.end) and compatibility(
                    doc, date_scope
                ) != "compatible":
                    continue
            eligible.add(i)
        if not eligible:
            return self._response([], "missing_scope_evidence" if has_scope else "weak_evidence", 0)
        grid = _grid_request(query, localized=localized) if request.corpus == "eo" else None
        requested_measures = measurements(query)
        static_water = translated_eo and requests_static_water(query)
        if static_water:
            requested_measures = (requested_measures - {"surface water extent"}) | {
                STATIC_WATER_OUTPUT
            }
        ndvi_observations = (
            translated_eo
            and NDVI_PRODUCT.search(query)
            and "NDVI reference statistics" not in requested_measures
        )
        if ndvi_observations:
            requested_measures |= {NDVI_OUTPUT}
        temperature = (
            requested_temperature(query)
            if request.corpus == "eo" and "land surface temperature" in requested_measures
            else None
        )
        cadence = (
            requested_cadence(
                query, within_day_groups=bool(temperature and temperature.grouping == BY_HOUR)
            )
            if request.corpus == "eo"
            else None
        )
        edition = version(query) if request.corpus == "eo" else None
        requested_formats = formats(query) if request.corpus == "eo" else set()
        wide_coverage = requested_coverage(query) if request.corpus == "eo" else None
        data_layout = requested_layout(query) if request.corpus == "eo" else None
        near_real_time = translated_eo and NEAR_REAL_TIME.search(query)
        level = _PROCESSING_LEVEL.search(query) if localized and request.corpus == "eo" else None

        terms = set(anchors(query))
        if inferred_area:
            terms.difference_update(
                token
                for alias in _AREA_PATTERN.findall(query.casefold())
                for token in anchors(alias)
                if _AREA_NAMES[alias] == inferred_area
            )
        if dates and request.corpus == "eo":
            terms.difference_update(t for t in dates.groups() if t)
        if not terms:
            return self._response([], "weak_evidence", 0)
        weights = self._weights(terms)
        total = sum(weights.values())
        translated_project = localized and request.corpus == "projects"
        topic_query = translated_project_wording(query) if translated_project else query
        query_concepts = concepts(topic_query) if request.corpus == "projects" else set()
        methods = requested_methods(query_concepts)
        requested_topics = requested_subjects(query_concepts) if methods else set()
        required_topics = required_project_topic(query_concepts)
        paraphrases = project_topics(query) if request.corpus == "projects" else set()
        requested_focus = (
            requested_project_focus(query, translated=translated_project)
            if request.corpus == "projects"
            else ()
        )
        requested_facets = (
            requested_project_facets(query, translated=localized)
            if request.corpus == "projects"
            else ()
        )
        named_project_topics = paraphrases & {"citizen monitoring"}
        if named_project_topics:
            named_project_topics |= paraphrases & {"biodiversity"}
        support_rules = eo_support_rules(query) if request.corpus == "eo" else ()
        expansions = tuple(phrase for _, _, phrase in support_rules)
        if request.corpus == "eo" and requested_measures:
            expansions += (" ".join(sorted(requested_measures)),)
        ordered, fused, lexical, semantic, scores = index.candidate_pools(
            request, eligible, expansions=expansions
        )
        project_focus = terms - anchors(_PROJECT_FILLER) if request.corpus == "projects" else set()
        project_dual = (
            set(list(lexical)[:15]) & set(list(semantic)[:15]) if project_focus else set()
        )
        facet_candidates = (
            set(list(lexical)[:5]) & set(list(semantic)[:5]) if requested_facets else set()
        )
        rare_project_terms = self._rare_project_terms(project_focus) if project_focus else set()
        phrase_records = (
            self._localized_phrase_records(query, self._localized_topics(terms))
            if translated_project
            else set()
        )
        topic_terms = set()
        if localized:
            topic_terms = self._localized_topics(
                anchors(topic_query) if translated_project else terms
            )
            if translated_project:
                topic_terms.difference_update({"due", "more", "some", "why"})
        rare_topic = self._rare_project_terms(topic_terms) if topic_terms else set()
        distinctive = self._localized_focus(topic_terms) if translated_project else set()
        instruments = source_instruments(query) if localized else set()
        ranked = []
        alternatives = []
        for number in ordered:
            doc = index.docs[number]
            if (
                bool(requested_measures)
                and isinstance(doc, EOCollection)
                and _AUXILIARY.search(doc.title)
                and not _AUXILIARY.search(query)
            ):
                continue
            title = anchors(doc.title)
            eo = isinstance(doc, EOCollection)
            title_measurements = measurements(doc.title) if eo and requested_measures else set()
            if ndvi_observations:
                if (
                    not NDVI_PRODUCT.search(doc.title)
                    or "NDVI reference statistics" in title_measurements
                ):
                    continue
                title_measurements |= {NDVI_OUTPUT}
            if static_water and static_water_statement(doc.title):
                title_measurements |= {STATIC_WATER_OUTPUT}
            technical = []
            if eo:
                description = doc.description or ""
                if data_layout:
                    technical.append(layout_check(doc.title, description, data_layout))
                if near_real_time:
                    technical.append(near_real_time_check(doc.title, description))
                if wide_coverage:
                    if (
                        static_water
                        and wide_coverage == "Global"
                        and _GLOBAL_BOX in (doc.bbox_parts or [])
                    ):
                        technical.append(
                            check(
                                "Declared coverage",
                                "Global",
                                "Global catalogue bounding box",
                                "catalogue spatial extent",
                                "[-180, -90, 180, 90]",
                            )
                        )
                    else:
                        technical.append(coverage_check(doc.title, description, wide_coverage))
                if grid:
                    technical.append(
                        grid_check(doc.spatial_resolution_m, description, grid, delivered=localized)
                    )
                if cadence:
                    evidence = self.cadence.get(number)
                    technical.append(
                        check(
                            "Output cadence",
                            cadence_label(cadence),
                            cadence_label(evidence[0]),
                            evidence[1],
                            evidence[2],
                            matches=evidence[0] == cadence,
                        )
                        if evidence
                        else check("Output cadence", cadence_label(cadence), None)
                    )
                if edition:
                    technical.append(edition_check(doc.title, description, edition))
                technical.extend(
                    format_check(doc.title, description, name) for name in sorted(requested_formats)
                )
                if level:
                    title_level = _PROCESSING_LEVEL.search(doc.title)
                    known = title_level or _PROCESSING_LEVEL.search(
                        "Level " + (doc.processing_level or "")
                    )
                    technical.append(
                        check(
                            "Processing level",
                            level[1].upper(),
                            known[1].upper() if known else None,
                            ("title" if title_level else "processing metadata") if known else None,
                            (doc.title if title_level else doc.processing_level) if known else None,
                            matches=bool(known and level[1].upper() == known[1].upper()),
                        )
                    )
                if temperature:
                    technical.extend(temperature_checks(doc.title, description, temperature))
            technical_gaps = [row for row in technical if row["status"] != "meets"]
            constrained = has_scope or bool(technical)
            source_text = doc.title + " " + (doc.description or "")
            if localized:
                if not topic_terms:
                    continue
                topic_text = source_text
                if translated_project:
                    topic_text = translated_project_wording(source_text)
                elif translated_eo:
                    topic_text = translated_eo_wording(source_text)
                source_topics = anchors(topic_text) & topic_terms
                instrument_text = source_text
                if eo and instruments:
                    instrument_text += " " + " ".join(doc.platform + doc.instrument)
                if (
                    len(source_topics) < min(3, len(topic_terms))
                    or len(source_topics) / len(topic_terms) < 0.55
                    or (rare_topic and not rare_topic & source_topics)
                    or (distinctive and not distinctive <= source_topics)
                    or (phrase_records and number not in phrase_records)
                    or (instruments and not instruments <= source_instruments(instrument_text))
                ):
                    continue
                if (
                    eo
                    and not requested_measures
                    and len(title & topic_terms) < min(2, len(topic_terms))
                ):
                    continue
            if named_project_topics and not named_project_topics <= project_topics(source_text):
                continue
            focus_evidence = project_focus_checks(doc.title, doc.description or "", requested_focus)
            if focus_evidence is None:
                continue
            has_limitation = any(pattern.search(source_text) for pattern, _, _ in support_rules)
            if isinstance(doc, EOCollection) and doc.spatial_resolution_m is not None:
                title |= anchors(f"{doc.spatial_resolution_m:g} m")
            best = None
            project_objective = None
            project_terms = set()
            project_title_terms = title & project_focus if number in project_dual else set()
            for passage_id in self.passages_for[number]:
                passage = index.passages[passage_id]
                if passage.field == "catalogue topics":
                    continue
                source = doc.title + " " + passage.text
                concept_source = (
                    translated_project_wording(source) if translated_project else source
                )
                source_concepts = concepts(concept_source) if query_concepts else set()
                if not required_topics <= source_concepts:
                    continue
                method_count = len(methods & source_concepts)
                if methods and (not method_count or not requested_topics & source_concepts):
                    continue
                property_field = eo and passage.field not in {"title", "collection description"}
                field_outputs = (
                    measurements(passage.text) if property_field and requested_measures else set()
                )
                output_sentences = (
                    described_outputs(passage.text, translated=translated_eo)
                    if eo and passage.field == "collection description" and requested_measures
                    else ()
                )
                if static_water and passage.field == "collection description":
                    statement = static_water_statement(passage.text)
                    if statement:
                        output_sentences += ((statement, frozenset({STATIC_WATER_OUTPUT})),)
                verified_outputs = title_measurements | field_outputs.union(
                    *(labels for _, labels in output_sentences)
                )
                outputs = requested_measures & verified_outputs
                documented_outputs = bool(requested_measures) and outputs == requested_measures
                variable_matches = requested_measures <= (
                    verified_outputs
                    if eo
                    else measurements(source)
                    if requested_measures
                    else set()
                )
                if (
                    eo
                    and title_measurements & _CONTRASTS
                    and (requested_measures & _CONTRASTS) - title_measurements
                ):
                    variable_matches = False
                    documented_outputs = False
                    outputs = set()
                present = anchors(passage.text) | title
                matched = present & terms
                coverage = math.fsum(weights[term] for term in matched) / total
                cosine = float(scores[passage_id])
                if project_title_terms and passage.field == "project objective" and cosine >= 0.48:
                    objective_terms = (project_focus & anchors(passage.text)) - title
                    project_terms.update(objective_terms)
                    priority = (len(objective_terms), cosine)
                    if len(objective_terms) >= 2 and (
                        project_objective is None or priority > project_objective[0]
                    ):
                        project_objective = (priority, passage, matched, cosine)
                support_note = next(
                    (note for pattern, note, _ in support_rules if pattern.search(source)),
                    None,
                )
                # A provider's title can name the same measured variable using a
                # different vocabulary, even with little surface-word overlap.
                structured_evidence = constrained and documented_outputs and cosine >= 0.35
                strict = structured_evidence or (
                    (number in lexical or number in semantic)
                    and (
                        variable_matches
                        and len(matched) >= min(2, len(terms))
                        and (
                            (coverage >= 0.52 and cosine >= 0.36)
                            or (coverage >= 0.40 and cosine >= 0.59)
                            or (
                                bool(requested_measures)
                                and isinstance(doc, EOCollection)
                                and bool(has_scope or grid)
                                and cosine >= 0.48
                            )
                        )
                    )
                )
                method_matches = (
                    supporting_methods(query_concepts, source_concepts)
                    if query_concepts
                    and cosine >= 0.44
                    and (variable_matches or method_count == len(methods) > 0)
                    else []
                )
                shared = paraphrases & project_topics(source) if paraphrases else set()
                project_support = cosine >= 0.50 and (
                    {"persistent drought", "drought mechanisms"} <= shared
                    or {"citizen monitoring", "biodiversity", "automated monitoring"} <= shared
                    or (
                        "river plastic litter" in shared and bool(shared - {"river plastic litter"})
                    )
                )
                partial_output = bool(outputs) and not documented_outputs and cosine >= 0.46
                if not (
                    strict or method_matches or support_note or project_support or partial_output
                ):
                    continue
                direct = strict and documented_outputs and not (support_note or has_limitation)
                tier = (
                    3 if direct else 2 if method_matches or support_note or project_support else 1
                )
                strength = (tier, method_count, coverage + cosine, coverage)
                if best is None or strength > best[0]:
                    best = (
                        strength,
                        passage,
                        matched,
                        cosine,
                        method_matches,
                        support_note,
                        outputs,
                        partial_output,
                        shared,
                    )
            # Demand corroboration in both retrieval lanes and a source objective.
            if (
                best is None
                and project_objective is not None
                and project_objective[3] >= 0.54
                and len(project_title_terms | project_terms) >= max(3, len(project_focus) * 0.45)
            ):
                _, passage, matched, cosine = project_objective
                best = ((1, 0, cosine, 0), passage, matched, cosine, [], None, set(), False, set())
            facets = ()
            if requested_facets and (best is not None or number in facet_candidates):
                facets = project_facet_evidence(
                    doc.title,
                    doc.description or "",
                    requested_facets,
                    translated=translated_project,
                )
            if (
                best is None
                and facets
                and facets[0].corroborated
                and max(float(scores[i]) for i in self.passages_for[number]) >= 0.62
            ):
                corroborated = next(
                    (
                        row
                        for row in facets[1:]
                        if row.corroborated
                        and row.facet.kind != "Setting"
                        and row.field == "project objective"
                    ),
                    None,
                )
                if corroborated:
                    sentence = " ".join(corroborated.excerpt.split())
                    passage_id = next(
                        (
                            i
                            for i in self.passages_for[number]
                            if index.passages[i].field == "project objective"
                            and sentence in index.passages[i].text
                        ),
                        None,
                    )
                    if passage_id is not None:
                        passage = index.passages[passage_id]
                        matched = terms & (title | anchors(passage.text))
                        cosine = float(scores[passage_id])
                        best = (
                            (1, 0, cosine, 0),
                            passage,
                            matched,
                            cosine,
                            [],
                            None,
                            set(),
                            False,
                            set(),
                        )
            if best is None:
                continue
            (
                strength,
                passage,
                matched,
                cosine,
                method_matches,
                support_note,
                outputs,
                partial_output,
                shared,
            ) = best
            if localized and (
                (eo and bool(requested_measures) and not (outputs or support_note))
                or (
                    not eo
                    and facets
                    and (
                        not facets[0].corroborated
                        or any(
                            row.facet.kind == "Method" and not row.corroborated for row in facets
                        )
                    )
                )
            ):
                continue
            if (
                rare_project_terms
                and strength[0] == 1
                and not rare_project_terms & anchors(source_text)
            ):
                continue
            if (
                strength[0] == 1
                and cosine < 0.50
                and not focus_evidence
                and sum(row.facet.kind != "Setting" for row in facets) >= 2
                and not any(row.corroborated for row in facets if row.facet.kind != "Setting")
            ):
                continue
            criteria = focus_evidence
            if eo:
                criteria = _scope_checks(doc, area_scope, date_scope, inferred_area) + technical
                for variable in sorted(requested_measures):
                    in_title = variable in outputs and variable in title_measurements
                    excerpt = (
                        next(
                            (
                                sentence
                                for sentence, labels in described_outputs(
                                    passage.text, translated=translated_eo
                                )
                                if variable in labels
                            ),
                            passage.text,
                        )
                        if variable in outputs and not in_title
                        else doc.title
                    )
                    if variable == STATIC_WATER_OUTPUT and variable in outputs and not in_title:
                        excerpt = static_water_statement(passage.text)
                    criteria.append(
                        check(
                            "Measured output",
                            variable,
                            variable if variable in outputs else None,
                            ("title" if in_title else passage.field)
                            if variable in outputs
                            else None,
                            excerpt if variable in outputs else None,
                        )
                    )
                if (auxiliary := _AUXILIARY.search(query)) is not None:
                    actual = _AUXILIARY.search(doc.title)
                    auxiliary_check = check(
                        "Auxiliary layer",
                        auxiliary[0],
                        actual[0] if actual else None,
                        "title" if actual else None,
                        doc.title if actual else None,
                        matches=bool(actual and auxiliary[0].casefold() == actual[0].casefold()),
                    )
                    criteria.append(auxiliary_check)
                    if auxiliary_check["status"] != "meets":
                        technical_gaps.append(auxiliary_check)
            else:
                criteria.extend(row.row() for row in facets)
                source = doc.title + " " + passage.text
                topic_title = (
                    translated_project_wording(doc.title) if translated_project else doc.title
                )
                if translated_project:
                    source = translated_project_wording(source)
                source_concepts = concepts(source) if query_concepts else set()
                title_concepts = (
                    (concepts(topic_title) | project_topics(doc.title))
                    if query_concepts or shared
                    else set()
                )
                for concept in sorted(query_concepts | paraphrases):
                    found = concept in source_concepts or concept in shared
                    in_title = concept in title_concepts
                    criteria.append(
                        check(
                            "Project objective",
                            concept,
                            concept if found else None,
                            ("title" if in_title else passage.field) if found else None,
                            (doc.title if in_title else passage.text) if found else None,
                        )
                    )
            if not (requested_measures if eo else criteria):
                criteria.append(
                    check("Measured output" if eo else "Project objective", original_query, None)
                )
            is_alternative = bool(technical_gaps or partial_output)
            direct = strength[0] == 3 and not is_alternative
            if direct:
                scope_note = "The catalogue documents the measured output and the listed criteria. Confirm local observation availability before use."
            elif is_alternative:
                scope_note = (
                    support_note
                    or "The source documents a related product. Use the criteria below to see what differs or remains unverified."
                )
            elif support_note:
                scope_note = support_note
            elif method_matches:
                scope_note = (
                    "The source describes "
                    + ", ".join(method_matches)
                    + ". Check whether the remaining methods, setting and reporting evidence meet the request."
                )
            elif isinstance(doc, EOCollection):
                scope_note = "The source provides relevant catalogue information. Verify measurement, dates and local coverage before use."
            else:
                scope_note = "The project record gives research evidence. Check which methods were delivered in its reporting."
            evidence = {
                "field": passage.field,
                "text": passage.text,
                "matched_terms": sorted(matched),
                "similarity": round(cosine, 6),
            }
            if passage.span is not None:
                evidence["span"] = passage.span
            if cadence:
                cadence_source = self.cadence.get(number)
                if cadence_source:
                    value, field, text = cadence_source
                    evidence["cadence"] = {
                        "label": cadence_label(value),
                        "field": field,
                        "text": text,
                    }
            row = {
                "id": doc.id,
                "title": doc.title,
                "source_url": doc.provenance.source_url,
                "rank_score": fused[number],
                "role": "direct" if direct else "supporting",
                "scope_note": scope_note,
                "compatibility": compatibility(
                    doc, request.model_copy(update={"bbox": area_scope.bbox})
                )
                if eo
                else "not_requested",
                "evidence": evidence,
                "criteria": criteria,
            }
            if is_alternative:
                if not request.strict_metadata and (outputs or support_note):
                    reason = (
                        _CHECK_REASONS.get(technical_gaps[0]["name"], "missing_output_evidence")
                        if technical_gaps
                        else "missing_output_evidence"
                    )
                    alternatives.append(
                        ((len(outputs), -len(technical_gaps), fused[number]), reason, row)
                    )
                continue
            ranked.append(
                (
                    (strength[0], strength[1], fused[number]),
                    support_note,
                    row,
                )
            )
        ranked.sort(key=lambda row: row[0], reverse=True)
        if len(support_rules) > 1:
            # Give each documented part of a comparison a place before repeated editions.
            covered = set()
            unique, repeated = [], []
            for entry in ranked:
                _, part, _ = entry
                (repeated if part in covered else unique).append(entry)
                if part is not None:
                    covered.add(part)
            ranked = unique + repeated
        results = [result for _, _, result in ranked[: request.top_k]]
        alternatives.sort(key=lambda row: row[0], reverse=True)
        reason = alternatives[0][1] if alternatives else "weak_evidence"
        payload = self._response(results, None if results else reason, len(ordered))
        payload["alternatives"] = [
            row for _, _, row in alternatives[: min(3, request.top_k - len(results))]
        ]
        if cadence:
            payload["interpreted_cadence"] = cadence_label(cadence)
        if inferred_area:
            payload["interpreted_area"] = _REGIONS[inferred_area][0]
        if query != original_query:
            payload["interpreted_query"] = query
        return payload

    def _weights(self, terms: set[str]) -> dict[str, float]:
        index = self.index
        return {
            term: min(
                3.5,
                1.0
                + math.log1p(
                    len(index.passages)
                    / (
                        1
                        + sum(
                            len(index.lexical["postings"][item])
                            for item in self.forms.get(term, ())
                        )
                    )
                ),
            )
            for term in sorted(terms)
        }

    def _rare_project_terms(self, terms: set[str]) -> set[str]:
        """Require literal evidence for unusually specific cues in fallback matches."""
        return set(self._indexed_topic_counts(terms, max(1, len(self.index.docs) // 2500), 8))

    @staticmethod
    def _localized_topics(terms: set[str] | frozenset[str]) -> set[str]:
        filler = anchors(_TRANSLATION_FILLER) | anchors(_PROJECT_FILLER)
        return {
            term
            for term in terms - filler
            if term.isalpha()
            and term
            not in {
                "netcdf",
                "cog",
                "geotiff",
                "geojson",
                "world",
                "whole",
                "month",
                "ten",
            }
        }

    def _localized_focus(self, terms: set[str]) -> set[str]:
        """Require the rarest indexed topic cue rather than high generic overlap alone."""
        counts = self._indexed_topic_counts(terms, max(4, len(self.index.docs) // 100), 4)
        if not counts:
            return set()
        smallest = min(counts.values())
        return {term for term, count in counts.items() if count == smallest}

    def _localized_phrase_records(self, query: str, terms: set[str]) -> set[int]:
        """Corroborate distinctive project phrases in the title or original objective."""
        words = [evidence_term(word) for word in tokenize(query)]
        phrases = {phrase for phrase in zip(words, words[1:], words[2:]) if set(phrase) <= terms}
        postings = self.index.lexical["postings"]
        witnesses = {
            term: {
                self.index.passages[row].record
                for token in self.forms.get(term, ())
                for row, _ in postings[token]
            }
            for term in {word for phrase in phrases for word in phrase}
        }
        fields: dict[int, tuple[str, str]] = {}
        best = set()
        limit = min(12, max(2, len(self.index.docs) // 100))
        for phrase in sorted(phrases):
            needle = " " + " ".join(phrase) + " "
            matching = set()
            for number in witnesses[phrase[0]] & witnesses[phrase[1]] & witnesses[phrase[2]]:
                if number not in fields:
                    doc = self.index.docs[number]
                    fields[number] = tuple(
                        " " + " ".join(map(evidence_term, tokenize(text))) + " "
                        for text in (doc.title, doc.description or "")
                    )
                if any(needle in field for field in fields[number]):
                    matching.add(number)
                    if len(matching) > limit:
                        break
            if 0 < len(matching) <= limit:
                if len(matching) < limit:
                    best.clear()
                    limit = len(matching)
                best.update(matching)
        return best

    def _indexed_topic_counts(self, terms: set[str], limit: int, min_length: int) -> dict[str, int]:
        index = self.index
        counts = {}
        for term in terms:
            if len(term) < min_length or not term.isalpha():
                continue
            records = set()
            for form in self.forms.get(term, ()):
                for number, _ in index.lexical["postings"][form]:
                    records.add(index.passages[number].record)
                    if len(records) > limit:
                        break
                if len(records) > limit:
                    break
            if 0 < len(records) <= limit:
                counts[term] = len(records)
        return counts

    @staticmethod
    def _response(results: list[dict], reason: str | None, considered: int) -> dict:
        return {
            "status": "matches" if results else "no_good_match",
            "reason": reason,
            "message": _MESSAGES[reason] if reason else None,
            "considered": considered,
            "policy": POLICY,
            "results": results,
            "alternatives": [],
        }
