"""Source-backed criteria used by the local Hybrid search."""

import math
import re
from functools import lru_cache
from typing import Literal, TypedDict

from .measurements import mentioned_measurements

State = Literal["meets", "misses", "unknown"]


class EvidenceCheck(TypedDict):
    name: str
    requested: str
    status: State
    documented: str | None
    field: str | None
    excerpt: str | None


def check(
    name: str,
    requested: str,
    documented: str | None,
    field: str | None = None,
    excerpt: str | None = None,
    *,
    matches: bool = True,
) -> EvidenceCheck:
    return {
        "name": name,
        "requested": requested,
        "status": "unknown" if documented is None else "meets" if matches else "misses",
        "documented": documented,
        "field": field,
        "excerpt": excerpt,
    }


_FORMATS = {
    "COG": re.compile(r"\b(?:COG|cloud[ -]opti[ms]i[sz]ed GeoTIFFs?)\b", re.I),
    "GeoTIFF": re.compile(r"\bGeoTIFFs?\b", re.I),
    "NetCDF": re.compile(r"\bNetCDF(?:[- ]?4)?\b", re.I),
    "GeoJSON": re.compile(r"\bGeoJSON\b", re.I),
    "Shapefile": re.compile(r"\bshapefiles?\b", re.I),
    "HDF5": re.compile(r"\bHDF[ -]?5\b", re.I),
    "Zarr": re.compile(r"\bZarr\b", re.I),
}
_OUTPUT = re.compile(
    r"\b(?:provided|distributed|delivered|released|published|available|download(?:able)?|supplied|"
    r"output|files?|format)\b",
    re.I,
)
_INPUT = re.compile(r"\b(?:inputs?|ancillary|uses?|using|derived from|converted from)\b", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def formats(text: str) -> set[str]:
    found = {name for name, pattern in _FORMATS.items() if pattern.search(text)}
    if "COG" in found:
        found.discard("GeoTIFF")
    return found


def format_check(title: str, description: str, requested: str) -> EvidenceCheck:
    title_formats = formats(title)
    citations = (
        [("title", title, title_formats)]
        if title_formats
        else [
            ("collection description", sentence, formats(sentence))
            for sentence in _SENTENCE.split(description)
            if _OUTPUT.search(sentence) and not _INPUT.search(sentence)
        ]
    )
    for field, excerpt, found in citations:
        matches = found & ({"COG", "GeoTIFF"} if requested == "GeoTIFF" else {requested})
        if matches:
            return check("Output format", requested, min(matches), field, excerpt)
    for field, excerpt, found in citations:
        if found:
            return check(
                "Output format", requested, ", ".join(sorted(found)), field, excerpt, matches=False
            )
    return check("Output format", requested, None)


_WIDE_COVERAGE = {
    "Global": re.compile(r"\b(?:global|world[ -]?wide)\b", re.I),
    "Northern Hemisphere": re.compile(r"\bnorthern hemisphere\b", re.I),
    "Southern Hemisphere": re.compile(r"\bsouthern hemisphere\b", re.I),
}
_COVERAGE_TEXT = re.compile(r"\b(?:covers?|coverage|over (?:the )?|available|scale|extent)\b", re.I)


def requested_coverage(query: str) -> str | None:
    values = [name for name, pattern in _WIDE_COVERAGE.items() if pattern.search(query)]
    return values[0] if len(values) == 1 else None


def coverage_check(title: str, description: str, requested: str) -> EvidenceCheck:
    phrases = [("title", title)] + [
        ("collection description", sentence)
        for sentence in _SENTENCE.split(description)
        if _COVERAGE_TEXT.search(sentence) and not _INPUT.search(sentence)
    ]
    for field, phrase in phrases:
        if documented := requested_coverage(phrase):
            return check(
                "Declared coverage",
                requested,
                documented,
                field,
                phrase,
                matches=documented == requested or documented == "Global",
            )
    return check("Declared coverage", requested, None)


_VERSION = re.compile(r"\b(?:version\s+|v)(\d{1,3}(?:\.\d{1,3})?|one|two|three|four|five)\b", re.I)
_VERSION_WORDS = {word: str(n) for n, word in enumerate(("one", "two", "three", "four", "five"), 1)}
_RELEASE = re.compile(
    r"\b(?:product|dataset|collection|release)\s+(?:is\s+)?(?:version\s+|v)\d{1,3}(?:\.\d{1,3})?\b"
    r"|\b(?:version\s+|v)\d{1,3}(?:\.\d{1,3})?\s+(?:product|dataset|collection|release)\b",
    re.I,
)
_OTHER_RELEASE = re.compile(
    r"\b(?:prior|previous|earlier|formerly|replaces?|compared with|supersedes?)\b", re.I
)
_ANGULAR_GRID = re.compile(r"\b\d+(?:\.\d+)?[ -]degrees?\s+(?:resolution|grid)\b", re.I)
_OUTPUT_GRID = re.compile(
    r"\b(?:product|data(?:set)?|maps?|rasters?)\s+(?:is|are)\s+"
    r"(?:delivered|provided|distributed|supplied)\s+at\s+(\d+(?:[.,]\d+)?)\s*(km|m)\b"
    r"(?=\s*(?:[.,!?;]|$|(?:spatial (?:resolution|grid)|resolution|grid spacing|"
    r"at the equator|as a stand-alone product)\b))",
    re.I,
)


def version(text: str) -> str | None:
    if match := _VERSION.search(text):
        value = match[1].casefold()
        return _VERSION_WORDS.get(value, value)
    return None


def edition_check(title: str, description: str, requested: str) -> EvidenceCheck:
    if documented := version(title):
        return check(
            "Product version",
            requested,
            documented,
            "title",
            title,
            matches=documented == requested,
        )
    citations = [
        (version(match.group()), sentence)
        for sentence in _SENTENCE.split(description)
        for match in _RELEASE.finditer(sentence)
        if not (_INPUT.search(sentence) or _OTHER_RELEASE.search(sentence))
    ]
    if citations and len({value for value, _ in citations}) == 1:
        documented, excerpt = citations[0]
        return check(
            "Product version",
            requested,
            documented,
            "collection description",
            excerpt,
            matches=documented == requested,
        )
    return check("Product version", requested, None)


def grid_check(
    spacing: float | None, description: str, grid: tuple[float, bool], *, delivered: bool = False
) -> EvidenceCheck:
    value, maximum = grid
    requested = f"{value:g} m" + (" or finer" if maximum else "")
    if spacing is not None:
        return check(
            "Grid spacing",
            requested,
            f"{spacing:g} m",
            "normalized catalogue metadata",
            matches=spacing <= value if maximum else math.isclose(spacing, value),
        )
    sentences = _SENTENCE.split(description)
    if delivered:
        declarations = {
            float(match[1].replace(",", ".")) * (1000 if match[2].casefold() == "km" else 1): match[
                0
            ]
            for sentence in sentences
            for match in _OUTPUT_GRID.finditer(sentence)
            if not re.search(r"\b(?:previous|earlier|input|no|not)\b", sentence, re.I)
        }
        if len(declarations) == 1:
            documented, excerpt = next(iter(declarations.items()))
            return check(
                "Grid spacing",
                requested,
                f"{documented:g} m",
                "collection description",
                excerpt,
                matches=documented <= value if maximum else math.isclose(documented, value),
            )
    for sentence in sentences:
        if (match := _ANGULAR_GRID.search(sentence)) and not _INPUT.search(sentence):
            return check(
                "Grid spacing",
                requested,
                match[0],
                "collection description",
                sentence,
                matches=False,
            )
    return check("Grid spacing", requested, None)


STATIC_WATER_OUTPUT = "static surface water presence"
NDVI_OUTPUT = "normalized difference vegetation index"
NDVI_PRODUCT = re.compile(r"\b(?:NDVI|normalized difference vegetation index)\b", re.I)
_EO_WORDING = (
    (
        re.compile(
            r"\b(?:mass extension of permanent water|permanent water bod(?:y|ies) extent|"
            r"(?:extent|area|surface area) of (?:the )?permanent (?:bodies of water|waters?(?: bodies| masses)?)|"
            r"surface extent covered by water on a permanent basis)\b",
            re.I,
        ),
        "permanent surface water extent",
    ),
    (re.compile(r"\bstandardized difference vegetation index\b", re.I), NDVI_OUTPUT),
    (
        re.compile(
            r"\b(?:surface temperature of (?:the )?(?:lake water|water (?:in|of) lakes?)|"
            r"water surface temperature of lakes?|"
            r"temperature of (?:the )?water (?:at|on) (?:the )?(?:lake surfaces?|surfaces? of lakes?))\b",
            re.I,
        ),
        "lake surface water temperature",
    ),
)
NEAR_REAL_TIME = re.compile(r"\b(?:NRT|near(?:ly)?[ -]real[ -]time|almost real time)\b", re.I)
_WATER = re.compile(r"\b(?:open water|surface water|water bod(?:y|ies)|water surfaces?)\b", re.I)
_STATIC_WATER_MAP = re.compile(
    r"\bstatic (?:map|mask|raster)s? of (?:the )?(?:open water|surface water|water bod(?:y|ies))\b"
    r"|\bstatic (?:open water|surface water|water bod(?:y|ies)) (?:map|mask|raster)s?\b",
    re.I,
)


def requests_static_water(query: str) -> bool:
    return bool(
        _WATER.search(query)
        and re.search(r"\bstatic\b", query, re.I)
        and re.search(r"\b(?:maps?|masks?|rasters?|dataset|product)\b", query, re.I)
    )


@lru_cache(maxsize=4096)
def translated_eo_wording(text: str) -> str:
    for pattern, replacement in _EO_WORDING:
        text = pattern.sub(replacement, text)
    return text


def near_real_time_check(title: str, description: str) -> EvidenceCheck:
    if NEAR_REAL_TIME.search(title):
        return check("Delivery mode", "Near real time", "Near real time", "title", title)
    if re.search(r"\boffline\b", title, re.I):
        return check("Delivery mode", "Near real time", "Offline", "title", title, matches=False)
    for sentence in _SENTENCE.split(description):
        if (
            NEAR_REAL_TIME.search(sentence)
            and _OUTPUT.search(sentence)
            and not _INPUT.search(sentence)
        ):
            return check(
                "Delivery mode",
                "Near real time",
                "Near real time",
                "collection description",
                sentence,
            )
    return check("Delivery mode", "Near real time", None)


def static_water_statement(text: str) -> str | None:
    for sentence in _SENTENCE.split(text):
        if _STATIC_WATER_MAP.search(sentence) and not re.search(
            r"\b(?:uses?|using|inputs?|derived from|based on|lack\w*|no|not)\b", sentence, re.I
        ):
            return sentence
    return None


_SERIES = re.compile(r"\b(?:time[ -]?series|daily series|temporal profiles?)\b", re.I)
_POINT = re.compile(
    r"\b(?:point[ -](?:based|level)|pointwise|local analysis|local time[ -]?series|"
    r"(?:for|at) (?:an? |each |a specific )?(?:individual |specific )?(?:points?|locations?|pixels?)|"
    r"without (?:having to )?download(?:ing)?[^.!?]{0,50}(?:global|whole globe))\b",
    re.I,
)
_REFORMATTED = re.compile(r"\breformats?\b[^.!?]{0,100}\binto (?:a )?time[ -]?series\b", re.I)
_STATIC = re.compile(r"\b(?:static (?:layers?|masks?)|ancillary files?)\b", re.I)


def requested_layout(query: str) -> str | None:
    if _STATIC.search(query):
        return "Static layers"
    if _SERIES.search(query) and _POINT.search(query):
        return "Point-specific time series"
    return None


def layout_check(title: str, description: str, requested: str) -> EvidenceCheck:
    if _STATIC.search(title):
        return check(
            "Data layout",
            requested,
            "Static layers",
            "title",
            title,
            matches=requested == "Static layers",
        )
    for sentence in _SENTENCE.split(description):
        if _INPUT.search(sentence) or re.search(r"\b(?:no|not|unavailable)\b", sentence, re.I):
            continue
        if (_SERIES.search(sentence) and _POINT.search(sentence)) or _REFORMATTED.search(sentence):
            documented = "Point-specific time series"
            return check(
                "Data layout",
                requested,
                documented,
                "collection description",
                sentence,
                matches=documented == requested,
            )
    return check("Data layout", requested, None)


_MEASURES = {
    "absorbed photosynthetically active radiation": (
        r"\b(?:FAPAR|fraction of absorbed photosynthetically active radiation|"
        r"fraction of (?:sunlight|light) [^.!?]{0,50}(?:photosynthesis|canopy) [^.!?]{0,25}absorbs?)\b"
    ),
    "river water level": r"\b(?:rivers? water levels?|water levels?(?:\s*\(WL\))?(?: of| for)? rivers?)\b",
    "NDVI reference statistics": (
        r"\b(?:NDVI|normalized difference vegetation index)[^.!?]{0,45}long[ -]term statistics\b"
        r"|\blong[ -]term (?:statistics|distribution)[^.!?]{0,30}\bNDVI\b"
    ),
    "aboveground forest carbon stock": (
        r"\b(?:above[ -]?ground (?:forest )?carbon stocks?|forest above[ -]?ground carbon stocks?)\b"
    ),
    "snow cover": r"\bsnow cover(?:age)?\b",
    "snow albedo": r"\b(?:snow[^.!?]{0,35}albedo|albedo of (?:the )?snow)\b",
    "fraction of green vegetation cover": (
        r"\b(?:fcover|fractions? of (?:green )?vegetation cover|green vegetation cover fractions?|"
        r"(?:ground|area|pixel) (?:fraction|percentage) covered by green vegetation)\b"
    ),
    "wet snow extent": r"\b(?:wet snow (?:extent|maps?)|SAR wet snow|maps? (?:of )?wet snow)\b",
    "fractional snow cover": (
        r"\b(?:fractional snow cover|fraction of (?:the surface |a pixel )?covered by snow|"
        r"percentage of (?:a |each )?[^.!?]{0,32}pixels? covered by snow)\b"
    ),
    "leaf area index": r"\b(?:leaf area index|(?:green )?leaf area per unit (?:horizontal )?ground area)\b",
    "burned area": r"\b(?:burn(?:ed|t) area|burn scars?)\b",
    "land surface temperature": r"\bLST\b",
}
_MEASURE_PATTERNS = {name: re.compile(expression, re.I) for name, expression in _MEASURES.items()}
_BROADER_OUTPUT = {
    "fractional snow cover": {"snow cover", "snow cover extent"},
    "wet snow extent": {"snow cover", "snow cover extent"},
}
_OUTPUT_LEAD = re.compile(
    r"^(?:[Tt]he (?:product|dataset|collection) |[Ii]t )?"
    r"(?:provides?|estimates?|maps?|supplies?|reports?|quantifies?|measures?|is defined as|defined as)\b",
    re.I,
)
_INPUT_CLAUSE = re.compile(
    r"\b(?:based on|derived from|calculated from|produced from|uses? as input|using)\b", re.I
)


@lru_cache(maxsize=4096)
def measurements(text: str) -> frozenset[str]:
    result = mentioned_measurements(text)
    result.update(name for name, pattern in _MEASURE_PATTERNS.items() if pattern.search(text))
    if "snow cover extent" in result:
        result.discard("snow cover")
    for measure in result & _BROADER_OUTPUT.keys():
        result.difference_update(_BROADER_OUTPUT[measure])
    return frozenset(result)


@lru_cache(maxsize=4096)
def described_outputs(
    text: str, *, translated: bool = False
) -> tuple[tuple[str, frozenset[str]], ...]:
    """Keep the output clause and its source sentence together."""
    outputs = []
    for sentence in _SENTENCE.split(text):
        if _OUTPUT_LEAD.match(sentence.strip()):
            before_inputs = _INPUT_CLAUSE.split(sentence, maxsplit=1)[0]
            if translated:
                before_inputs = translated_eo_wording(before_inputs)
            if found := measurements(before_inputs):
                outputs.append((sentence, found))
    return tuple(outputs)


_PROJECTS = {
    "persistent drought": r"\b(?:multi[ -]year droughts?|droughts? (?:persists?|lasts?) (?:for )?(?:several|multiple) years|persistent droughts?)\b",
    "river plastic litter": (
        r"\b(?:plastic(?: litter| pollution)?|litter)\b[^.!?]{0,100}\b(?:rivers?|riverbanks?|streams?)\b"
        r"|\b(?:rivers?|riverbanks?|streams?)\b[^.!?]{0,100}\b(?:plastic(?: litter| pollution)?|litter)\b"
    ),
    "citizen monitoring": r"\b(?:citizen science|community[ -]based monitoring|volunteer monitoring|volunteers? (?:who )?collect)\b",
    "school participation": r"\b(?:school (?:pupils|students|classes)|schools|schoolchildren|pupils)\b",
    "biodiversity": r"\b(?:biodiversity|biological diversity)\b",
    "automated monitoring": r"\b(?:hyperautomation|automation|automat(?:e|es|ed|ing))\b",
}
_PROJECT_PATTERNS = {name: re.compile(expression, re.I) for name, expression in _PROJECTS.items()}
_DROUGHT_MECHANISM = re.compile(r"\b(?:mechanisms?|processes|drivers|causes)\b", re.I)


@lru_cache(maxsize=4096)
def project_topics(text: str) -> frozenset[str]:
    result = {name for name, pattern in _PROJECT_PATTERNS.items() if pattern.search(text)}
    if "persistent drought" in result and _DROUGHT_MECHANISM.search(text):
        result.add("drought mechanisms")
    return frozenset(result)
