"""Extração dos pacotes da PREVIC (zip ou rar, sem extensão confiável no nome)."""

from __future__ import annotations

import shutil
import subprocess
import zipfile
from pathlib import Path

ZIP_MAGIC = b"PK\x03\x04"
RAR_MAGIC = b"Rar!\x1a\x07"


def kind(path: Path) -> str:
    with open(path, "rb") as fh:
        head = fh.read(8)
    if head.startswith(ZIP_MAGIC):
        return "zip"
    if head.startswith(RAR_MAGIC):
        return "rar"
    return "plain"


def _extract_rar(path: Path, dest: Path) -> None:
    """RAR precisa de ferramenta externa: unar, bsdtar ou 7z (o que existir)."""
    if shutil.which("unar"):
        cmd = ["unar", "-q", "-f", "-D", "-o", str(dest), str(path)]
    elif shutil.which("bsdtar"):
        cmd = ["bsdtar", "-xf", str(path), "-C", str(dest)]
    elif shutil.which("7z"):
        cmd = ["7z", "x", "-y", f"-o{dest}", str(path)]
    else:
        raise RuntimeError(
            "arquivo RAR exige 'unar', 'bsdtar' ou '7z' no PATH (ex.: apt-get install unar)"
        )
    subprocess.run(cmd, check=True, capture_output=True)


def extract(path: Path, dest: Path) -> list[Path]:
    """Extrai ``path`` em ``dest`` e devolve os arquivos (recursivo, ordenados).

    Arquivo que não é pacote é copiado tal qual. Zips dentro do pacote também são abertos.
    """
    dest.mkdir(parents=True, exist_ok=True)
    k = kind(path)
    if k == "zip":
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                target = (dest / info.filename).resolve()
                if not target.is_relative_to(dest.resolve()):
                    raise ValueError(f"caminho suspeito no zip: {info.filename}")
            zf.extractall(dest)
    elif k == "rar":
        _extract_rar(path, dest)
    else:
        shutil.copy2(path, dest / path.name)
    files = sorted(p for p in dest.rglob("*") if p.is_file())
    for inner in [p for p in files if kind(p) in ("zip", "rar")]:
        extract(inner, inner.with_suffix(inner.suffix + "_x"))
        inner.unlink()
    return sorted(p for p in dest.rglob("*") if p.is_file())
