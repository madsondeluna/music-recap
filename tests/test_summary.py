from datetime import datetime

import pytest
from PIL import Image

from album_grid import artists, cli, covers, glass, itunes
from album_grid.aggregate import AlbumStat, ArtistStat, PlayRecord, aggregate_artists, top_genres
from album_grid.ranges import TimeRange


def no_sleep(_):
    pass


def rec(artist, album, track, plays=1, ts=0, genre=""):
    return PlayRecord(artist, album, track, plays, ts, genre=genre)


# Agregacao de artistas e generos

def test_artists_ranked_and_merged():
    out = aggregate_artists(
        [
            rec("Mitski", "Puberty 2", "a", 3, 10),
            rec("mitski ", "Be the Cowboy", "b", 2, 30),
            rec("Lorde", "Virgin", "c", 5, 20),
            rec("Lorde", "", "single", 0),
        ]
    )
    # Empate em 5: Mitski tocou por ultimo (ts 30), vem primeiro.
    assert [a.name for a in out] == ["Mitski", "Lorde"]
    assert out[0].albums == 2


def test_artist_counts_tracks_without_album():
    out = aggregate_artists([rec("X", "", "t", 4)])
    assert out[0].plays == 4 and out[0].albums == 0


def test_top_genres_shares():
    g = top_genres(
        [rec("a", "b", "t", 6, genre="Alternative"), rec("a", "b", "u", 3, genre="Pop"),
         rec("a", "b", "v", 1, genre="MPB"), rec("a", "b", "w", 5, genre="")],
        n=2,
    )
    assert g == [("Alternative", 0.6), ("Pop", 0.3)]


def test_top_genres_empty():
    assert top_genres([rec("a", "b", "t", 2)]) == []


# Titulo, nome do arquivo e periodo

TZ = datetime.now().astimezone().tzinfo


@pytest.mark.parametrize(
    "label, title, stem",
    [
        ("7d", "Week Summary", "week_summary_2026-11-21"),
        ("1m", "Month Summary", "month_summary_2026-11-21"),
        ("all", "All-Time Summary", "all_time_summary_2026-11-21"),
        ("2026-01-01_2026-01-31", "Summary", "summary_2026-01-01_2026-01-31"),
    ],
)
def test_title_and_stem(label, title, stem):
    tr = TimeRange(datetime(2026, 11, 14, tzinfo=TZ), datetime(2026, 11, 21, 20, tzinfo=TZ), label)
    assert cli.title_and_stem(tr) == (title, stem)
    assert " " not in stem


def test_period_text():
    tr = TimeRange(datetime(2026, 11, 14, tzinfo=TZ), datetime(2026, 11, 21, tzinfo=TZ), "7d")
    assert cli.period_text(tr) == "Nov 14 to Nov 21, 2026"
    tr = TimeRange(datetime(2025, 12, 28, tzinfo=TZ), datetime(2026, 1, 4, tzinfo=TZ), "7d")
    assert cli.period_text(tr) == "Dec 28, 2025 to Jan 4, 2026"
    tr = TimeRange(None, datetime(2026, 11, 21, tzinfo=TZ), "all")
    assert cli.period_text(tr) == "All time, as of Nov 21, 2026"


def test_system_theme(monkeypatch):
    class P:
        def __init__(self, out):
            self.stdout = out

    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: P("Dark\n"))
    assert cli.system_theme() == "dark"
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: P(""))
    assert cli.system_theme() == "light"


def test_user_remembered(isolated_home):
    cli.save_config({"user": "someone"})
    assert cli.load_config() == {"user": "someone"}


# Foto de artista (so Apple)

def test_square_image_url():
    og = "https://is1-ssl.mzstatic.com/image/thumb/AMCArtistImages/v4/x/y.png/1200x630cw.png"
    assert artists.square_image_url(og, 800).endswith("/y.png/800x800cc.jpg")
    assert artists.square_image_url("https://music.apple.com/assets/meta/apple-music.png") is None


def test_artist_picture_from_apple_page(fake_session, fake_response):
    class Page(fake_response):
        text = '<meta property="og:image" content="https://is1-ssl.mzstatic.com/a/b.jpg/1200x630cw.png">'

    s = fake_session(
        [
            fake_response(200, {"results": [
                {"artistName": "Mitskii", "artistLinkUrl": "https://music.apple.com/x"},
                {"artistName": "Mitski", "artistLinkUrl": "https://music.apple.com/mitski"},
            ]}),
            Page(200),
        ]
    )
    url, definitive = artists.picture_url(s, "Mitski", 1000, sleep=no_sleep)
    assert url == "https://is1-ssl.mzstatic.com/a/b.jpg/1000x1000cc.jpg" and definitive
    assert s.calls[1][0] == "https://music.apple.com/mitski"


def test_artist_not_found_is_definitive(fake_session, fake_response):
    s = fake_session([fake_response(200, {"results": []})] * len(itunes.COUNTRIES))
    assert artists.picture_url(s, "Nobody", sleep=no_sleep) == (None, True)


def test_artist_throttled_is_not_definitive(fake_session, fake_response):
    s = fake_session([fake_response(429)] * 10)
    assert artists.picture_url(s, "Mitski", sleep=no_sleep) == (None, False)


# Ordem das capas: Music.app primeiro

def test_local_artwork_first_skips_itunes(tmp_path, fake_session, fake_response, monkeypatch):
    from tests.test_covers import png_bytes

    def fake_export(ids, out_path, max_tries=5):
        out_path.write_bytes(png_bytes((600, 600)))
        return True

    monkeypatch.setattr(covers.music, "export_artwork", fake_export)
    s = fake_session([])
    f = covers.CoverFetcher(tmp_path, use_music=True, tile=300, session=s, sleep=no_sleep)
    c = f.fetch_all([AlbumStat("A", "B", plays=1, track_ids=["P1"])])[0]
    assert c.source == "music" and s.calls == []


# Renderizacao do cartao

@pytest.mark.parametrize("theme", ["dark", "light"])
def test_build_summary_both_themes(tmp_path, theme):
    cover = tmp_path / "c.img"
    Image.new("RGB", (400, 400), (200, 40, 40)).save(cover, "PNG")
    s = glass.Summary(
        title="Week Summary",
        period="Nov 14 to Nov 21, 2026",
        user="someone",
        total_plays=123,
        albums=[AlbumStat("Artist", "Album", plays=9), AlbumStat("Other", "Second", plays=3)],
        album_covers=[cover, None],
        album_count=2,
        artists=[ArtistStat("Artist", 9), ArtistStat("Other Name", 3)],
        artist_images=[cover, None],
        artist_count=2,
        genres=[("Alternative", 0.7), ("Pop", 0.3)],
    )
    img = glass.build_summary(s, cols=3, rows=2, tile=120, theme=glass.THEMES[theme])
    u = 120 / 300
    assert img.mode == "RGB"
    assert img.width == 2 * int(56 * u) + 3 * 120 + 2 * int(22 * u)
    assert img.height > 2 * 120


def test_split_sections_have_different_heights(tmp_path):
    cover = tmp_path / "c.img"
    Image.new("RGB", (400, 400), (20, 90, 200)).save(cover, "PNG")
    s = glass.Summary("Week Summary", "Nov 14 to Nov 21, 2026", None, 0,
                      [AlbumStat("A", "B", plays=1)] * 4, [cover] * 4, 4,
                      [ArtistStat("A", 1)] * 10, [cover] * 10, 10, [])
    full = glass.build_summary(s, 2, 2, 90, glass.DARK)
    arts = glass.build_summary(s, 2, 2, 90, glass.DARK, sections=("artists",))
    albs = glass.build_summary(s, 2, 2, 90, glass.DARK, sections=("albums",))
    assert full.width == arts.width == albs.width
    assert arts.height < full.height and albs.height < full.height
