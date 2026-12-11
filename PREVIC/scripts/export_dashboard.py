"""Gera os CSVs do dashboard a partir de PREVIC/data/processed (rodar depois de build_previc.py).

Saída em PREVIC/data/dashboard/ (não versionado). Valores em R$ milhões.

| Arquivo | Linha | Uso no dashboard |
|---|---|---|
| alocacao_efpc.csv | mês × EFPC (e TODAS) | evolução e ranking |
| planos.csv | plano no último mês | aba Planos |
| fundos.csv | EFPC × fundo × nível (0 = exclusivo direto, 1 = dentro dele) | aba Fundos |
| acoes.csv | EFPC × ação | aba Ações (via fundos exclusivos) |

Uso:
    python PREVIC/scripts/export_dashboard.py [--month 202512]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "PREVIC" / "src"))

from previc_data.di import allocation  # noqa: E402

PROC = ROOT / "PREVIC" / "data" / "processed"
OUT = ROOT / "PREVIC" / "data" / "dashboard"

# tipo do DI → grupo mostrado
GROUPS = {
    "COTAS_EXCLUSIVO": "fundos_exclusivos",
    "COTAS_ABERTO": "fundos_abertos",
    "TIT_PUB": "titulos_publicos",
    "ACOES": "acoes",
    "TIT_PRIV": "credito_privado",
    "IMOVEIS": "imoveis",
    "OPERACAO_PARTICIPANTE": "emprestimos_participantes",
}
GROUP_COLS = [*GROUPS.values(), "outros"]


def grouped(aloc: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    tipos = [c for c in aloc.columns if c not in keys and not c.startswith("pct_") and c not in ("total", "sg_efpc")]
    out = aloc[keys].copy()
    for t, g in GROUPS.items():
        out[g] = aloc.get(t, 0.0)
    out["outros"] = aloc[[t for t in tipos if t not in GROUPS]].sum(axis=1)
    out["total"] = out[GROUP_COLS].sum(axis=1)
    out[[*GROUP_COLS, "total"]] = (out[[*GROUP_COLS, "total"]] / 1e6).round(2)
    return out


def fmt_cnpj(c: str) -> str:
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}" if isinstance(c, str) and len(c) == 14 else c


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--month", help="AAAAMM do look-through (default: o mais recente em processed/)")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    di = pd.read_parquet(PROC / "di.parquet")
    nomes = pd.read_parquet(PROC / "entidades.parquet")[["cod_efpc", "sg_efpc"]]
    planos = pd.read_parquet(PROC / "planos.parquet")

    # 1) alocação mensal por EFPC + linha TODAS
    a = grouped(allocation(di), ["data_base", "cod_efpc"]).merge(nomes, on="cod_efpc")
    tot = a.groupby("data_base", as_index=False)[[*GROUP_COLS, "total"]].sum()
    tot["cod_efpc"], tot["sg_efpc"] = 0, "TODAS"
    a = pd.concat([a, tot], ignore_index=True)
    a["data_base"] = a["data_base"].dt.strftime("%Y-%m-%d")
    a = a[["data_base", "sg_efpc", "cod_efpc", *GROUP_COLS, "total"]].sort_values(["data_base", "total"], ascending=[True, False])
    a.to_csv(OUT / "alocacao_efpc.csv", index=False)

    # 2) planos no último mês
    last = di["data_base"].max()
    p = grouped(allocation(di[di["data_base"] == last], ["cod_efpc", "cnpb"]), ["cod_efpc", "cnpb"]).merge(nomes, on="cod_efpc")
    info = planos.sort_values("data_comp").drop_duplicates("cnpb", keep="last")[["cnpb", "modalidade", "situacao"]]
    p = p.merge(info, on="cnpb", how="left")
    p.loc[p["cnpb"] == "9970000000", ["modalidade", "situacao"]] = ["PGA", "Plano de gestão administrativa"]
    p["plano"] = p["sg_efpc"] + " · " + p["cnpb"]
    p.insert(0, "data_base", last.strftime("%Y-%m-%d"))
    p[["data_base", "plano", "sg_efpc", "cod_efpc", "cnpb", "modalidade", "situacao", *GROUP_COLS, "total"]].sort_values(
        "total", ascending=False).to_csv(OUT / "planos.csv", index=False)

    # 3) fundos (níveis 0 e 1) com a ficha
    ym = args.month or sorted(f.stem.split("_")[-1] for f in PROC.glob("fundos_expo_*.parquet"))[-1]
    e = pd.read_parquet(PROC / f"fundos_expo_{ym}.parquet")
    e = e[e["nivel"] <= 1].groupby(["cod_efpc", "sg_efpc", "fundo", "nivel"], as_index=False)["valor"].sum()
    f = pd.read_parquet(PROC / "fundos.parquet")
    e = e.merge(f, on="fundo", how="left")
    e["valor_mi"] = (e["valor"] / 1e6).round(3)
    e["pl_fundo_mi"] = (e["pl_cadastro"] / 1e6).round(1)
    for c in ["ret_12m", "ret_24m", "ret_36m"]:
        e[c] = (e[c] * 100).round(2)
    e["taxa_adm"] = e["taxa_adm"].round(3)
    e["taxa_perf"] = e["taxa_perf"].round(2)
    e["tipo"] = e["tipo"].str.replace("Classes de Cotas de Fundos ", "", regex=False)
    e["nivel"] = e["nivel"].map({0: "Exclusivo (direto)", 1: "Dentro do exclusivo"})
    e["cnpj"] = e["fundo"].map(fmt_cnpj)
    e["chave"] = e["cod_efpc"].astype(str) + "|" + e["fundo"] + "|" + e["nivel"].str[:3]
    e["data_base"] = f"{ym[:4]}-{ym[4:]}-01"
    cols = ["chave", "data_base", "sg_efpc", "cod_efpc", "nivel", "cnpj", "nome", "gestor", "administrador", "tipo",
            "classe_cvm", "classe_anbima", "exclusivo", "valor_mi", "pl_fundo_mi", "taxa_adm", "taxa_perf",
            "benchmark_perf", "ret_12m", "ret_24m", "ret_36m", "data_ref_retorno", "alerta"]
    e["data_ref_retorno"] = pd.to_datetime(e["data_ref_retorno"]).dt.strftime("%Y-%m-%d")
    e[cols].sort_values("valor_mi", ascending=False).to_csv(OUT / "fundos.csv", index=False)

    # 4) ações via fundos exclusivos
    ac = pd.read_parquet(PROC / f"acoes_{ym}.parquet")
    ac = ac.groupby(["cod_efpc", "sg_efpc", "ativo"], as_index=False)["valor"].sum()
    ac = ac[ac["valor"].abs() >= 1e4]
    ac["valor_mi"] = (ac["valor"] / 1e6).round(3)
    ac["chave"] = ac["cod_efpc"].astype(str) + "|" + ac["ativo"]
    ac.rename(columns={"ativo": "ticker"})[["chave", "sg_efpc", "cod_efpc", "ticker", "valor_mi"]].sort_values(
        "valor_mi", ascending=False).to_csv(OUT / "acoes.csv", index=False)

    for fn in sorted(OUT.glob("*.csv")):
        n = len(fn.read_text(encoding="utf-8").splitlines()) - 1
        print(fn.name, n, "linhas", f"{fn.stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
