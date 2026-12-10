"""Orquestração: baixa (com cache em ``raw_dir``) e monta as tabelas em ``processed_dir``.

Tabelas (parquet):

| Arquivo | Chave | Conteúdo |
|---|---|---|
| ``di.parquet`` | data_base, cod_efpc, cnpb, tipo_ativo | DI completo, valores em R$ |
| ``planos.parquet`` | data_comp, sg_efpc, cnpb | balancete: modalidade, situação, ativo total |
| ``entidades.parquet`` | cod_efpc | sigla da EFPC (voto por valor) |
| ``alocacao.parquet`` | data_base, cod_efpc | R$ e % por tipo de ativo |
| ``lookthrough_YYYYMM.parquet`` | cod_efpc, cnpb, ativo | fundos exclusivos abertos até o ativo final |
| ``acoes_YYYYMM.parquet`` | cod_efpc, ativo | ações à vista via fundos exclusivos |
| ``fundos_expo_YYYYMM.parquet`` | cod_efpc, cnpb, fundo, nivel | R$ do plano em cada fundo da cadeia |
| ``fundos.parquet`` | fundo | ficha: tipo, classe CVM e ANBIMA, gestor, taxas, retornos 12/24/36m |
"""

from __future__ import annotations

import logging
from functools import partial
from pathlib import Path

import pandas as pd

from . import archives, cadastro, catalog, cvm, di, fundos, lookthrough
from .config import Config
from .http import download, fetch_json

log = logging.getLogger(__name__)


def _extracted(cfg: Config, sub: str, res: catalog.Resource) -> list[Path]:
    pkg = download(res.download_url, cfg.raw_dir / sub / "pacotes" / res.slug, cfg.http)
    dest = cfg.raw_dir / sub / "csv" / res.slug
    files = sorted(p for p in dest.rglob("*") if p.is_file()) if dest.exists() else []
    return files or archives.extract(pkg, dest)


def fetch_di(cfg: Config) -> list[Path]:
    url = f"{cfg.previc.site_root}/{cfg.previc.di_folder}"
    res = catalog.list_files(url, partial(fetch_json, cfg=cfg.http))
    log.info("DI: %d pacotes no catálogo", len(res))
    files: list[Path] = []
    for r in res:  # o catálogo vem do mais recente para o mais antigo
        files += _extracted(cfg, "di", r)
    return files


def fetch_balancetes(cfg: Config) -> list[Path]:
    url = f"{cfg.previc.site_root}/{cfg.previc.balancetes_planos_folder}"
    years = cfg.previc.balancete_years or None
    res = catalog.list_files(url, partial(fetch_json, cfg=cfg.http), subfolders=years)
    log.info("balancetes de planos: %d pacotes", len(res))
    files: list[Path] = []
    for r in res:
        files += _extracted(cfg, "balancetes_planos", r)
    return files


def cda_zip(cfg: Config, yyyymm: str) -> Path:
    """Zip da CDA que contém o mês: o mensal; se não existir (até 2022), o anual em HIST/."""
    monthly = cfg.cvm.cda_url.format(yyyymm=yyyymm)
    dest = cfg.raw_dir / "cvm_cda" / f"cda_fi_{yyyymm}.zip"
    try:
        return download(monthly, dest, cfg.http)
    except Exception as exc:  # 404 nos anos que só existem no HIST
        log.info("CDA mensal %s indisponível (%s); tentando o anual", yyyymm, exc)
    yyyy = yyyymm[:4]
    return download(cfg.cvm.cda_hist_url.format(yyyy=yyyy), cfg.raw_dir / "cvm_cda" / f"cda_fi_{yyyy}.zip", cfg.http)


def build_base(cfg: Config, di_files: list[Path], bal_files: list[Path]) -> dict[str, pd.DataFrame]:
    out = cfg.processed_dir
    out.mkdir(parents=True, exist_ok=True)
    d = di.load_di(di_files)
    planos = cadastro.load_balancetes_planos(bal_files)
    nomes = cadastro.entity_names(d, planos)
    aloc = di.allocation(d).merge(nomes[["cod_efpc", "sg_efpc"]], on="cod_efpc", how="left")
    d.to_parquet(out / "di.parquet", index=False)
    planos.to_parquet(out / "planos.parquet", index=False)
    nomes.to_parquet(out / "entidades.parquet", index=False)
    aloc.to_parquet(out / "alocacao.parquet", index=False)
    log.info("DI: %d linhas, %s a %s, %d EFPC", len(d), d["data_base"].min().date(), d["data_base"].max().date(), d["cod_efpc"].nunique())
    return {"di": d, "planos": planos, "entidades": nomes, "alocacao": aloc}


def build_lookthrough(cfg: Config, d: pd.DataFrame, nomes: pd.DataFrame, yyyymm: str) -> pd.DataFrame:
    month = pd.Timestamp(f"{yyyymm[:4]}-{yyyymm[4:]}-01") + pd.offsets.MonthEnd(0)
    dm = d[(d["data_base"] == month) & (d["tipo_ativo"] == "COTAS") & d["cnpj_fundo"].notna()]
    if dm.empty:
        raise ValueError(f"DI sem cotas de fundos exclusivos em {yyyymm}")
    holdings = dm.rename(columns={"cnpj_fundo": "fundo"})[["cod_efpc", "cnpb", "fundo", "valor"]]
    month_cda = cvm.CdaMonth(cda_zip(cfg, yyyymm), yyyymm)
    pl = month_cda.pl().set_index("fundo")["pl"]
    edges, fund_leaves = month_cda.edges_and_fund_leaves()
    funds = cvm.reachable_funds(holdings["fundo"].unique(), edges, cfg.lookthrough.max_depth)
    leaves = pd.concat([month_cda.leaves(funds), fund_leaves[fund_leaves["fundo"].isin(funds)]], ignore_index=True)
    edges = edges[edges["fundo"].isin(funds)]
    lt = lookthrough.look_through(holdings, pl, edges, leaves, cfg.lookthrough.max_depth, cfg.lookthrough.min_weight)
    expo = lookthrough.fund_exposures(holdings, pl, edges, cfg.lookthrough.max_depth, cfg.lookthrough.min_weight)
    expo = expo.merge(nomes[["cod_efpc", "sg_efpc"]], on="cod_efpc", how="left")
    expo.insert(0, "data_base", month)
    expo.to_parquet(cfg.processed_dir / f"fundos_expo_{yyyymm}.parquet", index=False)
    lt = lt.merge(nomes[["cod_efpc", "sg_efpc"]], on="cod_efpc", how="left")
    lt.insert(0, "data_base", month)
    out = cfg.processed_dir
    lt.to_parquet(out / f"lookthrough_{yyyymm}.parquet", index=False)
    acoes = lookthrough.by_entity_and_asset(lookthrough.equities(lt), nomes)
    acoes.to_parquet(out / f"acoes_{yyyymm}.parquet", index=False)
    cover = 1 - lt.loc[lt["bloco"].isin(["RESIDUO", "FUNDO_SEM_CDA", "PROFUNDIDADE_MAXIMA"]), "valor"].abs().sum() / holdings["valor"].abs().sum()
    log.info("look-through %s: %d linhas, %.1f%% do valor em fundos exclusivos identificado", yyyymm, len(lt), 100 * cover)
    return lt


def _returns_end(cfg: Config) -> pd.Timestamp:
    if cfg.fundos.returns_end != "auto":
        v = cfg.fundos.returns_end
        return pd.Timestamp(f"{v[:4]}-{v[4:]}-01") + pd.offsets.MonthEnd(0)
    return pd.Timestamp.today().normalize() - pd.offsets.MonthEnd(1)


def inf_diario_zip(cfg: Config, mes: pd.Timestamp, end: pd.Timestamp) -> Path:
    yyyymm = mes.strftime("%Y%m")
    dest = cfg.raw_dir / "cvm_inf_diario" / f"inf_diario_fi_{yyyymm}.zip"
    recent = (end.year - mes.year) * 12 + end.month - mes.month < cfg.fundos.refresh_months
    try:
        return download(cfg.fundos.inf_diario_url.format(yyyymm=yyyymm), dest, cfg.http, overwrite=recent and not _fresh(dest))
    except Exception as exc:
        log.info("informe diário %s indisponível (%s); tentando o anual", yyyymm, exc)
    yyyy = yyyymm[:4]
    return download(cfg.fundos.inf_diario_hist_url.format(yyyy=yyyy), cfg.raw_dir / "cvm_inf_diario" / f"inf_diario_fi_{yyyy}.zip", cfg.http)


def _fresh(path: Path, hours: float = 12.0) -> bool:
    import time

    return path.exists() and time.time() - path.stat().st_mtime < hours * 3600


def build_fundos(cfg: Config, funds: set[str]) -> pd.DataFrame:
    """Ficha + retornos dos fundos pedidos (de-para pelo CNPJ). Grava ``fundos.parquet``."""
    f = cfg.fundos
    raw = cfg.raw_dir / "cvm_cad"
    reg = fundos.load_registro(download(f.registro_url, raw / "registro_fundo_classe.zip", cfg.http, overwrite=not _fresh(raw / "registro_fundo_classe.zip")))
    cad = fundos.load_cad_fi(download(f.cad_fi_url, raw / "cad_fi.csv", cfg.http, overwrite=not _fresh(raw / "cad_fi.csv")))
    end = _returns_end(cfg)
    ext_files = []
    for yyyy in range(end.year - f.extrato_years + 1, end.year + 2):
        dest = raw / f"extrato_fi_{yyyy}.csv"
        try:
            ext_files.append(download(f.extrato_url.format(yyyy=yyyy), dest, cfg.http, overwrite=yyyy >= end.year and not _fresh(dest)))
        except Exception as exc:
            log.info("extrato %d indisponível: %s", yyyy, exc)
    ext = fundos.load_extratos(ext_files)
    months = pd.date_range(end - pd.offsets.MonthEnd(max(f.return_windows)), end, freq="ME")
    quotas = []
    for mes in months:
        z = inf_diario_zip(cfg, mes, end)
        q = fundos.month_end_quotas(z, funds)
        quotas.append(q[q["mes"] == mes])
    rets = fundos.trailing_returns(pd.concat(quotas, ignore_index=True), end, f.return_windows)
    table = fundos.fund_table(funds, reg, cad, ext, rets)
    table.to_parquet(cfg.processed_dir / "fundos.parquet", index=False)
    log.info(
        "fundos: %d CNPJ; cadastro %.0f%%, classe ANBIMA %.0f%%, taxa adm %.0f%%, retorno 12m %.0f%% (até %s)",
        len(table), 100 * table["no_cadastro"].mean(), 100 * table["classe_anbima"].notna().mean(),
        100 * table["taxa_adm"].notna().mean(), 100 * table["ret_12m"].notna().mean(), end.date(),
    )
    return table


def summary_md(d: pd.DataFrame, nomes: pd.DataFrame, lts: dict[str, pd.DataFrame], top: int = 25) -> str:
    """Resumo legível: maiores EFPC, alocação e maiores posições em ações via fundos."""
    last = d["data_base"].max()
    dl = d[d["data_base"] == last]
    aloc = di.allocation(dl).merge(nomes[["cod_efpc", "sg_efpc"]], on="cod_efpc").sort_values("total", ascending=False)
    lines = [f"# PREVIC: resumo do DI em {last.date()}", "",
             f"{dl['cod_efpc'].nunique()} EFPC, {dl[['cod_efpc', 'cnpb']].drop_duplicates().shape[0]} planos, "
             f"R$ {dl['valor'].sum() / 1e9:,.1f} bi.", "", "## Maiores EFPC (R$ bi e % por tipo)", ""]
    cols = [c for c in ["COTAS_EXCLUSIVO", "COTAS_ABERTO", "TIT_PUB", "ACOES", "TIT_PRIV", "IMOVEIS", "OPERACAO_PARTICIPANTE"] if c in aloc]
    lines.append("| EFPC | Total | " + " | ".join(cols) + " |")
    lines.append("|---|---:|" + "---:|" * len(cols))
    for _, r in aloc.head(top).iterrows():
        pcts = " | ".join(f"{100 * r['pct_' + c]:.0f}%" for c in cols)
        lines.append(f"| {r['sg_efpc']} | {r['total'] / 1e9:,.1f} | {pcts} |")
    for ym, lt in sorted(lts.items()):
        eq = lookthrough.equities(lt).groupby("ativo")["valor"].sum().sort_values(ascending=False)
        lines += ["", f"## Ações via fundos exclusivos, {ym} (todas as EFPC, R$ mi)", "",
                  "| Ativo | R$ mi |", "|---|---:|"]
        lines += [f"| {a} | {v / 1e6:,.0f} |" for a, v in eq.head(top).items()]
    return "\n".join(lines) + "\n"
