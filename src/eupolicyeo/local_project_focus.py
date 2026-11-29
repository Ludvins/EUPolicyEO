"""Corroborate specific CORDIS activities and programme names in source text."""

import re

from .local_checks import EvidenceCheck, check

_CUMULATIVE = (
    r"\b(?:cumulative (?:environmental |human |anthropogenic )?(?:pressures?|stressors?|impacts?|effects?)|"
    r"(?:combined|joint|interacting) (?:effects?|impacts?) (?:of|from) (?:multiple |human )?(?:pressures?|stressors?))\b"
)
_FIRE = (
    r"\b(?:(?:wildfire|fire)[ -](?:management|mitigation|prevention|suppression)|"
    r"(?:manag\w*|mitigat\w*|prevent\w*) (?:wildfires?|fires?)|(?:prescribed|controlled|cultural) burn\w*)\b"
)
_MONITORING_QUERY = (
    r"\b(?:biodiversity monitoring|monitor\w* (?:of )?(?:biological diversity|biodiversity)|"
    r"(?:species|habitat|wildlife) monitoring)\b"
)
_ECOLOGICAL_ENTITY = r"(?:biodiversity|biological diversity|species|habitats?|birds?|wildlife|ecological status|conservation status)"
_MONITORING = (
    rf"\b(?:{_ECOLOGICAL_ENTITY}[^.!?]{{0,95}}\b(?:monitor\w*|surveys?)|"
    rf"(?:monitor\w*|survey\w*)\b[^.!?]{{0,95}}\b{_ECOLOGICAL_ENTITY})\b"
)
_OCEAN_TWIN = r"\b(?:digital twin (?:of the )?ocean|EDITO(?:-Infra|-Model Lab)?)\b"
LAND_SEA_INTERFACE = re.compile(
    r"\b(?:land[ –—-]sea (?:interface|transition|boundary)|"
    r"(?:interface|transition|boundary) between (?:the )?land and (?:the )?sea)\b",
    re.I,
)
_COASTAL_WETLAND = re.compile(r"\bcoastal wetlands?\b", re.I)
_INDOOR_AIR = re.compile(r"\b(?:indoor air quality|air quality indoors)\b", re.I)
_TRANSLATED_FOCUS = {
    "Land–sea interface": LAND_SEA_INTERFACE,
    "Coastal wetlands": _COASTAL_WETLAND,
    "Indoor air quality": _INDOOR_AIR,
}
_NEGATED_FOCUS = re.compile(r"\b(?:without|does not|did not|excludes?|lack(?:s|ed|ing)?)\b", re.I)
_PROGRAMME_ROLE = re.compile(
    r"\b(?:integrat\w*|build\w*|deliver\w*|contribut\w*|infrastructure|models?|develop\w*)\b",
    re.I,
)
_RULES = {
    label: (re.compile(query, re.I), re.compile(source, re.I))
    for label, query, source in (
        ("Cumulative environmental pressures", _CUMULATIVE, _CUMULATIVE),
        ("Fire management", _FIRE, _FIRE),
        ("Biodiversity monitoring", _MONITORING_QUERY, _MONITORING),
        ("Digital Twin Ocean", _OCEAN_TWIN, _OCEAN_TWIN),
    )
}
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")
_MARINE = re.compile(r"\b(?:marine|ocean|aquatic)\b", re.I)
_DATA = re.compile(
    r"\b(?:interopera\w*|standardi[sz]\w*|harmoni[sz]\w*|reference librar\w*|EMODnet|European Marine Observation and Data Network)\b",
    re.I,
)


def requested_project_focus(query: str, *, translated: bool = False) -> tuple[str, ...]:
    focus = tuple(label for label, (pattern, _) in _RULES.items() if pattern.search(query))
    if translated:
        focus += tuple(
            label for label, pattern in _TRANSLATED_FOCUS.items() if pattern.search(query)
        )
    return focus


def project_focus_checks(
    title: str, objective: str, requested: tuple[str, ...]
) -> list[EvidenceCheck] | None:
    """Return the focus evidence, or exclude a record with an unsupported focus."""
    if not requested:
        return []
    sources = [
        ("title", title),
        *(("project objective", text) for text in _SENTENCES.split(objective)),
    ]
    twin = None
    if "Digital Twin Ocean" in requested:
        twin_pattern = _RULES["Digital Twin Ocean"][1]
        twin = next(
            (
                (field, text)
                for field, text in sources
                if twin_pattern.search(text) and (field == "title" or _PROGRAMME_ROLE.search(text))
            ),
            None,
        )
    rows = []
    for label in requested:
        translated = label in _TRANSLATED_FOCUS
        pattern = _TRANSLATED_FOCUS[label] if translated else _RULES[label][1]
        evidence = (
            twin
            if label == "Digital Twin Ocean"
            else next(
                (
                    (field, text)
                    for field, text in sources
                    if pattern.search(text) and (not translated or not _NEGATED_FOCUS.search(text))
                ),
                None,
            )
        )
        if evidence:
            rows.append(check("Project focus", label, label, *evidence))
        elif label == "Digital Twin Ocean" and (contribution := _marine_data_contribution(sources)):
            # A documented marine data contribution can be useful without a named affiliation.
            rows.extend(
                (
                    check("Project focus", label, None),
                    check(
                        "Supporting contribution",
                        "Marine monitoring data",
                        "Marine data interoperability",
                        *contribution,
                    ),
                )
            )
        elif label == "Biodiversity monitoring" and twin:
            rows.append(check("Project focus", label, None))
        else:
            return None
    return rows


def _marine_data_contribution(sources: list[tuple[str, str]]) -> tuple[str, str] | None:
    if not any(
        _MARINE.search(text) and re.search(r"\bmonitor\w*\b", text, re.I) for _, text in sources
    ):
        return None
    return next(((field, text) for field, text in sources if _DATA.search(text)), None)
