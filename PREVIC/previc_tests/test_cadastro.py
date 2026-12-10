from __future__ import annotations

import pandas as pd
import pytest
from previc_data.cadastro import entity_names, latest_plan_info, parse_balancete_planos_text
from previc_data.di import parse_di_text

HEADER = (
    "﻿Textbox13\r\n\"Valores em R$ 1,00\"\r\n\r\n"
    "DATA_COMP,SG_EFPC,LEGISLACAO_ENT,NU_CNPB,Textbox17,SITUACAO,NUM_CONTA,NM_CONTA,VL_SALDO_INICIAL,"
    "CS_NATUREZA_LANCAMENTO,VL_DEBITO,VL_CREDITO,VL_SALDO_FINAL,CS_NATUREZA_SALDO_FINAL\r\n"
)


def row(sg: str, cnpb: str, sit: str, conta: str, saldo: str) -> str:
    return f'12/2025,{sg},LC109,{cnpb},BD,{sit},{conta},X,"1,00",DV,"0,00","0,00","{saldo}",DV\r\n'


def test_parse_balancete_keeps_only_total_assets() -> None:
    text = HEADER + row("PETROS", "1970000111", "ATIVO", "1000000000000", "1.234.567,89") + row(
        "PETROS", "1970000111", "ATIVO", "1010100000000", "5,00"
    )
    p = parse_balancete_planos_text(text)
    assert len(p) == 1
    assert p["ativo_total"].iloc[0] == pytest.approx(1234567.89)
    assert p["data_comp"].iloc[0] == pd.Timestamp("2025-12-31")


def test_entity_names_votes_by_value_and_ignores_pga() -> None:
    planos = parse_balancete_planos_text(
        HEADER
        + row("PETROS", "1970000111", "ATIVO", "1000000000000", "10,00")
        + row("PETROS", "1970000222", "ATIVO", "1000000000000", "10,00")
        + row("MULTI", "1970000333", "EM TRANSFERÊNCIA", "1000000000000", "1,00")
    )
    di = parse_di_text(
        "202512;655;1970000111;TIT_PUB;1000;\n202512;655;1970000222;TIT_PUB;1000;\n"
        "202512;655;1970000333;TIT_PUB;5;\n202512;655;9970000000;CAIXA;1;\n202512;999;1111111111;CAIXA;1;\n"
    )
    names = entity_names(di, planos).set_index("cod_efpc")
    assert names.loc[655, "sg_efpc"] == "PETROS"
    assert names.loc[655, "confianca_nome"] > 0.99
    assert names.loc[999, "sg_efpc"] == "EFPC_999"  # sem balancete: código


def test_latest_plan_info_prefers_non_transfer_row() -> None:
    p = parse_balancete_planos_text(
        HEADER + row("A", "1970000111", "EM TRANSFERÊNCIA DE GERENCIAMENTO", "1000000000000", "1,00")
        + row("B", "1970000111", "ATIVO", "1000000000000", "1,00")
    )
    assert latest_plan_info(p)["sg_efpc"].tolist() == ["B"]
