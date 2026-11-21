import pytest

from music_recap.normalize import album_key, normalize_album, normalize_artist, strip_edition


@pytest.mark.parametrize(
    "raw",
    [
        "In Rainbows",
        "in rainbows",
        "  In   Rainbows ",
        "In Rainbows (Deluxe Edition)",
        "In Rainbows [Remastered]",
        "In Rainbows - Remastered 2016",
        "In Rainbows (Deluxe) [2009 Remaster]",
        "In Rainbows (Expanded Edition)",
        "In Rainbows (Super Deluxe)",
    ],
)
def test_editions_collapse(raw):
    assert normalize_album(raw) == "in rainbows"


def test_portuguese_edition():
    assert normalize_album("KM2 (De Luxo)") == "km2"


def test_strip_edition_keeps_case():
    assert strip_edition("Solar Power (Deluxe Edition)") == "Solar Power"


@pytest.mark.parametrize(
    "raw",
    [
        "Rainha dos Raios (Ao Vivo)",  # disco ao vivo e outro album
        "Brat and it's completely different but also still brat",
        "Live at Carnegie Hall",
        "Lost Weekend",
        "Nevermind (Live Version)",
        "Blue (Acoustic Version)",
    ],
)
def test_non_edition_suffixes_kept(raw):
    assert normalize_album(raw) == raw.casefold()


def test_title_that_is_only_an_edition_word_survives():
    assert normalize_album("Deluxe") == "deluxe"
    assert normalize_album("(Remastered)") != ""


def test_typographic_quotes_unified():
    assert normalize_album("Don’t Stop") == normalize_album("Don't Stop")


def test_artist_casefold_and_whitespace():
    assert normalize_artist("  ROSALÍA ") == "rosalía"
    assert normalize_artist("Charli  XCX") == "charli xcx"


def test_album_key_tuple():
    assert album_key("Radiohead", "In Rainbows (Deluxe)") == ("radiohead", "in rainbows")
