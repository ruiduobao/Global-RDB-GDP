#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build accepted national annual wide tables from user-supplied inputs.

The WDI cleaned table and a user-supplied entity catalog are sufficient to
build the two WDI wide tables.  The two UNSD-based wide tables are built only
when a separately supplied UNSD AMA cleaned table is available.

Run with:
  python -I -B pipeline/country_tables/build_country_tables.py \
      --root WORK --catalog CATALOG.csv --wdi-clean WDI.parquet --out WORK/out

Portable options:
  --root          input root used to discover clean tables/catalog
  --catalog       user-supplied entity catalog CSV
  --wdi-clean     user-supplied cleaned WDI parquet
  --unsd-clean    user-supplied cleaned UNSD AMA parquet (optional)
  --out           dedicated output directory outside the code repository
  --sources       auto (default), wdi, unsd or all
  --wdi-only      shorthand for --sources wdi
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import country_common as cc  # noqa: E402


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=None,
                        help="input root for portable discovery of clean tables and catalog")
    parser.add_argument("--catalog", type=Path, default=None,
                        help="user-supplied entity catalog CSV")
    parser.add_argument("--wdi-clean", type=Path, default=None,
                        help="user-supplied cleaned WDI parquet")
    parser.add_argument("--unsd-clean", type=Path, default=None,
                        help="user-supplied cleaned UNSD AMA parquet (optional)")
    parser.add_argument("--out", "--out-dir", "--output", dest="out", type=Path, required=True,
                        help="dedicated output directory outside the code repository")
    parser.add_argument("--sources", default="auto",
                        choices=["auto", "wdi", "unsd", "all", "wdi,unsd", "unsd,wdi"],
                        help="source groups to build (default: auto)")
    parser.add_argument("--wdi-only", action="store_true",
                        help="build only the two WDI tables")
    return parser.parse_args(argv)


def select_sources(args: argparse.Namespace, root: Path) -> tuple[list[str], dict[str, Path | None]]:
    requested = args.sources.lower()
    if args.wdi_only:
        if requested not in {"auto", "wdi"}:
            raise ValueError("--wdi-only conflicts with --sources " + args.sources)
        requested = "wdi"
    if requested in {"all", "wdi,unsd", "unsd,wdi"}:
        requested = "all"

    paths: dict[str, Path | None] = {"wdi": None, "unsd": None}
    if requested == "auto":
        wdi_explicit = args.wdi_clean not in (None, "")
        unsd_explicit = args.unsd_clean not in (None, "")
        if wdi_explicit or unsd_explicit:
            if wdi_explicit:
                paths["wdi"] = cc.resolve_clean_path(
                    args.wdi_clean, root, "wdi", required=True, option_name="--wdi-clean")
            if unsd_explicit:
                paths["unsd"] = cc.resolve_clean_path(
                    args.unsd_clean, root, "unsd", required=True, option_name="--unsd-clean")
        else:
            paths["wdi"] = cc.resolve_clean_path(
                None, root, "wdi", required=False, option_name="--wdi-clean")
            paths["unsd"] = cc.resolve_clean_path(
                None, root, "unsd", required=False, option_name="--unsd-clean")
        groups = [g for g in ("wdi", "unsd") if paths[g] is not None]
        if not groups:
            raise FileNotFoundError(
                f"no cleaned WDI or UNSD table found under {root}; "
                "pass --wdi-clean (and optionally --unsd-clean) or set --root")
        return groups, paths

    if requested == "wdi":
        paths["wdi"] = cc.resolve_clean_path(
            args.wdi_clean, root, "wdi", required=True, option_name="--wdi-clean")
        return ["wdi"], paths
    if requested == "unsd":
        paths["unsd"] = cc.resolve_clean_path(
            args.unsd_clean, root, "unsd", required=True, option_name="--unsd-clean")
        return ["unsd"], paths
    paths["wdi"] = cc.resolve_clean_path(
        args.wdi_clean, root, "wdi", required=True, option_name="--wdi-clean")
    paths["unsd"] = cc.resolve_clean_path(
        args.unsd_clean, root, "unsd", required=True, option_name="--unsd-clean")
    return ["wdi", "unsd"], paths


def build(args: argparse.Namespace) -> dict:
    root = cc.resolve_root(args.root)
    groups, clean_paths = select_sources(args, root)
    catalog_path = cc.resolve_catalog_path(args.catalog, root)
    catalog_sha = cc.sha256_file(catalog_path)
    catalog = cc.read_catalog(catalog_path)

    inputs = [catalog_path] + [p for p in clean_paths.values() if p is not None]
    out_dir = cc.validate_out_dir(args.out, inputs=inputs)

    clean_dfs: dict[str, pd.DataFrame] = {}
    clean_meta: dict[str, dict] = {}
    for group in groups:
        path = clean_paths[group]
        assert path is not None
        df = cc.read_clean_parquet(path)
        clean_dfs[group] = df
        clean_meta[group] = {
            "file": path.name,
            "sha256": cc.sha256_file(path),
            "rows": int(len(df)),
        }

    selected_tables = [t for t in cc.TABLE_ORDER if cc.TABLES[t]["group"] in groups]
    lookup: dict[str, dict] = {}
    tables_out: dict[str, pd.DataFrame] = {}
    coverage_rows: list[dict] = []
    table_summaries: list[dict] = []

    for table_name in selected_tables:
        cfg = cc.TABLES[table_name]
        prepared = cc.prepare_clean_rows(
            clean_dfs[cfg["group"]], table_name, catalog, clean_meta[cfg["group"]]["sha256"])
        out = cc.build_wide_table(table_name, prepared, catalog, lookup)
        tables_out[table_name] = out
        coverage_rows.extend(cc.coverage_by_year(table_name, out))
        table_summaries.append({
            "table": table_name,
            "rows": int(len(out)),
            "year_min": int(out["year"].min()),
            "year_max": int(out["year"].max()),
            "valid_gdp": int(out["valid_gdp"].sum()),
            "reported_by_indicator": {
                label: int(out[f"{label}_value"].notna().sum())
                for label, _, _ in cfg["indicators"]
            },
        })

    metadata_df = pd.DataFrame(
        [{"metadata_id": k, **v} for k, v in sorted(lookup.items())])
    if len(metadata_df):
        metadata_df = metadata_df[
            ["metadata_id"] + cc.METADATA_FIELDS + ["source", "license_status"]]
    else:
        metadata_df = pd.DataFrame(
            columns=["metadata_id"] + cc.METADATA_FIELDS + ["source", "license_status"])
    coverage_df = pd.DataFrame(coverage_rows)

    out_dir.mkdir(parents=True, exist_ok=True)
    for table_name in selected_tables:
        cc.write_csv_parquet(tables_out[table_name], out_dir, table_name)
    metadata_df.to_csv(out_dir / "metadata_dictionary.csv", index=False, encoding="utf-8-sig")
    coverage_df.to_csv(out_dir / "coverage_by_year.csv", index=False, encoding="utf-8-sig")

    manifest = {
        "status": "built",
        "sources": groups,
        "tables": table_summaries,
        "entity_count": int(len(catalog)),
        "years": [cc.MIN_YEAR, cc.MAX_YEAR],
        "rows_per_table": int(len(catalog) * len(cc.YEARS)),
        "metadata_records": int(len(lookup)),
        "inputs": {
            "catalog": {"file": catalog_path.name, "sha256": catalog_sha},
            "clean": clean_meta,
        },
    }
    (out_dir / "country_tables_build.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"built {len(selected_tables)} tables: {', '.join(selected_tables)}")
    print(
        f"entities={len(catalog)} years={cc.MIN_YEAR}-{cc.MAX_YEAR} "
        f"rows_per_table={len(catalog) * len(cc.YEARS)} "
        f"metadata_records={len(lookup)}")
    for item in table_summaries:
        print(
            f"  {item['table']}: rows={item['rows']} valid_gdp={item['valid_gdp']} "
            f"reported=" + ",".join(
                f"{k}={v}" for k, v in item["reported_by_indicator"].items()))
    return manifest


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        build(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
