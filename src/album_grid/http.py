"""GET com retry e backoff exponencial."""

from __future__ import annotations

import time
from typing import Callable

import requests

USER_AGENT = "album_grid/0.1"
RETRY_STATUS = {429, 500, 502, 503, 504}


class HttpError(RuntimeError):
    pass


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
            if resp.status_code not in RETRY_STATUS:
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
