"""Envio das reproducoes do Music.app para o Last.fm (track.scrobble).

O Music.app so guarda played count cumulativo e a data da ultima
reproducao. As reproducoes de cada faixa saem da cadeia de snapshots:
entre dois snapshots, a ultima reproducao tem o horario real (played date)
e as anteriores sao espalhadas no intervalo. O ledger guarda, por faixa,
ate qual played count ja foi enviado; rodar de novo nao reenvia nada.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Iterator

import requests

from . import music
from .http import HttpError, UncertainDelivery, get_with_retry, make_session, post_with_retry
from .music import TrackRow

API_URL = "https://ws.audioscrobbler.com/2.0/"
AUTH_URL = "https://www.last.fm/api/auth/"
KEYCHAIN_SERVICE = "music-recap-lastfm"

# O Last.fm recusa scrobbles com mais de 14 dias (ignoredMessage 3); a
# margem de uma hora cobre o tempo entre o plano e o envio.
MAX_AGE = timedelta(days=14) - timedelta(hours=1)
BATCH = 50
DEFAULT_MAX = 2000
# Erros temporarios segundo a documentacao: 11 offline, 16 indisponivel,
# 29 limite de requisicoes.
RETRY_CODES = {11, 16, 29}
# Codigos de ignoredMessage que nunca serao aceitos: artista ou faixa
# filtrados, horario antigo ou futuro demais. O 5 (limite diario) nao entra:
# essas reproducoes ficam para a proxima execucao.
DAILY_LIMIT = 5
# Codigo interno: envio interrompido e reproducao ausente do historico.
NOT_SENT = -1


class ScrobbleError(RuntimeError):
    pass


class AuthError(ScrobbleError):
    pass


@dataclass(frozen=True)
class Credentials:
    api_key: str
    secret: str
    session_key: str = ""
    user: str = ""


@dataclass(frozen=True)
class Scrobble:
    pid: str
    index: int  # played count da faixa logo depois desta reproducao
    artist: str
    track: str
    album: str
    ts: int


# credenciais no Keychain


def _keychain_get(account: str) -> str | None:
    try:
        proc = subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", account, "-w"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = proc.stdout.strip()
    return value if proc.returncode == 0 and value else None


def _keychain_set(account: str, value: str) -> None:
    proc = subprocess.run(
        ["security", "add-generic-password", "-U", "-s", KEYCHAIN_SERVICE, "-a", account, "-w", value],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise ScrobbleError(f"could not store {account} in the Keychain: {proc.stderr.strip()}")


def load_credentials() -> Credentials | None:
    key, secret, sk, user = (_keychain_get(a) for a in ("api_key", "api_secret", "session_key", "user"))
    if not (key and secret and sk):
        return None
    return Credentials(key, secret, sk, user or "")


def store_credentials(creds: Credentials) -> None:
    _keychain_set("api_key", creds.api_key)
    _keychain_set("api_secret", creds.secret)
    _keychain_set("session_key", creds.session_key)
    _keychain_set("user", creds.user)


# API


def sign(params: dict[str, str], secret: str) -> str:
    # format e callback ficam fora da assinatura.
    raw = "".join(f"{k}{params[k]}" for k in sorted(params) if k not in ("format", "callback"))
    return hashlib.md5((raw + secret).encode("utf-8")).hexdigest()


class LastFm:
    def __init__(
        self,
        creds: Credentials,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.creds = creds
        self.session = session or make_session()
        self.sleep = sleep

    def call(self, method: str, params: dict[str, str], post: bool = False) -> dict:
        p = {**params, "method": method, "api_key": self.creds.api_key}
        if post:
            p["sk"] = self.creds.session_key
        p["api_sig"] = sign(p, self.creds.secret)
        p["format"] = "json"
        attempts = 4
        for attempt in range(attempts):
            try:
                if post:
                    resp = post_with_retry(self.session, API_URL, data=p, sleep=self.sleep)
                else:
                    resp = get_with_retry(self.session, API_URL, params=p, sleep=self.sleep)
            except UncertainDelivery:
                raise
            except HttpError as exc:
                raise ScrobbleError(str(exc)) from None
            try:
                data = resp.json()
            except ValueError:
                raise ScrobbleError(f"Last.fm answered HTTP {resp.status_code} without JSON") from None
            code = data.get("error")
            if code is None:
                return data
            code = int(code)
            if code in RETRY_CODES and attempt < attempts - 1:
                self.sleep(5.0 * 2**attempt)
                continue
            if code == 9:
                raise AuthError("Last.fm session is invalid or revoked; run 'music-recap lastfm-login' again")
            raise ScrobbleError(f"Last.fm error {code}: {data.get('message', '')}")
        raise ScrobbleError("Last.fm kept answering with a temporary error")

    def scrobble(self, batch: list[Scrobble]) -> list[int]:
        """Envia ate 50 reproducoes; devolve o codigo ignoredMessage de cada uma."""
        params: dict[str, str] = {}
        for i, s in enumerate(batch):
            params[f"artist[{i}]"] = s.artist
            params[f"track[{i}]"] = s.track
            params[f"timestamp[{i}]"] = str(s.ts)
            if s.album:
                params[f"album[{i}]"] = s.album
        try:
            data = self.call("track.scrobble", params, post=True)
        except UncertainDelivery as exc:
            return self._recorded(batch, exc)
        items = (data.get("scrobbles") or {}).get("scrobble") or []
        if isinstance(items, dict):
            items = [items]
        if len(items) != len(batch):
            # O lote chegou; sem o detalhe por item, contar tudo como enviado
            # evita reenviar e duplicar.
            print(
                f"warning: Last.fm answered {len(items)} items for a batch of {len(batch)}; "
                "marking the batch as sent",
                file=sys.stderr,
            )
            return [0] * len(batch)
        return [int((it.get("ignoredMessage") or {}).get("code") or 0) for it in items]

    def _recorded(self, batch: list[Scrobble], exc: Exception) -> list[int]:
        """Depois de um envio interrompido, confere no historico o que foi gravado.

        Codigo 0 para o que ja esta no Last.fm; NOT_SENT para o resto, que fica
        no ledger como pendente e vai na proxima execucao.
        """
        if not self.creds.user:
            raise ScrobbleError(f"{exc}; no Last.fm username to check what was recorded") from None
        self.sleep(10.0)
        params = {
            "user": self.creds.user,
            # Bordas possivelmente exclusivas: um segundo de folga de cada lado.
            "from": str(min(s.ts for s in batch) - 1),
            "to": str(max(s.ts for s in batch) + 1),
            "limit": "200",
        }
        data = self.call("user.getRecentTracks", params)
        tracks = (data.get("recenttracks") or {}).get("track") or []
        if isinstance(tracks, dict):
            tracks = [tracks]
        seen = {int((t.get("date") or {}).get("uts") or 0) for t in tracks}
        codes = [0 if s.ts in seen else NOT_SENT for s in batch]
        print(
            f"warning: {exc}; {codes.count(0)} of {len(batch)} found on Last.fm, the rest stays pending",
            file=sys.stderr,
        )
        return codes


# ledger


@dataclass
class Ledger:
    counts: dict[str, int] = field(default_factory=dict)
    initialized: bool = False
    last_run: int = 0

    @classmethod
    def load(cls, path: Path) -> "Ledger":
        try:
            data = json.loads(path.read_text())
        except FileNotFoundError:
            return cls()
        except ValueError as exc:
            raise ScrobbleError(f"{path} is not valid JSON ({exc}); fix or remove it") from None
        return cls(
            counts={k: int(v) for k, v in data.get("counts", {}).items()},
            initialized=bool(data.get("initialized")),
            last_run=int(data.get("last_run") or 0),
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({"initialized": self.initialized, "last_run": self.last_run, "counts": self.counts})
        )
        tmp.replace(path)


@contextmanager
def exclusive(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ScrobbleError("another music-recap run is sending to Last.fm; try again when it ends") from None
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


# plano


def select_chain(snaps: list[tuple[datetime, Path]], start: datetime) -> list[tuple[datetime, Path]]:
    """Snapshots dentro da janela, mais o ultimo anterior a ela como base."""
    before = [s for s in snaps if s[0] < start]
    inside = [s for s in snaps if s[0] >= start]
    return ([before[-1]] if before else []) + inside


# Passo entre reproducoes reconstruidas de uma sincronizacao atrasada.
SYNC_STEP = 240


def _interval(lo: int, hi: int, prev: TrackRow | None, row: TrackRow) -> list[tuple[int, int]]:
    """Reproducoes entre dois snapshots (lo, hi]: a ultima no played date.

    Played date mais novo que o do snapshot anterior e o horario real da
    ultima reproducao, mesmo antes de lo: reproducoes do iPhone chegam ao Mac
    depois, pela sincronizacao. As anteriores ficam espalhadas entre lo (ou a
    reproducao conhecida anterior) e a ultima; na sincronizacao atrasada, em
    sequencia a cada SYNC_STEP antes dela.
    """
    prev_count = prev.played_count if prev else 0
    prev_date = prev.played_date if prev else 0
    if not prev_date < row.played_date <= hi:
        # Contagem subiu sem a data avancar: sem horario nenhum, nao envia.
        return []
    k = row.played_count - prev_count
    # Faixa com menos de 30 s nao conta no Last.fm; mais reproducoes que isso
    # no intervalo indicam contador importado, nao escuta.
    k = min(k, max(1, (hi - lo) // 30))
    first = row.played_count - k
    last = row.played_date
    if last > lo:
        start = max(lo, prev_date)
        return [(first + j, start + (last - start) * j // k) for j in range(1, k + 1)]
    return [(first + j, max(prev_date + 1, last - (k - j) * SYNC_STEP)) for j in range(1, k + 1)]


def candidates(pid: str, chain: list[tuple[int, dict[str, TrackRow]]], lo_ts: int) -> list[tuple[int, int]]:
    """(played count depois da reproducao, horario) de cada reproducao visivel na cadeia."""
    out: list[tuple[int, int]] = []
    prev_t: int | None = None
    prev_c: int | None = None
    prev_row: TrackRow | None = None
    for t, rows in chain:
        row = rows.get(pid)
        if row is None:
            if prev_c is None:
                prev_t = t
            continue
        if prev_c is None:
            if prev_t is None:
                # Presente no snapshot mais antigo: so a ultima reproducao
                # antes dele tem horario conhecido.
                if row.played_count > 0 and lo_ts <= row.played_date <= t:
                    out.append((row.played_count, row.played_date))
            elif row.played_date > prev_t:
                # Faixa adicionada e tocada entre dois snapshots.
                out.extend(_interval(prev_t, t, None, row))
            # Played date anterior ao snapshot de antes: contador trazido de
            # outra biblioteca, vira base sem envio.
        elif row.played_count > prev_c:
            out.extend(_interval(prev_t, t, prev_row, row))
        prev_t, prev_c, prev_row = t, row.played_count, row
    return out


@dataclass
class Plan:
    pending: list[Scrobble]
    baseline: dict[str, int]
    too_old: int
    head_time: int


def build_plan(chain: list[tuple[int, dict[str, TrackRow]]], ledger: Ledger, now: datetime) -> Plan:
    head_t, head = chain[-1]
    lo = int((now - MAX_AGE).timestamp())
    pending: list[Scrobble] = []
    baseline: dict[str, int] = {}
    too_old = 0
    for pid, row in head.items():
        sent = ledger.counts.get(pid)
        known = sent is not None
        if (known and row.played_count < sent) or not row.artist.strip() or not row.track.strip():
            # Contador zerado ou biblioteca reimportada: recomeca da contagem
            # atual, sem envio. Faixa sem artista ou titulo nao vai ao Last.fm.
            baseline[pid] = row.played_count
            continue
        new = [
            (n, ts)
            for n, ts in candidates(pid, chain, lo)
            if n > (sent or 0) and (known or not ledger.initialized or ts > ledger.last_run)
        ]
        fresh = [(n, ts) for n, ts in new if ts >= lo]
        too_old += len(new) - len(fresh)
        baseline[pid] = min(n for n, _ in fresh) - 1 if fresh else row.played_count
        pending.extend(Scrobble(pid, n, row.artist, row.track, row.album, ts) for n, ts in fresh)

    # Ordem cronologica e horarios unicos; o desempate por faixa e contagem
    # torna o plano deterministico.
    pending.sort(key=lambda s: (s.ts, s.pid, s.index))
    unique: list[Scrobble] = []
    prev = None
    for s in pending:
        ts = s.ts if prev is None or s.ts > prev else prev + 1
        unique.append(Scrobble(s.pid, s.index, s.artist, s.track, s.album, ts))
        prev = ts
    return Plan(unique, baseline, too_old, head_t)


def load_chain(snapshots_dir: Path, now: datetime) -> list[tuple[int, dict[str, TrackRow]]]:
    snaps = select_chain(music.list_snapshots(snapshots_dir), now - MAX_AGE)
    if not snaps:
        raise ScrobbleError(f"no snapshot in {snapshots_dir}; run 'music-recap snapshot' first")
    return [(int(t.timestamp()), music.read_snapshot(p)) for t, p in snaps]


# envio


@dataclass
class Result:
    sent: int = 0
    accepted: int = 0
    ignored: int = 0
    daily_limit: bool = False
    interrupted: bool = False


def send(plan: Plan, ledger: Ledger, ledger_path: Path, client: LastFm) -> Result:
    for pid, count in plan.baseline.items():
        ledger.counts[pid] = count
    ledger.save(ledger_path)
    res = Result()
    for i in range(0, len(plan.pending), BATCH):
        batch = plan.pending[i : i + BATCH]
        codes = client.scrobble(batch)
        for s, code in zip(batch, codes):
            if code == DAILY_LIMIT:
                res.daily_limit = True
                continue
            if code == NOT_SENT:
                res.interrupted = True
                continue
            ledger.counts[s.pid] = max(ledger.counts.get(s.pid, 0), s.index)
            res.sent += 1
            if code == 0:
                res.accepted += 1
            else:
                res.ignored += 1
        ledger.save(ledger_path)
        if res.daily_limit or res.interrupted:
            return res
    ledger.initialized = True
    ledger.last_run = plan.head_time
    ledger.save(ledger_path)
    return res


def _fmt(ts: int) -> str:
    return datetime.fromtimestamp(ts).astimezone().strftime("%Y-%m-%d %H:%M")


def run(
    home: Path,
    snapshots_dir: Path,
    dry_run: bool = False,
    max_scrobbles: int = DEFAULT_MAX,
    now: datetime | None = None,
    client: LastFm | None = None,
) -> Result:
    now = (now or datetime.now()).astimezone()
    ledger_path = home / "lastfm_ledger.json"
    with exclusive(home / "lastfm.lock"):
        ledger = Ledger.load(ledger_path)
        plan = build_plan(load_chain(snapshots_dir, now), ledger, now)
        old = f", {plan.too_old} older than 14 days left out" if plan.too_old else ""
        if dry_run:
            for s in plan.pending:
                print(f"{_fmt(s.ts)}  {s.artist} - {s.track}")
            print(f"lastfm: {len(plan.pending)} scrobbles would be sent{old} (dry run)", file=sys.stderr)
            return Result()
        if not plan.pending:
            for pid, count in plan.baseline.items():
                ledger.counts[pid] = count
            ledger.initialized = True
            ledger.last_run = plan.head_time
            ledger.save(ledger_path)
            print(f"lastfm: nothing new to send{old}", file=sys.stderr)
            return Result()
        if len(plan.pending) > max_scrobbles:
            raise ScrobbleError(
                f"{len(plan.pending)} scrobbles pending, above the limit of {max_scrobbles}. "
                "Check them with 'music-recap scrobble --dry-run' and raise the limit with --max if they are real."
            )
        if client is None:
            creds = load_credentials()
            if creds is None:
                raise AuthError("not logged in to Last.fm; run 'music-recap lastfm-login' first")
            client = LastFm(creds)
        res = send(plan, ledger, ledger_path, client)
        msg = f"lastfm: {res.accepted} scrobbles accepted"
        if res.ignored:
            msg += f", {res.ignored} ignored by Last.fm"
        msg += old
        if res.daily_limit:
            msg += f"; daily limit reached, {len(plan.pending) - res.sent} left for the next run"
        elif res.interrupted:
            msg += f"; connection lost, {len(plan.pending) - res.sent} left for the next run"
        print(msg, file=sys.stderr)
        return res
