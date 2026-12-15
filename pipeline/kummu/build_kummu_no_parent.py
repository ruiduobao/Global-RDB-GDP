#!/usr/bin/env python3
"""Build the Kummu v4 no-parent-mapping export from four archived CSV assets.

Only the four standalone CSV files (ADM0, ADM1, ADM2 tables and ADM1 metadata)
are read. The restricted GADM workbook, its parent crosswalk, and the DOSE v2.11
auxiliary member are not required or read. The result follows the same release
specification as export_no_parent.py: blank `parent_id`, drop the four other
`parent_id*` columns, and preserve all other fields/values.

Usage:
  python -I -B build_kummu_no_parent.py --base WORK \
    --output KUMNU_NO_PARENT.parquet [--manifest MANIFEST.json] \
    [--verify-reference REFERENCE_NO_PARENT.parquet]
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[2]
INPUTS = {
    "downloads/z18429133_tabulated_adm0_gdp_perCapita/tabulated_adm0_gdp_perCapita.csv": "adm0",
    "downloads/z18429133_tabulated_adm1_gdp_perCapita/tabulated_adm1_gdp_perCapita.csv": "adm1",
    "downloads/z18429133_tabulated_adm2_gdp_perCapita/tabulated_adm2_gdp_perCapita.csv": "adm2",
    "downloads/z18429133_adm1_metaData/adm1_metaData.csv": "adm1_metadata",
}


def sha256sum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _load(relative: str, name: str):
    path = Path(__file__).resolve().parent / relative
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--verify-reference", type=Path)
    args = parser.parse_args()
    base = args.base.resolve()
    output = args.output.resolve()
    for path in [base, output] + ([args.manifest.resolve()] if args.manifest else []):
        if path == REPO or REPO in path.parents:
            raise ValueError("working and output paths must be outside the repository")
    inputs = []
    for rel, role in INPUTS.items():
        path = base / rel
        if not path.is_file():
            raise FileNotFoundError(f"missing standalone CSV input: {rel}")
        inputs.append({
            "file": rel, "role": role, "bytes": path.stat().st_size,
            "sha256": sha256sum(path),
        })
    builder = _load("build_kummu_clean.py", "kummu_build_clean")
    exporter = _load("export_no_parent.py", "kummu_export_no_parent")
    main_frame, audit = builder.build_main(base, no_parent=True)
    out = exporter.drop_parent_metadata(main_frame)
    reference_info = None
    if args.verify_reference:
        ref = pd.read_parquet(args.verify_reference)
        exporter.verify_exact(ref, out)
        reference_info = {
            "file": args.verify_reference.name,
            "sha256": sha256sum(args.verify_reference),
            "rows": int(len(ref)),
            "columns": int(len(ref.columns)),
            "exact_equal": True,
        }
    output.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(output, index=False, engine="pyarrow", compression="zstd")
    manifest = {
        "input_mode": "four_standalone_kummu_v4_csvs_no_workbook_no_parent_crosswalk",
        "workbook_used": False,
        "parent_crosswalk_used": False,
        "dose_auxiliary_used": False,
        "inputs": inputs,
        "output_file": output.name,
        "output_sha256": sha256sum(output),
        "output_bytes": output.stat().st_size,
        "rows": int(len(out)),
        "columns_retained": list(out.columns),
        "columns_dropped": exporter.DROP,
        "columns_blanked": exporter.BLANKED,
        "standard_13_columns": exporter.STANDARD_13,
        "parent_id_policy": "parent_id is retained in the standard schema and set to an empty string for every row; no parent mapping is inferred from ISO3 or GID syntax.",
        "values_changed": False,
        "rows_dropped": 0,
        "source_license": "CC-BY-4.0",
        "source_url": exporter.SOURCE_URL,
        "source_doi": exporter.SOURCE_DOI,
        "build_audit": audit,
        "verification_against_reference": reference_info,
    }
    if args.manifest:
        manifest_path = args.manifest.resolve()
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: manifest[k] for k in ["input_mode", "rows", "output_file", "output_sha256",
                                               "workbook_used", "parent_crosswalk_used",
                                               "verification_against_reference"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
