"""Agregacao de reproducoes por (artista, album) e ranking."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable

from .normalize import album_key, normalize_album, normalize_artist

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
    genre: str = ""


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


@dataclass
class ArtistStat:
    name: str
    plays: int = 0
    albums: int = 0
    last_played: int = 0


def aggregate_artists(records: Iterable[PlayRecord]) -> list[ArtistStat]:
    """Ranking de artistas por reproducoes, com o mesmo desempate dos albuns.

    Diferente dos albuns, faixas sem album contam: o artista foi ouvido.
    """
    groups: dict[str, dict] = {}
    for r in records:
        if r.plays <= 0 or not r.artist.strip():
            continue
        key = normalize_artist(r.artist)
        g = groups.setdefault(key, {"names": Counter(), "plays": 0, "albums": set(), "last": 0})
        g["names"][r.artist.strip()] += r.plays
        g["plays"] += r.plays
        if r.album.strip():
            g["albums"].add(normalize_album(r.album))
        g["last"] = max(g["last"], r.ts)
    out = [
        ArtistStat(g["names"].most_common(1)[0][0], g["plays"], len(g["albums"]), g["last"])
        for g in groups.values()
    ]
    out.sort(key=lambda a: (-a.plays, -a.last_played, a.name.casefold()))
    return out


def top_genres(records: Iterable[PlayRecord], n: int = 5) -> list[tuple[str, float]]:
    """Os n generos com mais reproducoes e a fracao de cada um no total."""
    counts: Counter = Counter()
    for r in records:
        if r.plays > 0 and r.genre.strip():
            counts[r.genre.strip()] += r.plays
    total = sum(counts.values())
    if not total:
        return []
    return [(g, c / total) for g, c in counts.most_common(n)]
