#!/usr/bin/env python3
"""Create the Kummu v4 no-parent-mapping export from an existing clean table.

The transformation follows the release specification: keep the standard
13 columns with `parent_id` blanked for every row, remove the four columns
`parent_id_method`, `parent_id_raw`, `parent_id_reason` and `parent_id_source`,
and leave all other fields and values unchanged. It performs no network access
and does not read the GADM workbook or crosswalk.

Usage:
  python -I -B export_no_parent.py --source-main MAIN.parquet \
    --output KUMNU_NO_PARENT.parquet [--manifest MANIFEST.json] \
    [--verify-reference REFERENCE_NO_PARENT.parquet]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import pandas as pd
from pandas.testing import assert_frame_equal

REPO = Path(__file__).resolve().parents[2]
DROP = ["parent_id_method", "parent_id_raw", "parent_id_reason", "parent_id_source"]
BLANKED = ["parent_id"]
STANDARD_13 = [
    "source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
    "sector", "measure", "price", "unit", "value", "status",
]
SOURCE_URL = "https://zenodo.org/records/18429133"
SOURCE_DOI = "10.5281/zenodo.18429133"


def sha256sum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def drop_parent_metadata(frame: pd.DataFrame) -> pd.DataFrame:
    missing = [column for column in DROP + BLANKED if column not in frame.columns]
    if missing:
        raise ValueError(f"missing required parent columns: {missing}")
    expected = [column for column in frame.columns if column not in DROP]
    out = frame.drop(columns=DROP).copy()
    out["parent_id"] = ""
    if list(out.columns) != expected:
        raise ValueError("column order changed unexpectedly")
    if list(out.columns[:13]) != STANDARD_13:
        raise ValueError("standard 13-column prefix does not match the release specification")
    if not out["parent_id"].eq("").all():
        raise ValueError("parent_id was not blanked for every row")
    if len(out) != len(frame):
        raise ValueError("row count changed")
    return out


def verify_exact(reference: pd.DataFrame, produced: pd.DataFrame) -> bool:
    try:
        assert_frame_equal(reference, produced, check_dtype=True, check_exact=True)
    except AssertionError as exc:
        raise ValueError(f"reference mismatch: {exc}") from exc
    return True


def manifest_base(source_hash: str, output_path: Path, frame: pd.DataFrame,
                  drops: list[str], blanked: list[str], reference: dict | None) -> dict:
    return {
        "input_mode": "derive_from_existing_main_table",
        "source_sha256": source_hash,
        "output_file": output_path.name,
        "output_sha256": sha256sum(output_path),
        "output_bytes": output_path.stat().st_size,
        "rows": int(len(frame)),
        "columns_retained": list(frame.columns),
        "columns_dropped": list(drops),
        "columns_blanked": list(blanked),
        "standard_13_columns": STANDARD_13,
        "parent_id_policy": "parent_id is retained in the standard schema and set to an empty string for every row; no parent mapping is inferred from ISO3 or GID syntax.",
        "values_changed": False,
        "rows_dropped": 0,
        "source_license": "CC-BY-4.0",
        "source_url": SOURCE_URL,
        "source_doi": SOURCE_DOI,
        "verification_against_reference": reference,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--verify-reference", type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    paths = [output] + ([args.manifest.resolve()] if args.manifest else [])
    for path in paths:
        if path == REPO or REPO in path.parents:
            raise ValueError("output and manifest paths must be outside the repository")
    source = args.source_main.resolve()
    frame = pd.read_parquet(source)
    out = drop_parent_metadata(frame)
    reference_info = None
    if args.verify_reference:
        ref = pd.read_parquet(args.verify_reference)
        verify_exact(ref, out)
        reference_info = {
            "file": args.verify_reference.name,
            "sha256": sha256sum(args.verify_reference),
            "rows": int(len(ref)),
            "columns": int(len(ref.columns)),
            "exact_equal": True,
        }
    output.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(output, index=False, engine="pyarrow", compression="zstd")
    manifest = manifest_base(sha256sum(source), output, out, DROP, BLANKED, reference_info)
    if args.manifest:
        manifest_path = args.manifest.resolve()
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: manifest[k] for k in ["input_mode", "rows", "output_file", "output_sha256",
                                               "values_changed", "rows_dropped",
                                               "verification_against_reference"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
