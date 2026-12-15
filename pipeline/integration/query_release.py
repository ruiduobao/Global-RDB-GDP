#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified query entry for integration release outputs.

Examples (run with python -I):
  python -I query_release.py summary
  python -I query_release.py long --iso3 CHN --year 2020 --primary-only --limit 20
  python -I query_release.py long --source-dir 02_dose --level 1 --year-min 2015 --year-max 2023
  python -I query_release.py gaps --iso3 FRA --year 2020 --level 0
  python -I query_release.py stat-gaps --iso3 CHN
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

DEFAULT_LONG_COLS = [
    "source_dir", "source", "geo_id", "geo_name", "iso3", "level", "parent_id",
    "year", "sector", "measure", "price", "unit", "value", "status",
    "entity_key", "value_kind", "measure_class", "price_class", "status_class",
    "usable_amount", "primary_candidate", "primary_rule", "primary_source_dir",
    "level_map_status", "source_level_raw",
]
DEFAULT_GAP_COLS = [
    "entity_key", "iso3", "entity_name", "year", "level", "gap_status",
    "has_usable_amount", "has_model_or_percapita", "has_stat_level_record",
    "n_records", "n_usable_amount_records", "n_sources", "n_distinct_geo_ids",
    "n_expected_geo_ids", "n_missing_geo_ids", "coverage_status",
    "full_coverage_verified", "sources",
]
DEFAULT_STAT_COLS = [
    "entity_key", "iso3", "entity_name", "year", "level", "n_records",
    "n_amount_records", "n_usable_amount_records", "n_percapita_records",
    "n_distinct_geo_ids", "n_sources", "sources", "usable_sources",
    "has_usable_amount", "has_model_or_percapita",
]


def parse_csv_list(s: str | None) -> list[str] | None:
    if s is None or str(s).strip() == "":
        return None
    return [x.strip() for x in str(s).split(",") if x.strip() != ""]


def print_rows(rows: list[dict], columns: list[str], fmt: str, limit: int) -> None:
    if limit and limit > 0:
        rows = rows[:limit]
    if fmt == "json":
        print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        return
    if fmt == "csv":
        w = csv.DictWriter(sys.stdout, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
        return
    # simple readable table
    def s(v):
        if v is None:
            return ""
        if isinstance(v, bool):
            return "True" if v else "False"
        return str(v)
    widths = {c: max(len(c), *(len(s(r.get(c))) for r in rows)) if rows else len(c) for c in columns}
    print("\t".join(c.ljust(widths[c]) for c in columns))
    print("\t".join("-" * widths[c] for c in columns))
    for r in rows:
        print("\t".join(s(r.get(c)).ljust(widths[c]) for c in columns))


def build_filter(args):
    expr = None

    def add(cond):
        nonlocal expr
        expr = cond if expr is None else (expr & cond)

    sd_list = parse_csv_list(getattr(args, "source_dir", None))
    if sd_list:
        add(ds.field("source_dir").isin(sd_list))
    src_list = parse_csv_list(getattr(args, "source", None))
    if src_list:
        add(ds.field("source").isin(src_list))
    iso_list = parse_csv_list(getattr(args, "iso3", None))
    if iso_list:
        add(ds.field("iso3").isin([x.upper() for x in iso_list]))
    ek_list = parse_csv_list(getattr(args, "entity_key", None))
    if ek_list:
        add(ds.field("entity_key").isin(ek_list))
    geo_list = parse_csv_list(getattr(args, "geo_id", None))
    if geo_list:
        add(ds.field("geo_id").isin(geo_list))
    y = getattr(args, "year", None)
    if y is not None:
        add(ds.field("year") == int(y))
    ymin = getattr(args, "year_min", None)
    if ymin is not None:
        add(ds.field("year") >= int(ymin))
    ymax = getattr(args, "year_max", None)
    if ymax is not None:
        add(ds.field("year") <= int(ymax))
    lv = parse_csv_list(getattr(args, "level", None))
    if lv:
        add(ds.field("level").isin([int(x) for x in lv]))
    sector_vals = parse_csv_list(getattr(args, "sector", None))
    if sector_vals:
        # Comma-separated multi-select, e.g. --sector A,I,S
        add(ds.field("sector").isin(sector_vals))
    for field in ["measure", "price", "unit", "status", "value_kind", "measure_class", "gap_status", "coverage_status"]:
        val = getattr(args, field, None)
        if val is not None:
            add(ds.field(field) == val)
    if getattr(args, "primary_only", False):
        add(ds.field("primary_candidate") == True)  # noqa: E712
    if getattr(args, "usable_only", False):
        add(ds.field("usable_amount") == True)  # noqa: E712
    return expr


def cmd_long(args, release: Path) -> int:
    index_path = release / "index" / "file_index.csv"
    paths: list[str] = []
    available_cols: list[str] | None = None
    if index_path.exists():
        with index_path.open(encoding="utf-8-sig", newline="") as f:
            idx_rows = list(csv.DictReader(f))
        sd_filter = set(parse_csv_list(args.source_dir) or [])
        lic_filter = set(parse_csv_list(getattr(args, "license_status", None)) or [])
        exclude_restricted = bool(getattr(args, "exclude_restricted", False))
        for r in idx_rows:
            if sd_filter and r.get("source_dir") not in sd_filter:
                continue
            lstat = r.get("license_status", "review_required")
            if exclude_restricted and lstat == "restricted_local_only":
                continue
            if lic_filter and lstat not in lic_filter:
                continue
            p = release / r["relative_path"]
            if p.exists():
                paths.append(str(p))
    empty_schema = release / "long" / "empty_schema.parquet"
    if not paths:
        # Distinguish "build has no long data at all" (error) from "index exists
        # but source/license filters selected zero partitions" (valid empty result;
        # never fall back to unfiltered data).
        idx_rows_any = []
        if index_path.exists():
            with index_path.open(encoding="utf-8-sig", newline="") as f:
                idx_rows_any = list(csv.DictReader(f))
        if idx_rows_any:
            schema_json = release / "long" / "_schema.json"
            if schema_json.exists():
                sd = json.loads(schema_json.read_text(encoding="utf-8"))
                available_cols = []
                for key in ("standard_fields", "derived_fields", "extension_fields"):
                    for fld in sd.get(key, []):
                        n = fld.get("name") if isinstance(fld, dict) else None
                        if n and n not in available_cols:
                            available_cols.append(n)
            if available_cols is None:
                for r in idx_rows_any:
                    pth = release / r.get("relative_path", "")
                    if pth.exists():
                        available_cols = pq.ParquetFile(pth).schema_arrow.names
                        break
            rows = []
        elif empty_schema.exists():
            available_cols = ds.dataset(str(empty_schema), format="parquet").to_table().schema.names
            rows = []
        else:
            print("No long-table parquet files found under release/long. Run build_release.py first.", file=sys.stderr)
            return 2
    else:
        dataset = ds.dataset(paths, format="parquet")
        available_cols = dataset.schema.names
        expr = build_filter(args)
        scanner = dataset.scanner(filter=expr) if expr is not None else dataset.scanner()
        rows = []
        limit = args.limit
        for batch in scanner.to_batches():
            for r in batch.to_pylist():
                rows.append(r)
                if limit and limit > 0 and len(rows) >= limit:
                    break
            if limit and limit > 0 and len(rows) >= limit:
                break
    cols = parse_csv_list(args.columns) or DEFAULT_LONG_COLS
    cols = [c for c in cols if available_cols is None or c in available_cols]
    print_rows(rows, cols, args.format, args.limit)
    return 0


def cmd_gaps(args, release: Path) -> int:
    path = release / "gaps" / "entity_year_level_gaps.parquet"
    if not path.exists():
        print(f"Gap file not found: {path}", file=sys.stderr)
        return 2
    dataset = ds.dataset(str(path), format="parquet")
    expr = build_filter(args)
    table = dataset.to_table(filter=expr) if expr is not None else dataset.to_table()
    rows = table.to_pylist()
    cols = parse_csv_list(args.columns) or DEFAULT_GAP_COLS
    cols = [c for c in cols if c in table.schema.names]
    print_rows(rows, cols, args.format, args.limit)
    return 0


def cmd_stat_gaps(args, release: Path) -> int:
    path = release / "gaps" / "statistical_level_coverage.parquet"
    if not path.exists():
        print(f"Statistical level file not found: {path}", file=sys.stderr)
        return 2
    dataset = ds.dataset(str(path), format="parquet")
    expr = build_filter(args)
    table = dataset.to_table(filter=expr) if expr is not None else dataset.to_table()
    rows = table.to_pylist()
    cols = parse_csv_list(args.columns) or DEFAULT_STAT_COLS
    cols = [c for c in cols if c in table.schema.names]
    print_rows(rows, cols, args.format, args.limit)
    return 0


def cmd_summary(args, release: Path) -> int:
    path = release / "coverage" / "coverage_summary.csv"
    if not path.exists():
        manifest = release / "manifest" / "release_manifest.json"
        if manifest.exists():
            m = json.loads(manifest.read_text(encoding="utf-8"))
            for k, v in m.get("counts", {}).items():
                print(f"{k}\t{v}")
            return 0
        print(f"Summary file not found under {release}", file=sys.stderr)
        return 2
    with path.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            print(f"{r.get('metric')}\t{r.get('value')}")
    return 0


def add_common_filters(p, long_mode: bool = False) -> None:
    p.add_argument("--source-dir", default=None, help="Comma-separated source_dir e.g. 01_national,02_dose")
    if long_mode:
        p.add_argument("--source", default=None, help="Comma-separated original source values")
    p.add_argument("--iso3", default=None, help="Comma-separated ISO3 codes")
    p.add_argument("--entity-key", default=None, help="Comma-separated entity keys")
    if long_mode:
        p.add_argument("--geo-id", default=None, help="Comma-separated geo_id values")
    p.add_argument("--year", type=int, default=None)
    p.add_argument("--year-min", type=int, default=None)
    p.add_argument("--year-max", type=int, default=None)
    p.add_argument("--level", default=None, help="Comma-separated levels, e.g. 0,1,-1")
    if long_mode:
        for field in ["sector", "measure", "price", "unit", "status", "value_kind", "measure_class"]:
            p.add_argument(f"--{field.replace('_', '-')}", dest=field, default=None)
        p.add_argument("--primary-only", action="store_true")
        p.add_argument("--usable-only", action="store_true")
        p.add_argument("--exclude-restricted", action="store_true",
                       help="Exclude long-table partitions whose license_status is restricted_local_only (e.g. GEDA 2005)")
        p.add_argument("--license-status", default=None,
                       help="Comma-separated license_status filter on index partitions, e.g. review_required")
    else:
        for field in ["gap_status", "coverage_status"]:
            p.add_argument(f"--{field.replace('_', '-')}", dest=field, default=None)
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--format", choices=["table", "csv", "json"], default="table")
    p.add_argument("--columns", default=None, help="Comma-separated output columns")


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve()
    sys.path.insert(0, str(here.parent))
    from paths import resolve_release_dir
    default_release = resolve_release_dir(None)
    ap = argparse.ArgumentParser(description="Query integration release outputs")
    ap.add_argument("--release-dir", default=str(default_release))
    sub = ap.add_subparsers(dest="command", required=True)

    p_long = sub.add_parser("long", help="Query merged long table")
    add_common_filters(p_long, long_mode=True)
    p_gaps = sub.add_parser("gaps", help="Query entity-year-level 0-3 gaps")
    add_common_filters(p_gaps, long_mode=False)
    p_stat = sub.add_parser("stat-gaps", help="Query level -1 statistical-area coverage separately")
    add_common_filters(p_stat, long_mode=False)
    p_sum = sub.add_parser("summary", help="Print coverage summary")
    p_sum.add_argument("--format", choices=["table"], default="table")
    p_sum.add_argument("--limit", type=int, default=0)

    args = ap.parse_args(argv)
    release = Path(args.release_dir).resolve()
    if args.command == "long":
        return cmd_long(args, release)
    if args.command == "gaps":
        return cmd_gaps(args, release)
    if args.command == "stat-gaps":
        return cmd_stat_gaps(args, release)
    if args.command == "summary":
        return cmd_summary(args, release)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
