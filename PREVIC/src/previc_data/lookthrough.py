"""Look-through: das cotas de fundos exclusivos (DI) até os ativos finais (CDA da CVM).

Para cada plano (``cod_efpc``, ``cnpb``) com cotas do fundo F, a fração detida é
``valor_DI / PL_F``. Essa fração multiplica cada posição de F; as cotas que F tem de outros
fundos G propagam a fração ``frac_F × valor_{F→G} / PL_G``, nível a nível, até ``max_depth``.

O que não fecha vira linha explícita, para que a soma por plano bata com o DI:

- ``FUNDO_SEM_CDA``: fundo (ou subfundo) que não está na CDA do mês.
- ``PROFUNDIDADE_MAXIMA``: fração que ainda estava em cotas ao atingir ``max_depth`` (ciclos).
- ``RESIDUO``: diferença entre o valor no DI e o explicado (caixa, valores a pagar e
  receber, posições confidenciais ainda não divulgadas, defasagem entre DI e CDA).

Funções puras: recebem DataFrames e devolvem DataFrame.
"""

from __future__ import annotations

import pandas as pd

OWNER = ["cod_efpc", "cnpb"]
OUT_COLUMNS = [*OWNER, "bloco", "tp_aplic", "ativo", "descricao", "emissor", "isin", "valor", "nivel", "fundo_origem"]


def _special(frame: pd.DataFrame, bloco: str, ativo_col: str, nivel: int) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "cod_efpc": frame["cod_efpc"],
            "cnpb": frame["cnpb"],
            "bloco": bloco,
            "tp_aplic": bloco,
            "ativo": frame[ativo_col],
            "descricao": pd.NA,
            "emissor": pd.NA,
            "isin": pd.NA,
            "valor": frame["valor"],
            "nivel": nivel,
            "fundo_origem": frame[ativo_col],
        }
    )


def look_through(
    holdings: pd.DataFrame,
    pl: pd.Series,
    edges: pd.DataFrame,
    leaves: pd.DataFrame,
    max_depth: int = 8,
    min_weight: float = 1e-9,
) -> pd.DataFrame:
    """Exposição de cada plano aos ativos finais.

    holdings: ``cod_efpc, cnpb, fundo, valor`` (cotas de fundos exclusivos, do DI).
    pl: PL por fundo (índice = CNPJ com 14 dígitos).
    edges: ``fundo, fundo_cota, valor`` (bloco 2 da CDA).
    leaves: ``fundo, bloco, tp_aplic, ativo, descricao, emissor, isin, valor`` (demais blocos).
    """
    pl = pl[pl.notna() & (pl != 0)]
    h = holdings.groupby([*OWNER, "fundo"], as_index=False)["valor"].sum()
    known = h["fundo"].isin(pl.index)
    out: list[pd.DataFrame] = []
    if (~known).any():
        out.append(_special(h[~known], "FUNDO_SEM_CDA", "fundo", 0))

    frontier = h[known].copy()
    frontier["frac"] = frontier["valor"] / frontier["fundo"].map(pl)
    frontier = frontier[[*OWNER, "fundo", "frac"]]
    leaf_cols = ["fundo", "bloco", "tp_aplic", "ativo", "descricao", "emissor", "isin", "valor"]
    lv = leaves[leaf_cols]

    for nivel in range(1, max_depth + 1):
        if frontier.empty:
            break
        hit = frontier.merge(lv, on="fundo", how="inner")
        if not hit.empty:
            hit["valor"] = hit["valor"] * hit["frac"]
            hit["nivel"] = nivel
            out.append(hit.rename(columns={"fundo": "fundo_origem"})[OUT_COLUMNS])

        nxt = frontier.merge(edges, on="fundo", how="inner")
        if nxt.empty:
            frontier = nxt
            break
        nxt["exp"] = nxt["frac"] * nxt["valor"]  # R$ do plano investidos no subfundo
        sub_known = nxt["fundo_cota"].isin(pl.index)
        if (~sub_known).any():
            miss = nxt[~sub_known].assign(valor=lambda d: d["exp"])
            out.append(_special(miss, "FUNDO_SEM_CDA", "fundo_cota", nivel))
        nxt = nxt[sub_known]
        nxt = nxt.assign(frac=nxt["exp"] / nxt["fundo_cota"].map(pl))
        frontier = (
            nxt.groupby([*OWNER, "fundo_cota"], as_index=False)["frac"].sum()
            .rename(columns={"fundo_cota": "fundo"})
        )
        frontier = frontier[frontier["frac"].abs() > min_weight]
    else:
        if not frontier.empty:
            left = frontier.assign(valor=frontier["frac"] * frontier["fundo"].map(pl))
            out.append(_special(left, "PROFUNDIDADE_MAXIMA", "fundo", max_depth))

    res = pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=OUT_COLUMNS)
    explained = res.groupby(OWNER)["valor"].sum()
    total = h.groupby(OWNER)["valor"].sum()
    resid = (total - explained.reindex(total.index).fillna(0.0)).rename("valor").reset_index()
    resid = resid[resid["valor"].abs() > 0.005]
    if not resid.empty:
        resid = resid.assign(
            bloco="RESIDUO", tp_aplic="RESIDUO", ativo=pd.NA, descricao=pd.NA, emissor=pd.NA,
            isin=pd.NA, nivel=0, fundo_origem=pd.NA,
        )[OUT_COLUMNS]
        res = pd.concat([res, resid], ignore_index=True)
    return res.reset_index(drop=True)


def equities(lt: pd.DataFrame) -> pd.DataFrame:
    """Ações à vista (bloco 4, ``TP_APLIC`` começando com "Ações", inclusive cedidas em empréstimo)."""
    m = (lt["bloco"] == "BLC_4") & lt["tp_aplic"].fillna("").str.startswith("Ações")
    return lt[m]


def by_entity_and_asset(lt: pd.DataFrame, names: pd.DataFrame | None = None) -> pd.DataFrame:
    """Soma por EFPC × ativo, com a sigla da entidade se ``names`` (``cod_efpc, sg_efpc``) vier."""
    g = lt.groupby(["cod_efpc", "bloco", "tp_aplic", "ativo"], dropna=False, as_index=False).agg(valor=("valor", "sum"))
    if names is not None:
        g = g.merge(names[["cod_efpc", "sg_efpc"]], on="cod_efpc", how="left")
    return g.sort_values(["cod_efpc", "valor"], ascending=[True, False], ignore_index=True)


def fund_exposures(
    holdings: pd.DataFrame,
    pl: pd.Series,
    edges: pd.DataFrame,
    max_depth: int = 8,
    min_weight: float = 1e-9,
) -> pd.DataFrame:
    """R$ de cada plano em cada fundo da cadeia: nível 0 = fundo exclusivo do DI, 1 = fundos
    que ele tem em carteira, e assim por diante. ``valor`` no nível n inclui os níveis abaixo
    (não somar níveis diferentes)."""
    pl = pl[pl.notna() & (pl != 0)]
    h = holdings.groupby([*OWNER, "fundo"], as_index=False)["valor"].sum()
    out = [h.assign(nivel=0)]
    frontier = h[h["fundo"].isin(pl.index)].copy()
    frontier["frac"] = frontier["valor"] / frontier["fundo"].map(pl)
    for nivel in range(1, max_depth + 1):
        nxt = frontier[[*OWNER, "fundo", "frac"]].merge(edges, on="fundo", how="inner")
        if nxt.empty:
            break
        nxt["valor"] = nxt["frac"] * nxt["valor"]
        lvl = nxt.groupby([*OWNER, "fundo_cota"], as_index=False)["valor"].sum().rename(columns={"fundo_cota": "fundo"})
        out.append(lvl.assign(nivel=nivel))
        known = lvl[lvl["fundo"].isin(pl.index)]
        frontier = known.assign(frac=known["valor"] / known["fundo"].map(pl))
        frontier = frontier[frontier["frac"].abs() > min_weight]
        if frontier.empty:
            break
    res = pd.concat(out, ignore_index=True)
    agg: pd.DataFrame = res.groupby([*OWNER, "fundo", "nivel"], as_index=False).agg(valor=("valor", "sum"))
    return agg
