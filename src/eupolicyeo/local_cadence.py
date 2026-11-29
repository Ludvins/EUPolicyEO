"""Read documented output cadence without treating input imagery as output."""

import re

_UNIT = r"hour|day|week|month|year"
_COUNT = r"[1-9]\d{0,2}|one|two|three|five|seven|ten|fifteen|thirty"
_LABELS = {
    "hourly": (1, "hour"),
    "daily": (1, "day"),
    "weekly": (1, "week"),
    "fortnightly": (2, "week"),
    "monthly": (1, "month"),
    "yearly": (1, "year"),
    "annual": (1, "year"),
    "annually": (1, "year"),
}
_COUNTS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "five": 5,
    "seven": 7,
    "ten": 10,
    "fifteen": 15,
    "thirty": 30,
}
_CADENCE = re.compile(
    rf"\b(?:every|each|once per)\s+(?:(?P<count>{_COUNT})\s+)?(?P<unit>{_UNIT})s?\b"
    rf"|\b(?P<step>{_COUNT})[ -]?(?P<adj>hourly|daily|weekly|monthly|yearly)\b"
    rf"|\b(?P<window>{_COUNT})[ -](?P<window_unit>{_UNIT})\s+(?:composit(?:es?|ing)|output|intervals?|periods?|windows?|cadence|L[1-4])\b"
    r"|\b(?:maps?|rasters?|observations?) per (?P<frequency>hour)\b"
    r"|\b(?P<word>hourly|daily(?!\s+cycle)|weekly|fortnightly|monthly|yearly|annually|annual)\b",
    re.I,
)
_OUTPUT_FIRST = re.compile(
    r"(?:^|[.!?]\s+)(?:this (?:product|collection|dataset) )?"
    r"(?:provides |delivers |produces |"
    r"(?:temporal resolution|output cadence)\s*(?:is |of |:\s*)?)",
    re.I,
)
_REFORMAT = re.compile(r"\breformats? the\s+(?=[^\n]{1,120}\binto (?:a )?time[ -]?series\b)", re.I)

Cadence = tuple[int, str]


def _parse(match: re.Match[str]) -> Cadence:
    if match["frequency"]:
        return 1, match["frequency"].lower()
    if word := match["word"]:
        return _LABELS[word.lower()]
    count = (match["count"] or match["step"] or match["window"] or "1").lower()
    unit = match["unit"] or match["window_unit"]
    return (
        int(count) if count.isdecimal() else _COUNTS[count],
        unit.lower() if unit else _LABELS[match["adj"].lower()][1],
    )


def requested_cadence(query: str, *, within_day_groups: bool = False) -> Cadence | None:
    values = {_parse(match) for match in _CADENCE.finditer(query)}
    if within_day_groups:
        values.discard((1, "hour"))
    return next(iter(values)) if len(values) == 1 else None


def documented_cadence(title: str, description: str) -> tuple[Cadence, str, str] | None:
    title_matches = list(_CADENCE.finditer(title))
    if title_matches:
        if len({_parse(match) for match in title_matches}) == 1:
            return _parse(title_matches[0]), "title", title
        return None
    sentences = re.split(r"(?<=[.!?])\s+|\n+", description)
    evidence = [
        (_parse(match), sentence)
        for sentence in sentences
        for pattern in (_OUTPUT_FIRST, _REFORMAT)
        if (prefix := pattern.search(sentence)) is not None
        and (match := _CADENCE.match(sentence, prefix.end())) is not None
    ]
    if evidence and len({value for value, _ in evidence}) == 1:
        return evidence[0][0], "collection description", evidence[0][1]
    return None


def cadence_label(value: Cadence) -> str:
    count, unit = value
    return f"Every {unit}" if count == 1 else f"Every {count} {unit}s"
