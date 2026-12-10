"""Baixa os dados abertos da PREVIC (e a CDA da CVM) e monta as tabelas em PREVIC/data/processed.

Uso:
    python PREVIC/scripts/build_previc.py                       # DI + cadastro, look-through do último mês
    python PREVIC/scripts/build_previc.py --months 202506 202512
    python PREVIC/scripts/build_previc.py --no-lookthrough      # só PREVIC, sem CVM
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "PREVIC" / "src"))

from previc_data import pipeline  # noqa: E402
from previc_data.config import load_config  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="PREVIC/configs/base.yaml")
    ap.add_argument("--months", nargs="*", help="meses AAAAMM do look-through (default: o último do DI)")
    ap.add_argument("--no-lookthrough", action="store_true")
    ap.add_argument("--no-fundos", action="store_true", help="não monta a ficha dos fundos (taxa, classe ANBIMA, retornos)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    cfg = load_config(args.config)
    base = pipeline.build_base(cfg, pipeline.fetch_di(cfg), pipeline.fetch_balancetes(cfg))
    d, nomes = base["di"], base["entidades"]
    lts = {}
    if not args.no_lookthrough:
        months = args.months or [d["data_base"].max().strftime("%Y%m")]
        for ym in months:
            lts[ym] = pipeline.build_lookthrough(cfg, d, nomes, ym)
    if lts and not args.no_fundos:
        import pandas as pd

        funds: set[str] = set()
        for ym in lts:
            funds |= set(pd.read_parquet(cfg.processed_dir / f"fundos_expo_{ym}.parquet")["fundo"])
        pipeline.build_fundos(cfg, funds)
    md = pipeline.summary_md(d, nomes, lts)
    (cfg.processed_dir / "resumo.md").write_text(md, encoding="utf-8")
    logging.info("pronto: %s", cfg.processed_dir)


if __name__ == "__main__":
    main()
