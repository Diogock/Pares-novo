"""Download com retentativas.

O gov.br responde 401 a clientes sem User-Agent de navegador e derruba conexões com
frequência (``Connection reset by peer``). Todo acesso à rede passa por aqui.
"""

from __future__ import annotations

import json
import logging
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .config import HttpConfig

log = logging.getLogger(__name__)


def _open(url: str, cfg: HttpConfig, accept: str | None) -> Any:
    headers = {"User-Agent": cfg.user_agent}
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    return urllib.request.urlopen(req, timeout=cfg.timeout_s)


def _with_retries(url: str, cfg: HttpConfig, fn: Any) -> Any:
    last: Exception | None = None
    for attempt in range(1, cfg.retries + 1):
        try:
            return fn()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise
            last = exc
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
            last = exc
        wait = cfg.backoff_s * 2 ** (attempt - 1)
        log.warning("falha em %s (tentativa %d/%d): %s", url, attempt, cfg.retries, last)
        if attempt < cfg.retries:
            time.sleep(wait)
    assert last is not None
    raise last


def fetch_json(url: str, cfg: HttpConfig) -> Any:
    def go() -> Any:
        with _open(url, cfg, "application/json") as resp:
            return json.load(resp)

    return _with_retries(url, cfg, go)


def download(url: str, dest: Path, cfg: HttpConfig, overwrite: bool = False) -> Path:
    """Baixa ``url`` para ``dest`` (escrita atômica). Se já existe e não ``overwrite``, só devolve."""
    if dest.exists() and not overwrite:
        log.info("cache: %s", dest)
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")

    def go() -> Path:
        with _open(url, cfg, None) as resp, open(tmp, "wb") as fh:
            shutil.copyfileobj(resp, fh, length=1 << 20)
        tmp.replace(dest)
        return dest

    log.info("baixando %s → %s", url, dest)
    result: Path = _with_retries(url, cfg, go)
    return result
