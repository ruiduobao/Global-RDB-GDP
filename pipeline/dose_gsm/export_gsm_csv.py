#!/usr/bin/env python3
"""Export the GSM economic worksheet to a full-fidelity UTF-8 CSV.

Only the worksheet `data_output` (all rows and all columns, including header)
is exported. Workbook container metadata and the other worksheet are not
carried into the CSV. The tool fails closed on empty-string cells, formulas,
dates or unsupported cell types so missing and present values cannot be
silently conflated. It verifies that re-reading the CSV with the documented
pandas reader reproduces the original worksheet values and dtypes.

Usage:
  python -I -B export_gsm_csv.py --input GSM.xlsx --output GSM_DATA_OUTPUT.csv \
    --report GSM_DATA_OUTPUT_REPORT.json [--sheet data_output]
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sys
import zipfile
from collections import Counter
from datetime import date, datetime, time
from pathlib import Path

import openpyxl
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
DEFAULT_SHEET = "data_output"
FORMULA_RE = re.compile(rb"<f(?:\s|>)")
RETAINED_FLAGS = ("GID_0", "GID_1")


def sha256sum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _cell_text(value, cell_type: str) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        raise ValueError("boolean cells are not supported in this fidelity export")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite numeric cell cannot be represented without ambiguity")
        return repr(value)
    if isinstance(value, str):
        if value == "":
            raise ValueError("empty-string cell cannot be distinguished from a blank cell")
        if cell_type == "f":
            raise ValueError("formula cell is not supported in this fidelity export")
        return value
    if isinstance(value, (datetime, date, time)):
        raise ValueError("date/time cells are not supported in this fidelity export")
    raise ValueError(f"unsupported cell value type: {type(value).__name__}")


def _formula_tag_count(archive_path: Path) -> int:
    total = 0
    with zipfile.ZipFile(archive_path, "r") as archive:
        for name in archive.namelist():
            if name.startswith("xl/worksheets/") and name.endswith(".xml"):
                data = archive.read(name)
                total += len(FORMULA_RE.findall(data))
    return total


def load_gsm_csv(path: Path) -> pd.DataFrame:
    """Documented reader used for rebuilding from the exported CSV."""
    return pd.read_csv(
        path,
        dtype={c: str for c in RETAINED_FLAGS},
        keep_default_na=False,
        na_values=[""],
        float_precision="round_trip",
        low_memory=False,
    )


def verify_roundtrip(source: Path, csv_path: Path, sheet: str) -> dict:
    original = pd.read_excel(source, sheet_name=sheet)
    restored = load_gsm_csv(csv_path)
    result = {
        "reader": "pandas.read_csv(dtype GID_0/GID_1=str, keep_default_na=False, na_values=[''], float_precision='round_trip')",
        "source_workbook_shape": [int(original.shape[0]), int(original.shape[1])],
        "csv_shape": [int(restored.shape[0]), int(restored.shape[1])],
        "columns_equal": list(original.columns) == list(restored.columns),
        "shape_equal": original.shape == restored.shape,
        "dtype_differences": {},
        "value_mismatch_cells": 0,
        "null_mismatch_cells": 0,
        "passed": False,
    }
    if not result["columns_equal"] or not result["shape_equal"]:
        return result
    for column in original.columns:
        if str(original[column].dtype) != str(restored[column].dtype):
            result["dtype_differences"][str(column)] = {
                "workbook": str(original[column].dtype), "csv": str(restored[column].dtype)
            }
        left = original[column].reset_index(drop=True)
        right = restored[column].reset_index(drop=True)
        null_bad = (left.isna() != right.isna())
        result["null_mismatch_cells"] += int(null_bad.sum())
        both = ~left.isna() & ~right.isna()
        if both.any():
            eq = left[both].eq(right[both]).fillna(False).astype(bool)
            result["value_mismatch_cells"] += int((~eq).sum())
    result["passed"] = bool(
        not result["dtype_differences"]
        and not result["value_mismatch_cells"]
        and not result["null_mismatch_cells"]
    )
    return result


def export_sheet(input_path: Path, output_path: Path, report_path: Path, sheet: str) -> dict:
    if output_path.exists():
        raise FileExistsError(f"output already exists: {output_path}")
    formula_tags = _formula_tag_count(input_path)
    if formula_tags:
        raise ValueError(f"formula tags found in worksheet XML: {formula_tags}")
    workbook = openpyxl.load_workbook(input_path, read_only=True, data_only=True, keep_links=False)
    if sheet not in workbook.sheetnames:
        workbook.close()
        raise ValueError(f"worksheet not found: {sheet}")
    worksheet = workbook[sheet]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    counts: Counter = Counter()
    blank_count = 0
    rows_written = 0
    columns_count = 0
    header = None
    with output_path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        for row in worksheet.iter_rows(values_only=False):
            if header is None:
                header = [cell.value for cell in row]
                if any(not isinstance(value, str) or value == "" for value in header):
                    raise ValueError("header row must contain non-empty string names")
                if len(set(header)) != len(header):
                    raise ValueError("header row contains duplicate column names")
                columns_count = len(header)
                writer.writerow(header)
                rows_written += 1
                continue
            if len(row) != columns_count:
                raise ValueError("worksheet row width changed")
            values = []
            for cell in row:
                counts[cell.data_type] += 1
                if cell.value is None:
                    blank_count += 1
                values.append(_cell_text(cell.value, cell.data_type))
            writer.writerow(values)
            rows_written += 1
    workbook.close()
    roundtrip = verify_roundtrip(input_path, output_path, sheet)
    report = {
        "input_sha256": sha256sum(input_path),
        "input_bytes": input_path.stat().st_size,
        "output_file": output_path.name,
        "output_sha256": sha256sum(output_path),
        "output_bytes": output_path.stat().st_size,
        "format_change": "XLSX -> UTF-8 CSV; only the economic worksheet data_output is exported; workbook container parts and metadata (including docProps/core.xml, app.xml, custom.xml, styles, theme, relationships) and the variable_dictionary sheet are excluded; no formatting, formulas, hyperlinks or macros are carried.",
        "workbook_metadata_included": False,
        "other_sheets_included": False,
        "sheet_name": sheet,
        "encoding": "utf-8",
        "line_ending": "LF",
        "delimiter": ",",
        "rows_including_header": rows_written,
        "data_rows": rows_written - 1,
        "columns": columns_count,
        "header_columns": header,
        "cell_type_counts": dict(counts),
        "blank_cell_count": blank_count,
        "empty_string_cell_count": 0,
        "formula_tags_in_workbook_worksheets": formula_tags,
        "float_representation": "Python shortest round-trip repr for finite IEEE-754 doubles",
        "missing_representation": "empty CSV field; reader uses keep_default_na=False, na_values=['']",
        "roundtrip_verification": roundtrip,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not roundtrip["passed"]:
        raise SystemExit("CSV round-trip verification failed; see report")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--sheet", default=DEFAULT_SHEET)
    args = parser.parse_args()
    output = args.output.resolve()
    report_path = args.report.resolve()
    for path in (output, report_path):
        if path == REPO or REPO in path.parents:
            raise ValueError("output and report paths must be outside the code repository")
    report = export_sheet(args.input.resolve(), output, report_path, args.sheet)
    print(json.dumps({k: report[k] for k in [
        "input_sha256", "output_sha256", "output_bytes", "rows_including_header",
        "data_rows", "columns", "blank_cell_count", "format_change",
        "roundtrip_verification",
    ]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
