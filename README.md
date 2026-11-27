# music-recap

Command line tool that builds an image of the top albums from the Apple Music library (Music.app on macOS) over a chosen period: by default a borderless grid of covers in rank order, with no text; with `--style glass`, a summary card with top albums, top artists and the top genre in a Liquid Glass style with dark and light themes.

<p align="center">
  <img src="docs/example_dark.jpg" width="49%" alt="All-time summary card, dark theme">
  <img src="docs/example_light.jpg" width="49%" alt="All-time summary card, light theme">
</p>

## Apple Music gap

| Service | Listening history for recap tools |
| :--- | :--- |
| Spotify | Web API, user OAuth, top artists and tracks per period |
| Last.fm | public API, full scrobble history, no key cost |
| Apple Music | no built-in Last.fm scrobbling; the Apple Music API history endpoints need a MusicKit developer token (paid Apple Developer Program) plus a user token |

Recap and cover grid generators therefore target Spotify or Last.fm. music-recap reads the local Music.app library instead (play counts, last played date, genre), with no account or token. Sending plays to Last.fm is optional (see [Last.fm](#lastfm)).

Not affiliated with Apple. Images come from the public iTunes Search API and music.apple.com pages.

## Requirements

| Item | Value |
| :--- | :--- |
| OS | macOS with Music.app |
| Python | 3.11 or later |
| Dependencies | `requests`, `Pillow>=10.1` |
| Permission | Automation access to Music.app (and Photos with `--photos`) for the terminal, asked on first use |

## Install

```sh
git clone https://github.com/madsondeluna/music-recap.git && cd music-recap
python3.11 -m venv .venv
.venv/bin/pip install -e '.[test]'
ln -sf "$PWD/.venv/bin/music-recap" ~/.local/bin/music-recap   # any directory on PATH
```

## Usage

```sh
music-recap snapshot                          # record current play counts
music-recap --range 7d --grid 5x5             # ~/Desktop/week_summary_<date>.png
music-recap --range 1m --photos               # ~/Desktop/month_summary_<date>.png, also into Photos
music-recap --range all --style glass --labels --theme light --user name
music-recap --range all --grid 4x4 --labels
music-recap --from 2026-11-01 --to 2026-11-30 --metric tracks -o november.png
```

| Option | Values | Default |
| :--- | :--- | :--- |
| `--range` | `7d`, `1m`, `3m`, `6m`, `12m`, `all` (any `Nd`, `Nw`, `Nm`, `Ny`) | `7d` |
| `--from`, `--to` | `YYYY-MM-DD`, local time, `--to` inclusive | none |
| `--grid` | `NxM`, columns x rows, 1 to 30 each | `5x5` |
| `--tile` | side of each cover in px, 50 to 2000 | `300` |
| `--labels`, `--no-labels` | glass: rank, album and artist on each cover; plain: artist name, top left | off |
| `--metric` | `plays`, `tracks` (distinct tracks played) | `plays` |
| `--style` | `plain` (borderless cover grid, rank order left to right, top to bottom), `glass` (summary card) | `plain` |
| `--theme` | `auto` (follows macOS appearance), `dark`, `light` | `auto` |
| `--user` | Apple Music username for the header, stored in `~/.music_recap/config.json` | last value |
| `--artists` | number of artist avatars, `0` hides the section | `10` |
| `--output`, `-o` | PNG path | `~/Desktop/<prefix>_<end date>.png` |
| `--photos` | also import the PNG into Photos | off |
| `--snapshot`, `--no-snapshot` | record a snapshot first when the period ends now | on |
| `--partial` | rank the closest snapshot pair even when it misses the period edges; skips the last played date fallback | off |
| `--scrobble`, `--no-scrobble` | send plays not yet on Last.fm after the snapshot; needs a snapshot from this run | on once logged in |
| `--scrobble-max` | refuse to send more than N scrobbles in one run | `2000` |
| `--version` | print the version | |
| `-h`, `--help` | list all options | |

| Range | Title | File prefix |
| :--- | :--- | :--- |
| `7d` | Week Summary | `week_summary` |
| `1m` | Month Summary | `month_summary` |
| `3m`, `6m` | 3-Month, 6-Month Summary | `3_month_summary`, `6_month_summary` |
| `12m` | Year Summary | `year_summary` |
| `all` | All-Time Summary | `all_time_summary` |
| other | Summary | `summary_<from>_<to>` |

Ranking table goes to stdout; progress and warnings go to stderr. Exit codes: `0` success, `1` no data or Music.app error, `2` invalid arguments.

## Data model

Music.app exposes only the cumulative `played count` and the last `played date` per track. A period ranking is the difference between two snapshots.

| Step | Rule |
| :--- | :--- |
| Snapshot | TSV in `~/.music_recap/snapshots/snapshot_<YYYYmmddTHHMMSS>.tsv`: persistent ID, artist, album, track, played count, played date, genre |
| Pair selection | snapshots `(base, head)`, base older, minimising distance of base to period start plus head to period end |
| Coverage check | base or head more than 1 day from its period edge: fallback below, else error unless `--partial` |
| Fallback | period ends at the latest snapshot: tracks whose last `played date` falls in the period, one each; albums ranked by distinct tracks played, no play counts |
| Delta | `head - base` per persistent ID; track absent from base counts in full; negative delta counts as 0 |
| `--range all` | cumulative counts of the latest snapshot; one snapshot is enough |
| Fewer than 2 snapshots | error with instructions |

Exact play counts over the last N days need a snapshot from N days ago; until then the fallback applies. Run `music-recap snapshot` daily (launchd or cron) to keep any period available.

## Aggregation

| Case | Handling |
| :--- | :--- |
| Track without album | dropped |
| Spelling variants | grouped by key: NFKC, casefold, collapsed whitespace, typographic quotes unified |
| Edition suffixes | removed from the key only: `Deluxe`, `Remastered`, `Expanded`, `Anniversary`, `Edition`, `Bonus Tracks`, `De Luxo`, and similar, in brackets or after ` - ` |
| Display name | most played spelling within the group |
| Ties | most recent play first, then artist and album name |
| Artists | same keys; plays from tracks without album count |
| Genres | Music.app genre tag; the most played genre of the period and its share of plays |

## Images

| Order | Album cover source | Rule |
| :--- | :--- | :--- |
| 1 | Music.app artwork raw data via AppleScript | used when its short side is at least `--tile` |
| 2 | iTunes Search API (stores US, BR, FR), 1200 px or `--tile` if larger | normalised artist and album equal; retried without edition suffix |
| 3 | smaller Music.app artwork | |
| none | placeholder tile | |

| Order | Artist avatar source | Rule |
| :--- | :--- | :--- |
| 1 | iTunes Search API `entity=musicArtist`, then `og:image` of the public music.apple.com artist page, 1000 px square crop | normalised name equal |
| 2 | cover of the artist's most played album | |
| 3 | monogram | |

Caches: `~/.music_recap/covers/<sha1(artist\0album)>.img` and `~/.music_recap/artists/<sha1(artist)>.img`, keyed on normalised names. Payloads are checked with Pillow and written atomically. A cached cover smaller than `--tile` is upgraded when possible. A lookup that returned no match is remembered for 7 days; network errors and throttling are not. iTunes requests share one rate limiter (1.5 s spacing) and retry with exponential backoff on network errors, HTTP 403 and 429 (honouring `Retry-After`) and 5xx.

## Layout

| Style | Composition |
| :--- | :--- |
| `glass` | blurred top covers as background fading into the theme base colour; glass header (username, title, period, top genre of the period with its share, album and artist counts); play counts appear only in the terminal table; circular artist avatars; album covers with rounded corners, drop shadow, progressive blur and fade under the text, glass rank badge; empty cells as glass placeholders |
| `plain` | centre crop to square, LANCZOS resize, no margins; cells beyond the number of albums are black |

Both fill left to right and top to bottom in rank order. Scale follows `--tile`: a 5x5 glass card at 300 px is 1700 px wide. Glass uses SF Pro (`/System/Library/Fonts/SFNS.ttf`). Theme colours follow the Apple system palette: label `#1d1d1f` or white, secondary label at 60 % opacity, base `#f5f5f7` or black.

## Last.fm

```sh
music-recap lastfm-login          # once: API key and shared secret, browser authorization
music-recap scrobble --dry-run    # list what would be sent
music-recap scrobble              # snapshot, then send
music-recap --range 7d            # weekly summary; sends first when logged in
```

| Item | Value |
| :--- | :--- |
| API account | https://www.last.fm/api/account/create (API key and shared secret) |
| Credentials | macOS Keychain, service `music-recap-lastfm`: `api_key`, `api_secret`, `session_key`, `user` |
| Ledger | `~/.music_recap/lastfm_ledger.json`: per track persistent ID, the played count already sent |
| Lock | `~/.music_recap/lastfm.lock`; a second concurrent run exits with an error |
| Window | last 14 days; older plays are left out (Last.fm rejects them) |
| Batch | 50 scrobbles per request |

| `scrobble` option | Values | Default |
| :--- | :--- | :--- |
| `--dry-run` | list `date time  artist - track` on stdout, send nothing, write no ledger | off |
| `--max` | refuse to send more than N scrobbles | `2000` |
| `--snapshot`, `--no-snapshot` | record a snapshot first | on |

Play reconstruction from the snapshot chain:

| Case | Timestamps sent |
| :--- | :--- |
| play count rises between two snapshots, last played date advances inside the interval | last play at the played date; earlier ones evenly spaced between the previous snapshot (or previous played date) and it |
| last played date advances to before the previous snapshot (late iCloud sync from another device) | last play at the played date; earlier ones 4 min apart before it |
| play count rises, last played date unchanged or empty | none, counted as sent |
| track first seen with a last played date older than the previous snapshot (import) | none, counted as sent |
| first run, track in the oldest snapshot of the window | its last played date, if inside the window |
| play count falls (reset, re-import) | none, ledger set to the new count |
| track without artist or title | none |

A run sends only plays above the ledger count, so repeated runs send nothing new. The ledger is written after each batch. Ignored scrobbles (codes 1 to 4) count as sent; the daily limit (code 5) stops the run and leaves the rest for the next one. A POST interrupted by a network error is not repeated: the batch is checked against `user.getRecentTracks` and only the plays missing there stay pending. Error 9 (invalid session) asks for `lastfm-login` again.

## Files

| Path | Content |
| :--- | :--- |
| `src/music_recap/cli.py` | argument parsing, commands, ranking table |
| `src/music_recap/ranges.py` | period parsing |
| `src/music_recap/normalize.py` | aggregation keys |
| `src/music_recap/aggregate.py` | per album totals and ordering |
| `src/music_recap/music.py` | Music.app access, snapshots, diff |
| `src/music_recap/itunes.py` | iTunes Search API, rate limiter |
| `src/music_recap/covers.py` | cover lookup and cache |
| `src/music_recap/artists.py` | artist images |
| `src/music_recap/glass.py` | glass summary card |
| `src/music_recap/render.py` | plain grid |
| `src/music_recap/scrobble.py` | Last.fm login, play reconstruction, ledger, sending |
| `tests/` | pytest, no network or Music.app access |

`MUSIC_RECAP_HOME` overrides `~/.music_recap`.

## Tests

```sh
.venv/bin/pytest
```
