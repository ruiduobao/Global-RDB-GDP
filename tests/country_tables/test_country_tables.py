#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Data-free synthetic pytest suite for the country-table rebuild package."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[2]
CT_DIR = REPO / "pipeline" / "country_tables"
sys.path.insert(0, str(CT_DIR))
import country_common as cc  # noqa: E402

BUILD = CT_DIR / "build_country_tables.py"
VERIFY = CT_DIR / "verify_country_tables.py"
AUDIT = CT_DIR / "audit_country_tables.py"
COMPARE = CT_DIR / "compare_country_tables.py"


def run_cli(script: Path, *args, cwd: Path | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-I", "-B", str(script)] + [str(a) for a in args],
        cwd=str(cwd or REPO), capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=env)


def write_catalog(path: Path) -> None:
    rows = [
        ["AAA", "AAA", "AAA", "090", "Synthetic A", 1, 1, "synthetic", ""],
        ["BBB", "BBB", "BBB", "902", "Synthetic B", 1, 1, "synthetic", ""],
        ["CCC", "CCC", "CCC", "903", "Synthetic C", 1, 1, "synthetic", ""],
        ["DDD", "DDD", "DDD", "", "Synthetic D", 1, 0, "synthetic", "no UN code"],
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["entity_key", "iso3", "wb_code", "un_code", "name_en",
                    "in_wb217", "in_un_roster", "entity_origin", "note"])
        w.writerows(rows)


def clean_row(source: str, code: str, year: int, measure: str, sector: str,
              price: str, unit: str, value, status: str = "compiled", **over) -> dict:
    row = {
        "source": source, "geo_id": code, "geo_name": f"Synthetic {code}", "iso3": "",
        "level": 0, "parent_id": "", "year": year, "sector": sector,
        "measure": measure, "price": price, "unit": unit, "value": value,
        "status": status, "native_level": "synthetic", "source_geo_code": code,
        "source_geo_name": f"Synthetic {code}", "iso3_working": "",
        "sector_native": sector, "sector_method": "reported", "sector_components": "",
        "sector_std": sector, "is_subset": "0", "subset_of": "",
        "native_indicator_code": f"{source}_{measure}_{sector}_{price}",
        "native_indicator_name": f"Synthetic {measure} {sector}",
        "native_unit": f"Synthetic {unit}", "currency": "SYN", "scale": 1.0,
        "obs_status_native": "", "source_note": "", "footnote_flag": "0",
        "is_historical": "0", "overlap_flag": "0", "overlap_group": "",
        "is_projection": "0", "scope_caution": "", "source_version": "synthetic v1",
        "source_updated": "2026-01-01", "price_ref_year": "",
        "additivity_status": "source_value", "component_proxy_allowed": "1",
        "scope_id": f"{source}:{code}", "is_whole_country": "1",
        "common_parent_id": "", "common_parent_name": "", "common_iso3": "",
        "scope_relation": "", "status_basis": "source_compiled_series",
        "status_is_inferred": "0", "is_estimate": "0",
    }
    row.update(over)
    return row


def synthetic_wdi() -> list[dict]:
    rows: list[dict] = []
    lcu = ("current", "LCU_current")
    ppp = ("PPP_constant_2021", "intl$_constant_2021")
    # AAA: normal values, a negative sector, a zero triple, an interior gap.
    for year, gdp, a, i, s in [
        (1992, 100.0, 10.0, 40.0, 50.0),
        (1993, 110.0, 11.0, 44.0, 55.0),
        (1994, 120.0, 12.0, -5.0, 60.0),
        (1995, 0.0, 0.0, 0.0, 0.0),
        (2026, 200.0, 20.0, 80.0, 100.0),
    ]:
        rows.append(clean_row("WDI", "AAA", year, "GDP", "TOTAL", *lcu, gdp))
        rows.append(clean_row("WDI", "AAA", year, "GVA", "A", *lcu, a))
        rows.append(clean_row("WDI", "AAA", year, "GVA", "I", *lcu, i))
        rows.append(clean_row("WDI", "AAA", year, "GVA", "S", *lcu, s))
    for year, value in [(1992, 150.0), (1993, 160.0), (2026, 250.0)]:
        rows.append(clean_row("WDI", "AAA", year, "GDP", "TOTAL", *ppp, value,
                              price_ref_year="2021"))
    # BBB: missing sectors in one year; a zero PPP GDP.
    rows.append(clean_row("WDI", "BBB", 1992, "GDP", "TOTAL", *lcu, 200.0))
    rows.append(clean_row("WDI", "BBB", 1992, "GVA", "A", *lcu, 20.0))
    rows.append(clean_row("WDI", "BBB", 1992, "GVA", "I", *lcu, 80.0))
    rows.append(clean_row("WDI", "BBB", 1992, "GVA", "S", *lcu, 100.0))
    rows.append(clean_row("WDI", "BBB", 1993, "GDP", "TOTAL", *lcu, 210.0))
    rows.append(clean_row("WDI", "BBB", 1993, "GVA", "I", *lcu, 85.0))
    rows.append(clean_row("WDI", "BBB", 1992, "GDP", "TOTAL", *ppp, 300.0,
                          price_ref_year="2021"))
    rows.append(clean_row("WDI", "BBB", 2000, "GDP", "TOTAL", *ppp, 0.0,
                          price_ref_year="2021"))
    # CCC and DDD (DDD has only a World Bank code).
    rows.append(clean_row("WDI", "CCC", 1992, "GDP", "TOTAL", *lcu, 50.0))
    rows.append(clean_row("WDI", "CCC", 1992, "GVA", "A", *lcu, 5.0))
    rows.append(clean_row("WDI", "CCC", 1992, "GVA", "I", *lcu, 20.0))
    rows.append(clean_row("WDI", "CCC", 1992, "GVA", "S", *lcu, 25.0))
    rows.append(clean_row("WDI", "CCC", 1993, "GDP", "TOTAL", *lcu, 55.0))
    rows.append(clean_row("WDI", "DDD", 1992, "GDP", "TOTAL", *lcu, 10.0))
    # Rows that must be filtered out by level/whole-country/history/year/price/code.
    rows.append(clean_row("WDI", "AAA", 1992, "GDP", "TOTAL", *lcu, 999210.0, level=1))
    rows.append(clean_row("WDI", "AAA", 1993, "GDP", "TOTAL", *lcu, 999211.0,
                          is_whole_country="0"))
    rows.append(clean_row("WDI", "AAA", 1993, "GDP", "TOTAL", *lcu, 999212.0,
                          is_historical="1"))
    rows.append(clean_row("WDI", "AAA", 1991, "GDP", "TOTAL", *lcu, 999213.0))
    rows.append(clean_row("WDI", "AAA", 2027, "GDP", "TOTAL", *lcu, 999214.0))
    rows.append(clean_row("WDI", "AAA", 1992, "GDP", "TOTAL",
                          "constant_2015", "USD_constant_2015", 999215.0))
    rows.append(clean_row("WDI", "QQQ", 1992, "GDP", "TOTAL", *lcu, 999216.0))
    return rows


def synthetic_unsd() -> list[dict]:
    rows: list[dict] = []
    lon = ("constant_2020", "USD_constant_2020")
    cur = ("current", "USD_current")

    def add_entity(code: str, year: int, values: dict, current_sector_i=None):
        specs = {
            "gdp": ("GDP", "TOTAL", "compiled", "GDP"),
            "gva_total": ("GVA", "TOTAL", "compiled", "VA"),
            "gva_a": ("GVA", "A", "compiled", "ISIC_A-B"),
            "gva_i": ("GVA", "I", "derived", "derived_I"),
            "gva_s": ("GVA", "S", "derived", "derived_S"),
        }
        for price, unit in (lon, cur):
            for label, (measure, sector, status, native) in specs.items():
                if label not in values:
                    continue
                value = values[label]
                if price == "current" and label == "gva_i" and current_sector_i is not None:
                    value = current_sector_i
                over = {
                    "price_ref_year": "2020" if price == "constant_2020" else "",
                    "currency": "USD",
                    "native_indicator_code": native,
                    "sector_method": ("sum_reported_components" if status == "derived"
                                      else "reported_total" if sector == "TOTAL" else "direct"),
                    "status_basis": ("arithmetic_sum_of_reported_components"
                                     if status == "derived" else "source_compiled_series"),
                }
                if price == "constant_2020":
                    over["additivity_status"] = (
                        "non_additive_chain_linked_derived_sum"
                        if status == "derived"
                        else "chain_linked_native_value_not_additive_to_total")
                    over["component_proxy_allowed"] = "0" if status == "derived" else "1"
                else:
                    over["additivity_status"] = (
                        "additive_current_prices_derived_sum"
                        if status == "derived" else "source_value")
                    over["component_proxy_allowed"] = "1"
                rows.append(clean_row(
                    "UNSD_AMA", code, year, measure, sector, price, unit, value,
                    status=status, **over))

    add_entity("90", 1992,
               {"gdp": 500.0, "gva_total": 450.0, "gva_a": 50.0,
                "gva_i": 150.0, "gva_s": 250.0})
    add_entity("90", 1993,
               {"gdp": 510.0, "gva_total": 460.0, "gva_a": 52.0,
                "gva_i": 152.0, "gva_s": 256.0})
    # Override current values to create nonzero residual: current GDP/total above
    # are the same numeric values; make 1993 current sum differ by using a second
    # explicit set below.
    rows = [r for r in rows if not (
        r["source_geo_code"] == "90" and r["year"] == 1993 and
        r["price"] == "current" and r["sector"] in {"A", "I", "S", "TOTAL", "TOTAL"})]
    # Re-add explicit current 1993 rows for AAA with a residual.
    for measure, sector, status, native, val in [
        ("GDP", "TOTAL", "compiled", "GDP", 610.0),
        ("GVA", "TOTAL", "compiled", "VA", 530.0),
        ("GVA", "A", "compiled", "ISIC_A-B", 52.0),
        ("GVA", "I", "derived", "derived_I", 162.0),
        ("GVA", "S", "derived", "derived_S", 311.0),
    ]:
        over = {
            "price_ref_year": "", "currency": "USD", "native_indicator_code": native,
            "sector_method": ("sum_reported_components" if status == "derived"
                              else "reported_total" if sector == "TOTAL" else "direct"),
            "status_basis": ("arithmetic_sum_of_reported_components"
                             if status == "derived" else "source_compiled_series"),
            "additivity_status": ("additive_current_prices_derived_sum"
                                  if status == "derived" else "source_value"),
            "component_proxy_allowed": "1",
        }
        rows.append(clean_row("UNSD_AMA", "90", 1993, measure, sector, *cur, val,
                              status=status, **over))
    # BBB: missing A in constant 1992; negative I in current 1992.
    add_entity("902", 1992,
               {"gdp": 300.0, "gva_total": 280.0,
                "gva_i": 100.0, "gva_s": 180.0}, current_sector_i=-10.0)
    add_entity("902", 1993,
               {"gdp": 310.0, "gva_total": 290.0, "gva_a": 30.0,
                "gva_i": 110.0, "gva_s": 150.0})
    # CCC: complete 1992; 1993 only GDP/GVA total in constant prices.
    add_entity("903", 1992,
               {"gdp": 100.0, "gva_total": 90.0, "gva_a": 10.0,
                "gva_i": 30.0, "gva_s": 50.0})
    for measure, sector, status, native, val in [
        ("GDP", "TOTAL", "compiled", "GDP", 105.0),
        ("GVA", "TOTAL", "compiled", "VA", 95.0),
    ]:
        over = {
            "price_ref_year": "2020", "currency": "USD", "native_indicator_code": native,
            "additivity_status": "chain_linked_native_value_not_additive_to_total",
            "component_proxy_allowed": "1",
        }
        rows.append(clean_row("UNSD_AMA", "903", 1993, measure, sector, *lon, val,
                              status=status, **over))
    # Filtered out: regional/special level row.
    rows.append(clean_row(
        "UNSD_AMA", "90", 1992, "GDP", "TOTAL", *lon, 999999.0, level=-1,
        price_ref_year="2020",
        additivity_status="chain_linked_native_value_not_additive_to_total"))
    return rows


def make_inputs(base: Path, with_unsd: bool = True, use_root_layout: bool = False) -> dict:
    cat = base / "reference" / "entity_catalog.csv"
    write_catalog(cat)
    if use_root_layout:
        wdi_path = base / "clean" / "wdi.parquet"
        unsd_path = base / "clean" / "unsd_ama.parquet"
    else:
        wdi_path = base / "inputs" / "wdi.parquet"
        unsd_path = base / "inputs" / "unsd_ama.parquet"
    wdi_path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(synthetic_wdi()).to_parquet(wdi_path, index=False)
    if with_unsd:
        unsd_path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(synthetic_unsd()).to_parquet(unsd_path, index=False)
    return {"root": base, "catalog": cat, "wdi": wdi_path, "unsd": unsd_path}


def test_wdi_only_build_verify_and_audit():
    with tempfile.TemporaryDirectory(prefix="ct_wdi_") as tmp:
        base = Path(tmp)
        paths = make_inputs(base, with_unsd=False, use_root_layout=True)
        out = base / "out_wdi"
        p = run_cli(BUILD, "--root", paths["root"], "--out", out)
        assert p.returncode == 0, p.stdout + "\n" + p.stderr
        assert (out / "wdi_current_lcu.parquet").is_file()
        assert (out / "wdi_2021_constant_ppp.parquet").is_file()
        assert not (out / "un_current_usd.parquet").exists()
        assert not (out / "un_2020_constant_usd.parquet").exists()

        lcu = pd.read_parquet(out / "wdi_current_lcu.parquet")
        ppp = pd.read_parquet(out / "wdi_2021_constant_ppp.parquet")
        assert len(lcu) == len(cc.TABLES) * 0 + 4 * 35
        assert len(ppp) == 4 * 35
        assert lcu.columns.tolist() == [
            "entity_key", "iso3", "name_en", "year",
            "gdp_value", "gdp_status", "gdp_status_class", "gdp_value_flag", "gdp_metadata_id",
            "gva_a_value", "gva_a_status", "gva_a_status_class", "gva_a_value_flag", "gva_a_metadata_id",
            "gva_i_value", "gva_i_status", "gva_i_status_class", "gva_i_value_flag", "gva_i_metadata_id",
            "gva_s_value", "gva_s_status", "gva_s_status_class", "gva_s_value_flag", "gva_s_metadata_id",
            "all_zero_group", "valid_gdp", "all_zero_ais", "valid_ais",
        ]
        assert ppp.columns.tolist() == [
            "entity_key", "iso3", "name_en", "year", "gdp_value", "gdp_status",
            "gdp_status_class", "gdp_value_flag", "gdp_metadata_id",
            "all_zero_group", "valid_gdp",
        ]
        row = lcu[(lcu.entity_key == "AAA") & (lcu.year == 1992)].iloc[0]
        assert row.gdp_value == 100.0 and row.gva_a_value == 10.0
        assert row.gva_i_value == 40.0 and row.gva_s_value == 50.0
        assert bool(row.valid_gdp) and not bool(row.all_zero_group)
        neg = lcu[(lcu.entity_key == "AAA") & (lcu.year == 1994)].iloc[0]
        assert neg.gva_i_value == -5.0 and neg.gva_i_value_flag == "negative"
        assert neg.gva_i_status_class == "observed_reported"
        zero = lcu[(lcu.entity_key == "AAA") & (lcu.year == 1995)].iloc[0]
        assert zero.gdp_value == 0.0 and zero.gva_a_value == 0.0
        assert bool(zero.all_zero_group) and not bool(zero.valid_gdp)
        assert bool(zero.all_zero_ais) and not bool(zero.valid_ais)
        assert zero.gdp_status_class == "zero_value_pending_review"
        assert zero.gva_i_status_class == "zero_value_pending_review"
        zppp = ppp[(ppp.entity_key == "BBB") & (ppp.year == 2000)].iloc[0]
        assert zppp.gdp_value == 0.0 and bool(zppp.all_zero_group) and not bool(zppp.valid_gdp)
        # Filtered rows never replace accepted rows.
        assert lcu[(lcu.entity_key == "AAA") & (lcu.year == 1992)].iloc[0].gdp_value == 100.0
        assert lcu[(lcu.entity_key == "AAA") & (lcu.year == 1993)].iloc[0].gdp_value == 110.0
        assert lcu[~lcu.year.between(1992, 2026)].empty
        # Metadata dictionary linkage and scale formatting.
        md = pd.read_csv(out / "metadata_dictionary.csv", dtype=str, keep_default_na=False)
        assert len(md) > 0
        assert set(md["metadata_id"]).issuperset(set(lcu["gdp_metadata_id"].dropna()))
        assert set(md["scale"]) == {"1"}
        clean_sha = hashlib.sha256(paths["wdi"].read_bytes()).hexdigest()
        assert set(md.loc[md.source == "WDI", "source_file_sha256"]) == {clean_sha}
        assert set(md.loc[md.source == "WDI", "license_status"]) == {
            cc.TABLES["wdi_current_lcu"]["license_status"]}
        cov = pd.read_csv(out / "coverage_by_year.csv")
        assert len(cov) == 2 * 35

        pv = run_cli(VERIFY, "--root", paths["root"], "--out", out)
        assert pv.returncode == 0, pv.stdout + "\n" + pv.stderr
        report = json.loads((out / "verification.json").read_text(encoding="utf-8"))
        assert report["result"] == "PASS"
        assert set(report["negative_tests_detected"]) == {
            "value_tamper", "missing_tamper", "duplicate_key", "wrong_unit"}
        assert set(report["tables"]) == {"wdi_current_lcu", "wdi_2021_constant_ppp"}

        pa = run_cli(AUDIT, "--out", out)
        assert pa.returncode == 0, pa.stdout + "\n" + pa.stderr
        audit_report = json.loads((out / "audit_report.json").read_text(encoding="utf-8"))
        assert audit_report["result"] == "PASS"
        assert audit_report["negative_tests_detected"] == [
            "wrong_base_year", "region_promoted_to_country", "negative_value_clipped",
            "all_zero_sector_group", "interior_gap_filled"]
        summary = pd.read_csv(out / "coverage_summary.csv")
        assert len(summary) == 2
        lcu_row = summary[summary.table == "wdi_current_lcu"].iloc[0]
        assert lcu_row.sector_applicability == "included"
        assert int(lcu_row.complete_ais_all_zero) >= 1
        ppp_row = summary[summary.table == "wdi_2021_constant_ppp"].iloc[0]
        assert ppp_row.sector_applicability == "not_in_table"
        assert pd.isna(ppp_row.complete_ais)
        detailed = pd.read_csv(out / "coverage_detailed_by_year.csv")
        assert len(detailed) == 2 * 35
        assert (out / "source_file_index.csv").is_file()
        assert (out / "indicator_field_index.csv").is_file()
        assert (out / "output_field_dictionary.csv").is_file()


def test_both_sources_build_verify_audit_and_unsd_requirement():
    with tempfile.TemporaryDirectory(prefix="ct_all_") as tmp:
        base = Path(tmp)
        paths = make_inputs(base, with_unsd=True)
        out = base / "out_all"
        p = run_cli(
            BUILD, "--root", paths["root"], "--catalog", paths["catalog"],
            "--wdi-clean", paths["wdi"], "--unsd-clean", paths["unsd"],
            "--sources", "all", "--out", out)
        assert p.returncode == 0, p.stdout + "\n" + p.stderr
        for table in cc.TABLE_ORDER:
            assert (out / f"{table}.parquet").is_file()
            assert (out / f"{table}.csv").is_file()
        un_cur = pd.read_parquet(out / "un_current_usd.parquet")
        un_con = pd.read_parquet(out / "un_2020_constant_usd.parquet")
        assert "gdp_minus_gva" in un_cur.columns and "gva_minus_ais" in un_cur.columns
        assert "gdp_minus_gva" not in un_con.columns and "gva_minus_ais" not in un_con.columns
        # Numeric un_code normalization: catalog 090 matched clean code 90.
        r992 = un_cur[(un_cur.entity_key == "AAA") & (un_cur.year == 1992)].iloc[0]
        assert r992.gdp_value == 500.0
        assert r992.gva_i_status == "derived"
        assert r992.gva_i_status_class == "derived_non_observed"
        # Year 1993 current values were replaced with explicit residual values.
        r993 = un_cur[(un_cur.entity_key == "AAA") & (un_cur.year == 1993)].iloc[0]
        assert r993.gdp_value == 610.0 and r993.gva_total_value == 530.0
        assert r993.gva_minus_ais == 5.0
        assert r993.gdp_minus_gva == 80.0
        # BBB has a missing sector in constant 1992 and a negative sector in current.
        b_con = un_con[(un_con.entity_key == "BBB") & (un_con.year == 1992)].iloc[0]
        assert pd.isna(b_con.gva_a_value) and not bool(b_con.valid_ais)
        assert b_con.gva_total_value == 280.0
        b_cur = un_cur[(un_cur.entity_key == "BBB") & (un_cur.year == 1992)].iloc[0]
        assert b_cur.gva_i_value == -10.0 and b_cur.gva_i_value_flag == "negative"
        # DDD has no un_code and stays fully missing in UNSD tables.
        ddd = un_cur[un_cur.entity_key == "DDD"]
        assert len(ddd) == 35 and ddd.gdp_value.isna().all() and not ddd.valid_gdp.any()
        # Free-of-charge filtered regional row did not leak into the table.
        assert un_con[(un_con.entity_key == "AAA") & (un_con.year == 1992)].iloc[0].gdp_value == 500.0

        pv = run_cli(
            VERIFY, "--root", paths["root"], "--catalog", paths["catalog"],
            "--wdi-clean", paths["wdi"], "--unsd-clean", paths["unsd"],
            "--out", out, "--sources", "all")
        assert pv.returncode == 0, pv.stdout + "\n" + pv.stderr
        report = json.loads((out / "verification.json").read_text(encoding="utf-8"))
        assert report["result"] == "PASS"
        assert set(report["tables"]) == set(cc.TABLE_ORDER)

        pa = run_cli(AUDIT, "--out", out, "--sources", "all")
        assert pa.returncode == 0, pa.stdout + "\n" + pa.stderr
        audit_report = json.loads((out / "audit_report.json").read_text(encoding="utf-8"))
        assert audit_report["result"] == "PASS"
        assert audit_report["checks"]["un_constant_no_balance_field"] is True
        assert audit_report["checks"]["un_constant_complete_comparisons"] > 0
        assert audit_report["checks"]["un_current_residual_comparisons"] > 0
        summary = pd.read_csv(out / "coverage_summary.csv")
        assert len(summary) == 4
        assert set(summary.loc[summary.sector_applicability == "included", "table"]) == {
            "un_2020_constant_usd", "un_current_usd", "wdi_current_lcu"}
        assert list(summary.loc[summary.table == "wdi_2021_constant_ppp", "sector_applicability"]) == [
            "not_in_table"]

        # --sources all without a supplied/found UNSD clean table must fail.
        base2 = base / "wdi_only_root"
        p2 = make_inputs(base2, with_unsd=False, use_root_layout=True)
        out_fail = base2 / "out_fail"
        pf = run_cli(BUILD, "--root", p2["root"], "--sources", "all", "--out", out_fail)
        assert pf.returncode != 0
        assert "unsd" in (pf.stderr + pf.stdout).lower()
        assert not out_fail.exists()

        # Explicit --sources wdi stays WDI-only even when both files exist.
        out_wdi = base / "out_wdi_explicit"
        pw = run_cli(
            BUILD, "--root", paths["root"], "--catalog", paths["catalog"],
            "--wdi-clean", paths["wdi"], "--unsd-clean", paths["unsd"],
            "--sources", "wdi", "--out", out_wdi)
        assert pw.returncode == 0, pw.stdout + "\n" + pw.stderr
        assert (out_wdi / "wdi_current_lcu.parquet").is_file()
        assert not (out_wdi / "un_current_usd.parquet").exists()

        # Explicit --wdi-clean alone in auto mode is also WDI-only.
        out_wdi2 = base / "out_wdi_auto"
        pa2 = run_cli(
            BUILD, "--root", paths["root"], "--catalog", paths["catalog"],
            "--wdi-clean", paths["wdi"], "--out", out_wdi2)
        assert pa2.returncode == 0, pa2.stdout + "\n" + pa2.stderr
        assert (out_wdi2 / "wdi_current_lcu.parquet").is_file()
        assert not (out_wdi2 / "un_current_usd.parquet").exists()


def test_verify_and_compare_detect_tampering_and_print_differences():
    with tempfile.TemporaryDirectory(prefix="ct_cmp_") as tmp:
        base = Path(tmp)
        paths = make_inputs(base, with_unsd=False)
        out = base / "out"
        p = run_cli(
            BUILD, "--root", paths["root"], "--catalog", paths["catalog"],
            "--wdi-clean", paths["wdi"], "--out", out)
        assert p.returncode == 0, p.stdout + "\n" + p.stderr

        same = run_cli(COMPARE, "--reference", out, "--actual", out)
        assert same.returncode == 0, same.stdout + "\n" + same.stderr
        assert "TOTAL differences=0" in same.stdout or "passed=True" in same.stdout

        tampered = base / "tampered"
        shutil.copytree(out, tampered)
        df = pd.read_parquet(tampered / "wdi_current_lcu.parquet")
        mask = (df.entity_key == "AAA") & (df.year == 1992)
        idx = df.index[mask][0]
        df.loc[idx, "gdp_value"] = df.loc[idx, "gdp_value"] + 1.5
        df.to_parquet(tampered / "wdi_current_lcu.parquet", index=False)

        report_path = base / "compare_report.json"
        diff = run_cli(
            COMPARE, "--reference", out, "--actual", tampered,
            "--tables", "wdi_current_lcu", "--report", report_path)
        assert diff.returncode == 1
        assert "DIFF wdi_current_lcu.parquet" in diff.stdout
        assert "gdp_value" in diff.stdout and "AAA" in diff.stdout
        assert "expected" in diff.stdout and "actual" in diff.stdout
        creport = json.loads(report_path.read_text(encoding="utf-8"))
        assert creport["passed"] is False and creport["total_differences"] > 0

        pv = run_cli(
            VERIFY, "--root", paths["root"], "--catalog", paths["catalog"],
            "--wdi-clean", paths["wdi"], "--out", tampered)
        assert pv.returncode != 0
        vreport = json.loads((tampered / "verification.json").read_text(encoding="utf-8"))
        assert vreport["result"] == "FAIL"
        assert vreport.get("errors") and any("wdi_current_lcu" in e for e in vreport["errors"])

        # CSV-only tampering is caught by the CSV comparison path too.
        csv_tampered = base / "csv_tampered"
        shutil.copytree(out, csv_tampered)
        csv_path = csv_tampered / "wdi_2021_constant_ppp.csv"
        text = csv_path.read_text(encoding="utf-8-sig")
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if "AAA,AAA,Synthetic A,1992," in line:
                cells = line.split(",")
                cells[4] = str(float(cells[4]) + 2.0)
                lines[i] = ",".join(cells)
                break
        csv_path.write_text("\ufeff" + "\n".join(lines) + "\n", encoding="utf-8")
        diff_csv = run_cli(
            COMPARE, "--reference", out, "--actual", csv_tampered,
            "--tables", "wdi_2021_constant_ppp")
        assert diff_csv.returncode == 1
        assert "DIFF wdi_2021_constant_ppp.csv" in diff_csv.stdout
        assert "gdp_value" in diff_csv.stdout


def test_output_safety_catalog_errors_and_repository_hygiene():
    with tempfile.TemporaryDirectory(prefix="ct_safe_") as tmp:
        base = Path(tmp)
        paths = make_inputs(base, with_unsd=False)
        # Output inside the code repository must be refused before creation.
        forbidden = REPO / "never_create_country_tables_test_out"
        p = run_cli(
            BUILD, "--root", paths["root"], "--catalog", paths["catalog"],
            "--wdi-clean", paths["wdi"], "--out", forbidden)
        assert p.returncode != 0
        assert "refusing output inside the code repository" in p.stderr
        assert not forbidden.exists()
        # Non-empty arbitrary directory without marker must be refused.
        junk = base / "junk"
        junk.mkdir()
        (junk / "keep.txt").write_text("do not overwrite", encoding="utf-8")
        pj = run_cli(
            BUILD, "--root", paths["root"], "--catalog", paths["catalog"],
            "--wdi-clean", paths["wdi"], "--out", junk)
        assert pj.returncode != 0
        assert "marker" in pj.stderr
        assert (junk / "keep.txt").read_text(encoding="utf-8") == "do not overwrite"
        # Duplicate catalog keys are rejected.
        bad_cat = base / "bad_catalog.csv"
        bad_cat.write_text(
            "entity_key,iso3,wb_code,un_code,name_en\n"
            "AAA,AAA,AAA,090,Synthetic A\n"
            "AAA,AAA,BBB,902,Synthetic B\n", encoding="utf-8")
        pd_ = run_cli(
            BUILD, "--root", paths["root"], "--catalog", bad_cat,
            "--wdi-clean", paths["wdi"], "--out", base / "out_bad")
        assert pd_.returncode != 0
        assert "duplicate entity_key" in pd_.stderr

    # Repository hygiene: only code/docs under this package; no data or local
    # absolute workspace paths.
    package_files = sorted(
        list(CT_DIR.glob("**/*")) + list((REPO / "tests" / "country_tables").glob("**/*"))
        + [REPO / "docs" / "country-tables.md"])
    package_files = [p for p in package_files if p.is_file() and "__pycache__" not in p.parts]
    assert package_files, "expected new country-table files"
    assert {p.suffix for p in package_files} <= {".py", ".md"}
    forbidden_tokens = [
        "04_" + "GDP" + "\u9762\u677f",
        "96_" + "country_tables",
        "90_" + "release",
        "92_" + "catalog",
        "F:" + "/", "F:" + "\\",
        "\u5730\u7406\u6240",
        "P" + "=",
    ]
    for path in package_files:
        text = path.read_text(encoding="utf-8")
        assert not any(tok in text for tok in forbidden_tokens), (
            f"forbidden internal path token in {path}")
        # No Windows drive-letter absolute paths.
        assert not any(
            len(line) > 2 and line[1] == ":" and line[2] in "/\\"
            for line in text.splitlines()
        ), f"absolute drive path in {path}"
        # No embedded parquet/csv data files in the code directories.
        assert path.suffix not in {".parquet", ".csv", ".json"}
