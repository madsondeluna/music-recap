"""Busca de capa na iTunes Search API (sem chave)."""

from __future__ import annotations

import re

import requests

from .http import RETRY_STATUS, HttpError, RateLimiter, get_with_retry
from .normalize import normalize_album, normalize_artist, strip_edition

SEARCH_URL = "https://itunes.apple.com/search"
# Lojas consultadas em ordem; o catalogo varia por pais.
COUNTRIES = ("US", "BR", "FR")
# A loja responde 403 quando limita a taxa de consultas; entra no retry.
ITUNES_RETRY_STATUS = RETRY_STATUS | {403}
# Um limitador para todo o processo: capas e artistas usam a mesma API.
LIMITER = RateLimiter(1.5)

_PUNCT = re.compile(r"[^\w\s]")


def _loose(text: str) -> str:
    return _PUNCT.sub("", text).replace(" ", "")


def _score(artist: str, album: str, result: dict) -> int:
    # 0 = rejeitado. A capa errada e pior que nenhuma capa: artista e album
    # normalizados precisam bater. Prefixo nao basta, porque "Rainha dos
    # Raios" casaria com "Rainha dos Raios (Ao Vivo)", que e outro disco.
    r_artist = _loose(normalize_artist(result.get("artistName", "")))
    r_album = _loose(normalize_album(result.get("collectionName", "")))
    a, b = _loose(normalize_artist(artist)), _loose(normalize_album(album))
    if not a or not b or not r_artist or not r_album:
        return 0
    if not (a == r_artist or a in r_artist or r_artist in a):
        return 0
    if r_album != b:
        return 0
    return 2 if a == r_artist else 1


def artwork_url(
    session: requests.Session, artist: str, album: str, size: int = 1200, **kw
) -> str | None:
    # Busca com o titulo original e, se diferente, sem o sufixo de edicao:
    # "KM2 (De Luxo)" pode estar na loja so como "KM2".
    terms = [f"{artist} {album}"]
    base = strip_edition(album)
    if base != album.strip():
        terms.append(f"{artist} {base}")
    for term in terms:
        url = _search(session, term, artist, album, size, **kw)
        if url:
            return url
    return None


def _search(session, term, artist, album, size, **kw) -> str | None:
    for country in COUNTRIES:
        LIMITER.wait()
        resp = get_with_retry(
            session,
            SEARCH_URL,
            {"term": term, "entity": "album", "limit": 15, "country": country},
            retry_status=ITUNES_RETRY_STATUS,
            **kw,
        )
        if resp.status_code != 200:
            # Falha da loja, e nao "album inexistente": o chamador nao deve
            # registrar isso como ausencia de capa.
            raise HttpError(f"iTunes search returned HTTP {resp.status_code}")
        try:
            results = resp.json().get("results", [])
        except ValueError:
            continue
        best = max(results, key=lambda r: _score(artist, album, r), default=None)
        if best and _score(artist, album, best) > 0 and best.get("artworkUrl100"):
            # artworkUrl100 aceita qualquer tamanho no nome do arquivo.
            return re.sub(r"/\d+x\d+bb\.", f"/{size}x{size}bb.", best["artworkUrl100"])
    return None
