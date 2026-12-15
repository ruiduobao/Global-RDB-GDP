# -*- coding: utf-8 -*-
"""Archive-manifest profile tests for the portable ARDECO cleaner (synthetic only).

Covers the reusable parameter adaptation added for the formal source archive:
manifest auto/archive profile (ok / purpose / nuts_version filters), explicit
--manifest / --raw-dir / --profile CLI flags, checksum verification, and the
derived I/S + auxiliary routing invariants. No real archive data or private paths.

Run:  python -I -B -m pytest -p no:cacheprovider -q tests/additional_sources
"""
from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
PIPE = HERE.parents[1] / "pipeline" / "additional_sources"


def _load():
    spec = importlib.util.spec_from_file_location("ardeco_mod_test", PIPE / "ardeco_clean.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_archive(tmp_path):
    """Write a synthetic archive-style manifest + raw CSV directory."""
    meta = tmp_path / "archive" / "metadata"
    raw = tmp_path / "archive" / "downloads"
    meta.mkdir(parents=True)
    raw.mkdir(parents=True)
    # 10 NACE2 partition sectors (derivation closure set); detail views not needed here
    sectors = {"A": 10.0, "B-E": 20.0, "F": 5.0, "G-I": 10.0, "J": 5.0,
               "K": 5.0, "L": 5.0, "M_N": 5.0, "O-Q": 5.0, "R-U": 5.0}

    def write(name, rows):
        pd.DataFrame(rows).to_csv(raw / name, index=False)

    def row(geo, level, value, sector, name="Germany"):
        return {"NAME_HTML": name, "TERRITORY_ID": geo, "LEVEL_ID": level, "DATE": 2020,
                "VERSIONS": 2024, "UNIT": "MIO_EUR", "SECTOR": sector, "VALUE": value,
                "YEAR": 2020}

    man_rows = []

    def add(file, variable, unit, ver, sector, purpose="clean_primary", ok="True"):
        man_rows.append({"request_id": file, "purpose": purpose, "variable": variable,
                         "unit": unit, "nuts_version": str(ver), "sector": sector,
                         "file": file, "sha256": _sha(raw / file), "ok": ok})

    write("gdp_de.csv", [row("DE", 0, 100.0, "TOTAL")])
    add("gdp_de.csv", "SUVGD", "MIO_EUR", 2024, "TOTAL")
    write("gva_tot.csv", [row("DE", 0, 75.0, "TOTAL")])
    add("gva_tot.csv", "SUVGE", "MIO_EUR", 2024, "TOTAL")
    write("eu_tot.csv", [row("EU27_2020", 9, 400.0, "TOTAL", "EU27")])
    add("eu_tot.csv", "SUVGE", "MIO_EUR", 2024, "TOTAL")
    for i, (sec, val) in enumerate(sectors.items()):
        fn = "sec_%d.csv" % i
        write(fn, [row("DE", 0, val, sec)])
        add(fn, "SUVGZ", "MIO_EUR", 2024, sec)
    # noise rows that must be filtered out by archive profile
    write("old_v.csv", [row("DE", 0, 999.0, "TOTAL")])
    add("old_v.csv", "SUVGD", "MIO_EUR", 2021, "TOTAL")
    write("cmp.csv", [row("DE", 0, 888.0, "TOTAL")])
    add("cmp.csv", "SUVGD", "MIO_EUR", 2016, "TOTAL", purpose="comparison_only")
    write("bad.csv", [row("DE", 0, 777.0, "TOTAL")])
    man_rows.append({"request_id": "bad.csv", "purpose": "clean_primary", "variable": "SUVGD",
                     "unit": "MIO_EUR", "nuts_version": "2024", "sector": "TOTAL",
                     "file": "bad.csv", "sha256": _sha(raw / "bad.csv"), "ok": "False"})
    man_path = meta / "fetch_manifest.csv"
    pd.DataFrame(man_rows).to_csv(man_path, index=False)
    return man_path, raw


def test_load_manifest_archive_profile_filters(tmp_path):
    mod = _load()
    man_path, raw = _make_archive(tmp_path)
    full = pd.read_csv(man_path, dtype=str)
    assert len(full) == 16
    sel = mod.load_manifest(man_path, profile="auto", purpose="clean_primary", clean_version=2024)
    # 13 valid clean_primary v2024 ok rows: 3 TOTAL files + 10 partition sector files
    assert set(sel["nuts_version"]) == {"2024"}
    assert set(sel["purpose"]) == {"clean_primary"}
    assert set(sel["ok"]) == {"True"}
    assert "old_v.csv" not in set(sel["file"])
    assert "cmp.csv" not in set(sel["file"])
    assert "bad.csv" not in set(sel["file"])
    assert len(sel) == 13
    # explicit contract profile applies only nuts_version filter
    sel_contract = mod.load_manifest(man_path, profile="contract", clean_version=2024)
    assert len(sel_contract) == 14  # v2024 rows regardless of purpose/ok (13 valid + ok=False bad.csv)
    # archive with old version selection would pick old_v file only if 2021 requested
    sel_2021 = mod.load_manifest(man_path, profile="archive", purpose="clean_primary",
                                 clean_version=2021)
    assert list(sel_2021["file"]) == ["old_v.csv"]


def test_build_all_archive_layout_explicit_raw_dir(tmp_path):
    mod = _load()
    man_path, raw = _make_archive(tmp_path)
    root = tmp_path / "work"
    summary = mod.build_all(root, manifest_path=man_path, raw_dir=raw,
                            profile="archive", purpose="clean_primary", clean_version=2024)
    total = pd.read_parquet(root / "clean" / "ardeco_gdp_gva_total_nuts.parquet")
    sector = pd.read_parquet(root / "clean" / "ardeco_gva_sector_nuts.parquet")
    aux = pd.read_parquet(root / "auxiliary" / "ardeco_gdp_gva_aggregates_extra_regio.parquet")
    assert summary["manifest_rows_selected"] == 13
    assert len(total) == 2 and set(total["source_variable"]) == {"SUVGD", "SUVGE"}
    assert set(total["sector"]) == {"TOTAL"} and (total["geo_id"] == "DE").all()
    der = sector[sector["is_derived"].astype(bool)]
    assert len(der) == 2 and set(der["sector"]) == {"I", "S"}
    assert float(der.loc[der["sector"] == "I", "value"].iloc[0]) == pytest.approx(25.0)
    assert float(der.loc[der["sector"] == "S", "value"].iloc[0]) == pytest.approx(40.0)
    base = sector[~sector["is_derived"].astype(bool)]
    assert len(base) == 10 and "TOTAL" not in set(base["sector"])
    assert set(aux["geo_id"]) == {"EU27_2020"} and (aux["level"] == -1).all()
    # filtered noise rows (2021 / comparison_only / ok=False) never leak into output
    assert set(total["value"]) == {100.0, 75.0} or total["value"].max() < 200.0
    assert 999.0 not in set(total["value"]) and 888.0 not in set(total["value"])
    assert 777.0 not in set(total["value"])


def test_archive_checksum_mismatch_raises(tmp_path):
    mod = _load()
    man_path, raw = _make_archive(tmp_path)
    df = pd.read_csv(man_path, dtype=str)
    df.loc[df["file"] == "gdp_de.csv", "sha256"] = "0" * 64
    df.to_csv(man_path, index=False)
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        mod.build_all(tmp_path / "work", manifest_path=man_path, raw_dir=raw,
                      profile="archive", purpose="clean_primary", clean_version=2024)
    # --skip-sha256 / verify_sha256=False allows the same archive to run
    summary = mod.build_all(tmp_path / "work2", manifest_path=man_path, raw_dir=raw,
                            profile="archive", purpose="clean_primary", clean_version=2024,
                            verify_sha256=False)
    assert summary["manifest_rows_selected"] == 13


def test_cli_archive_flags(tmp_path):
    mod = _load()
    man_path, raw = _make_archive(tmp_path)
    root = tmp_path / "work_cli"
    rc = mod.main(["--root", str(root), "--manifest", str(man_path), "--raw-dir", str(raw),
                   "--profile", "archive", "--purpose", "clean_primary", "--clean-version", "2024"])
    assert rc == 0
    out = pd.read_parquet(root / "clean" / "ardeco_gdp_gva_total_nuts.parquet")
    assert len(out) == 2
    assert (root / "manifests" / "ardeco_build_summary.json").exists()

def test_archive_negative_missing_file(tmp_path):
    """Manifest row whose raw file is absent must fail (not silently drop a source)."""
    mod = _load()
    man_path, raw = _make_archive(tmp_path / "missing_case")
    (raw / "gdp_de.csv").unlink()
    with pytest.raises(FileNotFoundError):
        mod.build_all(tmp_path / "missing_work", manifest_path=man_path, raw_dir=raw,
                      profile="archive", purpose="clean_primary", clean_version=2024)


def test_archive_negative_wrong_unit_and_variable(tmp_path):
    """Unsupported unit or variable in manifest must be rejected explicitly."""
    mod = _load()
    man_path, raw = _make_archive(tmp_path / "unit_case")
    df = pd.read_csv(man_path, dtype=str)
    df.loc[df["file"] == "gdp_de.csv", "unit"] = "BAD_UNIT"
    df.to_csv(man_path, index=False)
    with pytest.raises(ValueError, match="unsupported ARDECO unit"):
        mod.build_all(tmp_path / "unit_work", manifest_path=man_path, raw_dir=raw,
                      profile="archive", purpose="clean_primary", clean_version=2024)

    man_path2, raw2 = _make_archive(tmp_path / "var_case")
    df2 = pd.read_csv(man_path2, dtype=str)
    df2.loc[df2["file"] == "gdp_de.csv", "variable"] = "UNKNOWN_VAR"
    df2.to_csv(man_path2, index=False)
    with pytest.raises(ValueError, match="unsupported ARDECO variable"):
        mod.build_all(tmp_path / "var_work", manifest_path=man_path2, raw_dir=raw2,
                      profile="archive", purpose="clean_primary", clean_version=2024)


def test_archive_negative_bad_types_and_manifest_schema(tmp_path):
    """Wrong-type values are dropped/coerced, never fabricated; malformed manifest rejected."""
    mod = _load()
    # manifest missing required column -> explicit error
    man_path, raw = _make_archive(tmp_path / "schema_case")
    df = pd.read_csv(man_path, dtype=str).drop(columns=["sector"])
    bad_man = tmp_path / "schema_case" / "bad_manifest.csv"
    df.to_csv(bad_man, index=False)
    with pytest.raises(ValueError, match="manifest missing column sector"):
        mod.load_manifest(bad_man, profile="archive")

    # raw CSV with wrong types: non-numeric VALUE / LEVEL_ID / YEAR must be dropped,
    # and non-numeric rows never enter the clean frame (no coercion into a number)
    raw_csv = tmp_path / "schema_case" / "bad_types.csv"
    pd.DataFrame([
        {"NAME_HTML": "Germany", "TERRITORY_ID": "DE", "LEVEL_ID": "not_int", "DATE": 2020,
         "VERSIONS": 2024, "UNIT": "MIO_EUR", "SECTOR": "TOTAL", "VALUE": 10.0, "YEAR": 2020},
        {"NAME_HTML": "Germany", "TERRITORY_ID": "DE", "LEVEL_ID": 0, "DATE": 2020,
         "VERSIONS": 2024, "UNIT": "MIO_EUR", "SECTOR": "TOTAL", "VALUE": "not_a_number",
         "YEAR": 2020},
        {"NAME_HTML": "Germany", "TERRITORY_ID": "DE", "LEVEL_ID": 0, "DATE": 2020,
         "VERSIONS": 2024, "UNIT": "MIO_EUR", "SECTOR": "TOTAL", "VALUE": 20.0, "YEAR": "20x0"},
        {"NAME_HTML": "Germany", "TERRITORY_ID": "DE", "LEVEL_ID": 0, "DATE": 2020,
         "VERSIONS": 2024, "UNIT": "MIO_EUR", "SECTOR": "TOTAL", "VALUE": 30.0, "YEAR": 2020},
    ]).to_csv(raw_csv, index=False)
    out = mod.parse_raw_csv(raw_csv, "SUVGD", "MIO_EUR", 2024, "TOTAL")
    assert len(out) == 1 and float(out["value"].iloc[0]) == 30.0
    assert int(out["year"].iloc[0]) == 2020 and int(out["native_level_code"].iloc[0]) == 0
