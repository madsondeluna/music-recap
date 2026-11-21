"""Agregacao de reproducoes por (artista, album) e ranking."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable

from .normalize import album_key

METRICS = ("plays", "tracks")


@dataclass(frozen=True)
class PlayRecord:
    # Uma faixa do diff de snapshots: plays e o aumento do played count
    # entre os dois snapshots.
    artist: str
    album: str
    track: str
    plays: int
    ts: int  # epoch da reproducao mais recente conhecida (0 se ausente)
    track_id: str = ""  # persistent ID no Music.app


@dataclass
class AlbumStat:
    artist: str
    album: str
    plays: int = 0
    tracks: int = 0
    last_played: int = 0
    track_ids: list[str] = field(default_factory=list)

    def metric(self, name: str) -> int:
        return self.tracks if name == "tracks" else self.plays


def aggregate(records: Iterable[PlayRecord], metric: str = "plays") -> list[AlbumStat]:
    """Agrupa por chave normalizada e ordena pelo metric pedido.

    Faixas sem album sao descartadas. Desempate: reproducao mais recente
    primeiro, depois ordem alfabetica para resultado deterministico.
    """
    if metric not in METRICS:
        raise ValueError(f"unknown metric {metric!r}")

    groups: dict[tuple[str, str], dict] = {}
    for r in records:
        if not r.album or not r.album.strip() or r.plays <= 0:
            continue
        key = album_key(r.artist, r.album)
        g = groups.setdefault(
            key,
            {
                "artists": Counter(),
                "albums": Counter(),
                "plays": 0,
                "tracks": set(),
                "last": 0,
                "ids": [],
            },
        )
        g["artists"][r.artist.strip()] += r.plays
        g["albums"][r.album.strip()] += r.plays
        g["plays"] += r.plays
        g["tracks"].add(r.track.strip().casefold())
        g["last"] = max(g["last"], r.ts)
        if r.track_id:
            g["ids"].append(r.track_id)

    stats = []
    for g in groups.values():
        # Grafia exibida: a mais frequente entre as variantes agregadas.
        stats.append(
            AlbumStat(
                artist=g["artists"].most_common(1)[0][0],
                album=g["albums"].most_common(1)[0][0],
                plays=g["plays"],
                tracks=len(g["tracks"]),
                last_played=g["last"],
                track_ids=g["ids"],
            )
        )
    stats.sort(key=lambda s: (-s.metric(metric), -s.last_played, s.artist.casefold(), s.album.casefold()))
    return stats
