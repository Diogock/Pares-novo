"""Catálogo dos arquivos de dados abertos da PREVIC.

O site da PREVIC é um Plone/Volto: a página HTML é montada em JavaScript, mas o mesmo
conteúdo sai em JSON trocando ``/previc/pt-br/...`` por ``/previc/++api++/pt-br/...``.
Cada pasta devolve ``items`` com ``@id``, ``title`` e ``@type``. Arquivos (``File``) são
baixados em ``<@id>/@@display-file/file``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

FetchJson = Callable[[str], Any]

_SITE = "/previc/pt-br/"
_API = "/previc/++api++/pt-br/"


@dataclass(frozen=True)
class Resource:
    title: str
    page_url: str  # @id público
    folder: str  # título da pasta onde está (ex.: "2025")

    @property
    def download_url(self) -> str:
        return f"{self.page_url}/@@display-file/file"

    @property
    def slug(self) -> str:
        return self.page_url.rstrip("/").rsplit("/", 1)[-1]


def to_api(url: str) -> str:
    return url.replace(_SITE, _API, 1) if _API not in url else url


def list_files(
    folder_url: str,
    fetch: FetchJson,
    recursive: bool = True,
    subfolders: list[str] | None = None,
    _folder_title: str = "",
    _depth: int = 0,
) -> list[Resource]:
    """Lista os ``File`` de uma pasta (e subpastas, se ``recursive``).

    ``subfolders``: só desce nas subpastas cujo título está na lista (vazio/None = todas).
    Vale só para o primeiro nível.
    """
    data = fetch(to_api(folder_url))
    out: list[Resource] = []
    for item in data.get("items", []):
        url = str(item["@id"])
        title = str(item.get("title", ""))
        if item.get("@type") == "File":
            out.append(Resource(title=title, page_url=url, folder=_folder_title))
        elif recursive and _depth < 3:
            if _depth == 0 and subfolders and title not in subfolders:
                continue
            out.extend(
                list_files(url, fetch, recursive, None, _folder_title=title, _depth=_depth + 1)
            )
    return out
