import io

import requests
from PIL import Image

from music_recap import covers, itunes
from music_recap.aggregate import AlbumStat
from music_recap.http import get_with_retry
from music_recap.render import build_grid


def png_bytes(size=(120, 80), color=(200, 30, 30), mode="RGB"):
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, "PNG")
    return buf.getvalue()


def itunes_payload(*results):
    return {"resultCount": len(results), "results": list(results)}


def result(artist, album, art="https://is1.mzstatic.com/x/100x100bb.jpg"):
    return {"artistName": artist, "collectionName": album, "artworkUrl100": art}


def no_sleep(_):
    pass


# retry


def test_retry_on_429_then_success(fake_session, fake_response):
    delays = []
    s = fake_session([fake_response(429, headers={"Retry-After": "3"}), fake_response(200, {})])
    resp = get_with_retry(s, "u", sleep=delays.append, backoff=1.0)
    assert resp.status_code == 200
    assert delays == [3.0]


def test_retry_exponential_backoff_on_network_error(fake_session, fake_response):
    delays = []
    s = fake_session([requests.ConnectionError("x"), fake_response(503), fake_response(200, {})])
    get_with_retry(s, "u", sleep=delays.append, backoff=0.5)
    assert delays == [0.5, 1.0]


def test_retry_gives_up(fake_session, fake_response):
    s = fake_session([fake_response(500)] * 3)
    try:
        get_with_retry(s, "u", retries=2, sleep=no_sleep)
    except Exception as exc:
        assert "3 attempts" in str(exc)
    else:
        raise AssertionError("expected failure")


def test_404_returned_without_retry(fake_session, fake_response):
    s = fake_session([fake_response(404)])
    assert get_with_retry(s, "u", sleep=no_sleep).status_code == 404


# iTunes


def test_itunes_exact_match_and_resize(fake_session, fake_response):
    s = fake_session(
        [fake_response(200, itunes_payload(result("Other", "In Rainbows"), result("Radiohead", "In Rainbows")))]
    )
    url = itunes.artwork_url(s, "Radiohead", "In Rainbows", 900, sleep=no_sleep)
    assert url == "https://is1.mzstatic.com/x/900x900bb.jpg"


def test_itunes_rejects_different_album_with_same_prefix(fake_session, fake_response):
    payload = itunes_payload(result("Alice Caymmi", "Rainha dos Raios (Ao Vivo)"))
    s = fake_session([fake_response(200, payload)] * len(itunes.COUNTRIES))
    assert itunes.artwork_url(s, "Alice Caymmi", "Rainha dos Raios", sleep=no_sleep) is None


def test_itunes_accepts_edition_variant(fake_session, fake_response):
    s = fake_session([fake_response(200, itunes_payload(result("Lorde", "Solar Power")))])
    assert itunes.artwork_url(s, "Lorde", "Solar Power (Deluxe Edition)", sleep=no_sleep)


def test_itunes_retries_without_edition_suffix(fake_session, fake_response):
    empty = fake_response(200, itunes_payload())
    hit = fake_response(200, itunes_payload(result("EBONY", "KM2")))
    s = fake_session([empty] * len(itunes.COUNTRIES) + [hit])
    assert itunes.artwork_url(s, "EBONY", "KM2 (De Luxo)", sleep=no_sleep)
    assert s.calls[-1][1]["term"] == "EBONY KM2"


# cache


def stat(artist="Radiohead", album="In Rainbows", ids=()):
    return AlbumStat(artist, album, plays=1, track_ids=list(ids))


def test_cache_key_normalized_and_separated():
    assert covers.cache_key("Radiohead", "In Rainbows") == covers.cache_key("radiohead ", "In Rainbows (Deluxe)")
    assert covers.cache_key("ab", "c") != covers.cache_key("a", "bc")


def test_fetch_downloads_then_uses_cache(tmp_path, fake_session, fake_response):
    s = fake_session(
        [
            fake_response(200, itunes_payload(result("Radiohead", "In Rainbows"))),
            fake_response(200, content=png_bytes((400, 400))),
        ]
    )
    f = covers.CoverFetcher(tmp_path, use_music=False, session=s, sleep=no_sleep)
    first = f.fetch_all([stat()])[0]
    assert first.source == "itunes" and first.path.exists()
    second = f.fetch_all([stat()])[0]
    assert second.source == "cache"
    assert len(s.calls) == 2


def test_invalid_image_not_cached(tmp_path, fake_session, fake_response):
    s = fake_session(
        [
            fake_response(200, itunes_payload(result("Radiohead", "In Rainbows"))),
            fake_response(200, content=b"<html>error</html>"),
        ]
    )
    f = covers.CoverFetcher(tmp_path, use_music=False, session=s, sleep=no_sleep)
    c = f.fetch_all([stat()])[0]
    assert c.path is None
    assert not list(tmp_path.glob("*.img"))
    # Download quebrado e transitorio: nao grava marcador de ausencia.
    assert not list(tmp_path.glob("*.miss"))


def test_store_failure_not_cached_as_miss(tmp_path, fake_session, fake_response):
    s = fake_session([fake_response(500)] * 10)
    f = covers.CoverFetcher(tmp_path, use_music=False, session=s, sleep=no_sleep)
    assert f.fetch_all([stat()])[0].path is None
    assert not list(tmp_path.glob("*.miss"))


def test_no_match_is_cached_as_miss(tmp_path, fake_session, fake_response):
    s = fake_session([fake_response(200, itunes_payload())] * len(itunes.COUNTRIES))
    f = covers.CoverFetcher(tmp_path, use_music=False, session=s, sleep=no_sleep)
    assert f.fetch_all([stat()])[0].path is None
    assert list(tmp_path.glob("*.miss"))
    # Segunda execucao nao consulta a loja.
    assert f.fetch_all([stat()])[0].source == "none"
    assert len(s.calls) == len(itunes.COUNTRIES)


def test_small_cached_cover_is_upgraded(tmp_path, fake_session, fake_response):
    s = fake_session(
        [
            fake_response(200, itunes_payload(result("Radiohead", "In Rainbows"))),
            fake_response(200, content=png_bytes((900, 900))),
        ]
    )
    f = covers.CoverFetcher(tmp_path, use_music=False, tile=600, session=s, sleep=no_sleep)
    img, _ = f._paths(stat())
    img.write_bytes(png_bytes((300, 300)))
    c = f.fetch_all([stat()])[0]
    assert c.source == "itunes"
    assert Image.open(c.path).size == (900, 900)


def test_small_cached_cover_kept_when_upgrade_fails(tmp_path, fake_session, fake_response):
    s = fake_session([fake_response(500)] * 10)
    f = covers.CoverFetcher(tmp_path, use_music=False, tile=600, session=s, sleep=no_sleep)
    img, _ = f._paths(stat())
    img.write_bytes(png_bytes((300, 300)))
    c = f.fetch_all([stat()])[0]
    assert c.source == "cache" and Image.open(c.path).size == (300, 300)


def test_itunes_403_is_retried(fake_session, fake_response):
    s = fake_session([fake_response(403), fake_response(200, itunes_payload(result("A", "B")))])
    assert itunes.artwork_url(s, "A", "B", sleep=no_sleep)


def test_music_artwork_fallback(tmp_path, fake_session, fake_response, monkeypatch):
    s = fake_session([fake_response(200, itunes_payload())] * len(itunes.COUNTRIES))

    def fake_export(ids, out_path, max_tries=5):
        assert ids == ["P1"]
        out_path.write_bytes(png_bytes(mode="RGBA", color=(0, 0, 255, 128)))
        return True

    monkeypatch.setattr(covers.music, "export_artwork", fake_export)
    f = covers.CoverFetcher(tmp_path, use_music=True, session=s, sleep=no_sleep)
    c = f.fetch_all([stat("Unknown", "Obscure", ids=["P1"])])[0]
    assert c.source == "music" and c.path.exists()


# montagem


def test_build_grid_size_order_and_empty_cells(tmp_path):
    red = tmp_path / "r.img"
    red.write_bytes(png_bytes((400, 200), (255, 0, 0)))
    stats = [stat("A", "a"), stat("B", "b")]
    img = build_grid(stats, [red, None], cols=3, rows=2, tile=60, labels=True)
    assert img.size == (180, 120)
    # Primeira celula: capa vermelha (centro, longe do rotulo).
    assert img.getpixel((30, 45))[0] > 200
    # Segunda: tile escuro de album sem capa.
    assert img.getpixel((62, 2)) == (28, 28, 30)
    # Celulas sem album ficam pretas.
    assert img.getpixel((150, 90)) == (0, 0, 0)
