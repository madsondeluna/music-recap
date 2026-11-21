# album_grid

Command line tool that builds a cover collage of the most played albums in the Apple Music library (Music.app on macOS), ranked over a chosen period.

## Requirements

| Item | Value |
| :--- | :--- |
| OS | macOS with Music.app |
| Python | 3.11 or later |
| Dependencies | `requests`, `Pillow>=10.1` |
| Permission | Automation access to Music.app for the terminal (asked on first run) |

## Install

```sh
python3.11 -m venv .venv
.venv/bin/pip install -e '.[test]'
ln -sf "$PWD/.venv/bin/album_grid" ~/.local/bin/album_grid   # any directory on PATH
```

## Usage

```sh
album_grid snapshot                       # record current play counts
album_grid --range 7d --grid 5x5          # collage for the last 7 days
album_grid --range all --grid 4x4 --no-labels
album_grid --from 2026-11-01 --to 2026-11-30 --metric tracks -o november.png
```

| Option | Values | Default |
| :--- | :--- | :--- |
| `--range` | `7d`, `1m`, `3m`, `6m`, `12m`, `all` (any `Nd`, `Nw`, `Nm`, `Ny`) | `7d` |
| `--from`, `--to` | `YYYY-MM-DD`, local time, `--to` inclusive | none |
| `--grid` | `NxM`, columns x rows, 1 to 30 each | `5x5` |
| `--tile` | side of each cover in px, 50 to 2000 | `300` |
| `--labels`, `--no-labels` | artist name, top left, white with shadow | on |
| `--metric` | `plays`, `tracks` (distinct tracks played) | `plays` |
| `--output`, `-o` | PNG path | `album_grid_<range>_<grid>.png` |
| `--snapshot`, `--no-snapshot` | record a snapshot first when the period ends now | on |
| `--partial` | rank the closest snapshot pair even when it misses the period edges | off |

Ranking table goes to stdout; progress and warnings go to stderr. Exit codes: `0` success, `1` no data or Music.app error, `2` invalid arguments.

## Data model

Music.app exposes only the cumulative `played count` and the last `played date` per track. A period ranking is the difference between two snapshots.

| Step | Rule |
| :--- | :--- |
| Snapshot | TSV in `~/.album_grid/snapshots/snapshot_<YYYYmmddTHHMMSS>.tsv`: persistent ID, artist, album, track, played count, played date |
| Pair selection | snapshots `(base, head)`, base older, minimising distance of base to period start plus head to period end |
| Coverage check | base or head more than 1 day from its period edge: error, unless `--partial` |
| Delta | `head - base` per persistent ID; track absent from base counts in full; negative delta counts as 0 |
| `--range all` | cumulative counts of the latest snapshot; one snapshot is enough |
| Fewer than 2 snapshots | error with instructions |

A ranking over the last N days needs a snapshot from N days ago. Run `album_grid snapshot` daily (launchd or cron) to keep any period available.

## Aggregation

| Case | Handling |
| :--- | :--- |
| Track without album | dropped |
| Spelling variants | grouped by key: NFKC, casefold, collapsed whitespace, typographic quotes unified |
| Edition suffixes | removed from the key only: `Deluxe`, `Remastered`, `Expanded`, `Anniversary`, `Edition`, `Bonus Tracks`, `De Luxo`, and similar, in brackets or after ` - ` |
| Display name | most played spelling within the group |
| Ties | most recent play first, then artist and album name |

## Covers

| Order | Source | Match rule |
| :--- | :--- | :--- |
| 1 | iTunes Search API (stores US, BR, FR), 1200 px or `--tile` if larger | normalised artist and album equal; retried without edition suffix |
| 2 | Music.app artwork raw data via AppleScript | first track of the album with artwork |
| none | dark tile with artist and album as text | |

Cache: `~/.album_grid/covers/<sha1(artist\0album)>.img`, keyed on the normalised names. Payloads are checked with Pillow before caching and written atomically. A failed lookup is remembered for 7 days. Downloads run on 6 threads with retry and exponential backoff on network errors, HTTP 429 (honouring `Retry-After`) and 5xx.

## Layout

Pillow, centre crop to square, LANCZOS resize, no margins, filled left to right and top to bottom in rank order. Cells beyond the number of albums are black, with a warning.

## Files

| Path | Content |
| :--- | :--- |
| `src/album_grid/cli.py` | argument parsing, commands, ranking table |
| `src/album_grid/ranges.py` | period parsing |
| `src/album_grid/normalize.py` | aggregation keys |
| `src/album_grid/aggregate.py` | per album totals and ordering |
| `src/album_grid/music.py` | Music.app access, snapshots, diff |
| `src/album_grid/itunes.py` | iTunes Search API |
| `src/album_grid/covers.py` | cover lookup and cache |
| `src/album_grid/render.py` | collage |
| `tests/` | pytest, no network or Music.app access |

`ALBUM_GRID_HOME` overrides `~/.album_grid`.

## Tests

```sh
.venv/bin/pytest
```
