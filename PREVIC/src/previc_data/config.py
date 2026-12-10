"""Configuração validada da coleta PREVIC (PREVIC/configs/base.yaml). Chaves desconhecidas são erro."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PathsConfig(_Strict):
    raw_dir: str
    processed_dir: str


class HttpConfig(_Strict):
    user_agent: str
    timeout_s: float = Field(gt=0)
    retries: int = Field(ge=1)
    backoff_s: float = Field(ge=0)


class PrevicConfig(_Strict):
    api_root: str
    site_root: str
    di_folder: str
    balancetes_planos_folder: str
    balancete_years: list[str] = Field(default_factory=list)


class CvmConfig(_Strict):
    cda_url: str
    cda_hist_url: str


class LookthroughConfig(_Strict):
    max_depth: int = Field(ge=1)
    min_weight: float = Field(ge=0)


class FundosConfig(_Strict):
    registro_url: str
    cad_fi_url: str
    extrato_url: str
    extrato_years: int = Field(ge=1)
    inf_diario_url: str
    inf_diario_hist_url: str
    return_windows: list[int]
    returns_end: str = "auto"
    refresh_months: int = Field(ge=0)


class Config(_Strict):
    name: str
    paths: PathsConfig
    http: HttpConfig
    previc: PrevicConfig
    cvm: CvmConfig
    lookthrough: LookthroughConfig
    fundos: FundosConfig

    @property
    def raw_dir(self) -> Path:
        return Path(self.paths.raw_dir)

    @property
    def processed_dir(self) -> Path:
        return Path(self.paths.processed_dir)


def load_config(path: str | Path) -> Config:
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    return Config.model_validate(raw)
