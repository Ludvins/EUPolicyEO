"""Documented topic and method pairs for supporting workstation results."""

import re

_SUBJECTS = {
    "soil erosion": r"\b(?:soil erosion|soil loss|erosion of soil|erosion by water)\b",
    "peatlands": r"\b(?:peatlands?|peat soils?|peat bogs?)\b",
    "wetland restoration": r"\b(?:wetland\w* restor\w*|restor\w* (?:of )?(?:\w+ ){0,2}wetland\w*|rewett\w*)\b",
    "forest monitoring": r"\b(?:forests?|forest inventories|silvicultur\w*)\b",
    "urban trees": r"\b(?:urban trees?|city trees?|trees in (?:our )?cities|urban tree canopy)\b",
    "insect monitoring": r"\b(?:insects?|pollinators?|arthropods?)\b",
    "riparian vegetation": r"\b(?:riparian vegetation|riparian forests?|riverine vegetation)\b",
    "aquatic turbidity": r"\b(?:water turbidity|turbidity|suspended particulate matter)\b",
    "river restoration": r"\b(?:river restor\w*|restor\w* (?:of )?(?:\w+ ){0,2}river\w*)\b",
    "environmental DNA": r"\b(?:environmental dna|edna|dna based)\b",
    "biomass": r"\b(?:biomass|above ground carbon|vegetation carbon stock)\b",
    "marine heatwaves": r"\b(?:marine|ocean(?:ic)?) heat[ -]?waves?\b",
}
_METHODS = {
    "remote sensing": r"\b(?:remote sensing|satellites?|earth observation)\b",
    "field sampling": r"\b(?:field (?:plots?|surveys?|sampling|measurements?|trials?)|ground truth|ground (?:plots?|measurements?)|in situ (?:observations?|data|measurements?|surveys?))\b",
    "camera-based detection": r"\b(?:cameras?|image (?:recognition|identification|classification)|smart traps?|computer vision)\b",
    "uncrewed airborne surveys": r"\b(?:drones?|uavs?|unmanned aerial|uncrewed aerial)\b",
    "sediment sampling": r"\b(?:sediment(?:s| cores?| sampling)?|benthic sample\w*)\b",
    "carbon monitoring and verification": r"\b(?:MRV|monitoring,? reporting,? and verification)\b",
}
_SETTINGS = {
    "farm or crop settings": r"\b(?:agricultur\w*|cropland|farmland|farm\w*|cultivat\w*|crop\w*)\b",
    "rainfall": r"\b(?:rainfall|heavy rain|precipitation|erosive storms?)\b",
    "drainage": r"\b(?:drainag\w*|drained|rewett\w*)\b",
}
_PATTERNS = {
    name: re.compile(pattern, re.I) for name, pattern in (_SUBJECTS | _METHODS | _SETTINGS).items()
}
_EO_SUPPORT = tuple(
    (re.compile(query, re.I), re.compile(source, re.I), note, terms)
    for query, source, note, terms in (
        (
            r"\bwet snow\b",
            r"\bwet[ /-]dry snow\b",
            "The product classifies wet and dry snow within its fractional-snow mask. Check that the mask and land-cover limits suit the requested area.",
            "wet dry snow state condition",
        ),
        (
            r"\b(?:open|surface)[ -]water extent\b.*\b(?:seasons?|seasonal)\b|\bseasonal\b.*\b(?:open|surface)[ -]water extent\b",
            r"\b(?:maps? of|measures?|estimates?) permanent water bod(?:y|ies) extent\b",
            "The product maps permanent water extent. Seasonal inundation and local observations still need evidence.",
            "permanent water body extent monthly maps",
        ),
        (
            r"\b(?:vegetation|canopy|plant|crop) water stress\b",
            r"\b(?:provides|estimates|maps) (?:actual )?evapotranspiration[^.!?]*\bcanopy transpiration\b",
            "Canopy transpiration is an indirect indicator. Check drought-year coverage and validate how it relates to vegetation water stress.",
            "actual evapotranspiration soil evaporation canopy transpiration",
        ),
        (
            r"\bwetlands?\b.*\b(?:open[ -]water|water occurrence)\b|\b(?:open[ -]water|water occurrence)\b.*\bwetlands?\b",
            r"\bland cover\b[^!?]{0,220}\bclasses\b[^!?]{0,190}\bwetlands\b",
            "The classification includes a wetland class. Check persistence and local habitat accuracy before treating it as a wetland inventory.",
            "land cover map classes grasslands wetlands croplands permanent water bodies",
        ),
        (
            r"\bwetlands?\b.*\b(?:open[ -]water|water occurrence)\b|\b(?:open[ -]water|water occurrence)\b.*\bwetlands?\b",
            r"\b(?:presence and condition of water surfaces|maps? of permanent water bod(?:y|ies) extent)\b",
            "The product describes water occurrence. Establish wetland habitat separately with a land-cover classification or validated inventory.",
            "presence condition water surfaces water cover duration permanent water body extent",
        ),
        (
            r"\bland[ -]use (?:transitions?|change)\b",
            r"\bland cover map\b.*\bland cover changes?\b",
            "Changes in mapped land cover can help locate transitions. Confirm land use with local classes or a separate use dataset.",
            "land cover map land cover changes",
        ),
        (
            r"\b(?:mowing frequency|number of (?:grassland mowing events|cuts))\b",
            r"\bgrassland mowing dates\b",
            "The product records mowing dates. Use the event layers to derive a count and check their detection limits.",
            "grassland mowing dates date of mowing events",
        ),
        (
            r"\bnumber of (?:grassland mowing events|cuts)\b",
            r"\b(?:mowing events|mowing frequency)\b[^.!?]{0,160}\b4\s*\+",
            "The product maps mowing frequency in classes. Its highest class combines four or more events, so an exact total needs event-level evidence.",
            "grassland mowing events number mowing frequency",
        ),
    )
)
_SPANISH = (
    (r"\bsuperficie(?:s)? quemada(?:s)?\b", "burned area"),
    (r"\bextensi[oó]n (?:de )?(?:agua|aguas)\b", "water extent"),
    (r"\bisla(?:s)? de calor\b", "heat island"),
    (r"\bhielo (?:de )?lagos?\b", "lake ice"),
    (r"\bteledetecci[oó]n\b", "remote sensing"),
    (r"\bproductos satelitales\b", "satellite products"),
    (r"\brestauraci[oó]n (?:de )?humedales\b", "wetland restoration"),
    (r"\bhumedales\b", "wetlands"),
    (r"\bmediterr[aá]neos?\b", "Mediterranean"),
    (r"\bespaña\b", "Spain"),
    (r"\bbosques\b", "forest"),
    (r"\bproyectos europeos\b", "European projects"),
    (r"\b(?:para (?:estimar|verificar)|en los|del|que usan)\b", " "),
)


def interpret_query(text: str) -> str:
    normalized = text
    for pattern, replacement in _SPANISH:
        normalized = re.sub(pattern, replacement, normalized, flags=re.I)
    return " ".join(normalized.split())


def concepts(text: str) -> set[str]:
    normalized = text.replace("-", " ")
    return {label for label, pattern in _PATTERNS.items() if pattern.search(normalized)}


def requested_methods(query_concepts: set[str]) -> set[str]:
    return (
        query_concepts.intersection(_METHODS) if query_concepts.intersection(_SUBJECTS) else set()
    )


def requested_subjects(query_concepts: set[str]) -> set[str]:
    return query_concepts.intersection(_SUBJECTS)


def required_project_topic(query_concepts: set[str]) -> set[str]:
    return query_concepts.intersection({"marine heatwaves", "carbon monitoring and verification"})


def eo_support_rules(query: str) -> tuple[tuple[re.Pattern[str], str, str], ...]:
    return tuple(
        (source, note, terms)
        for pattern, source, note, terms in _EO_SUPPORT
        if pattern.search(query)
    )


def supporting_methods(query_concepts: set[str], source_concepts: set[str]) -> list[str]:
    """Require an environmental subject and a separate requested method or setting."""
    shared = query_concepts & source_concepts
    if not shared.intersection(_SUBJECTS):
        return []
    if not shared.intersection(_METHODS | _SETTINGS):
        return []
    return sorted(shared)
