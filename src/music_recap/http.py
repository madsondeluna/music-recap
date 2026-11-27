"""GET com retry e backoff exponencial."""

from __future__ import annotations

import threading
import time
from typing import Callable

import requests

USER_AGENT = "music-recap/0.1"
RETRY_STATUS = {429, 500, 502, 503, 504}
POST_RETRY_STATUS = {429, 503}
POST_UNCERTAIN_STATUS = {500, 502, 504}


class HttpError(RuntimeError):
    pass


class UncertainDelivery(HttpError):
    """POST interrompido depois de enviado: o servidor pode ter gravado."""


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
    return _with_retry(
        lambda: session.get(url, params=params, timeout=timeout), url, retries, backoff, sleep, retry_status
    )


def post_with_retry(
    session: requests.Session,
    url: str,
    data: dict | None = None,
    retries: int = 4,
    backoff: float = 1.0,
    timeout: float = 20.0,
    sleep: Callable[[float], None] = time.sleep,
    retry_status: set[int] = POST_RETRY_STATUS,
) -> requests.Response:
    # Erro de rede, 500, 502 ou 504 num POST nao e repetido: o pedido pode ter
    # sido gravado antes da falha, e repetir duplicaria o efeito. 429 e 503
    # dizem que o servidor recusou sem processar.
    return _with_retry(
        lambda: session.post(url, data=data, timeout=timeout), url, retries, backoff, sleep, retry_status,
        retry_network=False, uncertain_status=POST_UNCERTAIN_STATUS,
    )


def _with_retry(
    request: Callable[[], requests.Response],
    url: str,
    retries: int = 4,
    backoff: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    retry_status: set[int] = RETRY_STATUS,
    retry_network: bool = True,
    uncertain_status: set[int] = frozenset(),
) -> requests.Response:
    """Repete erros de rede, 429 e 5xx; devolve qualquer outra resposta.

    Espera backoff * 2**tentativa, ou o Retry-After do servidor quando houver.
    Status fora de RETRY_STATUS e devolvido sem retry para o chamador.
    """
    last_err: str = ""
    for attempt in range(retries + 1):
        try:
            resp = request()
        except (requests.ConnectionError, requests.Timeout) as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            if not retry_network:
                raise UncertainDelivery(f"request to {url} interrupted: {last_err}") from None
            resp = None
        if resp is not None:
            if resp.status_code in uncertain_status:
                raise UncertainDelivery(f"request to {url} answered HTTP {resp.status_code}")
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
