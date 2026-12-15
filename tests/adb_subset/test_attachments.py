# -*- coding: utf-8 -*-
"""Attachment-level checks for the 77-row ADB-only KIDB subset.

Runs from any directory using only the public attachments under ASSETS/:
  ASSETS/raw_subset_adb_only.csv
  ASSETS/clean_subset_adb_only.csv
  ASSETS/clean_subset_adb_only.parquet
Optional index attachment (if separately provided):
  ASSETS/raw_subset_index.csv

No full source table, network or other side data is needed.
Run:
  python -I -X utf8 tests/adb_subset/test_attachments.py --assets-dir ASSETS
  python -I -X utf8 tests/adb_subset/test_attachments.py \
      --assets-dir ASSETS --raw-index ASSETS/raw_subset_index.csv
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def load_module(module_path: Path):
    spec = importlib.util.spec_from_file_location("adb_subset", module_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_csv_dicts(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        header = list(reader.fieldnames or [])
        rows = list(reader)
    return header, rows


def norm_cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float):
        return str(v)
    return str(v)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check ADB-only subset attachments (CSV + Parquet)")
    ap.add_argument("--assets-dir", default="ASSETS", help="directory containing the two CSV attachments and parquet")
    ap.add_argument("--raw", help="override raw CSV path")
    ap.add_argument("--clean", help="override clean CSV path")
    ap.add_argument("--parquet", help="override clean parquet path")
    ap.add_argument("--raw-index", help="optional raw_subset_index.csv for exact source_row validation")
    ap.add_argument("--expect-rows", type=int, default=77)
    ap.add_argument("--module", help="optional path to adb_subset.py")
    ap.add_argument("--report", help="optional JSON report output path")
    args = ap.parse_args(argv)

    assets = Path(args.assets_dir)
    raw = Path(args.raw) if args.raw else assets / "raw_subset_adb_only.csv"
    clean = Path(args.clean) if args.clean else assets / "clean_subset_adb_only.csv"
    parquet = Path(args.parquet) if args.parquet else assets / "clean_subset_adb_only.parquet"
    module_path = Path(args.module) if args.module else (
        HERE / "adb_subset.py" if (HERE / "adb_subset.py").exists()
        else REPO / "pipeline" / "adb_subset" / "adb_subset.py"
    )
    adb = load_module(module_path)

    errors: list[str] = []
    for label, p in [("raw", raw), ("clean", clean), ("parquet", parquet)]:
        if not p.exists():
            errors.append(f"missing {label} attachment: {p.name}")
    if errors:
        result = {"passed": False, "errors": errors}
        if args.report:
            Path(args.report).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
        return 1

    hashes = {p.name: sha256_file(p) for p in (raw, clean, parquet)}

    # 1) No-index validation from the two CSV attachments only.
    report_no_index = adb.validate_subset(raw, clean, raw_index_path=None)
    if not report_no_index.get("passed"):
        errors.append("no-index validation failed: " + str(sorted({e['code'] for e in report_no_index.get('errors', [])})))
    if report_no_index.get("raw_rows") != args.expect_rows or \
            report_no_index.get("raw_rows_accepted") != args.expect_rows or \
            report_no_index.get("clean_rows_checked") != args.expect_rows:
        errors.append(f"row counts differ from expected {args.expect_rows}: "
                      f"raw={report_no_index.get('raw_rows')} accepted={report_no_index.get('raw_rows_accepted')} "
                      f"clean={report_no_index.get('clean_rows_checked')}")
    wi = report_no_index.get("without_index") or {}
    if wi.get("fields_compared") != 33 or wi.get("fields_not_compared") != ["source_row"]:
        errors.append(f"unexpected no-index field coverage: {wi}")

    # 2) Reproduce clean rows without index; compare to clean CSV by key and report exact field differences.
    _, raw_rows = adb.read_csv_rows(raw)
    clean_header, clean_rows = read_csv_dicts(clean)
    reproduced = adb.reproduce_clean_rows(raw_rows, raw_index=None)
    rep_by_key = {(r["geo_id"], r["year"], r["measure"]): r for r in reproduced}
    clean_by_key = {(r["geo_id"], str(int(r["year"])), r["measure"]): r for r in clean_rows}
    field_diffs = Counter()
    row_diff_count = 0
    for key, cr in clean_by_key.items():
        rr = rep_by_key.get(key)
        if rr is None:
            errors.append(f"missing reproduced key: {key}")
            continue
        row_fields = [c for c in adb.CLEAN_COLUMNS if rr.get(c, "") != cr.get(c, "")]
        if row_fields:
            row_diff_count += 1
            for c in row_fields:
                field_diffs[c] += 1
    if len(rep_by_key) != len(clean_by_key):
        errors.append("reproduced and clean key counts differ")
    if set(field_diffs) != {"source_row"}:
        errors.append(f"expected only source_row field difference without index, got {dict(field_diffs)}")
    if field_diffs.get("source_row", 0) != args.expect_rows:
        errors.append(f"expected source_row difference in {args.expect_rows} rows, got {field_diffs.get('source_row', 0)}")
    if wi.get("field_diff_if_reproduced_without_index") != dict(field_diffs):
        errors.append("validation report no-index field difference does not match reproduced-vs-clean comparison")

    # 3) Parquet consistency with clean CSV across all 34 standard columns.
    parquet_check = {"checked": False}
    try:
        import pyarrow.parquet as pq
        pt = pq.read_table(parquet)
        if pt.num_rows != args.expect_rows:
            errors.append(f"parquet rows {pt.num_rows} != {args.expect_rows}")
        if pt.column_names != clean_header:
            errors.append("parquet schema columns differ from clean CSV header")
        prows = pt.to_pylist()
        p_by_key = {(r["geo_id"], str(int(r["year"])), r["measure"]): r for r in prows}
        mismatches = 0
        for key, cr in clean_by_key.items():
            pr = p_by_key.get(key)
            if pr is None:
                mismatches += 1
                continue
            for col in clean_header:
                if norm_cell(pr.get(col)) != cr.get(col, ""):
                    mismatches += 1
                    break
        if mismatches:
            errors.append(f"parquet differs from clean CSV in {mismatches} rows")
        parquet_check = {"checked": True, "rows": pt.num_rows, "columns": len(pt.column_names),
                         "mismatch_rows_vs_csv": mismatches}
    except Exception as exc:
        errors.append(f"parquet check failed: {exc}")

    # 4) Optional index attachment: exact source_row validation and reproduction.
    index_check = {"checked": False}
    if args.raw_index:
        ip = Path(args.raw_index)
        if not ip.exists():
            errors.append(f"missing optional raw index attachment: {ip.name}")
        else:
            report_index = adb.validate_subset(raw, clean, raw_index_path=ip)
            if not report_index.get("passed"):
                errors.append("index-backed validation failed: " +
                              str(sorted({e['code'] for e in report_index.get('errors', [])})))
            if report_index.get("source_row_checked") is not True or report_index.get("without_index") is not None:
                errors.append("index-backed report did not mark source_row checked")
            idx_map = adb.read_raw_index(ip)
            rep_idx = adb.reproduce_clean_rows(raw_rows, raw_index=idx_map)
            same_fields = all(
                all(r.get(c, "") == clean_by_key[(r["geo_id"], r["year"], r["measure"])].get(c, "")
                    for c in adb.CLEAN_COLUMNS)
                for r in rep_idx
            )
            if not same_fields or len(rep_idx) != len(clean_rows):
                errors.append("index-backed reproduction differs from clean attachment")
            index_check = {
                "checked": True,
                "passed": report_index.get("passed"),
                "reproduction_equal_all_fields": same_fields,
                "source_row_checked": report_index.get("source_row_checked"),
            }

    result = {
        "test_suite": "tests/adb_subset/test_attachments.py",
        "attachment_only": True,
        "input_hashes": hashes,
        "rows_expected": args.expect_rows,
        "no_index_validation": {
            "passed": report_no_index.get("passed"),
            "raw_rows": report_no_index.get("raw_rows"),
            "accepted_rows": report_no_index.get("raw_rows_accepted"),
            "clean_rows_checked": report_no_index.get("clean_rows_checked"),
            "error_count": report_no_index.get("error_count"),
            "fields_compared": wi.get("fields_compared"),
            "fields_not_compared": wi.get("fields_not_compared"),
            "source_row_skipped_rows": wi.get("source_row_skipped_rows"),
            "clean_rows_with_source_row": wi.get("clean_rows_with_source_row"),
            "reproduced_source_row": wi.get("reproduced_source_row"),
            "field_diff_if_reproduced_without_index": wi.get("field_diff_if_reproduced_without_index"),
            "reproduction": report_no_index.get("reproduction"),
        },
        "reproduced_vs_clean_no_index": {
            "rows_with_any_field_diff": row_diff_count,
            "field_diff_counts": dict(field_diffs),
        },
        "parquet_check": parquet_check,
        "optional_index_check": index_check,
        "passed": len(errors) == 0,
        "errors": errors,
    }
    if args.report:
        rp = Path(args.report)
        if rp.parent and not rp.parent.exists():
            rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "passed": result["passed"],
        "rows": args.expect_rows,
        "no_index_error_count": result["no_index_validation"]["error_count"],
        "field_diffs_without_index": result["reproduced_vs_clean_no_index"]["field_diff_counts"],
        "parquet_checked": parquet_check.get("checked"),
        "parquet_mismatch_rows": parquet_check.get("mismatch_rows_vs_csv"),
        "optional_index_checked": index_check.get("checked"),
        "errors": errors,
    }, ensure_ascii=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
