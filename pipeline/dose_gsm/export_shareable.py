#!/usr/bin/env python3
"""Export a GADM-free economy-only DOSE/GSM panel from raw economic inputs.

The exporter reads only the DOSE v2.18 CSV and GSM-GDP workbook in an isolated
working directory. It does not open GID_shapfile.rar, extracted/gid_lookup.csv
or any other GADM-derived dictionary. Source-native statistical keys (GID_0 and
GID_1) are preserved; all geographic confirmation is withheld (`level=-1`), and
GADM-derived names/classes/evidence are blank. The original main panel is not
modified.

Usage:
  python -I -B export_shareable.py --base WORK \
    --output WORK/dose_gsm_economy.parquet \
    --manifest WORK/dose_gsm_economy_manifest.json \
    [--verify-main MAIN_PANEL.parquet]
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
KEY = ["source", "geo_id", "year", "sector", "measure", "price", "unit"]
GEO_CONFIRMATION = "unconfirmed_geography_source_statistical_keys_only"
GADM_CLEARED_ALL = ["gadm_name", "native_level", "geo_level_evidence"]
GADM_CLEARED_GSM = ["geo_name", "geo_name_source", "parent_name"]
GEOGRAPHY_MUTABLE = set(GADM_CLEARED_ALL + GADM_CLEARED_GSM + ["level"])


def sha256sum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _load_build_panel():
    path = Path(__file__).with_name("build_panel.py")
    spec = importlib.util.spec_from_file_location("dose_gsm_build_panel", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def strip_gadm_geography(panel: pd.DataFrame) -> pd.DataFrame:
    """Blank GADM-derived fields while preserving source-native economic keys."""
    missing = [c for c in GADM_CLEARED_ALL + GADM_CLEARED_GSM if c not in panel.columns]
    if missing:
        raise ValueError(f"missing expected geography columns: {missing}")
    out = panel.copy()
    out["level"] = np.int8(-1)
    for column in GADM_CLEARED_ALL:
        out[column] = ""
    gsm = out["source"].ne("DOSE")
    for column in GADM_CLEARED_GSM:
        out.loc[gsm, column] = ""
    out["geo_confirmation_status"] = GEO_CONFIRMATION
    return out


def build_economy(base: Path) -> tuple[pd.DataFrame, dict]:
    base = base.resolve()
    if base == REPO or REPO in base.parents:
        raise ValueError("working directory must be outside the repository")
    bp = _load_build_panel()
    bp.configure(base)
    valid_iso3 = bp.load_iso3()
    dose_raw = bp.prepare_dose()
    dose_panel = bp.build_dose(dose_raw, None, valid_iso3)
    dose_names = dose_raw.drop_duplicates("GID_1").set_index("GID_1")["region"].astype(str).to_dict()
    dose_countries = dose_raw.drop_duplicates("GID_0").set_index("GID_0")["country"].astype(str).to_dict()
    gsm_panel = bp.build_gsm(None, valid_iso3, dose_names, dose_countries)
    panel = pd.concat([dose_panel, gsm_panel], ignore_index=True)
    panel["level"] = panel["level"].astype("int8")
    panel["year"] = panel["year"].astype("int16")
    panel["struct_change"] = panel["struct_change"].astype("Int16")
    panel["raw_to_value_multiplier"] = panel["raw_to_value_multiplier"].astype("float64")
    panel, exceptions = bp.apply_exception_flags(panel)
    panel = panel[bp.COLS].sort_values(["source", "geo_id", "year", "sector", "series_id"]).reset_index(drop=True)
    if not np.isfinite(panel["value"].to_numpy(dtype="float64")).all():
        raise ValueError("non-finite values in economy panel")
    panel = strip_gadm_geography(panel)
    dose_input = base / "downloads" / "dose_v2.18_csv" / "DOSE_V2.18.csv"
    gsm_csv = base / "downloads" / "gsm_economy_csv" / "gsm_gdp_data_output.csv"
    gsm_dir = base / "downloads" / "gsm_v1.0_xlsx"
    if gsm_csv.is_file():
        gsm_input = gsm_csv
    else:
        gsm_files = sorted(p for p in gsm_dir.iterdir() if p.suffix.lower() in {".xlsx", ".xls"}) if gsm_dir.is_dir() else []
        if len(gsm_files) != 1:
            raise FileNotFoundError("isolated base must contain GSM economy CSV or one GSM workbook")
        gsm_input = gsm_files[0]
    if not dose_input.is_file():
        raise FileNotFoundError("isolated base must contain DOSE_V2.18.csv")
    inputs = [dose_input, gsm_input]
    info = {
        "input_files": [
            {"file": p.relative_to(base).as_posix(), "bytes": p.stat().st_size, "sha256": sha256sum(p)}
            for p in inputs
        ],
        "exceptions": int(len(exceptions)),
    }
    return panel, info


def _row_equal(left: pd.Series, right: pd.Series) -> np.ndarray:
    left = left.reset_index(drop=True)
    right = right.reset_index(drop=True)
    both_na = left.isna() & right.isna()
    equal = left.eq(right).fillna(False).astype(bool)
    return (both_na | equal).to_numpy()


def verify_economy_against_main(main: pd.DataFrame, economy: pd.DataFrame) -> dict:
    """Verify seven keys, value/status, and every shared non-geography field."""
    result = {
        "passed": False,
        "main_rows": int(len(main)),
        "economy_rows": int(len(economy)),
        "seven_key_mismatch_count": 0,
        "value_mismatch_count": 0,
        "status_mismatch_count": 0,
        "other_field_mismatches": {},
        "status": "not_compared",
    }
    missing = [c for c in KEY + ["value", "status"] if c not in main.columns or c not in economy.columns]
    if missing:
        result["missing_columns"] = missing
        return result
    for name, frame in [("main", main), ("economy", economy)]:
        result[f"{name}_duplicate_keys"] = int(frame.duplicated(KEY).sum())
    if result["main_duplicate_keys"] or result["economy_duplicate_keys"]:
        return result
    left = main.sort_values(KEY, kind="mergesort").reset_index(drop=True)
    right = economy.sort_values(KEY, kind="mergesort").reset_index(drop=True)
    if len(left) != len(right) or not all(left[k].equals(right[k]) for k in KEY):
        result["seven_key_mismatch_count"] = max(len(left), len(right))
        return result
    value_bad = ~_row_equal(left["value"], right["value"])
    status_bad = ~_row_equal(left["status"], right["status"])
    result["value_mismatch_count"] = int(value_bad.sum())
    result["status_mismatch_count"] = int(status_bad.sum())
    for column in left.columns:
        if column in KEY or column in {"value", "status"} or column in GEOGRAPHY_MUTABLE:
            continue
        if column not in right.columns:
            result["other_field_mismatches"][column] = int(len(left))
            continue
        bad = ~_row_equal(left[column], right[column])
        if bad.any():
            result["other_field_mismatches"][column] = int(bad.sum())
    result["passed"] = bool(
        result["main_rows"] == result["economy_rows"]
        and not result["value_mismatch_count"]
        and not result["status_mismatch_count"]
        and not result["other_field_mismatches"]
    )
    result["status"] = "exact" if result["passed"] else "mismatch"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--verify-main", type=Path)
    args = parser.parse_args()
    base = args.base.resolve()
    output = args.output.resolve()
    for path in [base, output] + ([args.manifest.resolve()] if args.manifest else []):
        if path == REPO or REPO in path.parents:
            raise ValueError("working and output paths must be outside the repository")
    panel, info = build_economy(base)
    output.parent.mkdir(parents=True, exist_ok=True)
    panel.to_parquet(output, index=False, engine="pyarrow", compression="zstd")
    verification = None
    if args.verify_main:
        main_df = pd.read_parquet(args.verify_main)
        verification = verify_economy_against_main(main_df, panel)
        if not verification["passed"]:
            raise SystemExit(json.dumps({"verification": verification}, ensure_ascii=False, indent=2))
    manifest = {
        "output_file": output.name,
        "rows": int(len(panel)),
        "sources": {str(k): int(v) for k, v in panel["source"].value_counts().sort_index().items()},
        "key_columns": KEY,
        "level_value": -1,
        "geo_confirmation_status": GEO_CONFIRMATION,
        "cleared_for_all_rows": GADM_CLEARED_ALL,
        "cleared_for_gsm_only": GADM_CLEARED_GSM,
        "source_native_fields_retained": ["geo_id", "parent_id", "native_iso3", "iso3"],
        "geo_name_policy": "DOSE raw region name retained; GSM geo_name blank (no original name field)",
        "inputs": info["input_files"],
        "output": {"bytes": output.stat().st_size, "sha256": sha256sum(output)},
        "columns": list(panel.columns),
        "verification_against_main": verification,
    }
    if args.manifest:
        manifest_path = args.manifest.resolve()
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
