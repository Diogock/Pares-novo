"""CDA (Composição e Diversificação das Aplicações) dos fundos, dados abertos da CVM.

Usada para abrir os fundos exclusivos das EFPC (o DI da PREVIC só dá o CNPJ do fundo).

- Mensal: ``cda_fi_YYYYMM.zip`` (2023 em diante); anual: ``HIST/cda_fi_YYYY.zip`` (até 2022).
- Arquivos ``cda_fi_BLC_{1..8}_YYYYMM.csv`` e ``cda_fi_PL_YYYYMM.csv``, ``;``, latin-1.
- Colunas mudaram com a Resolução CVM 175: ``CNPJ_FUNDO`` → ``CNPJ_FUNDO_CLASSE`` e
  ``CNPJ_FUNDO_COTA`` → ``CNPJ_FUNDO_CLASSE_COTA``. Os dois formatos são aceitos.
- Posições sob confidencialidade (``DT_CONFID_APLIC``) podem ficar de fora até a data de
  divulgação: aparecem como resíduo no look-through.

Blocos:
1 títulos públicos · 2 cotas de fundos · 3 swaps · 4 ações, BDR, opções, futuros ·
5 depósitos e títulos bancários · 6 crédito privado (debêntures etc.) · 7 exterior · 8 demais.
"""

from __future__ import annotations

import io
import logging
import re
import zipfile
from collections.abc import Iterable
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)

LEAF_COLUMNS = ["fundo", "bloco", "tp_aplic", "ativo", "descricao", "emissor", "isin", "valor", "confidencial"]
EDGE_COLUMNS = ["fundo", "fundo_cota", "valor"]

# TP_APLIC de posições passivas (vendidas/devidas): entram com sinal negativo.
_SHORT = re.compile(r"Obriga|lançad|vendid|a pagar|passiv|exigibil", re.IGNORECASE)


def _digits(s: pd.Series) -> pd.Series:
    return s.astype("string").str.replace(r"\D", "", regex=True).str.zfill(14)


def _col(df: pd.DataFrame, *names: str) -> pd.Series:
    for n in names:
        if n in df.columns:
            return df[n].astype("string")
    return pd.Series(pd.NA, index=df.index, dtype="string")


def _members(zf: zipfile.ZipFile, yyyymm: str) -> dict[str, str]:
    """Bloco (``BLC_1``…``BLC_8``, ``PL``) → nome do membro no zip para o mês pedido."""
    out: dict[str, str] = {}
    for name in zf.namelist():
        m = re.search(r"cda_fi_(BLC_\d|PL)_(\d{6})\.csv$", name)
        if m and m.group(2) == yyyymm:
            out[m.group(1)] = name
    return out


def _read(zf: zipfile.ZipFile, member: str, funds: set[str] | None) -> pd.DataFrame:
    raw = zf.read(member)
    df = pd.read_csv(io.BytesIO(raw), sep=";", encoding="latin1", dtype=str, keep_default_na=False, na_values=[""])
    df["fundo"] = _digits(_col(df, "CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO"))
    if funds is not None:
        df = df[df["fundo"].isin(funds)]
    return df


def _value(df: pd.DataFrame) -> pd.Series:
    v = pd.to_numeric(_col(df, "VL_MERC_POS_FINAL"), errors="coerce").fillna(0.0)
    sign = _col(df, "TP_APLIC").fillna("").str.contains(_SHORT).map({True: -1.0, False: 1.0})
    return v * sign.astype(float)


def _leaf(df: pd.DataFrame, bloco: str, ativo: pd.Series, descricao: pd.Series, emissor: pd.Series, isin: pd.Series) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "fundo": df["fundo"],
            "bloco": bloco,
            "tp_aplic": _col(df, "TP_APLIC"),
            "ativo": ativo,
            "descricao": descricao,
            "emissor": emissor,
            "isin": isin,
            "valor": _value(df),
            "confidencial": _col(df, "DT_CONFID_APLIC").notna(),
        }
    )


def _leaves_from_block(bloco: str, df: pd.DataFrame) -> pd.DataFrame:
    if bloco == "BLC_1":
        venc = _col(df, "DT_VENC")
        return _leaf(df, bloco, _col(df, "TP_TITPUB").fillna("") + " " + venc.fillna(""),
                     _col(df, "TP_ATIVO"), pd.Series("TESOURO NACIONAL", index=df.index, dtype="string"), _col(df, "CD_ISIN"))
    if bloco == "BLC_3":
        return _leaf(df, bloco, _col(df, "CD_SWAP"), _col(df, "DS_SWAP"), _col(df, "EMISSOR"), _col(df, "CD_ISIN"))
    if bloco == "BLC_4":
        return _leaf(df, bloco, _col(df, "CD_ATIVO"), _col(df, "DS_ATIVO"), _col(df, "EMISSOR"), _col(df, "CD_ISIN"))
    if bloco in ("BLC_5", "BLC_6"):
        emissor = _col(df, "EMISSOR")
        cnpj = _col(df, "CNPJ_EMISSOR", "CPF_CNPJ_EMISSOR")
        return _leaf(df, bloco, _col(df, "TP_ATIVO").fillna("") + " " + cnpj.fillna(""),
                     _col(df, "TP_ATIVO"), emissor, _col(df, "CD_ISIN"))
    if bloco == "BLC_7":
        cod = _col(df, "CD_ATIVO_BV_MERC").fillna(_col(df, "DS_ATIVO_EXTERIOR"))
        return _leaf(df, bloco, cod, _col(df, "DS_ATIVO_EXTERIOR"), _col(df, "EMISSOR"), _col(df, "CD_ISIN"))
    # BLC_8 e qualquer outro
    return _leaf(df, bloco, _col(df, "DS_ATIVO"), _col(df, "DS_ATIVO"), _col(df, "EMISSOR"), _col(df, "CD_ISIN"))


class CdaMonth:
    """CDA de um mês, lida de um zip mensal ou anual."""

    def __init__(self, zip_path: Path, yyyymm: str) -> None:
        self.zip_path = zip_path
        self.yyyymm = yyyymm
        with zipfile.ZipFile(zip_path) as zf:
            self.members = _members(zf, yyyymm)
        if "PL" not in self.members or "BLC_2" not in self.members:
            raise FileNotFoundError(f"CDA {yyyymm} incompleta em {zip_path}: {sorted(self.members)}")

    def pl(self) -> pd.DataFrame:
        with zipfile.ZipFile(self.zip_path) as zf:
            df = _read(zf, self.members["PL"], None)
        out = pd.DataFrame({"fundo": df["fundo"], "denom_social": _col(df, "DENOM_SOCIAL"),
                            "pl": pd.to_numeric(_col(df, "VL_PATRIM_LIQ"), errors="coerce")})
        return out.groupby("fundo", as_index=False).agg(denom_social=("denom_social", "first"), pl=("pl", "sum"))

    def edges_and_fund_leaves(self) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Bloco 2 inteiro: cotas com CNPJ viram arestas; sem CNPJ (ex.: fundo no exterior), folhas."""
        with zipfile.ZipFile(self.zip_path) as zf:
            df = _read(zf, self.members["BLC_2"], None)
        sub = _col(df, "CNPJ_FUNDO_CLASSE_COTA", "CNPJ_FUNDO_COTA")
        has = sub.notna() & (sub.str.replace(r"\D", "", regex=True).str.len() > 0)
        e = df[has]
        edges = pd.DataFrame({"fundo": e["fundo"], "fundo_cota": _digits(sub[has]), "valor": _value(e)})
        edges = edges.groupby(["fundo", "fundo_cota"], as_index=False).agg(valor=("valor", "sum"))
        nl = df[~has]
        leaves = _leaf(nl, "BLC_2", _col(nl, "NM_FUNDO_CLASSE_SUBCLASSE_COTA", "NM_FUNDO_COTA"),
                       _col(nl, "TP_ATIVO"), _col(nl, "NM_FUNDO_CLASSE_SUBCLASSE_COTA", "NM_FUNDO_COTA"), _col(nl, "CD_ISIN"))
        return edges, leaves

    def leaves(self, funds: set[str] | None = None, blocks: Iterable[str] | None = None) -> pd.DataFrame:
        """Posições finais (blocos 1 e 3 a 8) dos fundos pedidos."""
        wanted = list(blocks) if blocks else [b for b in self.members if b.startswith("BLC_") and b != "BLC_2"]
        parts = []
        with zipfile.ZipFile(self.zip_path) as zf:
            for b in wanted:
                if b not in self.members:
                    log.warning("CDA %s sem %s", self.yyyymm, b)
                    continue
                parts.append(_leaves_from_block(b, _read(zf, self.members[b], funds)))
        if not parts:
            return pd.DataFrame(columns=LEAF_COLUMNS)
        return pd.concat(parts, ignore_index=True)


def reachable_funds(roots: Iterable[str], edges: pd.DataFrame, max_depth: int) -> set[str]:
    seen = set(roots)
    frontier = set(seen)
    children = edges.groupby("fundo")["fundo_cota"].apply(set).to_dict()
    for _ in range(max_depth):
        nxt: set[str] = set()
        for f in frontier:
            nxt |= children.get(f, set())
        nxt -= seen
        if not nxt:
            break
        seen |= nxt
        frontier = nxt
    return seen
