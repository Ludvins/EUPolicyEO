"""Offline query translation with conservative checks on search constraints."""

import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from .storage import file_hash, read_json

PACKAGES = {
    "es": (
        "translate-es_en-1_0",
        "es_en",
        "1b963aa0e0cb6e5ce874f0aa1a1949a19bc4d762e833532239a8834340f6b378",
    ),
    "fr": (
        "translate-fr_en-1_9",
        "translate-fr_en-1_9",
        "3b3052fee6bb1e8e8e632a26a723eb2a2c7710dfe73ba61ffd9b83e85d4f14c1",
    ),
    "de": (
        "translate-de_en-1_3",
        "translate-de_en-1_3",
        "becc2b0011f8249fcb89be9ecb75ba0d876b1fab93c28ee6ff0420936897d637",
    ),
}
MODEL_FILES = frozenset(
    {
        "sentencepiece.model",
        "model/config.json",
        "model/model.bin",
        "model/shared_vocabulary.json",
        "model/shared_vocabulary.txt",
    }
)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_IDENTIFIER = re.compile(
    r"\b(?:sentinel\s*[-–]?\s*[1-6][ab]?|landsat\s*[-–]?\s*\d+|airswot|"
    r"geotiff|netcdf|geojson|cog|laea|utm|modis|viirs|grace(?:\s*[-–]\s*fo)?|gedi|icesat[-–]?2)\b",
    re.I,
)
_EXCLUSION = re.compile(
    r"\b(?:sin|excepto|salvo|excluy\w+|sans|sauf|hors|exclu\w*|"
    r"ohne|außer|ausser|nicht|kein\w*|ausschließ\w*)\b",
    re.I,
)
_NON_FOREST = re.compile(r"\b(?:zonas|áreas|superficies) sin bosque\b", re.I)
_URBAN_NATURE_PLAN = re.compile(r"\bplan(?:es)? de naturaleza urbana\b", re.I)
_URBAN_PLAN_TRANSLATION = re.compile(r"\burban (?:(?:nature|greening) )?(plans?)\b", re.I)
_BOUND = {
    "max": re.compile(
        r"\b(?:au plus|au maximum|tout au plus|como m[áa]ximo|a lo sumo|maximal|"
        r"h[öo]chstens|at most|at a maximum|maximum|or finer|up to|no coarser than)\b",
        re.I,
    ),
    "min": re.compile(r"\b(?:au moins|al menos|mindestens|at least|minimum)\b", re.I),
    "exact": re.compile(r"\b(?:exactement|exactamente|genau|exactly)\b", re.I),
}
_UNIT = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*[- ]?\s*(km|m|metres?|meters?|kilometres?|kilometers?)\b", re.I
)
_ENGLISH_BOUND = {
    "max": re.compile(r"\b(?:at most|at a maximum|maximum|or finer|up to|no coarser than)\b", re.I),
    "min": re.compile(r"\b(?:at least|minimum)\b", re.I),
    "exact": re.compile(r"\bexactly\b", re.I),
}
_CATALOGUE_WORDING = (
    (r"\bfoliar area index\b", "leaf area index"),
    (r"\bland coverage\b", "land cover"),
    (
        r"\bGeoTIFF(?:s)? (version \d+(?:\.\d+)?) optimized for the cloud\b",
        r"cloud-optimized GeoTIFF \1",
    ),
    (r"\bGeoTIFF(?:s)? optimized for the cloud\b", "cloud-optimized GeoTIFF"),
    (r"\bforestless areas\b", "non-forest areas"),
    (r"\bdensity of wooded cover\b", "tree cover density"),
    (r"\bmixed cultivation of legumes and cereals\b", "legume cereal intercropping"),
    (r"\bimages (Sentinel(?:-\d)?)\b", r"\1 images"),
    (r"\bphotographs provided by citizens\b", "crowdsourced images"),
    (r"\bsubpixel\b", "sub-pixel"),
    (r"\b(?:throughout|across|all over) the world\b", "worldwide"),
    (r"\b(in|from|during|covering) the year (\d{4})\b", r"\1 \2"),
)
_SOURCE_CADENCE = {
    "day": re.compile(r"\b(?:diari[oa]s?|quotidien\w*|täglich\w*)\b", re.I),
    "month": re.compile(r"\b(?:mensual\w*|mensuel\w*|monatlich\w*)\b", re.I),
    "year": re.compile(r"\b(?:anual\w*|annuel\w*|jährlich\w*)\b", re.I),
}
_ENGLISH_CADENCE = {
    "day": re.compile(r"\b(?:daily|every day|each day)\b", re.I),
    "month": re.compile(r"\b(?:monthly|every month|each month)\b", re.I),
    "year": re.compile(r"\b(?:annual\w*|yearly|every year|each year)\b", re.I),
}


def _numbers(text: str) -> Counter:
    return Counter(Decimal(number.replace(",", ".")) for number in _NUMBER.findall(text))


def _identifiers(text: str) -> Counter:
    return Counter(re.sub(r"[\s–-]+", "", value.casefold()) for value in _IDENTIFIER.findall(text))


def source_instruments(text: str) -> set[str]:
    return set(_identifiers(text)) - {"geotiff", "netcdf", "geojson", "cog", "laea", "utm"}


def _distances(text: str) -> Counter:
    return Counter(
        Decimal(amount.replace(",", ".")) * (1000 if unit.lower().startswith(("kilo", "km")) else 1)
        for amount, unit in _UNIT.findall(text)
    )


def checked_translation(original: str, english: str) -> str | None:
    if (
        not english
        or "⁇" in english
        or _EXCLUSION.search(_NON_FOREST.sub("", original))
        or _numbers(original) != _numbers(english)
        or _identifiers(original) != _identifiers(english)
        or _distances(original) != _distances(english)
        or any(
            bool(pattern.search(original)) != bool(_ENGLISH_BOUND[key].search(english))
            for key, pattern in _BOUND.items()
        )
        or any(
            pattern.search(original) and not _ENGLISH_CADENCE[key].search(english)
            for key, pattern in _SOURCE_CADENCE.items()
        )
    ):
        return None
    if _URBAN_NATURE_PLAN.search(original) and not re.search(
        r"\burban nature plans?\b", english, re.I
    ):
        matches = list(_URBAN_PLAN_TRANSLATION.finditer(english))
        if len(matches) != 1:
            return None
        english = _URBAN_PLAN_TRANSLATION.sub(r"urban nature \1", english)
    return english


@dataclass(frozen=True)
class QueryTranslation:
    language: str
    english: str | None


class TranslationUnavailable(RuntimeError):
    pass


class LocalQueryTranslator:
    def __init__(self, root: Path):
        from lingua import Language, LanguageDetectorBuilder

        self.root = root
        self.languages = {Language.SPANISH: "es", Language.FRENCH: "fr", Language.GERMAN: "de"}
        self.detector = (
            LanguageDetectorBuilder.from_languages(
                Language.ENGLISH,
                Language.SPANISH,
                Language.FRENCH,
                Language.GERMAN,
                Language.ITALIAN,
                Language.PORTUGUESE,
                Language.DUTCH,
            )
            .with_minimum_relative_distance(0.15)
            .build()
        )

    @lru_cache(maxsize=3)
    def _model(self, language: str):
        import ctranslate2
        import sentencepiece

        path = self.root / language
        manifest = read_json(path / "manifest.json")
        files = manifest["files"]
        if (
            manifest["archive_sha256"] != PACKAGES[language][2]
            or set(files) - MODEL_FILES
            or not {"model/model.bin", "sentencepiece.model"} <= set(files)
            or any(file_hash(path / name) != expected for name, expected in files.items())
        ):
            raise ValueError("Local translation model failed its integrity check")
        return (
            ctranslate2.Translator(str(path / "model"), device="cpu", intra_threads=2),
            sentencepiece.SentencePieceProcessor(model_file=str(path / "sentencepiece.model")),
        )

    def __call__(self, query: str) -> QueryTranslation | None:
        language = self.languages.get(self.detector.detect_language_of(query))
        if language is None:
            return None
        try:
            model, tokenizer = self._model(language)
            tokens = tokenizer.encode(query, out_type=str)
            if len(tokens) > 160:
                return QueryTranslation(language, None)
            result = model.translate_batch([tokens], beam_size=4, max_decoding_length=256)[
                0
            ].hypotheses[0]
        except (ImportError, KeyError, OSError, RuntimeError, ValueError) as exc:
            raise TranslationUnavailable("Local translation model is unavailable") from exc
        english = " ".join(tokenizer.decode(result).replace("▁", " ").split())
        for pattern, replacement in _CATALOGUE_WORDING:
            english = re.sub(pattern, replacement, english, flags=re.I)
        if re.search(r"\bbosques? de frondosas\b", query, re.I):
            english = re.sub(r"\blush forests?\b", "broadleaved forest", english, flags=re.I)
        if re.search(r"\bcobertura del suelo\b", query, re.I):
            english = re.sub(r"\bsoil coverage\b", "land cover", english, flags=re.I)
        if re.search(r"\bMobilfunk\b", query, re.I):
            english = re.sub(r"\bmobile phones?\b", "cellular networks", english, flags=re.I)
        if re.search(r"\bVertrauensschicht\b", query, re.I):
            english = re.sub(r"\blayers? of trust\b", "confidence layer", english, flags=re.I)
        if re.search(r"\bvariables essentielles de biodiversité\b", query, re.I):
            english = re.sub(
                r"\bkey biodiversity variables\b",
                "essential biodiversity variables",
                english,
                flags=re.I,
            )
        verified = checked_translation(query, english) if len(result) < 256 else None
        return QueryTranslation(language, verified)


def load_local_translator(root: Path) -> LocalQueryTranslator | None:
    if not all((root / lang / "manifest.json").is_file() for lang in PACKAGES):
        return None
    try:
        return LocalQueryTranslator(root)
    except ImportError:
        return None
