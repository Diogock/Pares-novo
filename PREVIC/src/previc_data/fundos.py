"""Ficha dos fundos (de-para pelo CNPJ): tipo, classe CVM, classe ANBIMA, gestor, taxas e retornos.

Tudo vem dos dados abertos da CVM, sem precisar da API da ANBIMA (paga):

| Campo | Fonte |
|---|---|
| nome, tipo, classe CVM, **classe ANBIMA**, exclusivo, PL | ``registro_fundo_classe.zip`` (Res. CVM 175); ``cad_fi.csv`` como fallback |
| gestor, administrador | ``registro_fundo.csv`` (via ``ID_Registro_Fundo``); ``cad_fi.csv`` |
| taxa de administração e de performance | ``extrato_fi_AAAA.csv`` (mais recente); ``cad_fi.csv`` como fallback |
| retornos 12/24/36 meses | cota de fim de mês no ``inf_diario_fi_AAAAMM.zip`` |

Taxas em % a.a. como a CVM publica (``1.0`` = 1% a.a.). Retornos em fração (``0.12`` = 12%).
"""

from __future__ import annotations

import io
import logging
import zipfile
from collections.abc import Iterable
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)

FUND_COLUMNS = [
    "fundo", "nome", "tipo", "classe_cvm", "classe_anbima", "exclusivo", "publico_alvo", "situacao",
    "gestor", "administrador", "pl_cadastro", "taxa_adm", "taxa_perf", "benchmark_perf", "dt_taxa",
]


def _cnpj(s: pd.Series) -> pd.Series:
    return s.astype("string").str.replace(r"\D", "", regex=True).str.zfill(14)


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype("string").str.replace(",", ".", regex=False), errors="coerce")


def _csv(raw: bytes) -> pd.DataFrame:
    return pd.read_csv(io.BytesIO(raw), sep=";", encoding="latin1", dtype=str, keep_default_na=False, na_values=[""])


def load_registro(zip_path: Path) -> pd.DataFrame:
    """Classes (CVM 175) com gestor e administrador do fundo."""
    with zipfile.ZipFile(zip_path) as zf:
        names = {Path(n).name: n for n in zf.namelist()}
        rc = _csv(zf.read(names["registro_classe.csv"]))
        rf = _csv(zf.read(names["registro_fundo.csv"]))
    rf = rf[["ID_Registro_Fundo", "Gestor", "Administrador", "Tipo_Fundo"]].drop_duplicates("ID_Registro_Fundo")
    m = rc.merge(rf, on="ID_Registro_Fundo", how="left")
    out = pd.DataFrame(
        {
            "fundo": _cnpj(m["CNPJ_Classe"]),
            "nome": m["Denominacao_Social"],
            "tipo": m["Tipo_Classe"].fillna(m["Tipo_Fundo"]),
            "classe_cvm": m["Classificacao"],
            "classe_anbima": m["Classificacao_Anbima"],
            "exclusivo": m["Exclusivo"],
            "publico_alvo": m["Publico_Alvo"],
            "situacao": m["Situacao"],
            "gestor": m["Gestor"],
            "administrador": m["Administrador"],
            "pl_cadastro": _num(m["Patrimonio_Liquido"]),
            "_ativo": ~m["Situacao"].fillna("").str.contains("Cancel", case=False),
            "_dt": m["Data_Inicio_Situacao"],
        }
    )
    # mesmo CNPJ registrado mais de uma vez: fica o ativo mais recente
    out = out.sort_values(["fundo", "_ativo", "_dt"], ascending=[True, False, False])
    return out.drop_duplicates("fundo").drop(columns=["_ativo", "_dt"]).reset_index(drop=True)


def load_cad_fi(path: Path) -> pd.DataFrame:
    """Cadastro antigo (pré-175): traz taxa e, às vezes, classe ANBIMA."""
    c = _csv(path.read_bytes())
    out = pd.DataFrame(
        {
            "fundo": _cnpj(c["CNPJ_FUNDO"]),
            "nome": c["DENOM_SOCIAL"],
            "tipo": c["TP_FUNDO"],
            "classe_cvm": c["CLASSE"],
            "classe_anbima": c["CLASSE_ANBIMA"],
            "exclusivo": c["FUNDO_EXCLUSIVO"],
            "publico_alvo": c["PUBLICO_ALVO"],
            "situacao": c["SIT"],
            "gestor": c["GESTOR"],
            "administrador": c["ADMIN"],
            "pl_cadastro": _num(c["VL_PATRIM_LIQ"]),
            "taxa_adm": _num(c["TAXA_ADM"]),
            "taxa_perf": _num(c["TAXA_PERFM"]),
            "_dt": c["DT_INI_SIT"],
        }
    )
    out = out.sort_values(["fundo", "_dt"], ascending=[True, False])
    return out.drop_duplicates("fundo").drop(columns="_dt").reset_index(drop=True)


def load_extratos(files: Iterable[Path]) -> pd.DataFrame:
    """Taxas do extrato de informações; fica o registro mais recente de cada CNPJ."""
    parts = []
    for p in files:
        e = _csv(p.read_bytes())
        parts.append(
            pd.DataFrame(
                {
                    "fundo": _cnpj(e["CNPJ_FUNDO_CLASSE"] if "CNPJ_FUNDO_CLASSE" in e else e["CNPJ_FUNDO"]),
                    "taxa_adm": _num(e["TAXA_ADM"]),
                    "taxa_perf": _num(e["TAXA_PERFM"]),
                    "benchmark_perf": e.get("PARAM_TAXA_PERFM"),
                    "dt_taxa": pd.to_datetime(e["DT_COMPTC"], errors="coerce"),
                }
            )
        )
    if not parts:
        return pd.DataFrame(columns=["fundo", "taxa_adm", "taxa_perf", "benchmark_perf", "dt_taxa"])
    x = pd.concat(parts, ignore_index=True).sort_values("dt_taxa")
    return x.drop_duplicates("fundo", keep="last").reset_index(drop=True)


def month_end_quotas(zip_path: Path, funds: set[str] | None = None) -> pd.DataFrame:
    """Última cota de cada fundo no mês do arquivo. Com subclasses, fica a classe (sem
    subclasse) ou, na falta dela, a subclasse de maior PL."""
    with zipfile.ZipFile(zip_path) as zf:
        parts = [_csv(zf.read(n)) for n in zf.namelist() if n.endswith(".csv")]
    d = pd.concat(parts, ignore_index=True)
    col = "CNPJ_FUNDO_CLASSE" if "CNPJ_FUNDO_CLASSE" in d else "CNPJ_FUNDO"
    d["fundo"] = _cnpj(d[col])
    if funds is not None:
        d = d[d["fundo"].isin(funds)]
    sub = d["ID_SUBCLASSE"] if "ID_SUBCLASSE" in d else pd.Series(pd.NA, index=d.index)
    d = d.assign(
        data=pd.to_datetime(d["DT_COMPTC"]),
        cota=_num(d["VL_QUOTA"]),
        pl=_num(d["VL_PATRIM_LIQ"]),
        _sub=sub.notna(),
    )
    d = d[d["cota"] > 0]
    d["mes"] = d["data"] + pd.offsets.MonthEnd(0)
    d = d.sort_values(["fundo", "mes", "_sub", "data", "pl"], ascending=[True, True, True, False, False])
    return d.drop_duplicates(["fundo", "mes"])[["fundo", "mes", "data", "cota"]].reset_index(drop=True)


def trailing_returns(quotas: pd.DataFrame, end: pd.Timestamp, windows: Iterable[int]) -> pd.DataFrame:
    """Retorno de ``w`` meses até o fim de ``end``: cota(end) / cota(end − w meses) − 1.

    Exige cota nos dois meses exatos; senão o retorno fica vazio (fundo mais novo que a janela).
    """
    end = pd.Timestamp(end) + pd.offsets.MonthEnd(0)
    q = quotas.set_index(["fundo", "mes"])["cota"]
    last = q.xs(end, level="mes") if end in q.index.get_level_values("mes") else pd.Series(dtype=float)
    out = pd.DataFrame({"cota_fim": last})
    out.index.name = "fundo"
    for w in windows:
        start = end - pd.offsets.MonthEnd(w)
        base = q.xs(start, level="mes") if start in q.index.get_level_values("mes") else pd.Series(dtype=float)
        out[f"ret_{w}m"] = out["cota_fim"] / base.reindex(out.index) - 1
    out["data_ref_retorno"] = end
    return out.reset_index()


def fund_table(
    funds: Iterable[str],
    registro: pd.DataFrame,
    cad_fi: pd.DataFrame | None,
    extratos: pd.DataFrame,
    returns: pd.DataFrame,
) -> pd.DataFrame:
    """Ficha única por CNPJ. Prioridade: registro 175 > cad_fi; taxa: extrato > cad_fi."""
    base = pd.DataFrame({"fundo": sorted(set(funds))})
    r = registro.set_index("fundo")
    c = cad_fi.set_index("fundo") if cad_fi is not None else pd.DataFrame()
    out = base.set_index("fundo")
    for col in ["nome", "tipo", "classe_cvm", "classe_anbima", "exclusivo", "publico_alvo", "situacao", "gestor", "administrador", "pl_cadastro"]:
        s = r[col].reindex(out.index) if col in r else pd.Series(pd.NA, index=out.index)
        if col in c:
            s = s.fillna(c[col].reindex(out.index))
        out[col] = s
    x = extratos.set_index("fundo")
    for col in ["taxa_adm", "taxa_perf"]:
        s = x[col].reindex(out.index)
        if col in c:
            s = s.fillna(c[col].reindex(out.index))
        out[col] = s
    out["benchmark_perf"] = x["benchmark_perf"].reindex(out.index)
    out["dt_taxa"] = x["dt_taxa"].reindex(out.index)
    out["no_cadastro"] = out.index.isin(r.index) | (out.index.isin(c.index) if len(c) else False)
    out = out.join(returns.set_index("fundo"), how="left")
    out["alerta"] = data_alerts(out)
    return out.reset_index()


def data_alerts(t: pd.DataFrame, max_fee: float = 10.0, max_ret: float = 1.0) -> pd.Series:
    """Marca valores provavelmente errados na fonte (não altera o dado): taxa de adm acima de
    ``max_fee`` % a.a. e retorno anual médio acima de ``max_ret`` (100%) em módulo."""
    flags = pd.Series("", index=t.index, dtype="string")

    def add(mask: pd.Series, msg: str) -> None:
        mask = mask.fillna(False).astype(bool)
        flags[mask] = (flags[mask] + "; " + msg).str.lstrip("; ")

    add(t["taxa_adm"] > max_fee, f"taxa adm > {max_fee:g}% a.a.")
    for col in [c for c in t.columns if str(c).startswith("ret_") and str(c).endswith("m")]:
        years = int(str(col)[4:-1]) / 12
        annual = (1 + t[col]) ** (1 / years) - 1
        add(annual.abs() > max_ret, f"{col} suspeito")
    return flags.mask(flags == "")
