"""Foto de artista para os avatares circulares, so com fontes da Apple.

O Music.app nao expoe imagem de artista, e a Apple Music API exige um
developer token do MusicKit. Sem chave, o caminho e: iTunes Search API
(entity=musicArtist) devolve o link do artista em music.apple.com, e a
pagina publica traz a foto oficial na meta tag og:image.
"""

from __future__ import annotations

import hashlib
import html
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import requests

from . import itunes
from .covers import MISS_TTL, _atomic_write, _valid_image
from .http import HttpError, get_with_retry, make_session
from .normalize import normalize_artist

_OG_IMAGE = re.compile(r'<meta\s+property="og:image"\s+content="([^"]+)"', re.IGNORECASE)
# O og:image vem como cartao 1200x630 ("cw"); o sufixo "cc" pede recorte
# central quadrado no tamanho dado, servido pelo proprio CDN da Apple.
_SIZE_SUFFIX = re.compile(r"/\d+x\d+[a-z]{0,3}\.(?:png|jpg|jpeg|webp)$", re.IGNORECASE)


def artist_cache_key(name: str) -> str:
    return hashlib.sha1(normalize_artist(name).encode("utf-8")).hexdigest()


def _loose(text: str) -> str:
    return "".join(ch for ch in normalize_artist(text) if ch.isalnum())


def square_image_url(og_url: str, size: int = 1000) -> str | None:
    # Pagina sem foto aponta para um logo fora do CDN mzstatic: descartado.
    if "mzstatic.com" not in og_url or not _SIZE_SUFFIX.search(og_url):
        return None
    return _SIZE_SUFFIX.sub(f"/{size}x{size}cc.jpg", og_url)


def artist_page(session: requests.Session, name: str, **kw) -> tuple[str | None, bool]:
    """Devolve (url da pagina, definitivo). Exige nome igual apos normalizacao."""
    want = _loose(name)
    for country in itunes.COUNTRIES:
        itunes.LIMITER.wait()
        resp = get_with_retry(
            session,
            itunes.SEARCH_URL,
            {"term": name, "entity": "musicArtist", "limit": 10, "country": country},
            retry_status=itunes.ITUNES_RETRY_STATUS,
            **kw,
        )
        if resp.status_code != 200:
            return None, False
        try:
            results = resp.json().get("results", [])
        except ValueError:
            return None, False
        for r in results:
            if _loose(r.get("artistName", "")) == want and r.get("artistLinkUrl"):
                return r["artistLinkUrl"], True
    return None, True


def picture_url(session: requests.Session, name: str, size: int = 1000, **kw) -> tuple[str | None, bool]:
    try:
        page, definitive = artist_page(session, name, **kw)
    except HttpError:
        return None, False
    if not page:
        return None, definitive
    try:
        resp = get_with_retry(session, page, **kw)
    except HttpError:
        return None, False
    if resp.status_code != 200:
        return None, False
    m = _OG_IMAGE.search(resp.text)
    if not m:
        return None, True
    return square_image_url(html.unescape(m.group(1)), size), True


class ArtistImageFetcher:
    def __init__(
        self,
        cache_dir: Path,
        size: int = 1000,
        workers: int = 3,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.size = size
        self.workers = workers
        self.session = session or make_session()
        self.sleep = sleep

    def _fetch_one(self, name: str) -> Path | None:
        k = artist_cache_key(name)
        img, miss = self.cache_dir / f"{k}.img", self.cache_dir / f"{k}.miss"
        if img.exists():
            return img
        if miss.exists() and time.time() - miss.stat().st_mtime < MISS_TTL:
            return None
        url, definitive = picture_url(self.session, name, self.size, sleep=self.sleep)
        if url:
            try:
                resp = get_with_retry(self.session, url, retries=3, sleep=self.sleep)
            except HttpError:
                return None
            if resp.status_code == 200 and _valid_image(resp.content):
                _atomic_write(img, resp.content)
                return img
            return None
        if definitive:
            miss.touch()
        else:
            print(f"warning: artist image lookup failed for {name}", file=sys.stderr)
        return None

    def fetch_all(self, names: list[str]) -> list[Path | None]:
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            return list(pool.map(self._fetch_one, names))
