"""Check CORDIS query clauses against original titles and objective sentences."""

import re
from dataclasses import dataclass
from functools import lru_cache

from .local_checks import EvidenceCheck, check
from .local_project_focus import LAND_SEA_INTERFACE
from .retrieval import evidence_term, tokenize

_INTRO = re.compile(
    r"^(?:which|what|find|identify|locate|look for)\s+"
    r"(?:(?:a|an|the|EU|European|CORDIS|funded|research)\s+)*"
    r"(?:projects?|grants?|initiatives?|research|work)\s+(?:(?:that|which)\s+)?",
    re.I,
)
_PURPOSE_VERB = r"(?:assess|evaluate|estimate|predict|support|identify|detect|measure|monitor|map|reduce|improve|test|track|compare|understand|develop|achieve|combine)"
_DELIVERY_VERB = r"(?:gives?|provid\w*|deliver\w*|develop\w*|help\w*|disseminat\w*|establish\w*|open\w*|evaluat\w*)"
_BOUNDARIES = re.compile(
    r"\s+(?:(?P<method>using|that uses|through|via|by means of|based on)\s+"
    rf"|(?P<purpose>to)\s+(?={_PURPOSE_VERB}\b)"
    rf"|(?P<delivery>and)\s+(?={_DELIVERY_VERB}\b)"
    r"|(?P<setting>in|across|within)\s+(?=(?:[A-Z][a-z]+\b|(?:urban|marine|forest|coastal|agricultural)\s)))",
    re.I,
)
_SETTING = re.compile(r"^(?:[A-Z][\w-]+\b|(?:urban|marine|forest|coastal|agricultural)\s)")
_SENTENCE = re.compile(
    r"(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bet al\.)(?<!\bvs\.)(?<=[.!?])\s+|\n+",
    re.I,
)
_NEGATIVE = re.compile(
    r"\b(?:lack(?:s|ed|ing)?|does not|do not|did not|will not|cannot|fails? to|unavailable)\b", re.I
)
_FILLER = frozenset(
    "academic aim answer based bring brings bringing can could do does find give gives giving grant "
    "has have help helps helping how identify intended look looking made need new overall project "
    "projects provides provide providing relevant research seek show studies study together use uses using "
    "want what where which who will would".split()
)
_ALIASES = (
    (re.compile(r"\bnature[- ]based solutions?\b|\bNBS\b", re.I), "naturebasedsolution"),
    (
        re.compile(
            r"\b(?:free (?:and easy )?access|freely accessible|publicly accessible|open access)\b",
            re.I,
        ),
        "open access",
    ),
    (re.compile(r"\b(?:professionals?|practitioners?)\b", re.I), "practitioner"),
    (re.compile(r"\b(?:training|educational|education)\b", re.I), "education"),
    (re.compile(r"\b(?:land use|land-use)\b", re.I), "landuse"),
)
_TRANSLATED_ALIASES = (
    (re.compile(r"\b(?:remote sensing|remotely sensed)\b", re.I), "remote sensing"),
    (re.compile(r"\bgreenhouse gas(?:s?es)?\b", re.I), "greenhouse gas"),
    (re.compile(r"\b(?:reports?|reporting)\b", re.I), "reporting"),
    (LAND_SEA_INTERFACE, "land sea interface"),
    (
        re.compile(r"\b(?:in[ -]situ|on[ -]site) (?:observations?|measurements?|data)\b", re.I),
        "in situ observations",
    ),
    (
        re.compile(r"\b(?:unicellular|single[- ]cell) genomic(s?)\b", re.I),
        r"singlecell genomic\1",
    ),
    (
        re.compile(
            r"\baerial (?:imaging|imagery) (?:from|by|using) drones? "
            r"(?:equipped with|carrying) thermal(?: infrared)? cameras?\b"
            r"|\bthermal (?:imaging|imagery) (?:from|by|using) drones?\b",
            re.I,
        ),
        "thermal drone imagery",
    ),
)
_TRANSLATED_FILLER = frozenset("due more some why".split())
_LABELS = {
    "method": "Method",
    "purpose": "Purpose",
    "delivery": "Deliverable",
    "setting": "Setting",
}


@lru_cache(maxsize=4096)
def translated_project_wording(text: str) -> str:
    """Normalize equivalent method wording while keeping the cited text intact."""
    for pattern, replacement in _TRANSLATED_ALIASES:
        text = pattern.sub(replacement, text)
    return text


@lru_cache(maxsize=4096)
def _terms(text: str, translated: bool = False) -> frozenset[str]:
    for pattern, replacement in _ALIASES:
        text = pattern.sub(replacement, text)
    if translated:
        text = translated_project_wording(text)
    excluded = _FILLER | _TRANSLATED_FILLER if translated else _FILLER
    return frozenset(
        evidence_term(word) for word in tokenize(text) if len(word) > 2 and word not in excluded
    )


@dataclass(frozen=True)
class ProjectFacet:
    kind: str
    text: str
    terms: frozenset[str]


@dataclass(frozen=True)
class FacetEvidence:
    facet: ProjectFacet
    field: str
    excerpt: str
    matched: frozenset[str]

    @property
    def corroborated(self) -> bool:
        minimum = 1 if self.facet.kind == "Setting" else 2
        return len(self.matched) >= minimum and len(self.matched) / len(self.facet.terms) >= 0.60

    def row(self) -> EvidenceCheck:
        supported = self.corroborated
        documented = ", ".join(sorted(self.matched)) if supported else None
        row = check(
            f"Project {self.facet.kind.lower()}",
            self.facet.text,
            documented,
            self.field if supported else None,
            self.excerpt if supported else None,
        )
        if self.matched != self.facet.terms:
            row["status"] = "unknown"
        return row


def requested_project_facets(query: str, *, translated: bool = False) -> tuple[ProjectFacet, ...]:
    text = _INTRO.sub("", query.strip())
    parts = []
    start, kind = 0, "Activity"
    for marker in _BOUNDARIES.finditer(text):
        following = text[marker.end() :]
        if marker.lastgroup == "setting" and not _SETTING.match(following):
            continue
        parts.append((kind, text[start : marker.start()]))
        start, kind = marker.end(), _LABELS[marker.lastgroup]
    parts.append((kind, text[start:]))
    facets = []
    for kind, phrase in parts:
        phrase = phrase.strip(" .?!,;")
        terms = _terms(phrase, translated)
        if len(terms) >= (1 if kind == "Setting" else 2):
            facets.append(ProjectFacet(kind, phrase, terms))
    return tuple(facets[:4]) if len(facets) >= 2 and facets[0].kind == "Activity" else ()


def project_facet_evidence(
    title: str, objective: str, facets: tuple[ProjectFacet, ...], *, translated: bool = False
) -> tuple[FacetEvidence, ...]:
    if not facets:
        return ()
    sources = [
        ("title", title),
        *(
            ("project objective", part)
            for part in _SENTENCE.split(objective)
            if part and not _NEGATIVE.search(part)
        ),
    ]
    terms = [(field, text, _terms(text, translated)) for field, text in sources]
    result = []
    for facet in facets:
        choices = (
            FacetEvidence(facet, field, text, present & facet.terms)
            for field, text, present in terms
        )
        result.append(
            max(choices, key=lambda row: (len(row.matched), row.field == "project objective"))
        )
    return tuple(result)
