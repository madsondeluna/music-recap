"""GET com retry e backoff exponencial."""

from __future__ import annotations

import threading
import time
from typing import Callable

import requests

USER_AGENT = "music_recap/0.1"
RETRY_STATUS = {429, 500, 502, 503, 504}


class HttpError(RuntimeError):
    pass


class RateLimiter:
    """Intervalo minimo entre chamadas, compartilhado entre threads.

    A iTunes Search API devolve 403/429 em rajadas (observado com 6 threads
    e cache vazio); espacar as consultas evita a maior parte dos bloqueios.
    """

    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            delay = self._next - now
            self._next = max(now, self._next) + self.min_interval
        if delay > 0:
            time.sleep(delay)


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def get_with_retry(
    session: requests.Session,
    url: str,
    params: dict | None = None,
    retries: int = 4,
    backoff: float = 1.0,
    timeout: float = 20.0,
    sleep: Callable[[float], None] = time.sleep,
    retry_status: set[int] = RETRY_STATUS,
) -> requests.Response:
    """Repete erros de rede, 429 e 5xx; devolve qualquer outra resposta.

    Espera backoff * 2**tentativa, ou o Retry-After do servidor quando houver.
    Status fora de RETRY_STATUS e devolvido sem retry para o chamador.
    """
    last_err: str = ""
    for attempt in range(retries + 1):
        try:
            resp = session.get(url, params=params, timeout=timeout)
        except (requests.ConnectionError, requests.Timeout) as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            resp = None
        if resp is not None:
            if resp.status_code not in retry_status:
                return resp
            last_err = f"HTTP {resp.status_code}"
        if attempt == retries:
            break
        delay = backoff * (2**attempt)
        if resp is not None:
            ra = resp.headers.get("Retry-After", "")
            if ra.isdigit():
                delay = max(delay, float(ra))
        sleep(delay)
    raise HttpError(f"request to {url} failed after {retries + 1} attempts: {last_err}")
