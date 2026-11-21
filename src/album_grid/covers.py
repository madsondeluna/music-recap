"""Busca de capas com cache em disco.

Ordem: iTunes Search API, depois o raw data do artwork da faixa no
Music.app via AppleScript.
"""

from __future__ import annotations

import hashlib
import io
import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests
from PIL import Image

from . import itunes, music
from .aggregate import AlbumStat
from .http import HttpError, get_with_retry, make_session
from .normalize import album_key

# Uma falha de busca fica registrada por uma semana para nao repetir as
# mesmas consultas a cada execucao; depois disso tenta de novo.
MISS_TTL = 7 * 86400
MIN_SIDE = 50


@dataclass
class Cover:
    path: Path | None
    source: str  # "cache", "itunes", "music" ou "none"


def cache_key(artist: str, album: str) -> str:
    # Chave sobre a forma normalizada, com separador nulo para que
    # ("ab", "c") e ("a", "bc") nao colidam.
    a, b = album_key(artist, album)
    return hashlib.sha1(f"{a}\0{b}".encode("utf-8")).hexdigest()


def _valid_image(data: bytes) -> bool:
    # Corpo HTML ou download truncado nao entra no cache.
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
        with Image.open(io.BytesIO(data)) as im:
            return min(im.size) >= MIN_SIDE
    except Exception:
        return False


def _atomic_write(path: Path, data: bytes) -> None:
    # Threads diferentes podem gravar a mesma chave; tmp + rename evita
    # que uma leia o arquivo pela metade.
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp_")
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


class CoverFetcher:
    def __init__(
        self,
        cache_dir: Path,
        use_music: bool = True,
        size: int = 1200,
        workers: int = 6,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.use_music = use_music
        self.size = size
        self.workers = workers
        self.session = session or make_session()
        self.sleep = sleep

    def _paths(self, stat: AlbumStat) -> tuple[Path, Path]:
        k = cache_key(stat.artist, stat.album)
        return self.cache_dir / f"{k}.img", self.cache_dir / f"{k}.miss"

    def _download(self, url: str) -> bytes | None:
        try:
            resp = get_with_retry(self.session, url, retries=3, sleep=self.sleep)
        except HttpError:
            return None
        if resp.status_code != 200 or not _valid_image(resp.content):
            return None
        return resp.content

    def _network(self, stat: AlbumStat) -> tuple[bytes | None, str]:
        try:
            url = itunes.artwork_url(self.session, stat.artist, stat.album, self.size, sleep=self.sleep)
        except HttpError as exc:
            print(f"warning: iTunes search failed: {exc}", file=sys.stderr)
            url = None
        if url:
            data = self._download(url)
            if data:
                return data, "itunes"
        return None, "none"

    def _fetch_one(self, stat: AlbumStat) -> Cover:
        img, miss = self._paths(stat)
        if img.exists():
            return Cover(img, "cache")
        if miss.exists() and time.time() - miss.stat().st_mtime < MISS_TTL:
            return Cover(None, "none")
        data, source = self._network(stat)
        if data:
            _atomic_write(img, data)
            miss.unlink(missing_ok=True)
            return Cover(img, source)
        # A busca no Music.app vem depois; o marcador de falha so e
        # gravado quando nao ha mais nenhuma opcao.
        if not (self.use_music and stat.track_ids):
            miss.touch()
        return Cover(None, "none")

    def fetch_all(self, stats: list[AlbumStat]) -> list[Cover]:
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            covers = list(pool.map(self._fetch_one, stats))
        if self.use_music:
            # Apple Events em serie: o Music.app nao lida bem com chamadas
            # concorrentes.
            for i, (stat, cover) in enumerate(zip(stats, covers)):
                if cover.path is not None or not stat.track_ids:
                    continue
                img, miss = self._paths(stat)
                tmp = img.with_name(f".tmp_{img.stem}.raw")
                ok = music.export_artwork(stat.track_ids, tmp)
                if ok and _valid_image(tmp.read_bytes()):
                    os.replace(tmp, img)
                    miss.unlink(missing_ok=True)
                    covers[i] = Cover(img, "music")
                else:
                    tmp.unlink(missing_ok=True)
                    miss.touch()
        return covers
