from __future__ import annotations

import pandas as pd
import pytest
from previc_data.cvm import reachable_funds
from previc_data.lookthrough import equities, fund_exposures, look_through

A, B, C, X = "1" * 14, "2" * 14, "3" * 14, "9" * 14


def leaves(rows: list[tuple[str, str, str, float]]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["fundo", "bloco", "ativo", "valor"])
    df["tp_aplic"] = df["bloco"].map({"BLC_4": "Ações", "BLC_1": "Títulos Públicos"})
    for c in ["descricao", "emissor", "isin"]:
        df[c] = pd.NA
    return df


def test_two_level_lookthrough_known_answer() -> None:
    # plano tem 50 de A (PL 100). A = 60 em ações VALE3 + 40 em cotas de B (PL 80).
    # B = 80 em títulos públicos. Plano: 30 VALE3 + 50% de 40/80 de 80 = 20 em títulos.
    holdings = pd.DataFrame({"cod_efpc": [1], "cnpb": ["p"], "fundo": [A], "valor": [50.0]})
    pl = pd.Series({A: 100.0, B: 80.0})
    edges = pd.DataFrame({"fundo": [A], "fundo_cota": [B], "valor": [40.0]})
    lv = leaves([(A, "BLC_4", "VALE3", 60.0), (B, "BLC_1", "NTN-B", 80.0)])
    lt = look_through(holdings, pl, edges, lv)
    got = lt.set_index("ativo")["valor"]
    assert got["VALE3"] == pytest.approx(30.0)
    assert got["NTN-B"] == pytest.approx(20.0)
    assert "RESIDUO" not in set(lt["bloco"])  # fecha exatamente
    assert lt["valor"].sum() == pytest.approx(50.0)
    assert equities(lt)["ativo"].tolist() == ["VALE3"]


def test_missing_fund_and_residual_close_the_total() -> None:
    holdings = pd.DataFrame({"cod_efpc": [1, 1], "cnpb": ["p", "p"], "fundo": [A, X], "valor": [50.0, 7.0]})
    pl = pd.Series({A: 100.0})
    lv = leaves([(A, "BLC_4", "VALE3", 90.0)])  # 10% do PL de A não aparece (caixa etc.)
    lt = look_through(holdings, pl, pd.DataFrame(columns=["fundo", "fundo_cota", "valor"]), lv)
    by = lt.groupby("bloco")["valor"].sum()
    assert by["FUNDO_SEM_CDA"] == pytest.approx(7.0)
    assert by["RESIDUO"] == pytest.approx(5.0)
    assert lt["valor"].sum() == pytest.approx(57.0)


def test_cycle_stops_at_max_depth() -> None:
    holdings = pd.DataFrame({"cod_efpc": [1], "cnpb": ["p"], "fundo": [A], "valor": [10.0]})
    pl = pd.Series({A: 100.0, B: 100.0})
    edges = pd.DataFrame({"fundo": [A, B], "fundo_cota": [B, A], "valor": [100.0, 100.0]})
    lt = look_through(holdings, pl, edges, leaves([]), max_depth=3)
    assert set(lt["bloco"]) == {"PROFUNDIDADE_MAXIMA"}
    assert lt["valor"].sum() == pytest.approx(10.0)


def test_fund_exposures_and_reachable() -> None:
    holdings = pd.DataFrame({"cod_efpc": [1], "cnpb": ["p"], "fundo": [A], "valor": [50.0]})
    pl = pd.Series({A: 100.0, B: 80.0, C: 10.0})
    edges = pd.DataFrame({"fundo": [A, B], "fundo_cota": [B, C], "valor": [40.0, 8.0]})
    ex = fund_exposures(holdings, pl, edges).set_index(["fundo", "nivel"])["valor"]
    assert ex[(A, 0)] == pytest.approx(50.0)
    assert ex[(B, 1)] == pytest.approx(20.0)
    assert ex[(C, 2)] == pytest.approx(2.0)
    assert reachable_funds([A], edges, 8) == {A, B, C}
    assert reachable_funds([A], edges, 1) == {A, B}
