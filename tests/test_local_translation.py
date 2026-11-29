import pytest

from eupolicyeo.local_translation import checked_translation


@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("NetCDF à 10 m", "NetCDF at 100 m"),
        ("GeoTIFF à 10 m", "NetCDF at 10 m"),
        ("NetCDF à 10 m", "NetCDF with 10 km resolution"),
        ("COG à 10 m au maximum", "COG at 10 m"),
        ("Sin Sentinel-1 en 2024", "With Sentinel-1 in 2024"),
        ("Tägliche Karten aus 2024", "Monthly maps for 2024"),
    ],
)
def test_translation_cannot_change_verified_constraints(source, translation):
    assert checked_translation(source, translation) is None


def test_translation_accepts_spelling_and_formatting_with_same_constraints():
    english = "Cloud-optimized GeoTIFF at exactly 10 metres in 2024 from Sentinel-2."
    assert (
        checked_translation("GeoTIFF optimizado, exactamente 10 m en 2024 con Sentinel-2.", english)
        == english
    )


def test_translation_preserves_the_named_urban_nature_policy():
    source = "¿Qué proyecto desarrolla planes de naturaleza urbana?"
    assert checked_translation(source, "Which project develops urban plans?") == (
        "Which project develops urban nature plans?"
    )
    assert checked_translation(source, "Which project develops biodiversity policy?") is None
    assert checked_translation("planes urbanos", "urban plans") == "urban plans"
