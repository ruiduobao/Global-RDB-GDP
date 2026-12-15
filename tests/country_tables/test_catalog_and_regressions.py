#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Catalog-extraction and strengthened regression tests (synthetic, data-free)."""
from __future__ import annotations

import csv
import importlib.util
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[2]
CT_DIR = REPO / "pipeline" / "country_tables"
sys.path.insert(0, str(CT_DIR))

_spec = importlib.util.spec_from_file_location(
    "ct_base_tests", Path(__file__).with_name("test_country_tables.py"))
_base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_base)

run_cli = _base.run_cli
clean_row = _base.clean_row
make_inputs = _base.make_inputs
BUILD = _base.BUILD
VERIFY = _base.VERIFY
AUDIT = _base.AUDIT
COMPARE = _base.COMPARE
CATALOG = CT_DIR / "make_country_catalog.py"


def write_catalog_rows(path: Path, rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["entity_key", "iso3", "wb_code", "un_code", "name_en"])
        w.writerows(rows)


def write_clean_rows(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_parquet(path, index=False)


def test_catalog_from_wdi_clean_and_wide_neither_private_catalog_nor_amounts():
    with tempfile.TemporaryDirectory(prefix="ct_cat_wide_") as tmp:
        base = Path(tmp)
        paths = make_inputs(base, with_unsd=False, use_root_layout=True)
        wide_rows = []
        for key, iso, name in [
            ("AAA", "AAA", "Synthetic A"), ("BBB", "BBB", "Synthetic B"),
            ("CCC", "CCC", "Synthetic C"), ("DDD", "DDD", "Synthetic D"),
        ]:
            for year in (1992, 1993):
                wide_rows.append({
                    "entity_key": key, "iso3": iso, "name_en": name, "year": year,
                    "gdp_value": 987654321.25, "secret_amount": "DO_NOT_READ",
                })
        wide_path = base / "distributed_wdi_wide.parquet"
        pd.DataFrame(wide_rows).to_parquet(wide_path, index=False)
        cat_out = base / "entity_catalog_wdi.csv"
        p = run_cli(
            CATALOG, "--wdi-clean", paths["wdi"], "--wide", wide_path, "--out", cat_out)
        assert p.returncode == 0, p.stdout + "\n" + p.stderr
        cat = pd.read_csv(cat_out, dtype=str, keep_default_na=False)
        assert cat.columns.tolist() == ["entity_key", "iso3", "wb_code", "un_code", "name_en"]
        assert cat["entity_key"].tolist() == ["AAA", "BBB", "CCC", "DDD"]
        assert cat["wb_code"].tolist() == ["AAA", "BBB", "CCC", "DDD"]
        assert cat["iso3"].tolist() == ["AAA", "BBB", "CCC", "DDD"]
        assert cat["name_en"].tolist() == [
            "Synthetic A", "Synthetic B", "Synthetic C", "Synthetic D"]
        raw_catalog = cat_out.read_text(encoding="utf-8-sig")
        assert "987654321" not in raw_catalog
        assert "DO_NOT_READ" not in raw_catalog
        assert "gdp_value" not in cat.columns

        out_orig = base / "out_orig"
        p1 = run_cli(
            BUILD, "--root", paths["root"], "--catalog", paths["catalog"],
            "--wdi-clean", paths["wdi"], "--wdi-only", "--out", out_orig)
        assert p1.returncode == 0, p1.stdout + "\n" + p1.stderr
        out_ext = base / "out_extracted_catalog"
        p2 = run_cli(
            BUILD, "--root", paths["root"], "--catalog", cat_out,
            "--wdi-clean", paths["wdi"], "--wdi-only", "--out", out_ext)
        assert p2.returncode == 0, p2.stdout + "\n" + p2.stderr
        cmp = run_cli(COMPARE, "--reference", out_orig, "--actual", out_ext,
                      "--sources", "wdi")
        assert cmp.returncode == 0, cmp.stdout + "\n" + cmp.stderr
        pv = run_cli(
            VERIFY, "--root", paths["root"], "--catalog", cat_out,
            "--wdi-clean", paths["wdi"], "--out", out_ext)
        assert pv.returncode == 0, pv.stdout + "\n" + pv.stderr


def test_catalog_from_pure_coverage_and_wdi_directory_json_and_csv():
    with tempfile.TemporaryDirectory(prefix="ct_cat_cov_") as tmp:
        base = Path(tmp)
        paths = make_inputs(base, with_unsd=False, use_root_layout=True)
        cov_rows = []
        for key, iso, name in [
            ("AAA", "AAA", "Synthetic A"), ("BBB", "BBB", "Synthetic B"),
            ("CCC", "CCC", "Synthetic C"), ("DDD", "DDD", "Synthetic D"),
        ]:
            for year in (1992, 1993):
                cov_rows.append({
                    "entity_key": key, "iso3": iso, "name_en": name,
                    "year": year, "coverage_flag": "present",
                    "secret_amount": "DO_NOT_READ",
                })
        cov_path = base / "pure_coverage.csv"
        pd.DataFrame(cov_rows).to_csv(cov_path, index=False, encoding="utf-8-sig")

        dir_json = base / "WDI_WBC_data.json"
        entries = [
            {"id": "AAA", "name": "Synthetic A", "region": {"id": "LCN"}},
            {"id": "BBB", "name": "Synthetic B", "region": {"id": "LCN"}},
            {"id": "CCC", "name": "Synthetic C", "region": {"id": "LCN"}},
            {"id": "DDD", "name": "Synthetic D", "region": {"id": "LCN"}},
            {"id": "WLD", "name": "World", "region": {"id": "NA"}},
        ]
        dir_json.write_text(
            json.dumps([{"page": 1, "pages": 1}, entries], ensure_ascii=False),
            encoding="utf-8")
        cat_json = base / "catalog_from_cov_json.csv"
        pj = run_cli(
            CATALOG, "--coverage", cov_path, "--wdi-directory", dir_json,
            "--out", cat_json)
        assert pj.returncode == 0, pj.stdout + "\n" + pj.stderr
        cat = pd.read_csv(cat_json, dtype=str, keep_default_na=False)
        assert cat["entity_key"].tolist() == ["AAA", "BBB", "CCC", "DDD"]
        assert cat["wb_code"].tolist() == ["AAA", "BBB", "CCC", "DDD"]
        assert "WLD" not in set(cat["entity_key"])
        raw = cat_json.read_text(encoding="utf-8-sig")
        assert "DO_NOT_READ" not in raw and "coverage_flag" not in cat.columns

        dir_csv = base / "wdi_directory.csv"
        with dir_csv.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["id", "name", "region"])
            for row in entries:
                w.writerow([row["id"], row["name"], row["region"]["id"]])
        cat_csv = base / "catalog_from_cov_csv.csv"
        pc = run_cli(
            CATALOG, "--coverage", cov_path, "--wdi-directory", dir_csv,
            "--out", cat_csv)
        assert pc.returncode == 0, pc.stdout + "\n" + pc.stderr
        cat2 = pd.read_csv(cat_csv, dtype=str, keep_default_na=False)
        assert cat2["entity_key"].tolist() == ["AAA", "BBB", "CCC", "DDD"]
        assert cat2["wb_code"].tolist() == ["AAA", "BBB", "CCC", "DDD"]

        out = base / "out_from_cov_catalog"
        pb = run_cli(
            BUILD, "--root", paths["root"], "--catalog", cat_json,
            "--wdi-clean", paths["wdi"], "--wdi-only", "--out", out)
        assert pb.returncode == 0, pb.stdout + "\n" + pb.stderr
        ref = base / "out_ref"
        pr = run_cli(
            BUILD, "--root", paths["root"], "--catalog", paths["catalog"],
            "--wdi-clean", paths["wdi"], "--wdi-only", "--out", ref)
        assert pr.returncode == 0
        cmp = run_cli(COMPARE, "--reference", ref, "--actual", out, "--sources", "wdi")
        assert cmp.returncode == 0, cmp.stdout + "\n" + cmp.stderr


def test_regression_venezuela_all_zero_and_serbia_gdp_zero_vs_missing():
    with tempfile.TemporaryDirectory(prefix="ct_reg_zero_") as tmp:
        base = Path(tmp)
        root = base / "root"
        cat = root / "reference" / "entity_catalog.csv"
        write_catalog_rows(cat, [
            ["VEN", "VEN", "VEN", "862", "Synthetic VEN"],
            ["SRB", "SRB", "SRB", "688", "Synthetic SRB"],
        ])
        rows = []
        # Venezuela: nonzero GDP with all-zero A/I/S triple, then missing sectors.
        for year in (1992, 1993):
            rows.append(clean_row(
                "WDI", "VEN", year, "GDP", "TOTAL", "current", "LCU_current",
                float(year - 1991)))
            for sector in ("A", "I", "S"):
                rows.append(clean_row(
                    "WDI", "VEN", year, "GVA", sector, "current", "LCU_current", 0.0))
        rows.append(clean_row(
            "WDI", "VEN", 1994, "GDP", "TOTAL", "current", "LCU_current", 3.0))
        rows.append(clean_row(
            "WDI", "VEN", 1992, "GDP", "TOTAL", "PPP_constant_2021",
            "intl$_constant_2021", 1.0, price_ref_year="2021"))
        # Serbia: 1992 zero GDP row, 1993 missing row, 1994 positive row.
        rows.append(clean_row(
            "WDI", "SRB", 1992, "GDP", "TOTAL", "current", "LCU_current", 0.0))
        rows.append(clean_row(
            "WDI", "SRB", 1994, "GDP", "TOTAL", "current", "LCU_current", 5.0))
        rows.append(clean_row(
            "WDI", "SRB", 1992, "GDP", "TOTAL", "PPP_constant_2021",
            "intl$_constant_2021", 1.0, price_ref_year="2021"))
        wdi_path = root / "clean" / "wdi.parquet"
        write_clean_rows(wdi_path, rows)
        out = base / "out"
        p = run_cli(BUILD, "--root", root, "--catalog", cat, "--wdi-only", "--out", out)
        assert p.returncode == 0, p.stdout + "\n" + p.stderr
        g = pd.read_parquet(out / "wdi_current_lcu.parquet")
        ven_zero = g[(g.entity_key == "VEN") & (g.year == 1992)].iloc[0]
        assert ven_zero.gdp_value == 1.0 and bool(ven_zero.valid_gdp)
        assert not bool(ven_zero.all_zero_group)
        assert ven_zero.gva_a_value == 0.0 and ven_zero.gva_i_value == 0.0
        assert ven_zero.gva_s_value == 0.0
        assert ven_zero.gva_a_value_flag == "zero"
        assert ven_zero.gva_a_status_class == "zero_value_pending_review"
        assert bool(ven_zero.all_zero_ais) and not bool(ven_zero.valid_ais)
        ven_zero2 = g[(g.entity_key == "VEN") & (g.year == 1993)].iloc[0]
        assert bool(ven_zero2.all_zero_ais) and not bool(ven_zero2.valid_ais)
        ven_missing = g[(g.entity_key == "VEN") & (g.year == 1994)].iloc[0]
        assert pd.isna(ven_missing.gva_a_value)
        assert not bool(ven_missing.all_zero_ais) and not bool(ven_missing.valid_ais)

        srb_zero = g[(g.entity_key == "SRB") & (g.year == 1992)].iloc[0]
        srb_missing = g[(g.entity_key == "SRB") & (g.year == 1993)].iloc[0]
        srb_pos = g[(g.entity_key == "SRB") & (g.year == 1994)].iloc[0]
        assert srb_zero.gdp_value == 0.0
        assert srb_zero.gdp_value_flag == "zero"
        assert srb_zero.gdp_status_class == "zero_value_pending_review"
        assert bool(srb_zero.all_zero_group) and not bool(srb_zero.valid_gdp)
        assert pd.isna(srb_missing.gdp_value)
        assert pd.isna(srb_missing.gdp_value_flag)
        assert pd.isna(srb_missing.gdp_status_class)
        assert not bool(srb_missing.all_zero_group) and not bool(srb_missing.valid_gdp)
        assert srb_pos.gdp_value == 5.0 and bool(srb_pos.valid_gdp)
        pv = run_cli(VERIFY, "--root", root, "--catalog", cat, "--out", out)
        assert pv.returncode == 0, pv.stdout + "\n" + pv.stderr


def test_regression_tza_whole_country_vs_un_835_836():
    with tempfile.TemporaryDirectory(prefix="ct_reg_tza_") as tmp:
        base = Path(tmp)
        root = base / "root"
        cat = root / "reference" / "entity_catalog.csv"
        write_catalog_rows(cat, [
            ["TZA", "TZA", "TZA", "", "Synthetic TZA whole"],
            ["UN:835", "", "", "835", "Synthetic UN 835"],
            ["UN:836", "", "", "836", "Synthetic UN 836"],
        ])
        wdi_rows = [
            clean_row("WDI", "TZA", 1992, "GDP", "TOTAL", "current", "LCU_current", 10.0),
            clean_row("WDI", "TZA", 1992, "GVA", "A", "current", "LCU_current", 1.0),
            clean_row("WDI", "TZA", 1992, "GVA", "I", "current", "LCU_current", 2.0),
            clean_row("WDI", "TZA", 1992, "GVA", "S", "current", "LCU_current", 3.0),
            clean_row("WDI", "TZA", 1992, "GDP", "TOTAL", "PPP_constant_2021",
                      "intl$_constant_2021", 12.0, price_ref_year="2021"),
        ]
        un_rows = []
        for code, value in [("835", 100.0), ("836", 200.0)]:
            un_rows.append(clean_row(
                "UNSD_AMA", code, 1992, "GDP", "TOTAL", "constant_2020",
                "USD_constant_2020", value, level=-1, is_whole_country="0",
                price_ref_year="2020",
                additivity_status="chain_linked_native_value_not_additive_to_total"))
        write_clean_rows(root / "clean" / "wdi.parquet", wdi_rows)
        write_clean_rows(root / "clean" / "unsd_ama.parquet", un_rows)
        out = base / "out"
        p = run_cli(BUILD, "--root", root, "--sources", "all", "--out", out)
        assert p.returncode == 0, p.stdout + "\n" + p.stderr
        wdi_lcu = pd.read_parquet(out / "wdi_current_lcu.parquet")
        wdi_ppp = pd.read_parquet(out / "wdi_2021_constant_ppp.parquet")
        tza = wdi_lcu[(wdi_lcu.entity_key == "TZA") & (wdi_lcu.year == 1992)].iloc[0]
        assert tza.gdp_value == 10.0 and bool(tza.valid_gdp)
        assert wdi_ppp[
            (wdi_ppp.entity_key == "TZA") & (wdi_ppp.year == 1992)].iloc[0].gdp_value == 12.0
        for region_key in ("UN:835", "UN:836"):
            for table in (wdi_lcu, wdi_ppp):
                rows = table[table.entity_key == region_key]
                assert len(rows) == 35 and rows.gdp_value.isna().all()
                assert not rows.valid_gdp.any()
        for table_name in ("un_2020_constant_usd", "un_current_usd"):
            un = pd.read_parquet(out / f"{table_name}.parquet")
            for key in ("TZA", "UN:835", "UN:836"):
                rows = un[un.entity_key == key]
                assert len(rows) == 35 and rows.gdp_value.isna().all()
        pv = run_cli(VERIFY, "--root", root, "--out", out, "--sources", "all")
        assert pv.returncode == 0, pv.stdout + "\n" + pv.stderr


def test_regression_same_key_drop_and_duplicate_cancellation_detected():
    with tempfile.TemporaryDirectory(prefix="ct_reg_drop_") as tmp:
        base = Path(tmp)
        paths = make_inputs(base, with_unsd=False)
        out = base / "out"
        p = run_cli(
            BUILD, "--root", paths["root"], "--catalog", paths["catalog"],
            "--wdi-clean", paths["wdi"], "--wdi-only", "--out", out)
        assert p.returncode == 0, p.stdout + "\n" + p.stderr
        tampered = base / "tampered"
        shutil.copytree(out, tampered)
        df = pd.read_parquet(tampered / "wdi_current_lcu.parquet")
        drop_idx = df.index[(df.entity_key == "AAA") & (df.year == 1992)][0]
        dup_row = df.loc[(df.entity_key == "BBB") & (df.year == 1992)].copy()
        tampered_df = pd.concat([df.drop(index=drop_idx), dup_row], ignore_index=True)
        assert len(tampered_df) == len(df)  # same row count; drop/duplicate cancel
        tampered_df.to_parquet(tampered / "wdi_current_lcu.parquet", index=False)
        tampered_df.to_csv(
            tampered / "wdi_current_lcu.csv", index=False, encoding="utf-8-sig")

        diff = run_cli(
            COMPARE, "--reference", out, "--actual", tampered,
            "--tables", "wdi_current_lcu")
        assert diff.returncode == 1
        assert "actual_duplicate_keys" in diff.stdout
        assert "missing_key" in diff.stdout
        assert "DIFF wdi_current_lcu.parquet" in diff.stdout

        pv = run_cli(
            VERIFY, "--root", paths["root"], "--catalog", paths["catalog"],
            "--wdi-clean", paths["wdi"], "--out", tampered)
        assert pv.returncode != 0
        vreport = json.loads((tampered / "verification.json").read_text(encoding="utf-8"))
        assert vreport["result"] == "FAIL"
        assert vreport.get("errors")

        # Duplicate clean rows with the same key cannot sum/cancel into one value.
        dirty = base / "dirty_wdi.parquet"
        clean = pd.read_parquet(paths["wdi"])
        dup = clean[(clean.source_geo_code == "AAA") & (clean.year == 1992)
                    & (clean.measure == "GDP") & (clean.price == "current")].copy()
        dup["value"] = clean.loc[dup.index, "value"] / 2.0
        dirty_df = pd.concat([clean, dup], ignore_index=True)
        dirty_df.to_parquet(dirty, index=False)
        pdirty = run_cli(
            BUILD, "--root", paths["root"], "--catalog", paths["catalog"],
            "--wdi-clean", dirty, "--wdi-only", "--out", base / "out_dirty")
        assert pdirty.returncode != 0
        assert "duplicate" in pdirty.stderr.lower()


def test_regression_2026_forecast_never_imputed_or_carried_forward():
    with tempfile.TemporaryDirectory(prefix="ct_reg_2026_") as tmp:
        base = Path(tmp)
        root = base / "root"
        cat = root / "reference" / "entity_catalog.csv"
        write_catalog_rows(cat, [["AAA", "AAA", "AAA", "090", "Synthetic A"]])
        rows = [
            clean_row("WDI", "AAA", 2025, "GDP", "TOTAL", "current", "LCU_current", 10.0),
            clean_row("WDI", "AAA", 2026, "GDP", "TOTAL", "current", "LCU_current",
                      99.0, is_projection="1"),
            clean_row("WDI", "AAA", 2025, "GDP", "TOTAL", "PPP_constant_2021",
                      "intl$_constant_2021", 20.0, price_ref_year="2021"),
            clean_row("WDI", "AAA", 2026, "GDP", "TOTAL", "PPP_constant_2021",
                      "intl$_constant_2021", 199.0, status="forecast",
                      price_ref_year="2021"),
        ]
        write_clean_rows(root / "clean" / "wdi.parquet", rows)
        out = base / "out"
        p = run_cli(BUILD, "--root", root, "--out", out)
        assert p.returncode == 0, p.stdout + "\n" + p.stderr
        lcu = pd.read_parquet(out / "wdi_current_lcu.parquet")
        ppp = pd.read_parquet(out / "wdi_2021_constant_ppp.parquet")
        for table in (lcu, ppp):
            y2025 = table[(table.entity_key == "AAA") & (table.year == 2025)].iloc[0]
            y2026 = table[(table.entity_key == "AAA") & (table.year == 2026)].iloc[0]
            assert y2025.gdp_value in {10.0, 20.0}
            assert pd.isna(y2026.gdp_value)
            assert pd.isna(y2026.gdp_value_flag)
            assert not bool(y2026.valid_gdp)
        assert lcu[
            (lcu.entity_key == "AAA") & (lcu.year == 2025)].iloc[0].gdp_value == 10.0
        assert ppp[
            (ppp.entity_key == "AAA") & (ppp.year == 2025)].iloc[0].gdp_value == 20.0
        pv = run_cli(VERIFY, "--root", root, "--out", out)
        assert pv.returncode == 0, pv.stdout + "\n" + pv.stderr
        pa = run_cli(AUDIT, "--out", out)
        assert pa.returncode == 0, pa.stdout + "\n" + pa.stderr


def test_catalog_from_english_nameless_coverage_and_zipped_wdi_directory():
    with tempfile.TemporaryDirectory(prefix="ct_cat_eng_") as tmp:
        base = Path(tmp)
        # English coverage flags asset has only entity_key/year/level/flags:
        # no iso3, name_en, wb_code or un_code columns.
        cov_rows = []
        for key in ("AAA", "BBB", "DDD"):
            for year in (1992, 1993):
                cov_rows.append({
                    "entity_key": key, "year": year, "level": 0,
                    "coverage_status": "no_record", "no_record": "true",
                })
        cov_path = base / "entity_year_level_coverage_flags.csv"
        pd.DataFrame(cov_rows).to_csv(cov_path, index=False, encoding="utf-8-sig")
        entries = [
            {"id": "AAA", "name": "Synthetic A", "iso2Code": "US",
             "region": {"id": "LCN"}},
            {"id": "BBB", "name": "Synthetic B", "iso2Code": "GB",
             "region": {"id": "LCN"}},
            {"id": "WLD", "name": "World", "iso2Code": "1W",
             "region": {"id": "NA"}},
        ]
        zip_path = base / "raw_WDI_test.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr(
                "01_national/downloads/WDI_WBC/data.json",
                json.dumps([{"page": 1, "pages": 1}, entries], ensure_ascii=False))
        cat_out = base / "catalog_from_english_coverage.csv"
        p = run_cli(
            CATALOG, "--coverage", cov_path, "--wdi-directory", zip_path,
            "--out", cat_out)
        assert p.returncode == 0, p.stdout + "\n" + p.stderr
        cat = pd.read_csv(cat_out, dtype=str, keep_default_na=False).set_index("entity_key")
        assert cat.index.tolist() == ["AAA", "BBB", "DDD"]
        # Directory supplies wb_code/name_en and ISO2->ISO3 for matched entities.
        assert cat.loc["AAA", "wb_code"] == "AAA"
        assert cat.loc["AAA", "name_en"] == "Synthetic A"
        assert cat.loc["AAA", "iso3"] == "USA"
        assert cat.loc["BBB", "wb_code"] == "BBB"
        assert cat.loc["BBB", "name_en"] == "Synthetic B"
        assert cat.loc["BBB", "iso3"] == "GBR"
        # Unmatched entity stays in the 223-style grid but has no fabricated name/code.
        assert cat.loc["DDD", "wb_code"] == ""
        assert cat.loc["DDD", "name_en"] == ""
        assert cat.loc["DDD", "iso3"] == ""
        assert "WLD" not in cat.index
        assert cat["un_code"].eq("").all()


def test_fill_statistical_labels_switch_default_off_conflicts_and_scope():
    with tempfile.TemporaryDirectory(prefix="ct_cat_fill_") as tmp:
        base = Path(tmp)
        rows = [
            {"entity_key": "AIA", "iso3": "", "name_en": "Existing AIA Label", "year": 1992},
            {"entity_key": "COK", "iso3": "ZZZ", "name_en": "", "year": 1992},
            {"entity_key": "MSR", "iso3": "", "name_en": "", "year": 1992},
            {"entity_key": "TWN", "iso3": "TWN", "name_en": "Custom Taiwan Label", "year": 1992},
            {"entity_key": "UN:835", "iso3": "", "name_en": "", "year": 1992},
            {"entity_key": "UN:836", "iso3": "", "name_en": "", "year": 1992},
            {"entity_key": "AAA", "iso3": "", "name_en": "", "year": 1992},
        ]
        cov_path = base / "english_coverage_with_partial_labels.csv"
        pd.DataFrame(rows).to_csv(cov_path, index=False, encoding="utf-8-sig")

        # Default remains the original scenario B: no constant mapping applied.
        default_out = base / "catalog_default.csv"
        pd0 = run_cli(CATALOG, "--coverage", cov_path, "--out", default_out)
        assert pd0.returncode == 0, pd0.stdout + "\n" + pd0.stderr
        d0 = pd.read_csv(default_out, dtype=str, keep_default_na=False).set_index("entity_key")
        assert d0.loc["AIA", "name_en"] == "Existing AIA Label"
        assert d0.loc["AIA", "iso3"] == ""
        assert d0.loc["COK", "name_en"] == ""
        assert d0.loc["MSR", "name_en"] == "" and d0.loc["MSR", "iso3"] == ""
        assert d0.loc["UN:835", "name_en"] == ""
        assert d0.loc["AAA", "name_en"] == ""

        filled_out = base / "catalog_filled.csv"
        pf = run_cli(
            CATALOG, "--coverage", cov_path, "--fill-statistical-labels",
            "--out", filled_out)
        assert pf.returncode == 0, pf.stdout + "\n" + pf.stderr
        assert "statistical labels filled" in pf.stdout
        assert "preserved_nonempty=3" in pf.stdout
        d = pd.read_csv(filled_out, dtype=str, keep_default_na=False).set_index("entity_key")
        assert d.index.tolist() == ["AAA", "AIA", "COK", "MSR", "TWN", "UN:835", "UN:836"]
        # Existing non-empty labels are never overwritten, even when different.
        assert d.loc["AIA", "name_en"] == "Existing AIA Label"
        assert d.loc["AIA", "iso3"] == "AIA"
        assert d.loc["COK", "iso3"] == "ZZZ"
        assert d.loc["COK", "name_en"] == "Cook Islands"
        assert d.loc["TWN", "iso3"] == "TWN"
        assert d.loc["TWN", "name_en"] == "Custom Taiwan Label"
        # Only blank fields for the approved six keys are filled.
        assert d.loc["MSR", "iso3"] == "MSR"
        assert d.loc["MSR", "name_en"] == "Montserrat"
        assert d.loc["UN:835", "name_en"] == "U.R. of Tanzania: Mainland"
        assert d.loc["UN:835", "iso3"] == ""
        assert d.loc["UN:836", "name_en"] == "Zanzibar"
        assert d.loc["UN:836", "iso3"] == ""
        # Other entities are untouched, even when blank.
        assert d.loc["AAA", "name_en"] == "" and d.loc["AAA", "iso3"] == ""
        assert d["wb_code"].eq("").all()

        # Keys not present in input are not added by the constant mapping.
        only_aia = base / "only_aia.csv"
        pd.DataFrame([rows[0]]).to_csv(only_aia, index=False, encoding="utf-8-sig")
        out_aia = base / "catalog_only_aia.csv"
        pa = run_cli(
            CATALOG, "--coverage", only_aia, "--fill-statistical-labels",
            "--out", out_aia)
        assert pa.returncode == 0, pa.stdout + "\n" + pa.stderr
        da = pd.read_csv(out_aia, dtype=str, keep_default_na=False)
        assert da.entity_key.tolist() == ["AIA"]
        assert da.loc[0, "name_en"] == "Existing AIA Label"
        assert da.loc[0, "iso3"] == "AIA"
