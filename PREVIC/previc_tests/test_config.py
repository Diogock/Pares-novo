from __future__ import annotations

import pytest
import yaml
from previc_data.config import Config, load_config


def test_base_config_loads() -> None:
    cfg = load_config("PREVIC/configs/base.yaml")
    assert cfg.fundos.return_windows == [12, 24, 36]
    assert "++api++" in cfg.previc.api_root


def test_unknown_key_is_error() -> None:
    with open("PREVIC/configs/base.yaml", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    raw["http"]["bogus"] = 1
    with pytest.raises(ValueError):
        Config.model_validate(raw)
