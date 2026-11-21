"""Busca de capas com cache em disco.

Ordem: artwork da propria faixa no Music.app (exato, local, sem limite de
taxa); iTunes Search API para album sem artwork ou com artwork menor que o
tile; por fim o artwork pequeno, se houver.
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
        tile: int = 300,
        workers: int = 3,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.use_music = use_music
        self.tile = tile
        # iTunes entrega qualquer tamanho; 1200 px cobre o tile padrao com
        # folga e o cache serve para varios --tile sem nova busca.
        self.size = max(1200, tile)
        self.workers = workers
        self.session = session or make_session()
        self.sleep = sleep

    def _paths(self, stat: AlbumStat) -> tuple[Path, Path]:
        k = cache_key(stat.artist, stat.album)
        return self.cache_dir / f"{k}.img", self.cache_dir / f"{k}.miss"

    def _download(self, url: str) -> bytes | None:
        # None tanto para falha de rede quanto para conteudo invalido; os
        # dois casos sao tratados como transitorios pelo chamador.
        try:
            resp = get_with_retry(self.session, url, retries=3, sleep=self.sleep)
        except HttpError:
            return None
        if resp.status_code != 200 or not _valid_image(resp.content):
            return None
        return resp.content

    def _network(self, stat: AlbumStat) -> tuple[bytes | None, bool]:
        """Devolve (bytes, definitivo).

        definitivo=True so quando a loja respondeu e nao havia album
        correspondente; erro de rede, limite de taxa ou download quebrado
        nao viram marcador de ausencia.
        """
        try:
            url = itunes.artwork_url(self.session, stat.artist, stat.album, self.size, sleep=self.sleep)
        except HttpError as exc:
            print(f"warning: iTunes search failed for {stat.artist} - {stat.album}: {exc}", file=sys.stderr)
            return None, False
        if not url:
            return None, True
        data = self._download(url)
        return data, data is not None

    def _small(self, path: Path) -> bool:
        try:
            with Image.open(path) as im:
                return min(im.size) < self.tile
        except Exception:
            return True

    def _local(self, stat: AlbumStat) -> bytes | None:
        if not (self.use_music and stat.track_ids):
            return None
        img, _ = self._paths(stat)
        tmp = img.with_name(f".tmp_{img.stem}.raw")
        try:
            if music.export_artwork(stat.track_ids, tmp):
                data = tmp.read_bytes()
                return data if _valid_image(data) else None
            return None
        finally:
            tmp.unlink(missing_ok=True)

    def _big_enough(self, data: bytes) -> bool:
        with Image.open(io.BytesIO(data)) as im:
            return min(im.size) >= self.tile

    def fetch_all(self, stats: list[AlbumStat]) -> list[Cover]:
        covers: list[Cover | None] = [None] * len(stats)
        pending: list[int] = []  # precisam do iTunes
        local: dict[int, bytes] = {}  # artwork local pequeno, reserva

        # 1. cache e Music.app, em serie (Apple Events nao gostam de
        # chamadas concorrentes, e cada album leva ~0,2 s).
        for i, stat in enumerate(stats):
            img, miss = self._paths(stat)
            fresh_miss = miss.exists() and time.time() - miss.stat().st_mtime < MISS_TTL
            if img.exists() and (fresh_miss or not self._small(img)):
                covers[i] = Cover(img, "cache")
                continue
            if fresh_miss:
                covers[i] = Cover(None, "none")
                continue
            data = self._local(stat)
            if data and self._big_enough(data):
                _atomic_write(img, data)
                miss.unlink(missing_ok=True)
                covers[i] = Cover(img, "music")
                continue
            if data:
                local[i] = data
            pending.append(i)

        # 2. iTunes para o resto, em paralelo mas com limitador de taxa.
        def network(i: int) -> tuple[int, bytes | None, bool]:
            return (i, *self._network(stats[i]))

        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            results = list(pool.map(network, pending))

        for i, data, definitive in results:
            img, miss = self._paths(stats[i])
            if data:
                _atomic_write(img, data)
                miss.unlink(missing_ok=True)
                covers[i] = Cover(img, "itunes")
            elif i in local:
                # Artwork local pequeno serve; o marcador evita nova busca
                # no iTunes a cada execucao.
                _atomic_write(img, local[i])
                miss.touch()
                covers[i] = Cover(img, "music")
            elif img.exists():
                covers[i] = Cover(img, "cache")
            else:
                if definitive:
                    miss.touch()
                covers[i] = Cover(None, "none")
        return covers  # type: ignore[return-value]
