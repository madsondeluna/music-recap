"""Ponto de entrada: album_grid [opcoes] e album_grid snapshot."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from . import __version__, glass, music
from .aggregate import METRICS, AlbumStat, aggregate, aggregate_artists, top_genres
from .artists import ArtistImageFetcher
from .covers import CoverFetcher, cache_key
from .ranges import PRESETS, RangeError, TimeRange, parse_range
from .render import build_grid

# Titulo e prefixo do arquivo por periodo; o resto vira "Summary".
TITLES = {
    "7d": ("Week Summary", "week_summary"),
    "1w": ("Week Summary", "week_summary"),
    "1m": ("Month Summary", "month_summary"),
    "3m": ("3-Month Summary", "3_month_summary"),
    "6m": ("6-Month Summary", "6_month_summary"),
    "12m": ("Year Summary", "year_summary"),
    "1y": ("Year Summary", "year_summary"),
    "all": ("All-Time Summary", "all_time_summary"),
}


def home_dir() -> Path:
    # ALBUM_GRID_HOME permite isolar cache e snapshots (usado nos testes).
    return Path(os.environ.get("ALBUM_GRID_HOME", Path.home() / ".album_grid"))


def snapshots_dir() -> Path:
    return home_dir() / "snapshots"


def covers_dir() -> Path:
    return home_dir() / "covers"


def artists_dir() -> Path:
    return home_dir() / "artists"


def config_path() -> Path:
    return home_dir() / "config.json"


def load_config() -> dict:
    try:
        return json.loads(config_path().read_text())
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict) -> None:
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text(json.dumps(cfg, indent=2) + "\n")


def system_theme() -> str:
    # AppleInterfaceStyle so existe quando o macOS esta em modo escuro.
    try:
        out = subprocess.run(
            ["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.TimeoutExpired):
        return "dark"
    return "dark" if out.stdout.strip().lower() == "dark" else "light"


def title_and_stem(trange: TimeRange) -> tuple[str, str]:
    title, prefix = TITLES.get(trange.label, ("Summary", "summary"))
    if trange.label in TITLES:
        return title, f"{prefix}_{trange.end:%Y-%m-%d}"
    return title, f"{prefix}_{trange.label}"


def _day(d: datetime, with_year: bool) -> str:
    return f"{d:%b} {d.day}, {d.year}" if with_year else f"{d:%b} {d.day}"


def period_text(trange: TimeRange) -> str:
    end = trange.end
    if trange.start is None:
        return f"All time, as of {_day(end, True)}"
    same_year = trange.start.year == end.year
    return f"{_day(trange.start, not same_year)} to {_day(end, True)}"


def import_to_photos(path: Path) -> None:
    script = (
        "on run argv\n"
        '  tell application "Photos" to import {POSIX file (item 1 of argv)} skip check duplicates true\n'
        "end run"
    )
    proc = subprocess.run(["osascript", "-e", script, str(path)], capture_output=True, text=True)
    if proc.returncode != 0:
        err = proc.stderr.strip()
        if "-1743" in err:
            raise music.MusicError(
                "macOS blocked automation of Photos (error -1743). Allow it in "
                "System Settings > Privacy & Security > Automation for your terminal."
            )
        raise music.MusicError(f"Photos import failed: {err}")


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
    p.add_argument("--style", choices=("glass", "plain"), default="glass",
                   help="glass: summary card; plain: borderless cover grid (default glass)")
    p.add_argument("--theme", choices=("auto", "dark", "light"), default="auto",
                   help="glass colours; auto follows macOS (default auto)")
    p.add_argument("--user", metavar="NAME",
                   help="Apple Music username shown in the header; remembered")
    p.add_argument("--artists", type=int, metavar="N",
                   help="number of artist avatars in glass style, 0 to hide (default 10)")
    p.add_argument("--output", "-o", metavar="PATH",
                   help="PNG path (default ~/Desktop/<week|month|...>_summary_<date>.png)")
    p.add_argument("--layout", choices=("full", "split"), default="full",
                   help="glass: one full card, or split into _artists and _albums images (default full)")
    p.add_argument("--photos", action="store_true", help="also import the PNG(s) into Photos")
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
            f"warning: {len(top)} albums for {cells} cells; {cells - len(top)} cells left empty",
            file=sys.stderr,
        )

    fetcher = CoverFetcher(covers_dir(), use_music=True, tile=args.tile)
    covers = fetcher.fetch_all(top)
    missing = sum(1 for c in covers if c.path is None)
    if missing:
        print(f"warning: no cover found for {missing} album(s)", file=sys.stderr)

    title, stem = title_and_stem(trange)
    if args.style == "plain":
        image = build_grid(top, [c.path for c in covers], cols, rows, args.tile, args.labels)
    else:
        cfg = load_config()
        if args.user is not None:
            cfg["user"] = args.user.lstrip("@")
            save_config(cfg)
        theme = glass.THEMES[system_theme() if args.theme == "auto" else args.theme]
        artists = aggregate_artists(records)
        n_art = 10 if args.artists is None else max(0, args.artists)
        top_art = artists[:n_art]
        images = ArtistImageFetcher(artists_dir()).fetch_all([a.name for a in top_art])
        # Sem foto do artista: capa do album mais ouvido dele, ja em cache.
        by_artist: dict[str, Path] = {}
        for st in stats:
            p = covers_dir() / f"{cache_key(st.artist, st.album)}.img"
            if p.exists():
                by_artist.setdefault(st.artist.casefold(), p)
        images = [img or by_artist.get(a.name.casefold()) for a, img in zip(top_art, images)]
        summary = glass.Summary(
            title=title,
            period=period_text(trange),
            user=cfg.get("user"),
            total_plays=sum(r.plays for r in records if r.plays > 0),
            albums=top,
            album_covers=[c.path for c in covers],
            album_count=len(stats),
            artists=top_art,
            artist_images=images,
            artist_count=len(artists),
            genres=top_genres(records, 5),
        )
        if args.layout == "split":
            images = {
                f"_{sec}": glass.build_summary(summary, cols, rows, args.tile, theme, args.labels, (sec,))
                for sec in glass.SECTIONS
                if sec != "artists" or top_art
            }
        else:
            images = {"": glass.build_summary(summary, cols, rows, args.tile, theme, args.labels)}

    if args.style == "plain":
        images = {"": image}
    base = Path(args.output).expanduser() if args.output else Path.home() / "Desktop" / f"{stem}.png"
    base.parent.mkdir(parents=True, exist_ok=True)
    written = []
    for suffix, img in images.items():
        out = base.with_name(f"{base.stem}{suffix}{base.suffix or '.png'}")
        img.save(out, "PNG", optimize=True)
        written.append((out.resolve(), img.size))

    print_table(top, [c.source for c in covers], args.metric)
    print()
    for path, (w, h) in written:
        print(f"{path}  ({w}x{h})")
    if args.photos:
        try:
            for path, _ in written:
                import_to_photos(path)
            print(f"imported {len(written)} image(s) into Photos", file=sys.stderr)
        except music.MusicError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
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
