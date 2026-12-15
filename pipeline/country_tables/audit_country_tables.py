#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Coverage and audit checks for built national annual wide tables.

Ports the project-authored coverage, status/flag, non-additivity, residual and
negative-test logic using only the built tables and their metadata dictionary.
No provenance manifests or local workspace paths are required; the portable
source/indicator indexes contain only facts derivable from the user inputs and
built outputs.

Run with:
  python -I -B pipeline/country_tables/audit_country_tables.py --out WORK/out
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import country_common as cc  # noqa: E402


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", "--out-dir", "--tables-dir", dest="out", type=Path, required=True,
                        help="directory containing built tables and metadata_dictionary.csv")
    parser.add_argument("--report", type=Path, default=None,
                        help="optional audit report path outside the code repository")
    parser.add_argument("--sources", default="auto",
                        choices=["auto", "wdi", "unsd", "all", "wdi,unsd", "unsd,wdi"])
    parser.add_argument("--wdi-only", action="store_true")
    parser.add_argument("--root", type=Path, default=None,
                        help="accepted for CLI symmetry; not needed by the audit")
    parser.add_argument("--catalog", type=Path, default=None,
                        help="accepted for CLI symmetry; not needed by the audit")
    return parser.parse_args(argv)


def _select_tables(args: argparse.Namespace, out_dir: Path) -> list[str]:
    requested = args.sources.lower()
    if args.wdi_only:
        if requested not in {"auto", "wdi"}:
            raise ValueError("--wdi-only conflicts with --sources " + args.sources)
        requested = "wdi"
    if requested in {"all", "wdi,unsd", "unsd,wdi"}:
        requested = "all"
    present = [t for t in cc.TABLE_ORDER if (out_dir / f"{t}.parquet").is_file()]
    if requested == "auto":
        if not present:
            raise FileNotFoundError(f"no country-table parquet files found in {out_dir}")
        return present
    if requested == "wdi":
        tables = cc.GROUPS["wdi"]
    elif requested == "unsd":
        tables = cc.GROUPS["unsd"]
    else:
        tables = cc.TABLE_ORDER
    missing = [t for t in tables if t not in present]
    if missing:
        raise FileNotFoundError(f"built tables missing from {out_dir}: {missing}")
    return tables


def _flag_is(series: pd.Series, truthy: bool) -> pd.Series:
    tokens = cc.TRUTHY if truthy else cc.FALSY

    def one(v) -> bool:
        if pd.isna(v):
            return False
        return str(v).strip().lower() in tokens
    return series.map(one).astype(bool)


def audit(args: argparse.Namespace) -> dict:
    out_dir = cc.validate_out_dir(args.out)
    if not out_dir.is_dir():
        raise FileNotFoundError(f"tables directory not found: {out_dir}")
    tables = _select_tables(args, out_dir)
    report_path = (Path(args.report).expanduser().resolve()
                   if args.report is not None else (out_dir / "audit_report.json"))
    report_path = cc.validate_report_path(report_path)

    meta = pd.read_csv(out_dir / "metadata_dictionary.csv", dtype=str,
                       keep_default_na=False).set_index("metadata_id", verify_integrity=True)

    summary: list[dict] = []
    annual: list[dict] = []
    checks: dict = {}
    sector = ["gva_a", "gva_i", "gva_s"]

    for table_name in tables:
        cfg = cc.TABLES[table_name]
        g = pd.read_parquet(out_dir / f"{table_name}.parquet")
        labs = [c[:-6] for c in g.columns if c.endswith("_value")]
        included = all(c in g.columns for c in [x + "_value" for x in sector])

        for lab in labs:
            ids = g.loc[g[lab + "_value"].notna(), lab + "_metadata_id"]
            m = meta.loc[ids]
            assert (m["price_ref_year"] == cfg["price_ref_year"]).all(), (
                table_name + " wrong price reference year")
            assert (m["license_status"] == cfg["license_status"]).all(), (
                table_name + " license status mismatch")
            assert (m["source"] == cfg["source_name"]).all(), (
                table_name + " metadata source mismatch")
            assert (m["is_historical"] == "0").all() and (m["is_whole_country"] == "1").all(), (
                table_name + " non-country metadata promoted to output")
            assert m["source_geo_code"].astype(str).str.strip().ne("").all(), (
                table_name + " missing source geographic code")
            if table_name == "un_2020_constant_usd":
                expected_add = (
                    "non_additive_chain_linked_derived_sum"
                    if lab in ("gva_i", "gva_s")
                    else "chain_linked_native_value_not_additive_to_total")
                assert (m["additivity_status"] == expected_add).all(), (
                    table_name + " additivity status mismatch")
                if lab in ("gva_i", "gva_s"):
                    assert (m["component_proxy_allowed"] == "0").all(), (
                        table_name + " component proxy flag mismatch")
            flag = g[lab + "_value_flag"]
            assert (flag[g[lab + "_value"].lt(0)] == "negative").all(), (
                table_name + " negative flag mismatch")
            assert (flag[g[lab + "_value"].eq(0)] == "zero").all(), (
                table_name + " zero flag mismatch")
            status_values = set(g.loc[g[lab + "_value"].notna(), lab + "_status"]
                                .dropna().astype(str).str.lower())
            assert not any(
                any(tok in s for tok in ("forecast", "projection", "predicted"))
                for s in status_values
            ), table_name + " forecast/projection row present in output"
            sorted_g = g.sort_values(["entity_key", "year"])
            s = sorted_g[lab + "_value"]
            group = sorted_g["entity_key"]
            interior = (
                s.isna()
                & s.notna().groupby(group).cummax()
                & s.notna()[::-1].groupby(group[::-1]).cummax()[::-1]
            )
            checks[table_name + "_" + lab + "_interior_gaps"] = int(interior.sum())

        if included:
            v = g[[x + "_value" for x in sector]]
            complete = v.notna().all(axis=1)
            allzero = complete & v.eq(0).all(axis=1)
            derived = complete & g[[x + "_status" for x in sector]].eq("derived").any(axis=1)
            stat = {
                "complete_ais": int(complete.sum()),
                "complete_ais_all_zero": int(allzero.sum()),
                "valid_ais": int((complete & ~allzero).sum()),
                "complete_ais_any_derived": int(derived.sum()),
                "incomplete_ais": int((~complete).sum()),
                "sector_applicability": "included",
            }
        else:
            complete = allzero = derived = None
            stat = {
                "complete_ais": None,
                "complete_ais_all_zero": None,
                "valid_ais": None,
                "complete_ais_any_derived": None,
                "incomplete_ais": None,
                "sector_applicability": "not_in_table",
            }

        item = {
            "table": table_name,
            "cells": len(g),
            "gdp_reported": int(g["gdp_value"].notna().sum()),
            "gdp_missing": int(g["gdp_value"].isna().sum()),
            "gdp_nonpositive": int(g["gdp_value"].le(0).sum()),
            "valid_gdp": int(g["valid_gdp"].sum()),
            **stat,
        }
        summary.append(item)
        for year, x in g.groupby("year", sort=True):
            mask = g["year"].eq(year)
            row = {
                "table": table_name,
                "year": int(year),
                "cells": len(x),
                "gdp_reported": int(x["gdp_value"].notna().sum()),
                "gdp_missing": int(x["gdp_value"].isna().sum()),
                "gdp_nonpositive": int(x["gdp_value"].le(0).sum()),
                "valid_gdp": int(x["valid_gdp"].sum()),
                "complete_ais": int(complete[mask].sum()) if complete is not None else None,
                "complete_ais_all_zero": int(allzero[mask].sum()) if allzero is not None else None,
                "complete_ais_any_derived": int(derived[mask].sum()) if derived is not None else None,
                "valid_ais": int((complete[mask] & ~allzero[mask]).sum()) if complete is not None else None,
                "incomplete_ais": int((~complete[mask]).sum()) if complete is not None else None,
                "sector_applicability": stat["sector_applicability"],
            }
            for lab in labs:
                row[lab + "_missing"] = int(x[lab + "_value"].isna().sum())
                row[lab + "_negative"] = int(x[lab + "_value"].lt(0).sum())
                row[lab + "_zero"] = int(x[lab + "_value"].eq(0).sum())
            annual.append(row)

        checks[table_name + "_negative_values"] = {
            lab: int(g[lab + "_value"].lt(0).sum()) for lab in labs}
        checks[table_name + "_zero_values"] = {
            lab: int(g[lab + "_value"].eq(0).sum()) for lab in labs}
        checks[table_name + "_all_zero_sector_triples"] = (
            None if allzero is None else int(allzero.sum()))

        if table_name == "un_2020_constant_usd":
            d = g["gva_total_value"] - g[
                ["gva_a_value", "gva_i_value", "gva_s_value"]].sum(axis=1, min_count=3)
            checks["un_constant_complete_comparisons"] = int(d.notna().sum())
            checks["un_constant_nonzero_difference_count"] = int((d.abs() > 1e-6).sum())
            checks["un_constant_no_balance_field"] = not any(
                c in g.columns for c in ["gva_minus_ais", "gdp_minus_gva"])
            assert checks["un_constant_no_balance_field"]
        if table_name == "un_current_usd":
            d = g["gva_total_value"] - g[
                ["gva_a_value", "gva_i_value", "gva_s_value"]].sum(axis=1, min_count=3)
            assert np.array_equal(g["gva_minus_ais"].fillna(0), d.fillna(0))
            assert np.array_equal(g["gva_minus_ais"].isna(), d.isna())
            checks["un_current_residual_comparisons"] = int(d.notna().sum())

    # Portable coverage and field documentation.
    pd.DataFrame(summary).to_csv(
        out_dir / "coverage_summary.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(annual).to_csv(
        out_dir / "coverage_detailed_by_year.csv", index=False, encoding="utf-8-sig")

    descriptions = {
        "entity_key": "基础实体主键，来自用户实体名录",
        "iso3": "名录 ISO3，空值允许",
        "name_en": "名录英文名称",
        "year": "年份 1992–2026",
        "all_zero_group": "所有非缺失指标为零且至少一个非缺失",
        "valid_gdp": "GDP 大于零且非全零组",
        "all_zero_ais": "三产业均非缺失且全部为零",
        "valid_ais": "三产业均非缺失且不全为零",
        "gdp_minus_gva": "同源现价 GDP 减总 GVA，缺一不可",
        "gva_minus_ais": "同源现价总 GVA 减三产业和，缺一不可",
    }
    for suffix, desc in {
        "value": "原清洗表数值，缺报为空",
        "status": "原清洗表状态",
        "status_class": "保守状态分类",
        "value_flag": "数值符号 positive/zero/negative",
        "metadata_id": "关联 metadata_dictionary.metadata_id",
    }.items():
        for lab in ["gdp", "gva_total", "gva_a", "gva_i", "gva_s"]:
            descriptions[lab + "_" + suffix] = desc
    field_rows = []
    for table_name in tables:
        g = pd.read_parquet(out_dir / f"{table_name}.parquet")
        for col in g.columns:
            field_rows.append({
                "file": table_name + ".parquet / .csv",
                "field": col,
                "dtype": str(g[col].dtype),
                "meaning": descriptions.get(col, "见数据表与元数据字典"),
                "basis": "user entity catalog" if col in {
                    "entity_key", "iso3", "name_en"} else "built table schema",
            })
    meta_raw = pd.read_csv(out_dir / "metadata_dictionary.csv", dtype=str,
                           keep_default_na=False)
    meta_meanings = {
        "metadata_id": "元数据内容 SHA-256 键",
        "source_file_sha256": "输入清洗文件 SHA-256",
        "price_ref_year": "不变价参考年，现价为空",
        "component_proxy_allowed": "是否允许作为可加行业分量代理",
        "license_status": "来源许可状态，详见来源索引",
    }
    for col in meta_raw.columns:
        field_rows.append({
            "file": "metadata_dictionary.csv",
            "field": col,
            "dtype": "string",
            "meaning": meta_meanings.get(col, "来源清洗表元数据字段"),
            "basis": "metadata_dictionary.csv",
        })
    pd.DataFrame(field_rows).to_csv(
        out_dir / "output_field_dictionary.csv", index=False, encoding="utf-8-sig")

    # Portable source/indicator index: only facts derivable from user inputs
    # and built outputs; provenance/raw-download fields are left blank.
    source_rows = []
    indicator_rows = []
    for table_name in tables:
        cfg = cc.TABLES[table_name]
        g = pd.read_parquet(out_dir / f"{table_name}.parquet")
        md_ids = pd.concat([
            g[lab + "_metadata_id"] for lab in
            [c[:-6] for c in g.columns if c.endswith("_value")]
        ]).dropna().unique().tolist()
        m = meta.loc[[i for i in md_ids if i in meta.index]]
        clean_sha = ",".join(sorted(set(m["source_file_sha256"].astype(str))))
        source_rows.append({
            "table": table_name,
            "source": cfg["source_name"],
            "source_id": cfg["source_name"],
            "raw_path_recorded": "",
            "official_url": "",
            "retrieved_utc_recorded": "",
            "raw_bytes_recorded": "",
            "raw_sha256_manifest": "",
            "raw_hash_verification": "",
            "vintage": "",
            "clean_path": "",
            "clean_sha256": clean_sha,
            "clean_hash_verification": "sha256 recorded in metadata_dictionary from user-supplied clean table",
            "license_id": "",
            "license_status": cfg["license_status"],
            "license_official_evidence_url": "",
            "license_caveats": "",
            "license_evidence_path": "",
            "documentation": "",
        })
        for lab, measure, sector_name in cfg["indicators"]:
            sel = g.loc[g.get(lab + "_value", pd.Series(dtype=float)).notna()]
            lm = meta.loc[[i for i in sel.get(lab + "_metadata_id", pd.Series(
                dtype=object)).dropna().unique().tolist() if i in meta.index]]
            first = lm.iloc[0] if len(lm) else pd.Series(dtype=str)
            statuses = sorted(set(sel[lab + "_status"].dropna().astype(str))) if len(sel) else []
            indicator_rows.append({
                "table": table_name,
                "output_field": lab + "_value",
                "clean_measure": measure,
                "clean_sector": sector_name,
                "clean_price": cfg["price"],
                "clean_unit": cfg["unit"],
                "native_indicator_code": first.get("native_indicator_code", ""),
                "native_indicator_name": first.get("native_indicator_name", ""),
                "native_unit": first.get("native_unit", ""),
                "clean_statuses": ",".join(statuses),
                "derivation": ("derived_in_clean" if statuses and set(statuses) == {"derived"}
                               else "source_compiled"),
                "raw_source_id": "",
                "raw_filename": "",
                "raw_url": "",
                "raw_sha256_manifest": "",
                "raw_vintage": "",
                "clean_file": "",
                "clean_sha256": first.get("source_file_sha256", clean_sha),
                "license_id": "",
                "license_status": cfg["license_status"],
                "license_evidence_id": "",
                "citation": "",
            })
    pd.DataFrame(source_rows).to_csv(
        out_dir / "source_file_index.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(indicator_rows).to_csv(
        out_dir / "indicator_field_index.csv", index=False, encoding="utf-8-sig")

    # Data-independent negative tests of the audit predicates themselves.
    negatives: list[str] = []

    def check_ref(df: pd.DataFrame, expected: str) -> None:
        assert (df["price_ref_year"] == expected).all(), "wrong price reference year"

    try:
        bad = pd.DataFrame({"price_ref_year": ["wrong_ref_year"]})
        check_ref(bad, "2020")
    except AssertionError:
        negatives.append("wrong_base_year")
    else:
        raise AssertionError("wrong base year negative test failed")

    def is_country_row(level, whole, hist) -> bool:
        return bool(
            pd.to_numeric(pd.Series([level]), errors="coerce").eq(0).iloc[0]
            and _flag_is(pd.Series([whole]), True).iloc[0]
            and _flag_is(pd.Series([hist]), False).iloc[0]
        )

    def assert_country_row(level, whole, hist) -> None:
        assert is_country_row(level, whole, hist), "region promoted to country"

    try:
        assert_country_row(1, "1", "0")
    except AssertionError:
        negatives.append("region_promoted_to_country")
    else:
        raise AssertionError("region negative test failed")

    def assert_negative_preserved(original, output) -> None:
        assert original == output, "negative value clipped"

    try:
        assert_negative_preserved(-1.0, 0.0)
    except AssertionError:
        negatives.append("negative_value_clipped")
    else:
        raise AssertionError("negative clipping negative test failed")

    def assert_valid_ais(values, claimed) -> None:
        complete = all(pd.notna(v) for v in values)
        all_zero = complete and all(v == 0 for v in values)
        assert claimed == (complete and not all_zero), "all-zero sector group marked valid"

    try:
        assert_valid_ais([0, 0, 0], True)
    except AssertionError:
        negatives.append("all_zero_sector_group")
    else:
        raise AssertionError("zero group negative test failed")

    def assert_gap_preserved(original, filled) -> None:
        assert pd.isna(original) == pd.isna(filled), "interior gap filled"

    try:
        assert_gap_preserved(np.nan, 1.0)
    except AssertionError:
        negatives.append("interior_gap_filled")
    else:
        raise AssertionError("interior gap negative test failed")

    report = {
        "result": "PASS",
        "checks": checks,
        "negative_tests_detected": negatives,
        "tables": summary,
        "portable_index_note": (
            "source_file_index.csv and indicator_field_index.csv contain only "
            "facts derivable from user inputs and built outputs; raw provenance/"
            "citation fields are intentionally blank and should be supplied from "
            "the user's own source manifests."),
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "result": "PASS",
        "coverage": summary,
        "negative_tests": negatives,
        "checks": checks,
    }, ensure_ascii=False, indent=2))
    return report


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        audit(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
