"""Verify how land-surface temperature statistics are aggregated."""

import re
from dataclasses import dataclass
from functools import lru_cache

from .local_checks import EvidenceCheck, check

BY_HOUR = "Grouped by hour of day"
WHOLE_PERIOD = "Pooled across hours"
_OBSERVATIONS = "Hourly observations"
_INDEX = "Thermal Condition Index"
_DIURNAL = re.compile(
    r"\b(?:diurnal|daily cycle|hours? of (?:the )?day|each of the 24 hours|"
    r"separately (?:for|by) (?:each )?hour|(?:for|by) each hour)\b",
    re.I,
)
_POOLED = re.compile(
    r"\b(?:regardless of (?:any )?(?:specific )?hour|(?:pool\w*|aggregat\w*|combin\w*) across (?:all )?hours|"
    r"without (?:grouping|splitting|separating) by hour|across all hours)\b",
    re.I,
)
_THERMAL_INDEX = re.compile(r"\b(?:thermal condition index|lst[ -]tci)\b", re.I)
_STATISTICS = {
    "Minimum": re.compile(r"\b(?:minimum|minima)\b", re.I),
    "Median": re.compile(r"\bmedians?\b", re.I),
    "Maximum": re.compile(r"\b(?:maximum|maxima)\b", re.I),
    "Mean": re.compile(r"\b(?:mean|average)\b", re.I),
}
_STAT_CONTEXT = re.compile(
    r"\b(?:temperature|LST|statistic\w*|composit\w*|calculated|reported)\b", re.I
)
_SUMMARY = re.compile(r"\b(?:statistics|statistical overview|composites?)\b", re.I)
_GRID_LIMIT = re.compile(
    r"\b(?:minimum|maximum)\s+(?:spatial (?:resolution|spacing)|\d+(?:\.\d+)?\s*(?:m|km)\b)", re.I
)
_HOURLY = re.compile(r"\bhourly\b", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_INPUT = re.compile(r"\b(?:as (?:an? )?input|input imagery|derived from|based on)\b", re.I)


@dataclass(frozen=True)
class TemperatureCriteria:
    grouping: str | None
    statistics: frozenset[str]
    thermal_index: bool
    summary: bool


def _statistics(text: str) -> frozenset[str]:
    return frozenset(name for name, pattern in _STATISTICS.items() if pattern.search(text))


def requested_temperature(query: str) -> TemperatureCriteria:
    thermal_index = bool(_THERMAL_INDEX.search(query))
    statistics = _statistics(_GRID_LIMIT.sub("", query))
    summary = bool(_SUMMARY.search(query))
    diurnal = _DIURNAL.search(query)
    if _POOLED.search(query):
        grouping = WHOLE_PERIOD
    elif diurnal and (
        statistics or summary or not diurnal[0].lower().startswith(("for each", "by each"))
    ):
        grouping = BY_HOUR
    else:
        grouping = WHOLE_PERIOD if thermal_index else None
    return TemperatureCriteria(grouping, statistics, thermal_index, summary)


@lru_cache(maxsize=512)
def temperature_checks(
    title: str, description: str, request: TemperatureCriteria
) -> tuple[EvidenceCheck, ...]:
    """Attach a catalogue excerpt to each verified statistic or grouping."""
    passages = [("title", title)] + [
        ("collection description", sentence)
        for sentence in _SENTENCE.split(description)
        if not _INPUT.search(sentence)
    ]
    pooled = next(((field, text) for field, text in passages if _POOLED.search(text)), None)
    diurnal = next(((field, text) for field, text in passages if _DIURNAL.search(text)), None)
    index = next(((field, text) for field, text in passages if _THERMAL_INDEX.search(text)), None)
    raw = _HOURLY.search(title) and not any(_statistics(text) for _, text in passages)
    shape, proof = (
        (WHOLE_PERIOD, pooled)
        if pooled
        else (BY_HOUR, diurnal)
        if diurnal
        else (WHOLE_PERIOD, index)
        if index
        else (_OBSERVATIONS, ("title", title))
        if raw
        else (None, (None, None))
    )
    rows = []
    if request.grouping:
        rows.append(
            check(
                "Temperature grouping",
                request.grouping,
                shape,
                *proof,
                matches=shape == request.grouping,
            )
        )
    if request.thermal_index:
        rows.append(
            check("Temperature index", _INDEX, _INDEX if index else None, *(index or (None, None)))
        )
    if request.summary and not (request.statistics or request.grouping):
        overview = next(((field, text) for field, text in passages if _SUMMARY.search(text)), None)
        cited = overview or (proof if shape in {BY_HOUR, WHOLE_PERIOD} else None)
        rows.append(
            check(
                "Temperature statistic",
                "Statistical summary",
                "Statistical summary" if cited else _OBSERVATIONS if raw else None,
                *(cited or (("title", title) if raw else (None, None))),
                matches=bool(cited),
            )
        )
    for name in sorted(request.statistics):
        evidence = next(
            (
                (field, text)
                for field, text in passages
                if _STATISTICS[name].search(text) and _STAT_CONTEXT.search(text)
            ),
            None,
        )
        if evidence:
            rows.append(check("Temperature statistic", name, name, *evidence))
        elif raw:
            rows.append(
                check("Temperature statistic", name, _OBSERVATIONS, "title", title, matches=False)
            )
        else:
            rows.append(check("Temperature statistic", name, None))
    return tuple(rows)
