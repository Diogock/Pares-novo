from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from previc_data.di import allocation, load_di, parse_di_text

NEW = "﻿202512;14;1980000883;COTAS;100.5;04875086000157\r\n202512;14;1980000883;ACOES;50;\r\n202512;14;9970000000;CAIXA;1,5;\r\n"
OLD = (
    "DATA BASE;MATRICULA DA EFPC;CNPB;TIPO DO ATIVO;VALOR TOTAL;CNPJ_FUNDOS_EXCLUSIVOS;;;\r\n"
    "202001;14;1980000883;COTAS;1746733.199;;;;\r\n"
    "202001;14;1980000883;tit_pub;10;4875086000157\r\n"
)


def test_parse_new_format_without_header() -> None:
    df = parse_di_text(NEW)
    assert list(df["tipo_ativo"]) == ["COTAS", "ACOES", "CAIXA"]
    assert df["data_base"].iloc[0] == pd.Timestamp("2025-12-31")
    assert df["cnpj_fundo"].iloc[0] == "04875086000157"
    assert pd.isna(df["cnpj_fundo"].iloc[1])
    assert df["valor"].tolist() == pytest.approx([100.5, 50.0, 1.5])  # vírgula decimal aceita
    assert df["cnpb"].iloc[2] == "9970000000"


def test_parse_old_format_with_header_and_trailing_columns() -> None:
    df = parse_di_text(OLD)
    assert len(df) == 2  # cabeçalho descartado
    assert df["tipo_ativo"].iloc[1] == "TIT_PUB"
    assert df["cnpj_fundo"].iloc[1] == "04875086000157"  # zeros à esquerda recompostos


def test_load_di_keeps_first_copy_of_repeated_month(tmp_path: Path) -> None:
    a = tmp_path / "a.csv"
    b = tmp_path / "b.csv"
    a.write_text(NEW, encoding="utf-8")
    b.write_text(NEW.replace("100.5", "999"), encoding="utf-8")
    df = load_di([a, b])
    assert len(df) == 3
    assert df["valor"].max() == pytest.approx(100.5)


def test_allocation_splits_exclusive_and_open_funds() -> None:
    df = parse_di_text(NEW + "202512;14;1980000883;COTAS;49.5;\r\n")
    al = allocation(df).iloc[0]
    assert al["COTAS_EXCLUSIVO"] == pytest.approx(100.5)
    assert al["COTAS_ABERTO"] == pytest.approx(49.5)
    assert al["total"] == pytest.approx(201.5)
    assert al["pct_ACOES"] == pytest.approx(50 / 201.5)
