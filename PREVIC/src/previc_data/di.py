"""Demonstrativo de Investimentos (DI) dos dados abertos da PREVIC.

Um CSV por mês, ``;`` como separador, sem cabeçalho desde 2022 (com cabeçalho em 2020–2021):

    DATA BASE;MATRICULA DA EFPC;CNPB;TIPO DO ATIVO;VALOR TOTAL;CNPJ_FUNDOS_EXCLUSIVOS
    202512;14;1980000883;COTAS;14978919.126726;04875086000157

- Granularidade: EFPC × plano (CNPB) × tipo de ativo. Não há código do ativo: a linha
  ``ACOES`` é o total de ações da carteira própria, sem dizer quais.
- ``CNPJ_FUNDOS_EXCLUSIVOS`` só vem nas linhas ``COTAS`` de fundos exclusivos. COTAS sem
  CNPJ são fundos não exclusivos (abertos), sem identificação.
- O PGA (plano de gestão administrativa) usa o CNPB ``9970000000`` em todas as entidades:
  a chave de um plano é sempre (``cod_efpc``, ``cnpb``).
"""

from __future__ import annotations

import csv
import io
import logging
from collections.abc import Iterable
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)

PGA_CNPB = "9970000000"
DI_COLUMNS = ["data_base", "cod_efpc", "cnpb", "tipo_ativo", "valor", "cnpj_fundo"]


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin1")


def _to_float(s: str) -> float:
    s = s.strip()
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    elif "," in s and "." in s:  # 1.234.567,89
        s = s.replace(".", "").replace(",", ".")
    return float(s) if s else float("nan")


def _digits(s: str) -> str:
    return "".join(ch for ch in s if ch.isdigit())


def parse_di_text(text: str, source: str = "") -> pd.DataFrame:
    rows: list[tuple[str, int, str, str, float, str | None]] = []
    for rec in csv.reader(io.StringIO(text), delimiter=";"):
        if len(rec) < 5:
            continue
        first = rec[0].strip().lstrip("﻿")
        if not first.isdigit():  # cabeçalho ou lixo
            continue
        cnpj = _digits(rec[5]) if len(rec) > 5 else ""
        rows.append(
            (
                first,
                int(rec[1].strip()),
                _digits(rec[2]).zfill(10),
                rec[3].strip().upper(),
                _to_float(rec[4]),
                cnpj.zfill(14) if cnpj else None,
            )
        )
    df = pd.DataFrame(rows, columns=DI_COLUMNS)
    df["data_base"] = pd.to_datetime(df["data_base"], format="%Y%m") + pd.offsets.MonthEnd(0)
    df["cnpj_fundo"] = df["cnpj_fundo"].astype("string")
    if source:
        df["arquivo"] = source
    return df


def read_di_csv(path: Path) -> pd.DataFrame:
    return parse_di_text(_decode(path.read_bytes()), source=path.name)


def load_di(files: Iterable[Path]) -> pd.DataFrame:
    """Lê vários CSVs do DI. Se um mês aparece em mais de um arquivo, fica o primeiro lido."""
    parts: list[pd.DataFrame] = []
    seen: set[pd.Timestamp] = set()
    for path in files:
        if path.suffix.lower() not in (".csv", ".txt"):
            continue
        df = read_di_csv(path)
        if df.empty:
            log.warning("DI vazio: %s", path)
            continue
        months = set(df["data_base"].unique())
        dup = months & seen
        if dup:
            log.warning("%s repete meses já lidos (%s); ignorados", path.name, sorted(dup))
            df = df[~df["data_base"].isin(dup)]
        seen |= months
        parts.append(df)
    if not parts:
        return pd.DataFrame(columns=DI_COLUMNS)
    out = pd.concat(parts, ignore_index=True)
    return out.sort_values(["data_base", "cod_efpc", "cnpb", "tipo_ativo"], ignore_index=True)


def allocation(di: pd.DataFrame, by: list[str] | None = None) -> pd.DataFrame:
    """Alocação por tipo de ativo (R$ e % do total), por EFPC e data por default.

    COTAS ficam separadas em ``COTAS_EXCLUSIVO`` (com CNPJ) e ``COTAS_ABERTO`` (sem CNPJ).
    """
    by = by or ["data_base", "cod_efpc"]
    d = di.copy()
    is_cot = d["tipo_ativo"] == "COTAS"
    d.loc[is_cot & d["cnpj_fundo"].notna(), "tipo_ativo"] = "COTAS_EXCLUSIVO"
    d.loc[is_cot & d["cnpj_fundo"].isna(), "tipo_ativo"] = "COTAS_ABERTO"
    wide = d.pivot_table(index=by, columns="tipo_ativo", values="valor", aggfunc="sum", fill_value=0.0)
    wide.columns.name = None
    total = wide.sum(axis=1)
    pct = wide.div(total.where(total != 0), axis=0).add_prefix("pct_")
    out = pd.concat([wide, total.rename("total"), pct], axis=1)
    return out.reset_index()
