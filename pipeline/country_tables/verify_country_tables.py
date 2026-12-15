#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Independent verification of built national annual wide tables.

Checks are recomputed from the user-supplied cleaned source tables and entity
catalog rather than from the builder's intermediate objects.  The verifier
checks the full entity-year grid, values and missingness, status/flags,
metadata linkage, CSV/Parquet agreement, derived flags, residuals and four
negative/tamper tests, then writes verification.json.

Run with:
  python -I -B pipeline/country_tables/verify_country_tables.py \
      --root WORK --catalog CATALOG.csv --wdi-clean WDI.parquet \
      --out WORK/out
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
    parser.add_argument("--root", type=Path, default=None)
    parser.add_argument("--catalog", type=Path, default=None)
    parser.add_argument("--wdi-clean", type=Path, default=None)
    parser.add_argument("--unsd-clean", type=Path, default=None)
    parser.add_argument("--out", "--out-dir", dest="out", type=Path, required=True,
                        help="directory containing built tables (and default report path)")
    parser.add_argument("--report", type=Path, default=None,
                        help="optional verification report path outside the repository")
    parser.add_argument("--sources", default="auto",
                        choices=["auto", "wdi", "unsd", "all", "wdi,unsd", "unsd,wdi"],
                        help="tables to verify (default: auto-detect built tables)")
    parser.add_argument("--wdi-only", action="store_true")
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


def _resolve_clean_for_tables(args: argparse.Namespace, root: Path,
                              tables: list[str]) -> dict[str, Path]:
    groups = [g for g in ("wdi", "unsd") if any(cc.TABLES[t]["group"] == g for t in tables)]
    out: dict[str, Path] = {}
    for group in groups:
        explicit = args.wdi_clean if group == "wdi" else args.unsd_clean
        out[group] = cc.resolve_clean_path(
            explicit, root, group, required=True, option_name=f"--{group}-clean")
    return out


def _flag_is(series: pd.Series, truthy: bool) -> pd.Series:
    tokens = cc.TRUTHY if truthy else cc.FALSY

    def one(v) -> bool:
        if pd.isna(v):
            return False
        return str(v).strip().lower() in tokens
    return series.map(one).astype(bool)


def _expected_from_clean(clean_path: Path, table_name: str, catalog: pd.DataFrame,
                         clean_sha: str) -> pd.DataFrame:
    cfg = cc.TABLES[table_name]
    raw = cc.read_clean_parquet(clean_path)
    mapping = catalog[["entity_key", cfg["code_column"]]].copy()
    mapping.columns = ["entity_key", "code"]
    mapping["code"] = mapping["code"].map(cc.norm_code)
    mapping = mapping[mapping["code"].ne("")].copy()
    assert mapping["code"].is_unique, "catalog source-code mapping is not unique"
    a = raw.copy()
    a["code"] = a["source_geo_code"].map(cc.norm_code)
    a = a.merge(mapping, on="code", how="inner", validate="many_to_one")
    level = pd.to_numeric(a["level"], errors="coerce")
    year = pd.to_numeric(a["year"], errors="coerce")
    a = a[
        level.eq(0)
        & _flag_is(a["is_whole_country"], True)
        & _flag_is(a["is_historical"], False)
        & year.between(cc.MIN_YEAR, cc.MAX_YEAR)
        & a["price"].astype(str).eq(cfg["price"])
        & a["unit"].astype(str).eq(cfg["unit"])
        & ~cc.forecast_mask(a)
    ].copy()
    a["year"] = pd.to_numeric(a["year"]).astype("int64")
    a["source_file_sha256"] = clean_sha
    a["status_class"] = cc.assign_status_class(a)
    return a


def verify(args: argparse.Namespace) -> dict:
    root = cc.resolve_root(args.root)
    out_dir = Path(args.out).expanduser().resolve()
    if not out_dir.is_dir():
        raise FileNotFoundError(f"tables directory not found: {out_dir}")
    tables = _select_tables(args, out_dir)
    catalog_path = cc.resolve_catalog_path(args.catalog, root)
    catalog = cc.read_catalog(catalog_path)
    clean_paths = _resolve_clean_for_tables(args, root, tables)

    report_path = (Path(args.report).expanduser().resolve()
                   if args.report is not None else (out_dir / "verification.json"))
    report_path = cc.validate_report_path(report_path)

    meta = pd.read_csv(out_dir / "metadata_dictionary.csv", dtype=str,
                       keep_default_na=False).set_index("metadata_id", verify_integrity=True)
    base = catalog[["entity_key"]].merge(
        pd.DataFrame({"year": list(cc.YEARS)}), how="cross")
    expected_rows = len(base)

    def check(got: pd.DataFrame, expected: pd.DataFrame, col: str) -> None:
        assert len(got) == expected_rows, "grid row count mismatch"
        assert not got.duplicated(["entity_key", "year"]).any(), "grid uniqueness"
        m = (
            base.merge(got[["entity_key", "year", col]], on=["entity_key", "year"],
                       how="left", validate="one_to_one")
            .merge(expected, on=["entity_key", "year"], how="left", validate="one_to_one")
        )
        assert np.array_equal(m[col].isna(), m["expected"].isna()), "missing mismatch " + col
        assert np.array_equal(
            m[col].fillna(0).to_numpy(), m["expected"].fillna(0).to_numpy()
        ), "value mismatch " + col

    result: dict[str, dict] = {}
    negatives: list[str] = []
    errors: list[str] = []
    for table_name in tables:
        try:
            cfg = cc.TABLES[table_name]
            clean_path = clean_paths[cfg["group"]]
            clean_sha = cc.sha256_file(clean_path)
            a = _expected_from_clean(clean_path, table_name, catalog, clean_sha)
            inds = list(cfg["indicators"])

            got = pd.read_parquet(out_dir / f"{table_name}.parquet")
            csv = pd.read_csv(out_dir / f"{table_name}.csv", float_precision="round_trip")
            assert got.columns.tolist() == csv.columns.tolist() and len(csv) == len(got), \
                "CSV/Parquet schema or row-count mismatch"
            for col in got.columns:
                if pd.api.types.is_numeric_dtype(got[col]) and not pd.api.types.is_bool_dtype(got[col]):
                    assert (
                        np.array_equal(got[col].fillna(0).to_numpy(), csv[col].fillna(0).to_numpy())
                        and np.array_equal(got[col].isna(), csv[col].isna())
                    ), (table_name, col, "csv")
                else:
                    assert got[col].fillna("").astype(str).equals(
                        csv[col].fillna("").astype(str)), (table_name, col, "csv")

            for label, measure, sector in inds:
                part = a[
                    a["measure"].astype(str).eq(measure)
                    & a["sector"].astype(str).eq(sector)
                ].copy()
                assert not part.duplicated(["entity_key", "year"]).any(), \
                    f"{table_name} {label} duplicate clean rows"
                expected = part[["entity_key", "year", "value"]].rename(
                    columns={"value": "expected"})
                check(got, expected, label + "_value")

                joined = got[[
                    "entity_key", "year", label + "_status", label + "_status_class",
                    label + "_metadata_id", label + "_value_flag",
                ]].merge(part, on=["entity_key", "year"], how="inner", validate="one_to_one")
                assert (joined[label + "_status"] == joined["status"]).all(), \
                    f"{table_name} {label} status mismatch"
                assert (joined[label + "_status_class"] == joined["status_class"]).all(), \
                    f"{table_name} {label} status_class mismatch"
                assert (joined[label + "_value_flag"] == np.where(
                    joined["value"].eq(0), "zero",
                    np.where(joined["value"].lt(0), "negative", "positive"))).all(), \
                    f"{table_name} {label} value_flag mismatch"

                md = meta.reindex(joined[label + "_metadata_id"])
                assert md.index.notna().all() and md["source_geo_code"].notna().all(), \
                    f"{table_name} {label} metadata ids not found"
                assert (md["source"] == cfg["source_name"]).all(), \
                    f"{table_name} {label} metadata source mismatch"
                assert (md["license_status"] == cfg["license_status"]).all(), \
                    f"{table_name} {label} metadata license status mismatch"
                for c in cc.METADATA_FIELDS:
                    left = md[c].fillna("").astype(str)
                    right = joined[c].fillna("").astype(str)
                    if c == "scale":
                        left = left.map(cc.normalize_scale)
                        right = right.map(cc.normalize_scale)
                    assert np.array_equal(left.to_numpy(), right.to_numpy()), \
                        (table_name, label, c)

                if not negatives and len(expected):
                    changed = got.copy()
                    idx = changed[label + "_value"].first_valid_index()
                    changed.loc[idx, label + "_value"] += 1
                    missing = got.copy()
                    missing.loc[idx, label + "_value"] = np.nan
                    duplicate = got.copy()
                    duplicate.loc[1, ["entity_key", "year"]] = duplicate.loc[
                        0, ["entity_key", "year"]].values
                    wrong = part.copy()
                    wrong["unit"] = "wrong_unit"
                    wrong = wrong[wrong["unit"] == cfg["unit"]][
                        ["entity_key", "year", "value"]].rename(columns={"value": "expected"})
                    for test, bad, exp in [
                        ("value_tamper", changed, expected),
                        ("missing_tamper", missing, expected),
                        ("duplicate_key", duplicate, expected),
                        ("wrong_unit", got, wrong),
                    ]:
                        try:
                            check(bad, exp, label + "_value")
                        except AssertionError:
                            negatives.append(test)
                        else:
                            raise AssertionError("negative test failed " + test)

            vals = [f"{x[0]}_value" for x in inds]
            az = got[vals].notna().any(axis=1) & got[vals].fillna(0).eq(0).all(axis=1)
            assert got["all_zero_group"].equals(az), "all_zero_group mismatch"
            assert got["valid_gdp"].equals(got["gdp_value"].gt(0) & ~az), "valid_gdp mismatch"
            if "gva_a_value" in got.columns:
                v = got[["gva_a_value", "gva_i_value", "gva_s_value"]]
                complete = v.notna().all(axis=1)
                zeros = complete & v.eq(0).all(axis=1)
                assert got["all_zero_ais"].equals(zeros), "all_zero_ais mismatch"
                assert got["valid_ais"].equals(complete & ~zeros), "valid_ais mismatch"
            if table_name == "un_current_usd":
                for x, y in [
                    ("gdp_minus_gva", got["gdp_value"] - got["gva_total_value"]),
                    ("gva_minus_ais", got["gva_total_value"] - got[
                        ["gva_a_value", "gva_i_value", "gva_s_value"]].sum(
                            axis=1, min_count=3)),
                ]:
                    assert np.array_equal(got[x].isna(), y.isna()), f"{x} missing mismatch"
                    assert np.array_equal(got[x].fillna(0), y.fillna(0)), f"{x} value mismatch"

            result[table_name] = {
                "rows": int(len(got)),
                "year_min": int(got["year"].min()),
                "year_max": int(got["year"].max()),
                "valid_gdp": int(got["valid_gdp"].sum()),
                "reported_by_indicator": {
                    x[0]: int(got[x[0] + "_value"].notna().sum()) for x in inds
                },
            }
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{table_name}: {exc}")

    report = {
        "result": "PASS" if not errors else "FAIL",
        "method": (
            "independent clean join using entity catalog source codes; full grid values "
            "and missingness, metadata, CSV/Parquet, flags and residuals"),
        "negative_tests_detected": negatives,
        "tables": result,
    }
    if errors:
        report["errors"] = errors
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        report = verify(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0 if report.get("result") == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
