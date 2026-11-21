"""Ponto de entrada: album_grid [opcoes] e album_grid snapshot."""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from . import __version__, music
from .aggregate import METRICS, AlbumStat, aggregate
from .covers import CoverFetcher
from .ranges import PRESETS, RangeError, parse_range
from .render import build_grid


def home_dir() -> Path:
    # ALBUM_GRID_HOME permite isolar cache e snapshots (usado nos testes).
    return Path(os.environ.get("ALBUM_GRID_HOME", Path.home() / ".album_grid"))


def snapshots_dir() -> Path:
    return home_dir() / "snapshots"


def covers_dir() -> Path:
    return home_dir() / "covers"


def parse_grid(value: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", value)
    if not m:
        raise argparse.ArgumentTypeError(f"grid must look like 5x5, got {value!r}")
    cols, rows = int(m.group(1)), int(m.group(2))
    if not (1 <= cols <= 30 and 1 <= rows <= 30):
        raise argparse.ArgumentTypeError("grid sides must be between 1 and 30")
    return cols, rows


def parse_tile(value: str) -> int:
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"tile must be an integer, got {value!r}") from None
    if not 50 <= n <= 2000:
        raise argparse.ArgumentTypeError("tile must be between 50 and 2000 px")
    return n


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="album_grid",
        description="Cover collage of your most played Apple Music albums.",
        epilog="Subcommand: 'album_grid snapshot' records the current play counts.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--range", dest="range_str", metavar="RANGE",
                   help=f"period: {', '.join(PRESETS)} (default 7d)")
    p.add_argument("--from", dest="date_from", metavar="YYYY-MM-DD", help="period start (local time)")
    p.add_argument("--to", dest="date_to", metavar="YYYY-MM-DD", help="period end, inclusive")
    p.add_argument("--grid", type=parse_grid, default=(5, 5), metavar="NxM",
                   help="columns x rows (default 5x5)")
    p.add_argument("--tile", type=parse_tile, default=300, metavar="PX",
                   help="side of each cover in px (default 300)")
    p.add_argument("--labels", action=argparse.BooleanOptionalAction, default=True,
                   help="artist name in the top left corner (default on)")
    p.add_argument("--metric", choices=METRICS, default="plays",
                   help="plays or distinct tracks (default plays)")
    p.add_argument("--output", "-o", metavar="PATH", help="PNG path")
    p.add_argument("--partial", action="store_true",
                   help="rank the closest snapshot pair even if it misses the period edges")
    p.add_argument("--snapshot", action=argparse.BooleanOptionalAction, default=True,
                   help="record a snapshot first when the period ends now (default on)")
    return p


def build_snapshot_parser() -> argparse.ArgumentParser:
    return argparse.ArgumentParser(
        prog="album_grid snapshot",
        description=f"Write the Music.app play counts to {snapshots_dir()}/snapshot_<time>.tsv",
    )


def cmd_snapshot(argv: list[str]) -> int:
    build_snapshot_parser().parse_args(argv)
    try:
        rows = music.read_library()
    except music.MusicError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    path = music.write_snapshot(rows, snapshots_dir())
    played = sum(1 for r in rows if r.played_count > 0)
    print(f"{path}  ({len(rows)} tracks, {played} with plays)")
    return 0


def _cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 3] + "..."


def print_table(stats: list[AlbumStat], sources: list[str], metric: str) -> None:
    aw = min(32, max([6] + [len(s.artist) for s in stats]))
    bw = min(40, max([5] + [len(s.album) for s in stats]))
    head = f"{'#':>3}  {'Artist':<{aw}}  {'Album':<{bw}}  {'Plays':>5}  {'Tracks':>6}  Cover"
    print(head)
    print("-" * len(head))
    for i, (s, src) in enumerate(zip(stats, sources), 1):
        print(
            f"{i:>3}  {_cut(s.artist, aw):<{aw}}  {_cut(s.album, bw):<{bw}}  "
            f"{s.plays:>5}  {s.tracks:>6}  {src}"
        )
    print(f"\nranked by {metric}")


def cmd_grid(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    try:
        trange = parse_range(args.range_str, args.date_from, args.date_to)
    except RangeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    cols, rows = args.grid

    # Snapshot automatico: quando o periodo termina agora, a borda final do
    # diff passa a ser o estado atual da biblioteca, e cada execucao deixa
    # um ponto a mais no historico.
    ends_now = abs((datetime.now().astimezone() - trange.end).total_seconds()) < 60
    if args.snapshot and ends_now:
        try:
            path = music.write_snapshot(music.read_library(), snapshots_dir())
            print(f"snapshot written: {path}", file=sys.stderr)
        except music.MusicError as exc:
            print(f"warning: could not take a snapshot: {exc}", file=sys.stderr)

    try:
        records, note = music.records_for_range(
            snapshots_dir(), trange.start, trange.end, allow_partial=args.partial
        )
    except (music.NotEnoughSnapshots, music.PartialCoverage) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"period {trange.label}: {note}", file=sys.stderr)

    stats = aggregate(records, args.metric)
    if not stats:
        print(f"error: no plays with album information in period {trange.label}", file=sys.stderr)
        return 1
    cells = cols * rows
    top = stats[:cells]
    if len(top) < cells:
        print(
            f"warning: {len(top)} albums for {cells} cells; {cells - len(top)} cells left black",
            file=sys.stderr,
        )

    fetcher = CoverFetcher(covers_dir(), use_music=True, size=max(600, args.tile))
    covers = fetcher.fetch_all(top)
    missing = sum(1 for c in covers if c.path is None)
    if missing:
        print(f"warning: no cover found for {missing} album(s)", file=sys.stderr)

    image = build_grid(top, [c.path for c in covers], cols, rows, args.tile, args.labels)
    out = Path(args.output or f"album_grid_{trange.label}_{cols}x{rows}.png").expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out, "PNG", optimize=True)

    print_table(top, [c.source for c in covers], args.metric)
    print(f"\n{out.resolve()}  ({image.width}x{image.height})")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # "snapshot" e despachado a parte para que as opcoes do grid funcionem
    # direto no nivel superior, sem subcomando.
    if argv and argv[0] == "snapshot":
        return cmd_snapshot(argv[1:])
    return cmd_grid(argv)


if __name__ == "__main__":
    sys.exit(main())
