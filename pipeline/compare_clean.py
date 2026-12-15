#!/usr/bin/env python3
"""Exact seven-key, value and field-by-field comparison of two clean tables.

Both tables must be unique on the seven-key panel key. After sorting by that
key, the script checks row/key alignment, compares the original numeric value
column with exact equality, and checks every remaining field. NaN equals NaN.
Dtypes are reported separately; this is a value/field comparison, not a dtype
conformance test. No input file is modified.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

KEY_COLUMNS = ["source", "geo_id", "year", "sector", "measure", "price", "unit"]
REQUIRED = KEY_COLUMNS + ["value"]


def row_mismatch(left: pd.Series, right: pd.Series) -> np.ndarray:
    left = left.reset_index(drop=True)
    right = right.reset_index(drop=True)
    both_na = left.isna() & right.isna()
    equal = left.eq(right).fillna(False).astype(bool)
    return ~(both_na | equal).to_numpy()


def compare_tables(reference: pd.DataFrame, actual: pd.DataFrame,
                   keys: list[str] | None = None, samples: int = 5) -> dict:
    keys = list(keys or KEY_COLUMNS)
    result: dict = {
        "passed": False,
        "key_columns": keys,
        "reference_rows": int(len(reference)),
        "actual_rows": int(len(actual)),
        "reference_columns": list(reference.columns),
        "actual_columns": list(actual.columns),
    }
    result["schema_equal"] = result["reference_columns"] == result["actual_columns"]
    missing_cols = [c for c in keys + ["value"] if c not in reference.columns or c not in actual.columns]
    result["missing_required_columns"] = missing_cols
    if missing_cols:
        return result

    ref_dups = int(reference.duplicated(keys).sum())
    act_dups = int(actual.duplicated(keys).sum())
    result["reference_duplicate_keys"] = ref_dups
    result["actual_duplicate_keys"] = act_dups
    if ref_dups or act_dups:
        return result

    ref = reference.sort_values(keys, kind="mergesort").reset_index(drop=True)
    act = actual.sort_values(keys, kind="mergesort").reset_index(drop=True)
    if len(ref) != len(act):
        result["row_count_equal"] = False
    else:
        result["row_count_equal"] = True

    keys_equal = len(ref) == len(act) and all(ref[k].equals(act[k]) for k in keys)
    result["keys_equal_in_order"] = bool(keys_equal)
    if not keys_equal:
        ref_keys = pd.MultiIndex.from_frame(ref[keys])
        act_keys = pd.MultiIndex.from_frame(act[keys])
        missing = ref_keys.difference(act_keys)
        extra = act_keys.difference(ref_keys)
        result["missing_key_count"] = int(len(missing))
        result["extra_key_count"] = int(len(extra))
        return result

    both_na = ref["value"].isna() & act["value"].isna()
    value_equal = ref["value"].eq(act["value"]).fillna(False).astype(bool)
    value_bad = ~(both_na | value_equal)
    result["value_mismatch_count"] = int(value_bad.sum())
    result["value_exact_equal"] = bool(not value_bad.any())

    shared = [c for c in ref.columns if c not in keys and c != "value" and c in act.columns]
    missing_actual_fields = [c for c in ref.columns if c not in act.columns]
    extra_actual_fields = [c for c in act.columns if c not in ref.columns]
    field_mismatches = {}
    dtype_differences = []
    for column in ref.columns:
        if column in keys:
            continue
        if column not in act.columns:
            field_mismatches[column] = int(len(ref))
            continue
        if str(ref[column].dtype) != str(act[column].dtype):
            dtype_differences.append({"column": column, "reference": str(ref[column].dtype), "actual": str(act[column].dtype)})
        if column == "value":
            continue
        bad = row_mismatch(ref[column], act[column])
        if bad.any():
            field_mismatches[column] = int(bad.sum())
            if "sample_mismatches" not in result:
                index = np.flatnonzero(bad)[:samples]
                result["sample_mismatches"] = [
                    {"key": {k: ref.at[int(i), k].item() if hasattr(ref.at[int(i), k], "item") else ref.at[int(i), k] for k in keys},
                     "field": column}
                    for i in index
                ]
    result["missing_actual_fields"] = missing_actual_fields
    result["extra_actual_fields"] = extra_actual_fields
    result["field_mismatch_counts"] = field_mismatches
    result["dtype_differences"] = dtype_differences
    result["fields_compared"] = len(shared) + 1
    result["passed"] = bool(
        result["schema_equal"] and result["row_count_equal"] and keys_equal
        and not value_bad.any() and not field_mismatches
        and not missing_actual_fields and not extra_actual_fields
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--actual", required=True, type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--keys", nargs="+", default=KEY_COLUMNS)
    args = parser.parse_args()
    reference = pd.read_parquet(args.reference)
    actual = pd.read_parquet(args.actual)
    result = compare_tables(reference, actual, args.keys, args.samples)
    result["reference_name"] = args.reference.name
    result["actual_name"] = args.actual.name
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.report:
        report = args.report.resolve()
        repo = Path(__file__).resolve().parents[1]
        if report == repo or repo in report.parents:
            raise ValueError("report path must be outside the repository")
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(text, encoding="utf-8")
    print(text)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
