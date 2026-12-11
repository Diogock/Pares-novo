"""Cadastro de planos e entidades a partir dos balancetes de planos da PREVIC.

O DI só traz códigos (matrícula da EFPC e CNPB). O balancete de planos traz a sigla da
entidade (``SG_EFPC``), o CNPB, a modalidade (BD/CD/CV), a situação e o ativo total do plano.

Formato do CSV (``,``, UTF-8 com BOM, valores ``1.234,56``), com 3 linhas de título antes do
cabeçalho::

    DATA_COMP,SG_EFPC,LEGISLACAO_ENT,NU_CNPB,Textbox17,SITUACAO,NUM_CONTA,NM_CONTA,
    VL_SALDO_INICIAL,CS_NATUREZA_LANCAMENTO,VL_DEBITO,VL_CREDITO,VL_SALDO_FINAL,CS_NATUREZA_SALDO_FINAL
"""

from __future__ import annotations

import io
import logging
from collections.abc import Iterable
from pathlib import Path

import pandas as pd

from .di import _decode

log = logging.getLogger(__name__)

CONTA_ATIVO = "1000000000000"
PLANO_COLUMNS = ["data_comp", "sg_efpc", "legislacao", "cnpb", "modalidade", "situacao", "ativo_total"]


def _br_number(s: pd.Series) -> pd.Series:
    clean = s.astype("string").str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
    return pd.to_numeric(clean, errors="coerce")


def parse_balancete_planos_text(text: str) -> pd.DataFrame:
    """Uma linha por plano e mês, com o ativo total (conta 1). Demais contas são descartadas."""
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.lstrip("﻿").startswith("DATA_COMP")), None)
    if start is None:
        raise ValueError("cabeçalho DATA_COMP não encontrado no balancete")
    df = pd.read_csv(io.StringIO("\n".join(lines[start:])), dtype=str, keep_default_na=False)
    df = df[df["NUM_CONTA"].str.strip() == CONTA_ATIVO].copy()
    saldo = _br_number(df["VL_SALDO_FINAL"])
    sign = df["CS_NATUREZA_SALDO_FINAL"].str.strip().map({"DV": 1.0, "CR": -1.0}).fillna(1.0)
    out = pd.DataFrame(
        {
            "data_comp": pd.to_datetime(df["DATA_COMP"].str.strip(), format="%m/%Y") + pd.offsets.MonthEnd(0),
            "sg_efpc": df["SG_EFPC"].str.strip(),
            "legislacao": df["LEGISLACAO_ENT"].str.strip(),
            "cnpb": df["NU_CNPB"].str.replace(r"\D", "", regex=True).str.zfill(10),
            "modalidade": df["Textbox17"].str.strip(),
            "situacao": df["SITUACAO"].str.strip(),
            "ativo_total": saldo * sign,
        }
    )
    return out.reset_index(drop=True)


def load_balancetes_planos(files: Iterable[Path]) -> pd.DataFrame:
    parts = []
    for path in files:
        if path.suffix.lower() != ".csv":
            continue
        try:
            parts.append(parse_balancete_planos_text(_decode(path.read_bytes())))
        except (ValueError, KeyError) as exc:
            log.warning("balancete ignorado (%s): %s", path.name, exc)
    if not parts:
        return pd.DataFrame(columns=PLANO_COLUMNS)
    out = pd.concat(parts, ignore_index=True).drop_duplicates()
    return out.sort_values(["data_comp", "sg_efpc", "cnpb"], ignore_index=True)


def entity_names(di: pd.DataFrame, planos: pd.DataFrame) -> pd.DataFrame:
    """Matrícula da EFPC (DI) → sigla (balancete), por voto ponderado pelo valor investido.

    Usa o mês mais recente de cada entidade no DI e a sigla do mesmo mês no balancete (ou a
    mais recente anterior). Planos em transferência de gerenciamento aparecem em duas siglas;
    o voto por valor resolve. O PGA (CNPB compartilhado) não vota.
    """
    from .di import PGA_CNPB

    d = di[di["cnpb"] != PGA_CNPB]
    last = d.groupby("cod_efpc")["data_base"].transform("max")
    d = d[d["data_base"] == last].groupby(["cod_efpc", "cnpb", "data_base"], as_index=False).agg(valor=("valor", "sum"))
    p = planos.sort_values("data_comp")[["data_comp", "cnpb", "sg_efpc"]]
    m = pd.merge_asof(
        d.sort_values("data_base"),
        p.drop_duplicates(["data_comp", "cnpb"], keep="first"),
        left_on="data_base",
        right_on="data_comp",
        by="cnpb",
        direction="backward",
    )
    # plano sem balancete anterior: tenta o primeiro posterior
    miss = m["sg_efpc"].isna()
    if miss.any():
        first = p.drop_duplicates("cnpb", keep="first").set_index("cnpb")["sg_efpc"]
        m.loc[miss, "sg_efpc"] = m.loc[miss, "cnpb"].map(first)
    m = m.dropna(subset=["sg_efpc"])
    m["peso"] = m["valor"].abs() + 1.0  # +1: plano zerado ainda vota
    votes = m.groupby(["cod_efpc", "sg_efpc"], as_index=False).agg(peso=("peso", "sum"))
    votes["share"] = votes["peso"] / votes.groupby("cod_efpc")["peso"].transform("sum")
    best = votes.sort_values(["cod_efpc", "share"], ascending=[True, False]).drop_duplicates("cod_efpc")
    out = pd.DataFrame({"cod_efpc": sorted(di["cod_efpc"].unique())})
    out = out.merge(best[["cod_efpc", "sg_efpc", "share"]], on="cod_efpc", how="left")
    out["sg_efpc"] = out["sg_efpc"].fillna("EFPC_" + out["cod_efpc"].astype(str))
    return out.rename(columns={"share": "confianca_nome"})


def latest_plan_info(planos: pd.DataFrame) -> pd.DataFrame:
    """Último registro de cada CNPB (fora o PGA). Em empate, o que não está em transferência."""
    p = planos.copy()
    p["_transf"] = p["situacao"].str.contains("TRANSFER", case=False, na=False)
    p = p.sort_values(["cnpb", "data_comp", "_transf"], ascending=[True, False, True])
    return p.drop_duplicates("cnpb").drop(columns="_transf").reset_index(drop=True)
