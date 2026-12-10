from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pandas as pd
import pytest
from previc_data.archives import extract, kind
from previc_data.catalog import list_files, to_api
from previc_data.fundos import data_alerts, month_end_quotas, trailing_returns

SITE = "https://www.gov.br/previc/pt-br/dados-abertos/di"


def test_catalog_walks_folders_and_filters_years() -> None:
    tree = {
        to_api(SITE): {"items": [
            {"@id": SITE + "/2025", "title": "2025", "@type": "Document"},
            {"@id": SITE + "/2019", "title": "2019", "@type": "Document"},
            {"@id": SITE + "/x.zip", "title": "X", "@type": "File"},
        ]},
        to_api(SITE + "/2025"): {"items": [{"@id": SITE + "/2025/t4", "title": "4º Tri", "@type": "File"}]},
        to_api(SITE + "/2019"): {"items": [{"@id": SITE + "/2019/t4", "title": "4º Tri", "@type": "File"}]},
    }
    res = list_files(SITE, tree.__getitem__, subfolders=["2025"])
    assert [r.slug for r in res] == ["t4", "x.zip"]  # ordem do catálogo; 2019 filtrado
    assert res[0].folder == "2025"
    assert res[0].download_url.endswith("/2025/t4/@@display-file/file")
    assert "/++api++/" in to_api(SITE)


def test_extract_zip_detected_by_magic(tmp_path: Path) -> None:
    pkg = tmp_path / "pacote"  # sem extensão, como no site
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("2S25/202512.csv", "202512;14;1;COTAS;1;\n")
    pkg.write_bytes(buf.getvalue())
    assert kind(pkg) == "zip"
    files = extract(pkg, tmp_path / "out")
    assert [f.name for f in files] == ["202512.csv"]


def test_month_end_quotas_and_trailing_returns(tmp_path: Path) -> None:
    rows = ["TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;ID_SUBCLASSE;DT_COMPTC;VL_TOTAL;VL_QUOTA;VL_PATRIM_LIQ;CAPTC_DIA;RESG_DIA;NR_COTST"]
    rows += ["FIF;11.111.111/1111-11;;2025-11-27;1;1.00;10;0;0;1", "FIF;11.111.111/1111-11;;2025-11-28;1;1.10;10;0;0;1",
             "FIF;11.111.111/1111-11;SUB1;2025-11-28;1;9.99;99;0;0;1"]
    z = tmp_path / "inf.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("inf.csv", "\n".join(rows))
    q = month_end_quotas(z)
    assert q["cota"].tolist() == [pytest.approx(1.10)]  # último dia, classe sem subclasse
    q2 = pd.DataFrame({"fundo": ["1" * 14] * 3, "mes": pd.to_datetime(["2023-11-30", "2024-11-30", "2025-11-30"]), "cota": [1.0, 1.1, 1.21]})
    r = trailing_returns(q2, pd.Timestamp("2025-11-15"), [12, 24, 36]).iloc[0]
    assert r["ret_12m"] == pytest.approx(0.1)
    assert r["ret_24m"] == pytest.approx(0.21)
    assert pd.isna(r["ret_36m"])  # sem cota em nov/2022


def test_data_alerts() -> None:
    t = pd.DataFrame({"taxa_adm": [0.5, 102.0], "ret_12m": [0.1, 3.0]})
    a = data_alerts(t)
    assert pd.isna(a.iloc[0])
    assert "taxa adm" in a.iloc[1] and "ret_12m" in a.iloc[1]
