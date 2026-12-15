#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compare rebuilt national annual wide tables with a reference directory.

Reports row counts, key alignment, schema differences, value/field mismatches
and CSV/Parquet mismatches, printing concrete sample differences.  Also
compares metadata_dictionary.csv and coverage_by_year.csv when present in the
reference directory, and optionally audit artifacts.

Run with:
  python -I -B pipeline/country_tables/compare_country_tables.py \
      --reference REF_DIR --actual WORK/out --report WORK/compare.json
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
    parser.add_argument("--reference", type=Path, required=True,
                        help="reference output directory")
    parser.add_argument("--actual", type=Path, required=True,
                        help="rebuilt output directory to check")
    parser.add_argument("--tables", nargs="+", default=None,
                        help="optional explicit table names")
    parser.add_argument("--sources", default="auto",
                        choices=["auto", "wdi", "unsd", "all", "wdi,unsd", "unsd,wdi"])
    parser.add_argument("--include-audit", action="store_true",
                        help="also compare audit coverage files/checks when present")
    parser.add_argument("--report", type=Path, default=None,
                        help="optional JSON report path outside the code repository")
    parser.add_argument("--max-diffs", type=int, default=10,
                        help="maximum sample differences printed per artifact (default: 10)")
    return parser.parse_args(argv)


def _select_tables(args: argparse.Namespace, ref_dir: Path) -> list[str]:
    if args.tables:
        bad = [t for t in args.tables if t not in cc.TABLES]
        if bad:
            raise ValueError(f"unknown table names: {bad}")
        return list(args.tables)
    requested = args.sources.lower()
    if requested in {"all", "wdi,unsd", "unsd,wdi"}:
        requested = "all"
    if requested == "auto":
        tables = [
            t for t in cc.TABLE_ORDER
            if (ref_dir / f"{t}.parquet").is_file() or (ref_dir / f"{t}.csv").is_file()
        ]
        if not tables:
            raise FileNotFoundError(f"no country-table files found in reference dir {ref_dir}")
        return tables
    if requested == "wdi":
        return list(cc.GROUPS["wdi"])
    if requested == "unsd":
        return list(cc.GROUPS["unsd"])
    return list(cc.TABLE_ORDER)


def _key_text(row: pd.Series, keys: list[str]) -> str:
    return ",".join(f"{k}={row[k]}" for k in keys)


def _value_text(value) -> str:
    try:
        if pd.isna(value):
            return "NaN"
    except (TypeError, ValueError):
        pass
    return repr(value.item() if hasattr(value, "item") else value)


def _diff_mask(a: pd.Series, b: pd.Series) -> np.ndarray:
    a = a.reset_index(drop=True)
    b = b.reset_index(drop=True)
    numeric = (
        pd.api.types.is_numeric_dtype(a) and pd.api.types.is_numeric_dtype(b)
        and not pd.api.types.is_bool_dtype(a) and not pd.api.types.is_bool_dtype(b)
    )
    if numeric:
        both_na = a.isna() & b.isna()
        equal = a.eq(b).fillna(False).astype(bool)
        return ~(both_na | equal).to_numpy()
    aa = a.astype(object)
    bb = b.astype(object)
    out = []
    for x, y in zip(aa, bb):
        xna = bool(pd.isna(x))
        yna = bool(pd.isna(y))
        if xna or yna:
            out.append(not (xna and yna))
        elif x == y:
            out.append(False)
        else:
            out.append(str(x) != str(y))
    return np.asarray(out, dtype=bool)


def compare_frames(ref: pd.DataFrame, act: pd.DataFrame, keys: list[str],
                   label: str, max_diffs: int) -> dict:
    info = {
        "label": label,
        "reference_rows": int(len(ref)),
        "actual_rows": int(len(act)),
        "reference_columns": list(ref.columns),
        "actual_columns": list(act.columns),
        "differences": 0,
        "samples": [],
        "field_mismatch_counts": {},
    }
    samples_left = max_diffs

    def add_sample(kind: str, **kw) -> None:
        nonlocal samples_left
        if samples_left > 0:
            item = {"kind": kind, **kw}
            info["samples"].append(item)
            samples_left -= 1

    missing_required = [k for k in keys if k not in ref.columns or k not in act.columns]
    if missing_required:
        info["differences"] += len(missing_required)
        add_sample("missing_key_column", columns=missing_required)
        return info
    missing_cols = [c for c in ref.columns if c not in act.columns]
    extra_cols = [c for c in act.columns if c not in ref.columns]
    if missing_cols:
        info["differences"] += len(missing_cols)
        info["missing_columns"] = missing_cols
        add_sample("missing_columns", columns=missing_cols)
    if extra_cols:
        info["differences"] += len(extra_cols)
        info["extra_columns"] = extra_cols
        add_sample("extra_columns", columns=extra_cols)
    if not missing_cols and not extra_cols and list(ref.columns) != list(act.columns):
        info["differences"] += 1
        add_sample("column_order", expected=list(ref.columns), actual=list(act.columns))

    ref_dups = int(ref.duplicated(keys).sum())
    act_dups = int(act.duplicated(keys).sum())
    if ref_dups:
        info["differences"] += ref_dups
        add_sample("reference_duplicate_keys", count=ref_dups)
    if act_dups:
        info["differences"] += act_dups
        add_sample("actual_duplicate_keys", count=act_dups)
    # Report missing/extra unique keys even when duplicates exist, so dropping
    # one key and duplicating another (equal row count) cannot cancel out.
    ref_key_index = pd.MultiIndex.from_frame(ref[keys])
    act_key_index = pd.MultiIndex.from_frame(act[keys])
    missing_unique = ref_key_index.unique().difference(act_key_index.unique())
    extra_unique = act_key_index.unique().difference(ref_key_index.unique())
    if len(missing_unique):
        info["differences"] += int(len(missing_unique))
        for key in list(missing_unique)[:max(0, samples_left)]:
            add_sample("missing_key", key=str(tuple(key)))
    if len(extra_unique):
        info["differences"] += int(len(extra_unique))
        for key in list(extra_unique)[:max(0, samples_left)]:
            add_sample("extra_key", key=str(tuple(key)))
    if ref_dups or act_dups:
        return info

    ref_idx = ref.set_index(keys)
    act_idx = act.set_index(keys)
    shared = ref_idx.index.intersection(act_idx.index)
    r = ref_idx.loc[shared].sort_index()
    a = act_idx.loc[shared].sort_index()
    common_cols = [c for c in ref.columns if c in act.columns and c not in keys]
    for col in common_cols:
        bad = _diff_mask(r[col], a[col])
        count = int(bad.sum())
        if not count:
            continue
        info["differences"] += count
        info["field_mismatch_counts"][col] = count
        for pos in np.flatnonzero(bad)[:max(0, samples_left)]:
            key = r.index[pos]
            key_txt = ",".join(f"{k}={v}" for k, v in zip(keys, key if isinstance(key, tuple) else (key,)))
            add_sample(
                "value",
                field=col,
                key=key_txt,
                expected=_value_text(r[col].iloc[pos]),
                actual=_value_text(a[col].iloc[pos]),
            )
    return info


def compare_artifact(ref_dir: Path, act_dir: Path, filename: str, keys: list[str],
                     max_diffs: int, reference_filename: str | None = None,
                     ref_filter=None, act_filter=None,
                     drop_empty_ref_columns: bool = False) -> dict:
    ref_path = ref_dir / (reference_filename or filename)
    act_path = act_dir / filename
    if not ref_path.is_file():
        return {}
    if not act_path.is_file():
        info = {
            "label": filename,
            "differences": 1,
            "samples": [{"kind": "missing_actual_file", "file": filename}],
            "field_mismatch_counts": {},
        }
        return info
    if filename.endswith(".parquet"):
        ref_df = pd.read_parquet(ref_path)
        act_df = pd.read_parquet(act_path)
    else:
        ref_df = pd.read_csv(ref_path, dtype=str, keep_default_na=False,
                             encoding="utf-8-sig", float_precision="round_trip")
        act_df = pd.read_csv(act_path, dtype=str, keep_default_na=False,
                             encoding="utf-8-sig", float_precision="round_trip")
    if ref_filter is not None:
        ref_df = ref_filter(ref_df)
    if act_filter is not None:
        act_df = act_filter(act_df)
    if drop_empty_ref_columns:
        for col in list(ref_df.columns):
            if col not in act_df.columns and ref_df[col].astype(str).str.strip().eq("").all():
                ref_df = ref_df.drop(columns=[col])
    return compare_frames(ref_df, act_df, keys, filename, max_diffs)


def _metadata_ids_for_tables(directory: Path, tables: list[str]) -> set[str]:
    ids: set[str] = set()
    for table in tables:
        path = directory / f"{table}.parquet"
        if not path.is_file():
            continue
        df = pd.read_parquet(path)
        for col in df.columns:
            if col.endswith("_metadata_id"):
                ids.update(df[col].dropna().astype(str).tolist())
    return ids


def compare_audit_report(ref_dir: Path, act_dir: Path, tables: list[str]) -> dict:
    ref_path = ref_dir / "rework_audit.json"
    act_path = act_dir / "audit_report.json"
    if not ref_path.is_file():
        return {}
    info = {"label": "audit_report", "differences": 0, "samples": [],
            "field_mismatch_counts": {}}
    if not act_path.is_file():
        info["differences"] = 1
        info["samples"].append({"kind": "missing_actual_file", "file": act_path.name})
        return info
    ref = json.loads(ref_path.read_text(encoding="utf-8"))
    act = json.loads(act_path.read_text(encoding="utf-8"))
    for key in ["result", "negative_tests_detected"]:
        if ref.get(key) != act.get(key):
            info["differences"] += 1
            info["samples"].append({
                "kind": "field", "field": key,
                "expected": ref.get(key), "actual": act.get(key)})
    r_checks = ref.get("checks", {})
    a_checks = act.get("checks", {})

    def relevant(name: str) -> bool:
        if any(name.startswith(t + "_") for t in tables):
            return True
        if "un_2020_constant_usd" in tables and name.startswith("un_constant_"):
            return True
        if "un_current_usd" in tables and name.startswith("un_current_"):
            return True
        return False

    r_checks = {k: v for k, v in r_checks.items() if relevant(k)}
    for name in sorted(set(r_checks) | set(a_checks)):
        if name not in a_checks:
            info["differences"] += 1
            info["samples"].append({"kind": "missing_check", "field": name})
        elif name not in r_checks:
            info["differences"] += 1
            info["samples"].append({"kind": "extra_check", "field": name})
        elif r_checks[name] != a_checks[name]:
            info["differences"] += 1
            info["samples"].append({
                "kind": "field", "field": name,
                "expected": r_checks[name], "actual": a_checks[name]})
    return info


def compare(args: argparse.Namespace) -> dict:
    ref_dir = Path(args.reference).expanduser().resolve()
    act_dir = Path(args.actual).expanduser().resolve()
    if not ref_dir.is_dir():
        raise FileNotFoundError(f"reference directory not found: {ref_dir}")
    if not act_dir.is_dir():
        raise FileNotFoundError(f"actual directory not found: {act_dir}")
    report_path = None
    if args.report is not None:
        report_path = cc.validate_report_path(args.report)
    tables = _select_tables(args, ref_dir)

    artifacts: list[dict] = []
    for table_name in tables:
        parquet_file = f"{table_name}.parquet"
        csv_file = f"{table_name}.csv"
        parquet_ref = ref_dir / parquet_file
        parquet_act = act_dir / parquet_file
        if not parquet_ref.is_file():
            artifacts.append({
                "label": parquet_file, "differences": 1,
                "samples": [{"kind": "missing_reference_file", "file": parquet_file}],
                "field_mismatch_counts": {},
            })
        elif not parquet_act.is_file():
            artifacts.append({
                "label": parquet_file, "differences": 1,
                "samples": [{"kind": "missing_actual_file", "file": parquet_file}],
                "field_mismatch_counts": {},
            })
        else:
            r = pd.read_parquet(parquet_ref)
            a = pd.read_parquet(parquet_act)
            info = compare_frames(r, a, ["entity_key", "year"], parquet_file, args.max_diffs)
            info["dtype_differences"] = [
                {"column": c, "reference": str(r[c].dtype), "actual": str(a[c].dtype)}
                for c in r.columns if c in a.columns and str(r[c].dtype) != str(a[c].dtype)
            ]
            if info["dtype_differences"]:
                info["differences"] += len(info["dtype_differences"])
                for item in info["dtype_differences"][:max(0, args.max_diffs - len(info["samples"]))]:
                    info["samples"].append({"kind": "dtype", **item})
            artifacts.append(info)
        artifacts.append(compare_artifact(
            ref_dir, act_dir, csv_file, ["entity_key", "year"], args.max_diffs))
    ref_meta_ids = _metadata_ids_for_tables(ref_dir, tables)
    act_meta_ids = _metadata_ids_for_tables(act_dir, tables)
    artifacts.append(compare_artifact(
        ref_dir, act_dir, "metadata_dictionary.csv", ["metadata_id"], args.max_diffs,
        ref_filter=lambda df: df[df["metadata_id"].isin(ref_meta_ids)],
        act_filter=lambda df: df[df["metadata_id"].isin(act_meta_ids)]))
    selected = set(tables)
    artifacts.append(compare_artifact(
        ref_dir, act_dir, "coverage_by_year.csv", ["table", "year"], args.max_diffs,
        ref_filter=lambda df: df[df["table"].isin(selected)],
        act_filter=lambda df: df[df["table"].isin(selected)],
        drop_empty_ref_columns=True))
    if args.include_audit:
        artifacts.append(compare_artifact(
            ref_dir, act_dir, "coverage_summary.csv", ["table"], args.max_diffs,
            ref_filter=lambda df: df[df["table"].isin(selected)],
            act_filter=lambda df: df[df["table"].isin(selected)]))
        artifacts.append(compare_artifact(
            ref_dir, act_dir, "coverage_detailed_by_year.csv",
            ["table", "year"], args.max_diffs,
            ref_filter=lambda df: df[df["table"].isin(selected)],
            act_filter=lambda df: df[df["table"].isin(selected)],
            drop_empty_ref_columns=True))
        artifacts.append(compare_audit_report(ref_dir, act_dir, tables))

    artifacts = [x for x in artifacts if x]
    total = sum(int(x.get("differences", 0)) for x in artifacts)
    report = {
        "passed": total == 0,
        "reference_name": ref_dir.name,
        "actual_name": act_dir.name,
        "tables": tables,
        "total_differences": total,
        "artifacts": artifacts,
    }
    for item in artifacts:
        label = item.get("label", "artifact")
        if item.get("differences", 0) == 0:
            print(f"OK {label} rows={item.get('reference_rows', '?')}/{item.get('actual_rows', '?')}")
            continue
        print(
            f"DIFF {label} differences={item.get('differences')} "
            f"rows={item.get('reference_rows', '?')}/{item.get('actual_rows', '?')}")
        counts = item.get("field_mismatch_counts") or {}
        if counts:
            print("  field_counts=" + json.dumps(counts, ensure_ascii=False, sort_keys=True))
        for sample in item.get("samples", []):
            print("  " + json.dumps(sample, ensure_ascii=False, sort_keys=True))
    print(
        f"SUMMARY passed={report['passed']} tables={len(tables)} "
        f"artifacts={len(artifacts)} total_differences={total}")
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        report = compare(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    sys.exit(main())
