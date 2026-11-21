"""Fonte Music.app: snapshots de played count e diff entre snapshots.

O AppleScript so expoe played count cumulativo e played date da ultima
reproducao. O ranking de um periodo sai da diferenca de played count entre
dois snapshots tirados nas bordas do periodo.
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .aggregate import PlayRecord

SNAPSHOT_FMT = "%Y%m%dT%H%M%S"
SNAPSHOT_COLUMNS = ["persistent_id", "artist", "album", "track", "played_count", "played_date", "genre"]

# Leitura em lote: cada chamada tracks.<prop>() devolve um array com o
# valor de todas as faixas em um unico Apple Event. Um laco por faixa em
# AppleScript leva minutos numa biblioteca grande.
_JXA_SNAPSHOT = r"""
const Music = Application('Music');
const t = Music.libraryPlaylists[0].tracks;
const dates = t.playedDate().map(d => (d ? Math.floor(d.getTime() / 1000) : 0));
JSON.stringify({
  ids: t.persistentID(), artists: t.artist(), albums: t.album(),
  names: t.name(), counts: t.playedCount(), dates: dates, genres: t.genre()
});
"""

_APPLESCRIPT_ARTWORK = r"""
on run argv
  set pid to item 1 of argv
  set outPath to item 2 of argv
  tell application "Music"
    set matches to (every track of library playlist 1 whose persistent ID is pid)
    if (count of matches) is 0 then return "none"
    set t to item 1 of matches
    if (count of artworks of t) is 0 then return "none"
    set d to raw data of artwork 1 of t
  end tell
  set f to open for access (POSIX file outPath) with write permission
  try
    set eof f to 0
    write d to f
    close access f
  on error errMsg
    close access f
    error errMsg
  end try
  return "ok"
end run
"""


class MusicError(RuntimeError):
    pass


@dataclass(frozen=True)
class TrackRow:
    persistent_id: str
    artist: str
    album: str
    track: str
    played_count: int
    played_date: int
    genre: str = ""


def _osascript(args: list[str], script: str) -> str:
    proc = subprocess.run(
        ["osascript", *args, "-e", script],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        err = proc.stderr.strip()
        if "-1743" in err:
            raise MusicError(
                "macOS blocked automation of Music.app (error -1743). Allow it in "
                "System Settings > Privacy & Security > Automation for your terminal."
            )
        if "-600" in err:
            raise MusicError("Music.app is not running and could not be launched.")
        raise MusicError(f"osascript failed: {err}")
    return proc.stdout


def read_library() -> list[TrackRow]:
    out = _osascript(["-l", "JavaScript"], _JXA_SNAPSHOT)
    data = json.loads(out)
    rows = []
    genres = data.get("genres") or [""] * len(data["ids"])
    for pid, ar, al, nm, cnt, dt, gn in zip(
        data["ids"], data["artists"], data["albums"], data["names"], data["counts"], data["dates"], genres
    ):
        rows.append(TrackRow(pid, ar or "", al or "", nm or "", int(cnt or 0), int(dt or 0), gn or ""))
    return rows


# arquivos de snapshot


def write_snapshot(rows: list[TrackRow], directory: Path, when: datetime | None = None) -> Path:
    when = (when or datetime.now()).astimezone()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"snapshot_{when.strftime(SNAPSHOT_FMT)}.tsv"
    tmp = path.with_suffix(".tsv.tmp")
    # csv com delimitador tab cuida de aspas quando um nome contem tab.
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, delimiter="\t")
        w.writerow(SNAPSHOT_COLUMNS)
        for r in rows:
            w.writerow([r.persistent_id, r.artist, r.album, r.track, r.played_count, r.played_date, r.genre])
    tmp.replace(path)
    return path


def read_snapshot(path: Path) -> dict[str, TrackRow]:
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        out = {}
        for row in reader:
            out[row["persistent_id"]] = TrackRow(
                row["persistent_id"],
                row["artist"],
                row["album"],
                row.get("track", ""),
                int(row["played_count"] or 0),
                int(row.get("played_date") or 0),
                # Snapshots antigos nao tem a coluna genre.
                row.get("genre") or "",
            )
        return out


def snapshot_time(path: Path) -> datetime | None:
    stem = path.stem.removeprefix("snapshot_")
    try:
        return datetime.strptime(stem, SNAPSHOT_FMT).astimezone()
    except ValueError:
        return None


def list_snapshots(directory: Path) -> list[tuple[datetime, Path]]:
    if not directory.is_dir():
        return []
    found = [(snapshot_time(p), p) for p in directory.glob("snapshot_*.tsv")]
    return sorted((t, p) for t, p in found if t is not None)


# selecao do par e diff


class NotEnoughSnapshots(MusicError):
    pass


def select_pair(
    snapshots: list[tuple[datetime, Path]], start: datetime | None, end: datetime
) -> tuple[tuple[datetime, Path], tuple[datetime, Path]]:
    """Escolhe o par (base, topo) mais proximo das bordas do periodo.

    Minimiza |t_base - start| + |t_topo - end| com t_base < t_topo. Com
    start None (range "all") a base e o snapshot mais antigo.
    """
    if len(snapshots) < 2:
        raise NotEnoughSnapshots(
            f"a period ranking needs two snapshots, found {len(snapshots)}. "
            "Run 'music_recap snapshot' now and again at the end of the period; "
            "--range all works with a single snapshot."
        )
    best = None
    for i in range(len(snapshots)):
        for j in range(i + 1, len(snapshots)):
            ti, tj = snapshots[i][0], snapshots[j][0]
            cost = (0 if start is None else abs((ti - start).total_seconds())) + abs(
                (tj - end).total_seconds()
            )
            if start is None:
                # Para "all", prefere a base mais antiga e o topo mais perto do fim.
                cost += (ti - snapshots[0][0]).total_seconds()
            if best is None or cost < best[0]:
                best = (cost, snapshots[i], snapshots[j])
    return best[1], best[2]


def diff_snapshots(base: dict[str, TrackRow], head: dict[str, TrackRow]) -> list[PlayRecord]:
    """Reproducoes entre dois snapshots, por faixa.

    Faixa ausente na base conta todo o played count do topo (foi adicionada
    no intervalo). Contagem que diminuiu (biblioteca reimportada, contador
    zerado) e tratada como zero.
    """
    records = []
    for pid, row in head.items():
        before = base[pid].played_count if pid in base else 0
        delta = max(0, row.played_count - before)
        if delta == 0:
            continue
        records.append(
            PlayRecord(
                artist=row.artist,
                album=row.album,
                track=row.track or pid,
                plays=delta,
                ts=row.played_date,
                track_id=pid,
                genre=row.genre,
            )
        )
    return records


def absolute_counts(head: dict[str, TrackRow]) -> list[PlayRecord]:
    # Para range "all" o played count cumulativo ja e a resposta.
    return [
        PlayRecord(r.artist, r.album, r.track or pid, r.played_count, r.played_date, track_id=pid, genre=r.genre)
        for pid, r in head.items()
        if r.played_count > 0
    ]


class PartialCoverage(MusicError):
    pass


def played_in_period(head: dict[str, TrackRow], start: datetime, end: datetime) -> list[PlayRecord]:
    """Faixas cuja ultima reproducao cai no periodo, uma vez cada.

    Para um periodo que termina agora isso e exato quanto a QUAIS faixas
    tocaram: se a ultima reproducao e posterior ao inicio, a faixa tocou no
    periodo. O que se perde e QUANTAS vezes; o ranking vira faixas
    distintas por album.
    """
    lo, hi = start.timestamp(), end.timestamp()
    return [
        PlayRecord(r.artist, r.album, r.track or pid, 1, r.played_date, track_id=pid, genre=r.genre)
        for pid, r in head.items()
        if r.played_date and lo <= r.played_date <= hi
    ]


def records_for_range(
    directory: Path, start: datetime | None, end: datetime, allow_partial: bool = False
) -> tuple[list[PlayRecord], str, bool]:
    """Devolve (records, descricao do que foi coberto, contagem exata).

    1. Par de snapshots a menos de um dia de cada borda: diff exato.
    2. Sem esse par, e o periodo termina no snapshot mais recente: faixas
       com ultima reproducao no periodo (exato = False, sem contagens).
    3. Caso contrario erro, ou o par mais proximo com allow_partial.
    """
    snaps = list_snapshots(directory)
    if start is None and snaps:
        t, p = snaps[-1]
        return absolute_counts(read_snapshot(p)), f"cumulative play counts as of {t:%Y-%m-%d %H:%M}", True
    tolerance = 86400
    pair = None
    try:
        pair = select_pair(snaps, start, end)
    except NotEnoughSnapshots:
        if not snaps:
            raise
    if pair is not None:
        (tb, pb), (th, ph) = pair
        note = f"snapshots {tb:%Y-%m-%d %H:%M} -> {th:%Y-%m-%d %H:%M}"
        if abs((tb - start).total_seconds()) <= tolerance and abs((th - end).total_seconds()) <= tolerance:
            return diff_snapshots(read_snapshot(pb), read_snapshot(ph)), note, True

    latest_t, latest_p = snaps[-1]
    if not allow_partial and abs((latest_t - end).total_seconds()) <= tolerance:
        recs = played_in_period(read_snapshot(latest_p), start, end)
        note = (
            f"tracks last played since {start:%Y-%m-%d %H:%M} (no snapshot from the period start, "
            "so no play counts; albums ranked by distinct tracks played)"
        )
        return recs, note, False

    if pair is None:
        raise NotEnoughSnapshots(
            "a period ranking needs a snapshot near each end of the period. "
            "Run 'music_recap snapshot' daily; --range all works with a single snapshot."
        )
    wanted = f"{start:%Y-%m-%d %H:%M} -> {end:%Y-%m-%d %H:%M}"
    msg = f"the closest snapshot pair ({note}) does not match the period ({wanted})"
    if not allow_partial:
        raise PartialCoverage(
            f"{msg}. Snapshots must exist near both ends of the period; "
            "pass --partial to rank the snapshot pair anyway."
        )
    print(f"warning: {msg}; ranking the snapshot pair", file=sys.stderr)
    return diff_snapshots(read_snapshot(pb), read_snapshot(ph)), note, True


# capa embutida


def export_artwork(persistent_ids: list[str], out_path: Path, max_tries: int = 5) -> bool:
    """Grava o raw data da primeira faixa do album que tiver artwork."""
    for pid in persistent_ids[:max_tries]:
        try:
            res = subprocess.run(
                ["osascript", "-e", _APPLESCRIPT_ARTWORK, pid, str(out_path)],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            continue
        if res.returncode == 0 and res.stdout.strip() == "ok" and out_path.exists():
            return True
    return False
