#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Independent full-field and summary comparison for Indonesian PURR candidates.

Read-only: compares the current reference candidates with a separate recomputation
directory, writes only an optional JSON report. It compares every decoded field
by 7-column key and emits keyed fingerprints, so a same amount multiset with
regions/rows swapped is still detected. Raw monetary values are never printed
in mismatch samples.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

KEY_COLS = ["source", "geo_id", "year", "sector", "measure", "price", "unit"]

FINAL_SUMMARY_EXPECTATIONS = {
    "fixed": {
        "rows": 23742,
        "is_child_aggregate_true": 7,
        "unit_multiplier_raw_minus1_n": 7,
        "is_pre_split_aggregate_true": 76,
        "is_provisional_true": 3218,
        "pre_split_and_provisional_true": 16,
    },
    "native": {
        "rows": 31030,
        "is_post2000_child_true": 7295,
        "is_pre_split_aggregate_true": 859,
        "is_provisional_true": 4296,
        "pre_split_and_provisional_true": 124,
        "unit_multiplier_raw_minus1_n": 0,
    },
    "rejected": {
        "rows": 4,
    },
}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _key_text(df: pd.DataFrame, key_cols: list[str]) -> pd.Series:
    parts = []
    for col in key_cols:
        parts.append(df[col].fillna("<NULL>").astype(str).str.replace("\x1f", " ", regex=False).str.replace("\n", " ", regex=False))
    key = parts[0]
    for part in parts[1:]:
        key = key + "\x1f" + part
    return key


def _value_text(series: pd.Series) -> pd.Series:
    def fmt(v):
        if pd.isna(v):
            return "<NULL>"
        return format(float(v), ".17g")
    return series.map(fmt)


def summarize_frame(df: pd.DataFrame, key_cols: list[str] = KEY_COLS) -> dict:
    key_text = _key_text(df, key_cols)
    sorted_keys = sorted(key_text.tolist())
    ordered = df.assign(__key=key_text).sort_values("__key", kind="mergesort")
    values = _value_text(ordered["value"]) if "value" in ordered.columns else pd.Series([""] * len(ordered))
    pair_lines = (ordered["__key"].astype(str) + "\x1f" + values).tolist()
    summary = {
        "rows": int(len(df)),
        "unique_keys": int(key_text.nunique()),
        "duplicate_keys": int(key_text.duplicated(keep=False).sum()),
        "key_digest": _sha256_text("\n".join(sorted_keys) + "\n"),
        "amount_key_pair_digest": _sha256_text("\n".join(sorted(pair_lines)) + "\n"),
        "amount_multiset_digest": _sha256_text("\n".join(sorted(values.tolist())) + "\n"),
    }
    metrics = {
        "is_child_aggregate_true": "is_child_aggregate",
        "is_post2000_child_true": "is_post2000_child",
        "is_pre_split_aggregate_true": "is_pre_split_aggregate",
        "is_provisional_true": "is_provisional",
        "unit_multiplier_raw_minus1_n": "unit_multiplier_raw",
        "implied_original_value_missing_n": "implied_original_value",
    }
    for out_name, col in metrics.items():
        if col in df.columns:
            if col == "unit_multiplier_raw":
                summary[out_name] = int((df[col] == -1.0).sum())
            elif col == "implied_original_value":
                summary[out_name] = int(df[col].isna().sum())
            else:
                summary[out_name] = int(df[col].astype(bool).sum())
    if "is_pre_split_aggregate" in df.columns and "is_provisional" in df.columns:
        summary["pre_split_and_provisional_true"] = int(
            (df["is_pre_split_aggregate"].astype(bool) & df["is_provisional"].astype(bool)).sum()
        )
    if "status" in df.columns:
        summary["status_counts"] = {str(k): int(v) for k, v in df["status"].value_counts().items()}
    return summary


def compare_frames(expected: pd.DataFrame, actual: pd.DataFrame, key_cols: list[str] = KEY_COLS) -> dict:
    columns_equal = list(expected.columns) == list(actual.columns)
    result = {
        "rows_expected": int(len(expected)),
        "rows_actual": int(len(actual)),
        "columns_equal": columns_equal,
        "missing_columns_actual": [c for c in expected.columns if c not in actual.columns],
        "extra_columns_actual": [c for c in actual.columns if c not in expected.columns],
        "expected_summary": summarize_frame(expected, key_cols),
        "actual_summary": summarize_frame(actual, key_cols),
        "mismatch_columns": {},
        "all_fields_match": False,
    }
    common_keys = [c for c in key_cols if c in expected.columns and c in actual.columns]
    if len(common_keys) != len(key_cols) or not columns_equal:
        result["key_comparison_skipped"] = True
        return result
    m = expected.merge(actual, on=common_keys, how="outer", suffixes=("_exp", "_act"), indicator=True)
    result["keys_both"] = int((m["_merge"] == "both").sum())
    result["keys_only_expected"] = int((m["_merge"] == "left_only").sum())
    result["keys_only_actual"] = int((m["_merge"] == "right_only").sum())
    mismatches = {}
    for col in [c for c in expected.columns if c not in key_cols]:
        x, y = m[col + "_exp"], m[col + "_act"]
        if pd.api.types.is_numeric_dtype(x) and pd.api.types.is_numeric_dtype(y):
            bad = ~((x == y) | np.isclose(x.astype(float), y.astype(float), rtol=0, atol=1e-12, equal_nan=True))
        else:
            bad = ~((x == y) | (x.isna() & y.isna()))
        n = int(bad.sum())
        if n:
            idx = m.index[bad]
            mismatches[col] = {
                "count": n,
                "sample_keys": m.loc[idx[:5], common_keys].to_dict("records"),
            }
    result["mismatch_columns"] = mismatches
    result["all_fields_match"] = (
        result["keys_only_expected"] == 0 and result["keys_only_actual"] == 0 and not mismatches
    )
    return result


def _check_summary_expectations(name: str, summary: dict) -> dict:
    expected = FINAL_SUMMARY_EXPECTATIONS.get(name, {})
    checks = {}
    for key, val in expected.items():
        checks[key] = (summary.get(key) == val)
    return {"passed": all(checks.values()), "checks": checks, "expected": expected}


def verify_recompute(final_root: Path, recompute_root: Path, report_path: Path | None = None) -> dict:
    final_root = Path(final_root)
    recompute_root = Path(recompute_root)
    fixed_expected = pd.read_parquet(final_root / "candidate/idn_purr_pdrb_total_2000bounds_candidate.parquet")
    fixed_actual = pd.read_parquet(recompute_root / "idn_purr_pdrb_total_2000bounds_candidate.parquet")
    native_expected = pd.read_parquet(final_root / "candidate/idn_purr_pdrb_total_native_candidate.parquet")
    native_actual = pd.read_parquet(recompute_root / "idn_purr_pdrb_total_native_candidate.parquet")
    rejected_expected = pd.read_csv(final_root / "candidate/idn_purr_native_rejected_rows.csv")
    rejected_actual = pd.read_csv(recompute_root / "idn_purr_native_rejected_rows.csv")

    datasets = {
        "fixed": compare_frames(fixed_expected, fixed_actual),
        "native": compare_frames(native_expected, native_actual),
        "rejected": compare_frames(
            rejected_expected, rejected_actual,
            key_cols=["region_name_corrected", "year", "value_standardized", "match_status"],
        ),
    }
    summary_checks = {
        name: _check_summary_expectations(name, datasets[name]["actual_summary"])
        for name in datasets
    }
    file_hashes = {}
    for name, rel in (
        ("fixed_csv", "candidate/idn_purr_pdrb_total_2000bounds_candidate.csv"),
        ("native_csv", "candidate/idn_purr_pdrb_total_native_candidate.csv"),
    ):
        fp = final_root / rel
        rp = recompute_root / Path(rel).name
        file_hashes[name] = {
            "expected": _sha256_file(fp),
            "actual": _sha256_file(rp),
            "equal": _sha256_file(fp) == _sha256_file(rp),
        }
    report = {
        "all_ok": all(d["all_fields_match"] for d in datasets.values())
        and all(v["passed"] for v in summary_checks.values())
        and all(v["equal"] for v in file_hashes.values()),
        "datasets": datasets,
        "summary_checks": summary_checks,
        "file_hashes": file_hashes,
    }
    if report_path is not None:
        Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Compare current reference Indonesian candidates with an independent recomputation")
    ap.add_argument("--final-root", required=True, help="current reference root containing candidate/ and outputs")
    ap.add_argument("--recompute-root", required=True, help="isolated recompute output directory")
    ap.add_argument("--report", default=None, help="optional JSON report path")
    return ap


def main(argv=None) -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    args = build_parser().parse_args(argv)
    report = verify_recompute(Path(args.final_root), Path(args.recompute_root), Path(args.report) if args.report else None)
    concise = {
        "all_ok": report["all_ok"],
        "datasets": {
            k: {
                "all_fields_match": v["all_fields_match"],
                "rows_expected": v["rows_expected"],
                "rows_actual": v["rows_actual"],
                "summary_mismatch": sorted(v.get("mismatch_columns", {}).keys()),
            } for k, v in report["datasets"].items()
        },
        "summary_checks": {k: v["passed"] for k, v in report["summary_checks"].items()},
        "file_hashes_equal": {k: v["equal"] for k, v in report["file_hashes"].items()},
    }
    print(json.dumps(concise, ensure_ascii=False, indent=2))
    return 0 if report["all_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
