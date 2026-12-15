#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Repeatable multi-source GDP panel release builder.

Reads all `<NN>_*/clean/*.parquet` under the source root (read-only), validates
the 13 minimum fields, preserves extension columns, writes compressed
per-source partitioned Parquet long tables, primary-candidate comparison info,
entity x year x level 0-3 missingness gaps (with a fixed world/UN entity
denominator), statistical-level (-1) coverage separately, coverage CSVs, hashes,
manifest and run log.

Only writes inside the requested --out directory (default ./integration_release).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import shutil
import sys
import time
import traceback
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

# Allow `python -I script.py`
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from release_lib import (
    ALLOWED_LEVELS, ALLOWED_LEVELS as _ALLOWED, COVERAGE_LEVEL_FIELDS,
    DERIVED_FIELDS, DERIVED_TYPES, LEVEL_MAP_FIELDS, REQUIRED_FIELDS,
    RESERVED_FIELDS, STANDARD_TYPES, YEAR_MAX, YEAR_MIN,
    LevelCrosswalk, RegionUniverse, classify_measure, classify_price,
    classify_status, classify_value_kind, discover_clean_files,
    discover_level_crosswalk, discover_region_universe, discover_source_dirs,
    is_usable_amount, load_catalog, load_priority, norm_token, norm_str_array,
    cast_float64_array, cast_int64_array, parse_native_level_numeric, priority_for,
    resolve_entity_key, sha256_file, sha256_text, USABLE_STATUS_CLASSES,
)

from paths import RULES_DIR, ensure_safe_output_dir, resolve_catalog, resolve_panel_root, resolve_release_dir

SCHEMA_VERSION = "1.0"

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


class BuildError(RuntimeError):
    pass


class BuildLogger:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.f = path.open("w", encoding="utf-8", newline="")
        self.t0 = time.time()

    def _write(self, level: str, msg: str) -> None:
        elapsed = time.time() - self.t0
        line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} +{elapsed:7.2f}s] {level}: {msg}"
        print(line, flush=True)
        self.f.write(line + "\n")
        self.f.flush()

    def info(self, msg: str) -> None:
        self._write("INFO", msg)

    def warning(self, msg: str) -> None:
        self._write("WARN", msg)

    def error(self, msg: str) -> None:
        self._write("ERROR", msg)

    def close(self) -> None:
        self.f.close()


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def write_parquet(path: Path, table: pa.Table) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd", compression_level=3, use_dictionary=True)


def norm_array(arr: pa.Array, upper: bool = False, empty_to_null: bool = False) -> pa.Array:
    a = norm_str_array(arr, upper=upper)
    if empty_to_null:
        is_empty = pc.fill_null(pc.equal(a, ""), False)
        a = pc.if_else(is_empty, pa.scalar(None, type=pa.string()), a)
    return a


def fill_str(arr: pa.Array) -> pa.Array:
    return pc.fill_null(arr, "")


def mask_nonempty(arr: pa.Array) -> pa.Array:
    return pc.fill_null(pc.not_equal(arr, ""), False)


def cast_ext_array(arr: pa.Array, target_type: pa.DataType) -> pa.Array:
    if pa.types.is_null(arr.type):
        return pa.nulls(len(arr), type=target_type)
    if target_type == pa.string():
        if pa.types.is_string(arr.type) or pa.types.is_large_string(arr.type):
            return pc.cast(arr, pa.string(), safe=False)
        try:
            return pc.cast(arr, pa.string(), safe=False)
        except Exception:
            return pa.array([None if v is None else str(v) for v in arr.to_pylist()], type=pa.string())
    try:
        return pc.cast(arr, target_type, safe=False)
    except Exception:
        # Conservative fallback should not occur because conflicting extension
        # types are resolved to string during schema union.
        raise BuildError(f"Cannot cast extension column of type {arr.type} to {target_type}")


class LongPartWriterManager:
    def __init__(self, stage: Path, schema: pa.Schema, max_part_rows: int,
                 max_output_bytes: int, logger: BuildLogger):
        self.base = stage / "long" / "by_source"
        self.schema = schema
        self.max_part_rows = max_part_rows
        self.max_output_bytes = max_output_bytes
        self.logger = logger
        self.states: dict[str, dict] = {}
        self.index_records: list[dict] = []
        self.total_bytes = 0
        self.total_rows = 0

    def _open_new(self, rec: dict) -> dict:
        sd = rec["source_dir"]
        pkey = rec["partition_key"]
        key = (sd, pkey)
        st = self.states.setdefault(key, {
            "part_idx": 0, "writer": None, "path": None, "rows": 0,
            "min_year": None, "max_year": None, "rec": rec,
        })
        st["rec"] = rec
        part_idx = st["part_idx"]
        d = self.base / sd / pkey
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"part-{part_idx:05d}.parquet"
        writer = pq.ParquetWriter(path, self.schema, compression="zstd", compression_level=3, use_dictionary=True)
        st["writer"] = writer
        st["path"] = path
        st["rel"] = f"long/by_source/{sd}/{pkey}/part-{part_idx:05d}.parquet"
        st["rows"] = 0
        st["min_year"] = None
        st["max_year"] = None
        st["part_idx"] = part_idx + 1
        return st

    def _close_current(self, key: tuple[str, str]) -> None:
        st = self.states.get(key)
        if not st or st.get("writer") is None:
            return
        path: Path = st["path"]
        st["writer"].close()
        st["writer"] = None
        size = path.stat().st_size
        sha = sha256_file(path)
        self.total_bytes += size
        if self.total_bytes > self.max_output_bytes:
            raise BuildError(
                f"Output long-table bytes {self.total_bytes} exceed budget {self.max_output_bytes}"
            )
        rec = st["rec"]
        self.index_records.append({
            "relative_path": st["rel"],
            "source_dir": rec["source_dir"],
            "source_file": rec["relative_path"],
            "source_file_sha256": rec["sha256"],
            "partition_key": rec["partition_key"],
            "license_status": rec["license_status"],
            "license_note": rec["license_note"],
            "rows": st["rows"],
            "bytes": size,
            "sha256": sha,
            "min_year": st["min_year"],
            "max_year": st["max_year"],
        })
        st["rows"] = 0
        st["min_year"] = None
        st["max_year"] = None

    def write(self, rec: dict, table: pa.Table) -> None:
        if table.num_rows == 0:
            return
        if table.schema != self.schema:
            table = table.cast(self.schema)
        sd = rec["source_dir"]
        key = (sd, rec["partition_key"])
        st = self.states.get(key)
        if not st or st.get("writer") is None:
            st = self._open_new(rec)
        start = 0
        n = table.num_rows
        while start < n:
            if st["rows"] >= self.max_part_rows:
                self._close_current(key)
                st = self._open_new(rec)
            capacity = self.max_part_rows - st["rows"]
            take = min(capacity, n - start)
            sub = table.slice(start, take)
            st["writer"].write_table(sub)
            st["rows"] += take
            years = sub.column("year").drop_null()
            if len(years) > 0:
                mm = pc.min_max(years).as_py()
                if mm.get("min") is not None:
                    st["min_year"] = mm["min"] if st["min_year"] is None else min(st["min_year"], mm["min"])
                    st["max_year"] = mm["max"] if st["max_year"] is None else max(st["max_year"], mm["max"])
            self.total_rows += take
            start += take

    def close_all(self) -> None:
        for key in sorted(self.states):
            self._close_current(key)


class RejectWriterManager:
    schema = pa.schema([
        ("source_dir", pa.string()),
        ("source_file", pa.string()),
        ("row_index", pa.int64()),
        ("reject_reason", pa.string()),
        ("record_json", pa.string()),
    ])

    def __init__(self, stage: Path, max_part_rows: int = 200000):
        self.base = stage / "rejects" / "by_source"
        self.max_part_rows = max_part_rows
        self.states: dict[str, dict] = {}

    def write(self, sd: str, rows: list[dict]) -> None:
        if not rows:
            return
        st = self.states.get(sd)
        if not st or st["writer"] is None or st["rows"] >= self.max_part_rows:
            if st and st["writer"] is not None:
                st["writer"].close()
            st = st or {"part_idx": 0, "writer": None, "rows": 0}
            d = self.base / sd
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"part-{st['part_idx']:05d}.parquet"
            st["writer"] = pq.ParquetWriter(path, self.schema, compression="zstd", compression_level=3)
            st["part_idx"] += 1
            st["rows"] = 0
            self.states[sd] = st
        table = pa.Table.from_pylist(rows, schema=self.schema)
        st["writer"].write_table(table)
        st["rows"] += len(rows)

    def close_all(self) -> None:
        for st in self.states.values():
            if st.get("writer") is not None:
                st["writer"].close()
                st["writer"] = None


class OverlapWriter:
    schema = pa.schema([
        ("comparison_group_id", pa.string()),
        ("entity_key", pa.string()),
        ("iso3", pa.string()),
        ("geo_id", pa.string()),
        ("geo_name", pa.string()),
        ("level", pa.int8()),
        ("year", pa.int16()),
        ("sector", pa.string()),
        ("measure", pa.string()),
        ("measure_class", pa.string()),
        ("price", pa.string()),
        ("price_class", pa.string()),
        ("unit", pa.string()),
        ("value_kind", pa.string()),
        ("primary_source_dir", pa.string()),
        ("primary_source", pa.string()),
        ("primary_value", pa.float64()),
        ("primary_status", pa.string()),
        ("primary_status_class", pa.string()),
        ("other_source_dir", pa.string()),
        ("other_source", pa.string()),
        ("other_value", pa.float64()),
        ("other_status", pa.string()),
        ("other_status_class", pa.string()),
        ("same_source", pa.bool_()),
        ("abs_diff", pa.float64()),
        ("rel_diff", pa.float64()),
    ])

    def __init__(self, path: Path, flush_size: int = 5000):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.writer = pq.ParquetWriter(path, self.schema, compression="zstd", compression_level=3)
        self.buf: list[dict] = []
        self.flush_size = flush_size
        self.rows = 0

    def write(self, row: dict) -> None:
        self.buf.append(row)
        if len(self.buf) >= self.flush_size:
            self.flush()

    def flush(self) -> None:
        if self.buf:
            self.writer.write_table(pa.Table.from_pylist(self.buf, schema=self.schema))
            self.rows += len(self.buf)
            self.buf = []

    def close(self) -> bool:
        self.flush()
        self.writer.close()
        if self.rows == 0:
            # Keep an empty schema file only if it was opened; callers may ignore it.
            pass
        return self.rows > 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    here = Path(__file__).resolve()
    default_root = resolve_panel_root(None)
    default_release = resolve_release_dir(None)
    ap = argparse.ArgumentParser(description="Build multi-source GDP panel release")
    ap.add_argument("--root", default=str(default_root), help="Source parent containing NN_*/clean/*.parquet")
    ap.add_argument("--out", default=str(default_release), help="Release output directory (only this is written)")
    ap.add_argument("--catalog", default=str(RULES_DIR / "entity_catalog.csv"),
                    help="Entity catalog CSV; not bundled, obtain/provide separately or build with build_entity_catalog.py")
    ap.add_argument("--priority", default=str(RULES_DIR / "source_priority.csv"))
    ap.add_argument("--level-crosswalk", default=None, help="Optional verified level crosswalk CSV/Parquet")
    ap.add_argument("--crosswalk-source-dirs", default="04_eurostat,05_oecd,09_ardeco",
                    help="Comma-separated source_dirs allowed to use verified level crosswalk (default 04/05/09 only)")
    ap.add_argument("--region-universe", default=None, help="Optional expected region universe for full-coverage checks")
    ap.add_argument("--license-policy", default=str(RULES_DIR / "license_policy.csv"))
    ap.add_argument("--exclude-restricted", action="store_true",
                    help="Skip files whose license_status is restricted_local_only (future local public-subset rebuild; not public release clearance)")
    ap.add_argument("--batch-size", type=int, default=100000)
    ap.add_argument("--max-part-rows", type=int, default=500000)
    ap.add_argument("--max-output-bytes", type=int, default=3 * 1024 * 1024 * 1024)
    ap.add_argument("--max-memory-bytes", type=int, default=3 * 1024 * 1024 * 1024)
    ap.add_argument("--build-id", default=None)
    ap.add_argument("--allow-empty", action="store_true", help="Allow build when no clean parquet files/valid rows exist")
    return ap.parse_args(argv)


def make_file_slug(rel_path: str) -> str:
    rel = rel_path.replace("\\", "/")
    stem = Path(rel).stem
    safe = re.sub(r"[^0-9A-Za-z._-]+", "_", stem).strip("._-") or "file"
    return f"{safe[:40]}__{sha256_text(rel, 10)}"


RESTRICTED_VALUE_RE = re.compile(
    r"(restrict|禁|禁止|no[_ -]?redistribut|not[_ -]?for[_ -]?redistribut|non[_ -]?redistribut|"
    r"local[_ -]?only|internal[_ -]?only|confidential|proprietary|closed|不得再分发|禁止再分发)",
    re.I,
)
LICENSE_COL_RE = re.compile(r"(licen[cs]e|restrict|redistribut|confidential)", re.I)


def load_license_policy(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def policy_match(pattern: str, text: str) -> bool:
    if not pattern:
        return False
    try:
        if pattern.startswith("re:"):
            return re.search(pattern[3:], text, re.I) is not None
        return pattern.lower() in text.lower()
    except Exception:
        return False


def classify_file_license(source_dir: str, rel_path: str, license_values: list[str], source_values: list[str],
                          policy_rows: list[dict]) -> tuple[str, str]:
    """Return (license_status, note). Default is review_required; only explicit
    restricted markers/policy rules become restricted_local_only."""
    status = "review_required"
    note = "No explicit open/cleared license marker in clean table or rules/license_policy.csv; audit before external release."
    for v in license_values:
        if RESTRICTED_VALUE_RE.search(v):
            status = "restricted_local_only"
            note = f"Restricted marker found in license/restriction column: {v[:200]}"
            break
    file_text = rel_path.replace("\\", "/")
    file_name = Path(rel_path).name
    # Collect all matching rules with specificity. Restricted wins over any review
    # rule; otherwise the most specific match (file_name > source > source_dir)
    # wins. This prevents broad review rules from downgrading restricted sources.
    matches: list[tuple[int, int, str, str]] = []
    for order, pr in enumerate(policy_rows):
        sd_pat = str(pr.get("source_dir", "") or "").strip()
        if sd_pat and sd_pat not in ("*", source_dir):
            continue
        field = str(pr.get("match_field", "") or "").strip().lower()
        pat = str(pr.get("match_pattern", "") or "").strip()
        if not pat:
            continue
        hit = False
        specificity = 0
        if field == "file_name":
            hit = policy_match(pat, file_name) or policy_match(pat, file_text)
            specificity = 3
        elif field == "source":
            hit = any(policy_match(pat, sv) for sv in source_values)
            specificity = 2
        elif field == "source_dir":
            hit = policy_match(pat, source_dir)
            specificity = 1
        if hit:
            pstatus = str(pr.get("license_status", "") or "review_required").strip() or "review_required"
            pnote = str(pr.get("note", "") or "").strip()
            matches.append((specificity, -order, pstatus, pnote))
    if matches:
        restricted = [m for m in matches if m[2] == "restricted_local_only"]
        pool = restricted if restricted else matches
        # Highest specificity; restricted pool already ensures restricted wins.
        spec, neg_order, pstatus, pnote = max(pool, key=lambda x: (x[0], x[1]))
        if status != "restricted_local_only" or pstatus == "restricted_local_only":
            status = pstatus
            note = pnote or ("Matched restricted license policy." if pstatus == "restricted_local_only" else note)
    return status, note


EXT_MODEL_BOOL_RE = re.compile(
    r"(model_prediction|is_model|model_used|is_estimate(?:d)?|estimated_flag|is_projection|is_forecast|is_interpolated|is_downscaled|predicted)",
    re.I,
)
EXT_DERIVED_BOOL_RE = re.compile(r"^is_derived$", re.I)
EXT_DERIVED_TEXT_COL_RE = re.compile(r"^(derivation|amount_basis|status_group|derivation_method)$", re.I)
EXT_MODEL_TEXT_COL_RE = re.compile(r"(sector_basis|amount_basis|gsm_source_flag|derivation|value_origin)", re.I)
EXT_MODEL_TEXT_VALUE_RE = re.compile(
    r"(model|predict|filled|equal[_ ]?split|backcast|interp|extrapolat|proxy|imputed|synthetic|forecast|projection)",
    re.I,
)
EXT_UNAVAIL_BOOL_COL_RE = re.compile(r"^(has_value|is_available|is_valid_value)$", re.I)


def extension_flags_for_row(i: int, flag_lists: dict[str, list]) -> tuple[bool, bool, bool, bool, bool]:
    """Conservatively detect extension-column model/derived/unavailable markers.

    Structured flags are used (not free-text status_detail), so e.g. 02 GSM
    observed/compiled rows stay observed per-capita rows rather than being
    misread because status_detail mentions the filled series.
    """
    ext_model = False
    ext_derived = False
    ext_unavail = False
    ext_direct_false = False
    ext_inherited_e = False
    for name, vals in flag_lists.items():
        v = vals[i]
        low = name.lower()
        if EXT_MODEL_BOOL_RE.search(name):
            if v is True or str(v).strip().lower() in {"1", "true", "yes"}:
                ext_model = True
        if EXT_DERIVED_BOOL_RE.search(name):
            if v is True or str(v).strip().lower() in {"1", "true", "yes"}:
                ext_derived = True
        if EXT_UNAVAIL_BOOL_COL_RE.search(name):
            if v is False or str(v).strip().lower() in {"0", "false", "no"}:
                ext_unavail = True
        if low == "direct_report_ok":
            if v is False or str(v).strip().lower() in {"0", "false", "no"}:
                ext_direct_false = True
        if low == "status_inherited":
            if str(v or "").strip().upper() == "E":
                ext_inherited_e = True
        if low in {"is_projection", "is_forecast", "is_interpolated"}:
            if v is True or str(v).strip().lower() in {"1", "true", "yes"}:
                ext_model = True
        if EXT_MODEL_TEXT_COL_RE.search(name) and isinstance(v, str):
            if EXT_MODEL_TEXT_VALUE_RE.search(v):
                ext_model = True
        if EXT_DERIVED_TEXT_COL_RE.search(name) and isinstance(v, str):
            if "derived" in v.lower():
                ext_derived = True
    return ext_model, ext_derived, ext_unavail, ext_direct_false, ext_inherited_e


def run_build(args: argparse.Namespace, logger: BuildLogger, build_id: str, work_dir: Path, stage: Path) -> dict:
    root = Path(args.root).resolve()
    out = Path(args.out).resolve()
    if not root.exists():
        raise BuildError(f"Source root does not exist: {root}")
    logger.info(f"Build id: {build_id}")
    logger.info(f"Source root (read-only): {root}")
    logger.info(f"Release output dir: {out}")
    logger.info(f"Batch size: {args.batch_size}; max part rows: {args.max_part_rows}; "
                f"output budget: {args.max_output_bytes} bytes; memory budget: {args.max_memory_bytes} bytes")

    # --- Load references ---
    catalog_rows, catalog_lookup = load_catalog(Path(args.catalog))
    logger.info(f"Entity denominator catalog loaded: {len(catalog_rows)} entities from {args.catalog}")
    priorities, priority_rows = load_priority(Path(args.priority))
    logger.info(f"Source priority rules loaded: {len(priorities)} rows from {args.priority}")
    license_policy_path = Path(args.license_policy)
    license_policy_rows = load_license_policy(license_policy_path)
    logger.info(f"License policy loaded: {len(license_policy_rows)} rows from {license_policy_path}")
    cautions_path = RULES_DIR / "level_cautions.csv"
    level_cautions: list[dict] = []
    if cautions_path.exists():
        with cautions_path.open(encoding="utf-8-sig", newline="") as f:
            level_cautions = list(csv.DictReader(f))
        logger.info(f"Level cautions loaded: {len(level_cautions)} rows from {cautions_path}")

    crosswalk_path = discover_level_crosswalk(root, args.level_crosswalk)
    crosswalk_allowed = {x.strip() for x in str(args.crosswalk_source_dirs).split(",") if x.strip()}
    crosswalk = LevelCrosswalk(crosswalk_path, allowed_source_dirs=crosswalk_allowed)
    if crosswalk_path is None:
        logger.info("Verified level crosswalk: not found; original level retained for every row (including -1).")
    else:
        logger.info(f"Verified level crosswalk: {crosswalk_path}; raw_rules={crosswalk.rule_count_raw}; "
                    f"allowed_source_dirs={sorted(crosswalk_allowed)}; sha256={crosswalk.sha256}; load_error={crosswalk.load_error}")

    universe_path = discover_region_universe(root, args.region_universe)
    universe = RegionUniverse(universe_path)
    if universe_path is None:
        logger.info("Region universe: not found; subnational gap reports presence only and never claims full coverage.")
    else:
        logger.info(f"Region universe: {universe_path}; entries={len(universe.entries)}; "
                    f"sha256={universe.sha256}; load_error={universe.load_error}")

    # --- Discover source dirs/files and hash input ---
    source_dirs = discover_source_dirs(root)
    source_info: list[dict] = []
    for sd_path in source_dirs:
        sd = sd_path.name
        rank, p_label, p_rationale = priority_for(sd, priorities)
        files = discover_clean_files(sd_path)
        source_info.append({
            "path": sd_path, "source_dir": sd, "rank": rank,
            "priority_label": p_label, "rationale": p_rationale,
            "clean_files": files,
        })
    source_info.sort(key=lambda x: (x["rank"], x["source_dir"]))

    file_records: list[dict] = []
    rejected_files: list[dict] = []
    valid_files: list[dict] = []
    for si in source_info:
        sd = si["source_dir"]
        if not si["clean_files"]:
            logger.info(f"Source dir {sd}: no clean/*.parquet files found.")
        for path in si["clean_files"]:
            rel = path.relative_to(root).as_posix()
            rec = {
                "source_dir": sd, "path": path, "source_path_original": str(path), "relative_path": rel,
                "bytes": 0, "sha256": "", "modified_utc": "",
                "rows_in_file": None, "status": "valid_schema", "error": "", "schema": None,
            }
            try:
                # Freeze a stable snapshot inside the release work directory so that
                # concurrent upstream rewrites cannot change a file mid-build.
                snapshot_dir = work_dir / "snapshot" / sd
                snapshot_dir.mkdir(parents=True, exist_ok=True)
                pkey = make_file_slug(rel)
                snapshot_path = snapshot_dir / f"{pkey}.parquet"
                shutil.copyfile(path, snapshot_path)
                size = snapshot_path.stat().st_size
                sha = sha256_file(snapshot_path)
                rec["path"] = snapshot_path
                rec["bytes"] = size
                rec["sha256"] = sha
                rec["modified_utc"] = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
                pf = pq.ParquetFile(snapshot_path)
                schema = pf.schema_arrow
                rec["schema"] = schema
                rec["rows_in_file"] = pf.metadata.num_rows if pf.metadata is not None else None
                rec["partition_key"] = pkey
                rec["license_values"] = []
                rec["license_status"] = "review_required"
                rec["license_note"] = ""
                lic_cols = [f.name for f in schema if LICENSE_COL_RE.search(f.name) and f.name not in REQUIRED_FIELDS]
                read_cols = list(lic_cols)
                if license_policy_rows:
                    read_cols = sorted(set(read_cols + (["source"] if "source" in schema.names else [])))
                lic_vals: list[str] = []
                src_vals: list[str] = []
                if read_cols:
                    try:
                        lt = pq.read_table(rec["path"], columns=read_cols)
                        for c in lic_cols:
                            if c in lt.schema.names:
                                carr = lt.column(c)
                                if pa.types.is_boolean(carr.type):
                                    if any(bool(x) for x in set(carr.to_pylist()) if x is not None):
                                        lic_vals.append(f"{c}=True")
                                else:
                                    for v in set(carr.to_pylist()):
                                        if v is not None and str(v).strip() != "":
                                            lic_vals.append(str(v).strip())
                        if "source" in lt.schema.names:
                            src_vals = [str(v) for v in set(lt.column("source").to_pylist()) if v is not None]
                    except Exception as exc:
                        logger.warning(f"Could not read license/source columns from {rel}: {exc}")
                rec["license_values"] = lic_vals[:100]
                rec["license_status"], rec["license_note"] = classify_file_license(
                    sd, rel, lic_vals[:1000], src_vals[:1000], license_policy_rows
                )
                missing = [c for c in REQUIRED_FIELDS if c not in schema.names]
                if missing:
                    rec["status"] = "rejected_file_missing_required_fields"
                    rec["error"] = "missing required columns: " + ",".join(missing)
                    rejected_files.append({
                        "source_dir": sd, "relative_path": rel, "bytes": size, "sha256": sha,
                        "error": rec["error"], "license_status": rec["license_status"],
                    })
                    logger.warning(f"Rejected file {rel}: {rec['error']}")
                elif args.exclude_restricted and rec["license_status"] == "restricted_local_only":
                    rec["status"] = "excluded_restricted_local_only"
                    rec["error"] = "Excluded by --exclude-restricted because license_status=restricted_local_only"
                    logger.warning(f"Excluded restricted file {rel}: {rec['license_note']}")
                else:
                    valid_files.append(rec)
                    logger.info(f"Accepted file for processing: {rel} ({size} bytes, rows={rec['rows_in_file']}, license={rec['license_status']})")
            except FileNotFoundError as exc:
                rec["status"] = "rejected_file_missing_at_snapshot"
                rec["error"] = f"{type(exc).__name__}: {exc}"
                rec["license_status"] = rec.get("license_status", "review_required")
                rec["license_note"] = rec.get("license_note", "")
                rec["partition_key"] = rec.get("partition_key", make_file_slug(rel))
                rejected_files.append({
                    "source_dir": sd, "relative_path": rel, "bytes": rec.get("bytes", 0),
                    "sha256": rec.get("sha256", ""), "error": rec["error"],
                    "license_status": rec["license_status"],
                })
                logger.warning(f"Input file vanished before snapshot: {rel}")
            except Exception as exc:
                rec["status"] = "rejected_file_unreadable"
                rec["error"] = f"{type(exc).__name__}: {exc}"
                rec["license_status"] = rec.get("license_status", "review_required")
                rec["license_note"] = rec.get("license_note", "")
                rec["partition_key"] = rec.get("partition_key", make_file_slug(rel))
                rejected_files.append({
                    "source_dir": sd, "relative_path": rel, "bytes": size, "sha256": sha,
                    "error": rec["error"], "license_status": rec["license_status"],
                })
                logger.error(f"Rejected unreadable file {rel}: {rec['error']}")
            file_records.append(rec)

    if not valid_files and not args.allow_empty:
        raise BuildError("No valid clean/*.parquet files found. Use --allow-empty only for an explicit schema/gap baseline.")

    # --- Unified schema: standard 13 + derived + union of extension columns ---
    standard_fields = [(name, STANDARD_TYPES[name]) for name in REQUIRED_FIELDS]
    derived_fields = [(name, typ) for name, typ in DERIVED_FIELDS]
    orig_extra_names = sorted({
        fld.name
        for rec in valid_files
        for fld in rec["schema"]
        if fld.name not in REQUIRED_FIELDS
    })
    ext_rename: dict[str, str] = {}
    taken = set(RESERVED_FIELDS)
    for name in orig_extra_names:
        target = name
        if name in RESERVED_FIELDS:
            target = "ext__" + name
        while target in taken:
            target = "ext__" + target
        taken.add(target)
        ext_rename[name] = target
    ext_type_lists: dict[str, list[pa.DataType]] = defaultdict(list)
    for rec in valid_files:
        for fld in rec["schema"]:
            if fld.name in REQUIRED_FIELDS:
                continue
            target = ext_rename[fld.name]
            ext_type_lists[target].append(fld.type)
    ext_specs: list[tuple[str, pa.DataType]] = []
    for target in sorted(ext_type_lists):
        types = ext_type_lists[target]
        uniq = {str(t) for t in types}
        if len(uniq) == 1:
            t = types[0]
            if pa.types.is_null(t):
                t = pa.string()
        else:
            t = pa.string()
        ext_specs.append((target, t))
    ext_type_map = dict(ext_specs)
    unified_schema = pa.schema(standard_fields + derived_fields + ext_specs)
    logger.info(f"Unified long schema: 13 standard + {len(derived_fields)} derived + {len(ext_specs)} extension columns")

    schema_doc = {
        "schema_version": SCHEMA_VERSION,
        "standard_fields": [{"name": n, "type": str(t)} for n, t in standard_fields],
        "derived_fields": [{"name": n, "type": str(t)} for n, t in derived_fields],
        "extension_fields": [{"name": n, "type": str(t)} for n, t in ext_specs],
        "extension_rename_map": ext_rename,
        "level_semantics": {
            "0": "country/economy", "1": "confirmed admin level 1",
            "2": "confirmed admin level 2", "3": "confirmed admin level 3",
            "-1": "statistical area or undetermined level; kept separate from 0-3 gaps",
        },
        "value_kind": "amount / per_capita / per_worker / index_or_rate / other",
        "measure_class": "GDP / GVA / OTHER",
        "price_class": "current / constant / ppp / unspecified / other",
        "status_class": "observed_reported / observed_definition_differs / model_prediction / backcast / mixed_non_observed / derived_non_observed / limited_compilation / source_estimate / flagged_non_observed / zero_value_pending_review / unavailable / unknown; only observed_reported and observed_definition_differs amount rows with zero_value_review=false can be usable_amount/primary candidates",
        "zero_value_review": "true for any amount value == 0 (original value and status preserved); observed amount zeros become status_class=zero_value_pending_review and are not usable_amount/primary candidates; already non-observed classes keep their class. Not a claim that every zero is wrong.",
        "price_class_note": "price_class is a coarse grouping (current/constant/ppp/unspecified/other); e.g. current_pps is current-price PPS (price_class=current, raw price/unit preserve current_pps/PPS). Cross-currency comparisons must use raw price + unit, not coarse price_class alone.",
        "primary_candidate_rule": "Only usable_amount rows compete; within a comparison group (entity_key/geo, level, year, sector token, measure_class, price token, unit token, value_kind, status_class) the highest-priority source (lowest source_priority number) first seen is primary; ties/duplicates are not primary and are recorded in comparison/overlap_pairs.parquet.",
    }

    # --- Accumulators ---
    source_stats: dict[str, dict] = {}
    for si in source_info:
        sd = si["source_dir"]
        source_stats[sd] = {
            "source_dir": sd, "priority_rank": si["rank"], "priority_label": si["priority_label"],
            "rationale": si["rationale"], "files_found": len(si["clean_files"]),
            "files_used": 0, "files_rejected": 0, "rows_raw": 0, "rows_valid": 0, "rows_rejected": 0,
            "input_bytes": 0, "input_hashes": [], "distinct_sources": set(), "distinct_entities": set(),
            "years_min": None, "years_max": None, "levels": set(), "value_kinds": Counter(),
            "units": set(), "usable_rows": 0, "model_rows": 0, "percapita_rows": 0,
            "stat_unverified_rows": 0, "unmatched_rows": 0, "output_rows": 0, "output_files": 0,
            "output_bytes": 0, "output_hashes": [], "license_values": set(),
            "files_excluded_restricted": 0, "license_status_files": Counter(),
            "non_observed_rows": 0,
        }
    for rec in file_records:
        ss = source_stats[rec["source_dir"]]
        ss["input_bytes"] += rec["bytes"]
        ss["input_hashes"].append((rec["relative_path"], rec["sha256"]))
        ss["license_status_files"][rec.get("license_status", "review_required")] += 1
        if rec["status"] == "excluded_restricted_local_only":
            ss["files_excluded_restricted"] += 1
        elif rec["status"] != "valid_schema":
            ss["files_rejected"] += 1
        else:
            ss["files_used"] += 1

    source_year_stats: dict[tuple[str, int], dict] = {}
    reject_reason_counter: Counter = Counter()
    gap_state: dict[tuple[str, int, int], dict] = {}
    observed_entities: dict[str, dict] = {}
    observed_sources: dict[str, set] = defaultdict(set)
    unmatched_counter: Counter = Counter()
    appendix_counter: dict[tuple, list] = {}
    primary_seen: dict[str, tuple] = {}
    comparison_summary: dict[tuple, dict] = {}
    license_col_re = re.compile(r"(licen[cs]e|restrict|confidential)", re.I)

    long_mgr = LongPartWriterManager(stage, unified_schema, args.max_part_rows, args.max_output_bytes, logger)
    reject_mgr = RejectWriterManager(stage)
    overlap_path = stage / "comparison" / "overlap_pairs.parquet"
    overlap_writer = OverlapWriter(overlap_path)

    total_rows_raw = 0
    total_rows_valid = 0
    total_rows_rejected = 0
    total_unmatched = 0
    max_batch_bytes = 0
    batch_count = 0
    logger.info(f"Starting processing of {len(valid_files)} file(s) ...")

    def update_gap_state(entity_key: str, year: int, level: int, source_label: str, source_dir: str,
                         geo_id: str, value_kind: str, status_class: str, usable: bool,
                         zero_review: bool = False) -> None:
        key = (entity_key, year, level)
        st = gap_state.get(key)
        if st is None:
            st = {
                "n_records": 0, "n_amount": 0, "n_usable": 0, "n_model": 0,
                "n_model_prediction": 0, "n_backcast": 0, "n_mixed": 0,
                "n_derived": 0, "n_limited": 0, "n_source_estimate": 0, "n_flagged": 0,
                "n_zero_review": 0,
                "n_non_observed": 0, "n_percapita": 0, "n_per_worker": 0,
                "sources": set(), "usable_sources": set(),
                "model_sources": set(), "non_observed_sources": set(), "percap_sources": set(),
                "per_worker_sources": set(),
                "source_dirs": set(), "geo_ids": set(),
            }
            gap_state[key] = st
        st["n_records"] += 1
        if zero_review:
            st["n_zero_review"] += 1
        if value_kind == "amount":
            st["n_amount"] += 1
            if status_class not in USABLE_STATUS_CLASSES:
                st["n_non_observed"] += 1
                st["non_observed_sources"].add(source_label)
        if usable:
            st["n_usable"] += 1
            st["usable_sources"].add(source_label)
        if status_class in ("model_prediction", "backcast", "source_estimate"):
            st["n_model"] += 1
            st["model_sources"].add(source_label)
        if status_class == "model_prediction":
            st["n_model_prediction"] += 1
        elif status_class == "backcast":
            st["n_backcast"] += 1
        elif status_class == "mixed_non_observed":
            st["n_mixed"] += 1
        elif status_class == "derived_non_observed":
            st["n_derived"] += 1
        elif status_class == "limited_compilation":
            st["n_limited"] += 1
        elif status_class == "source_estimate":
            st["n_source_estimate"] += 1
        elif status_class == "flagged_non_observed":
            st["n_flagged"] += 1
        if value_kind == "per_capita":
            st["n_percapita"] += 1
            st["percap_sources"].add(source_label)
        if value_kind == "per_worker":
            st["n_per_worker"] += 1
            st["per_worker_sources"].add(source_label)
        st["sources"].add(source_label)
        st["source_dirs"].add(source_dir)
        st["geo_ids"].add(geo_id)

    # Process in priority order so first usable amount in a group is primary.
    for rec in valid_files:
        sd = rec["source_dir"]
        rank = source_stats[sd]["priority_rank"]
        path: Path = rec["path"]
        rel_path = rec["relative_path"]
        file_sha = rec["sha256"]
        logger.info(f"Processing {rel_path} (source_dir={sd}, priority={rank}) ...")
        pf = pq.ParquetFile(path)
        file_row_offset = 0
        file_valid = 0
        file_rejected = 0
        file_raw = 0
        try:
            batch_iter = pf.iter_batches(batch_size=args.batch_size)
            for batch in batch_iter:
                batch_count += 1
                n = batch.num_rows
                if n == 0:
                    continue
                batch_bytes = int(sum(col.nbytes for col in batch.columns))
                if batch_bytes > max_batch_bytes:
                    max_batch_bytes = batch_bytes
                if batch_bytes > args.max_memory_bytes:
                    raise BuildError(
                        f"Single batch estimated bytes {batch_bytes} exceed memory budget {args.max_memory_bytes}; "
                        f"reduce --batch-size"
                    )
                cols = {name: batch.column(batch.schema.get_field_index(name)) for name in batch.schema.names}

                source_arr = fill_str(norm_array(cols["source"]))
                geo_id_arr = fill_str(norm_array(cols["geo_id"]))
                geo_name_arr = fill_str(norm_array(cols["geo_name"]))
                iso3_arr = norm_array(cols["iso3"], upper=True, empty_to_null=True)
                parent_arr = norm_array(cols["parent_id"], empty_to_null=True)
                sector_arr = fill_str(norm_array(cols["sector"]))
                measure_arr = fill_str(norm_array(cols["measure"]))
                price_arr = fill_str(norm_array(cols["price"]))
                unit_arr = fill_str(norm_array(cols["unit"]))
                status_arr = fill_str(norm_array(cols["status"]))
                year64 = cast_int64_array(cols["year"])
                level64 = cast_int64_array(cols["level"])
                value64 = cast_float64_array(cols["value"])

                conds = [
                    mask_nonempty(source_arr),
                    mask_nonempty(geo_id_arr),
                    mask_nonempty(sector_arr),
                    mask_nonempty(measure_arr),
                    pc.and_(pc.is_valid(year64), pc.and_(pc.greater_equal(year64, YEAR_MIN), pc.less_equal(year64, YEAR_MAX))),
                    pc.and_(pc.is_valid(level64), pc.is_in(level64, value_set=pa.array(list(ALLOWED_LEVELS), type=pa.int64()))),
                    pc.and_(pc.is_valid(value64), pc.is_finite(value64)),
                ]
                valid_mask = conds[0]
                for c in conds[1:]:
                    valid_mask = pc.and_(valid_mask, c)
                valid_mask = pc.fill_null(valid_mask, False)
                n_valid = int(pc.sum(pc.cast(valid_mask, pa.int64())).as_py() or 0)
                n_invalid = n - n_valid

                # Reject rows with a clear reason; never silently drop.
                if n_invalid:
                    invalid_idx = pc.indices_nonzero(pc.invert(valid_mask)).to_pylist()
                    src_l = source_arr.to_pylist()
                    geo_l = geo_id_arr.to_pylist()
                    sec_l = sector_arr.to_pylist()
                    meas_l = measure_arr.to_pylist()
                    year_l = year64.to_pylist()
                    level_l = level64.to_pylist()
                    value_l = value64.to_pylist()
                    reason_pairs = []
                    for idx in invalid_idx:
                        reasons = []
                        if not src_l[idx]:
                            reasons.append("missing_source")
                        if not geo_l[idx]:
                            reasons.append("missing_geo_id")
                        if not sec_l[idx]:
                            reasons.append("missing_sector")
                        if not meas_l[idx]:
                            reasons.append("missing_measure")
                        y = year_l[idx]
                        if y is None:
                            reasons.append("year_missing_or_non_integer")
                        elif y < YEAR_MIN or y > YEAR_MAX:
                            reasons.append(f"year_out_of_range_{y}")
                        lv = level_l[idx]
                        if lv is None:
                            reasons.append("level_missing_or_non_integer")
                        elif lv not in ALLOWED_LEVELS:
                            reasons.append(f"invalid_level_{lv}")
                        v = value_l[idx]
                        if v is None:
                            reasons.append("value_missing_or_non_numeric")
                        elif not math.isfinite(float(v)):
                            reasons.append("value_non_finite")
                        reasons_s = ";".join(reasons) or "invalid_row"
                        reason_pairs.append((idx, reasons_s))
                        reject_reason_counter[(sd, reasons_s)] += 1
                    raw_table = pa.Table.from_batches([batch])
                    invalid_idx_pa = pa.array([x[0] for x in reason_pairs], type=pa.int64())
                    raw_rows = raw_table.take(invalid_idx_pa).to_pylist()
                    reject_rows = []
                    for (idx, reasons_s), raw_row in zip(reason_pairs, raw_rows):
                        reject_rows.append({
                            "source_dir": sd, "source_file": rel_path,
                            "row_index": int(file_row_offset + idx),
                            "reject_reason": reasons_s,
                            "record_json": json.dumps(raw_row, ensure_ascii=False, default=str),
                        })
                    reject_mgr.write(sd, reject_rows)
                    file_rejected += n_invalid
                    sy = source_year_stats.setdefault((sd, -1), {
                        "rows_valid": 0, "rows_rejected": 0, "entities": set(), "levels": set(),
                        "amount_rows": 0, "percapita_rows": 0, "model_rows": 0,
                        "non_observed_amount_rows": 0,
                        "usable_amount_rows": 0, "stat_unverified_rows": 0,
                        "units": set(), "value_kinds": set(), "n_sources": set(),
                    })
                    sy["rows_rejected"] += n_invalid

                if n_valid:
                    fb = pa.Table.from_batches([batch]).filter(valid_mask)
                    # Filtered standard arrays
                    source_f = source_arr.filter(valid_mask)
                    geo_id_f = geo_id_arr.filter(valid_mask)
                    geo_name_f = geo_name_arr.filter(valid_mask)
                    iso3_f = iso3_arr.filter(valid_mask)
                    parent_f = parent_arr.filter(valid_mask)
                    sector_f = sector_arr.filter(valid_mask)
                    measure_f = measure_arr.filter(valid_mask)
                    price_f = price_arr.filter(valid_mask)
                    unit_f = unit_arr.filter(valid_mask)
                    status_f = status_arr.filter(valid_mask)
                    year_f = year64.filter(valid_mask)
                    level_f = level64.filter(valid_mask)
                    value_f = value64.filter(valid_mask)

                    # Filtered extension arrays, cast to unified schema
                    ext_arrays: list[pa.Array] = []
                    for target, target_type in ext_specs:
                        orig_name = None
                        for o, t in ext_rename.items():
                            if t == target:
                                orig_name = o
                                break
                        if orig_name is not None and orig_name in batch.schema.names:
                            arr = batch.column(batch.schema.get_field_index(orig_name)).filter(valid_mask)
                            ext_arrays.append(cast_ext_array(arr, target_type))
                        else:
                            ext_arrays.append(pa.nulls(n_valid, type=target_type))

                    # License/restriction extension values per source
                    for name in batch.schema.names:
                        if name in REQUIRED_FIELDS:
                            continue
                        if license_col_re.search(name):
                            arr = batch.column(batch.schema.get_field_index(name)).filter(valid_mask)
                            for v in set(arr.to_pylist()):
                                if v is not None and str(v).strip() != "":
                                    if len(source_stats[sd]["license_values"]) < 100:
                                        source_stats[sd]["license_values"].add(str(v).strip())

                    # Extension flag columns for conservative model/unavailable detection
                    flag_lists: dict[str, list] = {}
                    for name in batch.schema.names:
                        if name in REQUIRED_FIELDS:
                            continue
                        low = name.lower()
                        if (EXT_MODEL_BOOL_RE.search(name) or EXT_UNAVAIL_BOOL_COL_RE.search(name)
                                or EXT_DERIVED_BOOL_RE.search(name) or EXT_DERIVED_TEXT_COL_RE.search(name)
                                or low in {"is_projection", "is_forecast", "is_interpolated",
                                           "direct_report_ok", "status_inherited"}
                                or EXT_MODEL_TEXT_COL_RE.search(name)):
                            if name in fb.schema.names:
                                flag_lists[name] = fb.column(name).to_pylist()

                    # Optional version/native-level hints for 04/05/09 crosswalk precision
                    version_col_lists: dict[str, list] = {}
                    if crosswalk.path is not None and sd in crosswalk.allowed_source_dirs:
                        for name in batch.schema.names:
                            if name in REQUIRED_FIELDS:
                                continue
                            if re.search(r"(version|native_level|grid_family|numerator|geo_version|codelist)", name, re.I):
                                if name in fb.schema.names:
                                    version_col_lists[name] = fb.column(name).to_pylist()

                    native_level_l = None
                    if "native_level" in fb.schema.names:
                        native_level_l = fb.column("native_level").to_pylist()
                    level_mismatch_l = None
                    if "level_mismatch" in fb.schema.names:
                        level_mismatch_l = fb.column("level_mismatch").to_pylist()

                    # Python lists for derived logic
                    source_l = source_f.to_pylist()
                    geo_id_l = geo_id_f.to_pylist()
                    geo_name_l = geo_name_f.to_pylist()
                    iso3_l = [x or "" for x in iso3_f.to_pylist()]
                    parent_l = parent_f.to_pylist()
                    sector_l = sector_f.to_pylist()
                    measure_l = measure_f.to_pylist()
                    price_l = price_f.to_pylist()
                    unit_l = unit_f.to_pylist()
                    status_l = status_f.to_pylist()
                    year_l = year_f.to_pylist()
                    raw_level_l = level_f.to_pylist()
                    value_l = value_f.to_pylist()

                    d_source_dir = []
                    d_source_file = []
                    d_source_sha = []
                    d_priority = []
                    d_entity = []
                    d_value_kind = []
                    d_measure_class = []
                    d_price_class = []
                    d_status_class = []
                    d_usable = []
                    d_group = []
                    d_primary = []
                    d_primary_rule = []
                    d_primary_sd = []
                    d_final_level = []
                    d_raw_level = []
                    d_level_mapped = []
                    d_level_status = []
                    d_level_rule = []
                    d_level_note = []
                    d_zero_review = []

                    ss = source_stats[sd]
                    for i in range(n_valid):
                        src = source_l[i] or sd
                        geo_id = geo_id_l[i]
                        geo_name = geo_name_l[i]
                        iso = iso3_l[i]
                        yr = int(year_l[i])
                        raw_level = int(raw_level_l[i])
                        val = float(value_l[i])
                        sector = sector_l[i]
                        measure = measure_l[i]
                        price = price_l[i]
                        unit = unit_l[i]
                        status = status_l[i]

                        vh = []
                        if version_col_lists:
                            for vname, vvals in version_col_lists.items():
                                vv = vvals[i]
                                if vv is not None and str(vv).strip() != "":
                                    vh.append(f"{vname}={vv}")
                        nl_text = native_level_l[i] if native_level_l is not None else ""
                        nl_num = parse_native_level_numeric(nl_text)
                        lmismatch = False
                        if level_mismatch_l is not None:
                            v_mm = level_mismatch_l[i]
                            lmismatch = bool(v_mm) if v_mm is not None else False
                        lm = crosswalk.map(sd, geo_id, raw_level, yr, iso3=iso, version_hints=vh,
                                           native_level_num=nl_num, level_mismatch=lmismatch)
                        final_level = int(lm["level"])
                        if final_level not in ALLOWED_LEVELS:
                            final_level = raw_level

                        ek, is_obs = resolve_entity_key(iso, geo_id, final_level, catalog_lookup, geo_name)
                        if is_obs and ek:
                            if ek not in observed_entities:
                                observed_entities[ek] = {
                                    "entity_key": ek,
                                    "iso3": iso if iso else "",
                                    "wb_code": "",
                                    "un_code": "",
                                    "name_en": geo_name or ek,
                                    "in_wb217": 0,
                                    "in_un_roster": 0,
                                    "entity_origin": "observed_in_source",
                                    "note": f"Observed in clean source data (first source_dir={sd}); not in base catalog.",
                                }
                            observed_sources[ek].add(sd)

                        measure_class = classify_measure(measure)
                        value_kind = classify_value_kind(measure, unit)
                        price_class = classify_price(price, unit)
                        status_class = classify_status(status)
                        ext_model, ext_derived, ext_unavail, ext_direct_false, ext_inherited_e = extension_flags_for_row(i, flag_lists)
                        observed_like = status_class in ("observed_reported", "observed_definition_differs", "unknown", "unavailable")
                        if ext_inherited_e:
                            status_class = "model_prediction"
                        elif ext_model and observed_like:
                            status_class = "model_prediction"
                        elif ext_derived and observed_like:
                            status_class = "derived_non_observed"
                        elif ext_unavail and status_class in ("observed_reported", "observed_definition_differs", "unknown"):
                            status_class = "unavailable"
                        if ext_direct_false and status_class in ("observed_reported", "observed_definition_differs"):
                            status_class = "flagged_non_observed"
                        zero_review = bool(value_kind == "amount" and val == 0.0)
                        if zero_review and status_class in USABLE_STATUS_CLASSES:
                            status_class = "zero_value_pending_review"
                        usable = is_usable_amount(value_kind, status_class)

                        entity_group = (iso if iso else geo_id) if final_level == 0 else (f"{iso}:{geo_id}" if iso else geo_id)
                        group_key = "|".join([
                            entity_group, str(final_level), str(yr),
                            norm_token(sector) or "unspecified",
                            measure_class, norm_token(price) or "unspecified",
                            norm_token(unit) or "unspecified", value_kind, status_class,
                        ])
                        gid = sha256_text(group_key)

                        primary_candidate = False
                        primary_rule = ""
                        primary_source_dir = ""
                        if usable:
                            existing = primary_seen.get(gid)
                            if existing is None:
                                primary_candidate = True
                                primary_rule = "highest_priority_usable_amount"
                                primary_source_dir = sd
                                primary_seen[gid] = (sd, src, val, status, status_class, rank)
                            else:
                                psd, psrc, pval, pstatus, pclass, prank = existing
                                primary_source_dir = psd
                                if psd == sd:
                                    primary_rule = "duplicate_within_same_source_after_first"
                                elif prank == rank:
                                    primary_rule = "same_priority_lower_order"
                                else:
                                    primary_rule = "lower_priority_source"
                                abs_diff = abs(val - pval)
                                rel_diff = abs_diff / abs(pval) if pval not in (0.0, -0.0) else None
                                same_source = (psd == sd and psrc == src)
                                overlap_writer.write({
                                    "comparison_group_id": gid,
                                    "entity_key": ek,
                                    "iso3": iso or None,
                                    "geo_id": geo_id,
                                    "geo_name": geo_name,
                                    "level": final_level,
                                    "year": yr,
                                    "sector": sector,
                                    "measure": measure,
                                    "measure_class": measure_class,
                                    "price": price,
                                    "price_class": price_class,
                                    "unit": unit,
                                    "value_kind": value_kind,
                                    "primary_source_dir": psd,
                                    "primary_source": psrc,
                                    "primary_value": pval,
                                    "primary_status": pstatus,
                                    "primary_status_class": pclass,
                                    "other_source_dir": sd,
                                    "other_source": src,
                                    "other_value": val,
                                    "other_status": status,
                                    "other_status_class": status_class,
                                    "same_source": same_source,
                                    "abs_diff": abs_diff,
                                    "rel_diff": rel_diff,
                                })
                                ckey = (psd, sd, psrc, src, same_source)
                                cs = comparison_summary.setdefault(ckey, {
                                    "primary_source_dir": psd, "other_source_dir": sd,
                                    "primary_source": psrc, "other_source": src, "same_source": same_source,
                                    "n_overlap_rows": 0, "n_diff_rows": 0, "sum_abs_diff": 0.0,
                                    "n_rel_defined": 0, "sum_abs_rel_diff": 0.0, "max_abs_rel_diff": 0.0,
                                })
                                cs["n_overlap_rows"] += 1
                                if abs_diff > 0:
                                    cs["n_diff_rows"] += 1
                                cs["sum_abs_diff"] += abs_diff
                                if rel_diff is not None:
                                    cs["n_rel_defined"] += 1
                                    cs["sum_abs_rel_diff"] += rel_diff
                                    cs["max_abs_rel_diff"] = max(cs["max_abs_rel_diff"], rel_diff)
                        else:
                            rule_map = {
                                "model_prediction": "model_prediction_not_usable",
                                "backcast": "backcast_not_usable",
                                "mixed_non_observed": "mixed_non_observed_not_usable",
                                "derived_non_observed": "derived_non_observed_not_usable",
                                "limited_compilation": "limited_compilation_not_usable",
                                "source_estimate": "source_estimate_not_usable",
                                "flagged_non_observed": "flagged_non_observed_not_usable",
                                "zero_value_pending_review": "zero_value_pending_review_not_usable",
                                "unavailable": "unavailable_status_not_usable",
                                "unknown": "unknown_status_not_usable",
                            }
                            if value_kind != "amount":
                                primary_rule = "non_amount_value"
                            else:
                                primary_rule = rule_map.get(status_class, "not_usable_amount")
                            existing = primary_seen.get(gid)
                            primary_source_dir = existing[0] if existing else ""

                        d_source_dir.append(sd)
                        d_source_file.append(rel_path)
                        d_source_sha.append(file_sha)
                        d_priority.append(rank)
                        d_entity.append(ek)
                        d_value_kind.append(value_kind)
                        d_measure_class.append(measure_class)
                        d_price_class.append(price_class)
                        d_status_class.append(status_class)
                        d_usable.append(usable)
                        d_group.append(gid)
                        d_primary.append(primary_candidate)
                        d_primary_rule.append(primary_rule)
                        d_primary_sd.append(primary_source_dir)
                        d_final_level.append(final_level)
                        d_raw_level.append(raw_level)
                        d_level_mapped.append(bool(lm["mapped"]))
                        d_level_status.append(lm["status"])
                        d_level_rule.append(lm["rule_version"])
                        d_level_note.append(lm["note"])
                        d_zero_review.append(zero_review)

                        # Level-mapping appendix: record all rows when a crosswalk is
                        # present or when an unverified -1 level is retained.
                        if crosswalk.path is not None or raw_level == -1:
                            akey = (sd, geo_id, geo_name, iso, raw_level, final_level,
                                    str(lm["status"]), str(lm["rule_version"]), str(lm["note"]))
                            ent = appendix_counter.get(akey)
                            if ent is None:
                                appendix_counter[akey] = [1, yr, yr]
                            else:
                                ent[0] += 1
                                if yr < ent[1]:
                                    ent[1] = yr
                                if yr > ent[2]:
                                    ent[2] = yr

                        # Gap state and coverage
                        if ek:
                            update_gap_state(ek, yr, final_level, src, sd, geo_id, value_kind, status_class, usable, zero_review)
                        else:
                            total_unmatched += 1
                            ss["unmatched_rows"] += 1
                            unmatched_counter[(sd, iso, geo_id, geo_name, final_level)] += 1

                        ss["distinct_sources"].add(src)
                        if ek:
                            ss["distinct_entities"].add(ek)
                        ss["levels"].add(final_level)
                        ss["value_kinds"][value_kind] += 1
                        ss["units"].add(unit or "unspecified")
                        if usable:
                            ss["usable_rows"] += 1
                        if status_class in ("model_prediction", "backcast", "source_estimate"):
                            ss["model_rows"] += 1
                        if value_kind == "amount" and status_class not in USABLE_STATUS_CLASSES:
                            ss["non_observed_rows"] += 1
                        if value_kind == "per_capita":
                            ss["percapita_rows"] += 1
                        if final_level == -1:
                            ss["stat_unverified_rows"] += 1
                        ss["years_min"] = yr if ss["years_min"] is None else min(ss["years_min"], yr)
                        ss["years_max"] = yr if ss["years_max"] is None else max(ss["years_max"], yr)

                        sy = source_year_stats.setdefault((sd, yr), {
                            "rows_valid": 0, "rows_rejected": 0, "entities": set(), "levels": set(),
                            "amount_rows": 0, "percapita_rows": 0, "model_rows": 0,
                            "non_observed_amount_rows": 0,
                            "usable_amount_rows": 0, "stat_unverified_rows": 0,
                            "units": set(), "value_kinds": set(), "n_sources": set(),
                        })
                        sy["rows_valid"] += 1
                        if ek:
                            sy["entities"].add(ek)
                        sy["levels"].add(final_level)
                        sy["value_kinds"].add(value_kind)
                        sy["units"].add(unit or "unspecified")
                        sy["n_sources"].add(src)
                        if value_kind == "amount":
                            sy["amount_rows"] += 1
                        if value_kind == "per_capita":
                            sy["percapita_rows"] += 1
                        if status_class in ("model_prediction", "backcast", "source_estimate"):
                            sy["model_rows"] += 1
                        if value_kind == "amount" and status_class not in USABLE_STATUS_CLASSES:
                            sy["non_observed_amount_rows"] += 1
                        if usable:
                            sy["usable_amount_rows"] += 1
                        if final_level == -1:
                            sy["stat_unverified_rows"] += 1

                    # Build output table in unified schema order
                    arrays: list[pa.Array] = [
                        source_f, geo_id_f, geo_name_f, pc.cast(iso3_f, pa.string()),
                        pa.array(d_final_level, type=pa.int8()),
                        parent_f, pc.cast(year_f, pa.int16()), sector_f, measure_f,
                        price_f, unit_f, pc.cast(value_f, pa.float64()), status_f,
                        pa.array(d_source_dir, type=pa.string()),
                        pa.array(d_source_file, type=pa.string()),
                        pa.array(d_source_sha, type=pa.string()),
                        pa.array(d_priority, type=pa.int16()),
                        pa.array(d_entity, type=pa.string()),
                        pa.array(d_value_kind, type=pa.string()),
                        pa.array(d_measure_class, type=pa.string()),
                        pa.array(d_price_class, type=pa.string()),
                        pa.array(d_status_class, type=pa.string()),
                        pa.array(d_usable, type=pa.bool_()),
                        pa.array(d_group, type=pa.string()),
                        pa.array(d_primary, type=pa.bool_()),
                        pa.array(d_primary_rule, type=pa.string()),
                        pa.array(d_primary_sd, type=pa.string()),
                        pa.array(d_raw_level, type=pa.int8()),
                        pa.array(d_level_mapped, type=pa.bool_()),
                        pa.array(d_level_status, type=pa.string()),
                        pa.array(d_level_rule, type=pa.string()),
                        pa.array(d_level_note, type=pa.string()),
                        pa.array(d_zero_review, type=pa.bool_()),
                    ] + ext_arrays
                    out_table = pa.Table.from_arrays(arrays, schema=unified_schema)
                    long_mgr.write(rec, out_table)
                    file_valid += n_valid

                file_raw += n
                file_row_offset += n
        except BuildError:
            raise
        except Exception as exc:
            raise BuildError(f"Error while processing {rel_path}: {type(exc).__name__}: {exc}") from exc

        rec["rows_valid"] = file_valid
        rec["rows_rejected"] = file_rejected
        rec["rows_in_file"] = file_row_offset
        total_rows_raw += file_raw
        total_rows_valid += file_valid
        total_rows_rejected += file_rejected
        source_stats[sd]["rows_raw"] += file_raw
        source_stats[sd]["rows_valid"] += file_valid
        source_stats[sd]["rows_rejected"] += file_rejected
        logger.info(f"Finished {rel_path}: raw={file_raw}, valid={file_valid}, rejected={file_rejected}")

    # Close long writers, then finalize reject/overlap writers.
    long_mgr.close_all()
    reject_mgr.close_all()
    has_overlap = overlap_writer.close()
    if not has_overlap:
        try:
            overlap_path.unlink()
        except OSError:
            pass

    logger.info(f"All files processed: raw={total_rows_raw}, valid={total_rows_valid}, rejected={total_rows_rejected}; "
                f"long bytes={long_mgr.total_bytes}; batch_count={batch_count}; max_batch_bytes={max_batch_bytes}")

    # Fill source output stats from part index
    for idx_rec in long_mgr.index_records:
        ss = source_stats[idx_rec["source_dir"]]
        ss["output_rows"] += idx_rec["rows"]
        ss["output_files"] += 1
        ss["output_bytes"] += idx_rec["bytes"]
        ss["output_hashes"].append((idx_rec["relative_path"], idx_rec["sha256"]))

    # --- Entity denominator = base catalog + observed extras ---
    base_keys = {str(r["entity_key"]).strip() for r in catalog_rows}
    all_entities: list[dict] = []
    for r in catalog_rows:
        er = dict(r)
        er["in_base_catalog"] = True
        all_entities.append(er)
    for ek in sorted(observed_entities):
        if ek in base_keys:
            continue
        er = dict(observed_entities[ek])
        er["in_base_catalog"] = False
        if observed_sources.get(ek):
            er["note"] = (er.get("note", "") + " sources=" + ";".join(sorted(observed_sources[ek]))).strip()
        all_entities.append(er)
    # Deterministic order: catalog first (sorted by entity_key), then observed extras sorted.
    all_entities.sort(key=lambda x: (0 if x.get("in_base_catalog") else 1, str(x["entity_key"])))
    entity_by_key = {str(e["entity_key"]): e for e in all_entities}
    logger.info(f"Gap denominator entities: base={len(catalog_rows)}, observed_extra={len(all_entities)-len(catalog_rows)}, total={len(all_entities)}")

    # --- Gaps: entity x year x level 0-3 ---
    gap_fields = [
        "entity_key", "iso3", "wb_code", "un_code", "entity_name", "entity_origin",
        "in_base_catalog", "in_wb217", "in_un_roster", "year", "level", "gap_status",
        "has_usable_amount", "has_model_or_estimate", "has_model_prediction", "has_backcast",
        "has_mixed_non_observed", "has_derived_non_observed", "has_limited_compilation",
        "has_source_estimate", "has_flagged_non_observed", "has_zero_value_review",
        "has_percapita", "has_per_worker",
        "has_model_or_percapita", "has_non_observed_amount", "has_any_record", "has_stat_level_record",
        "has_subnational_record_any_level", "subnational_levels_present",
        "n_records", "n_amount_records", "n_usable_amount_records",
        "n_model_or_estimate_records", "n_model_prediction_records", "n_backcast_records",
        "n_mixed_records", "n_derived_non_observed_records", "n_limited_compilation_records",
        "n_source_estimate_records", "n_flagged_non_observed_records", "n_zero_value_review_records",
        "n_non_observed_amount_records", "n_percapita_records",
        "n_per_worker_records", "n_stat_level_records",
        "n_sources", "n_usable_sources", "n_model_or_percapita_sources", "n_non_observed_sources",
        "sources", "usable_sources", "model_or_percapita_sources", "per_worker_sources",
        "non_observed_sources", "source_dirs",
        "n_distinct_geo_ids", "n_expected_geo_ids", "n_missing_geo_ids",
        "coverage_status", "full_coverage_verified",
    ]
    gap_rows: list[dict] = []
    stat_entities = set()
    for e in all_entities:
        ek = str(e["entity_key"])
        for yr in range(YEAR_MIN, YEAR_MAX + 1):
            stat_st = gap_state.get((ek, yr, -1))
            stat_present = stat_st is not None
            if stat_present:
                stat_entities.add(ek)
            stat_n = stat_st["n_records"] if stat_present else 0
            sub_present_levels = [lv for lv in (1, 2, 3) if (ek, yr, lv) in gap_state]
            has_sub_any = bool(sub_present_levels)
            sub_levels_str = ";".join(str(x) for x in sub_present_levels)
            for lvl in (0, 1, 2, 3):
                st = gap_state.get((ek, yr, lvl))
                n_records = st["n_records"] if st else 0
                n_amount = st["n_amount"] if st else 0
                n_usable = st["n_usable"] if st else 0
                n_model = st["n_model"] if st else 0
                n_mpred = st["n_model_prediction"] if st else 0
                n_back = st["n_backcast"] if st else 0
                n_mixed = st["n_mixed"] if st else 0
                n_derived = st["n_derived"] if st else 0
                n_limited = st["n_limited"] if st else 0
                n_srcest = st["n_source_estimate"] if st else 0
                n_flagged = st["n_flagged"] if st else 0
                n_zero_review = st["n_zero_review"] if st else 0
                n_non_obs = st["n_non_observed"] if st else 0
                n_percap = st["n_percapita"] if st else 0
                n_per_worker = st["n_per_worker"] if st else 0
                has_usable = n_usable > 0
                has_model = n_model > 0
                has_mpred = n_mpred > 0
                has_back = n_back > 0
                has_mixed = n_mixed > 0
                has_derived = n_derived > 0
                has_limited = n_limited > 0
                has_srcest = n_srcest > 0
                has_flagged = n_flagged > 0
                has_zero_review = n_zero_review > 0
                has_non_obs = n_non_obs > 0
                has_percap = n_percap > 0
                has_per_worker = n_per_worker > 0
                has_mp = has_model or has_percap or has_per_worker
                has_any = n_records > 0
                sources = st["sources"] if st else set()
                usable_sources = st["usable_sources"] if st else set()
                mp_sources = ((st["model_sources"] | st["percap_sources"] | st["per_worker_sources"])
                              if st else set())
                non_obs_sources = st["non_observed_sources"] if st else set()
                source_dirs = st["source_dirs"] if st else set()
                geo_ids = st["geo_ids"] if st else set()
                n_distinct = len(geo_ids)

                if lvl == 0:
                    coverage_status = "country_level"
                    full_cov = False
                    n_expected = None
                    n_missing = None
                else:
                    expected = universe.expected(ek, lvl, yr)
                    if n_distinct == 0:
                        coverage_status = "no_region_records"
                        full_cov = False
                        n_expected = len(expected) if expected is not None else None
                        n_missing = len(expected) if expected is not None else None
                    elif expected is None:
                        coverage_status = "some_regions_only_universe_unknown"
                        full_cov = False
                        n_expected = None
                        n_missing = None
                    else:
                        missing = expected - geo_ids
                        n_expected = len(expected)
                        n_missing = len(missing)
                        if n_expected > 0 and len(missing) == 0:
                            coverage_status = "full_coverage_verified"
                            full_cov = True
                        elif n_expected == 0:
                            coverage_status = "some_regions_only_empty_universe"
                            full_cov = False
                        else:
                            coverage_status = "partial_of_named_universe"
                            full_cov = False

                if has_usable:
                    gap_status = "available_amount"
                elif has_mp:
                    gap_status = "model_or_percapita_only"
                elif has_non_obs:
                    gap_status = "non_observed_amount_only"
                elif has_any:
                    gap_status = "non_amount_only"
                elif stat_present:
                    gap_status = "admin_level_unverified_only"
                else:
                    gap_status = "no_source"

                gap_rows.append({
                    "entity_key": ek,
                    "iso3": e.get("iso3", ""),
                    "wb_code": e.get("wb_code", ""),
                    "un_code": e.get("un_code", ""),
                    "entity_name": e.get("name_en", e.get("entity_name", "")),
                    "entity_origin": e.get("entity_origin", ""),
                    "in_base_catalog": bool(e.get("in_base_catalog", False)),
                    "in_wb217": int(e.get("in_wb217", 0) or 0),
                    "in_un_roster": int(e.get("in_un_roster", 0) or 0),
                    "year": yr,
                    "level": lvl,
                    "gap_status": gap_status,
                    "has_usable_amount": has_usable,
                    "has_model_or_estimate": has_model,
                    "has_model_prediction": has_mpred,
                    "has_backcast": has_back,
                    "has_mixed_non_observed": has_mixed,
                    "has_derived_non_observed": has_derived,
                    "has_limited_compilation": has_limited,
                    "has_source_estimate": has_srcest,
                    "has_flagged_non_observed": has_flagged,
                    "has_zero_value_review": has_zero_review,
                    "has_percapita": has_percap,
                    "has_per_worker": has_per_worker,
                    "has_model_or_percapita": has_mp,
                    "has_non_observed_amount": has_non_obs,
                    "has_any_record": has_any,
                    "has_stat_level_record": stat_present,
                    "has_subnational_record_any_level": has_sub_any,
                    "subnational_levels_present": sub_levels_str,
                    "n_records": n_records,
                    "n_amount_records": n_amount,
                    "n_usable_amount_records": n_usable,
                    "n_model_or_estimate_records": n_model,
                    "n_model_prediction_records": n_mpred,
                    "n_backcast_records": n_back,
                    "n_mixed_records": n_mixed,
                    "n_derived_non_observed_records": n_derived,
                    "n_limited_compilation_records": n_limited,
                    "n_source_estimate_records": n_srcest,
                    "n_flagged_non_observed_records": n_flagged,
                    "n_zero_value_review_records": n_zero_review,
                    "n_non_observed_amount_records": n_non_obs,
                    "n_percapita_records": n_percap,
                    "n_per_worker_records": n_per_worker,
                    "n_stat_level_records": stat_n,
                    "n_sources": len(sources),
                    "n_usable_sources": len(usable_sources),
                    "n_model_or_percapita_sources": len(mp_sources),
                    "n_non_observed_sources": len(non_obs_sources),
                    "sources": ";".join(sorted(sources)),
                    "usable_sources": ";".join(sorted(usable_sources)),
                    "model_or_percapita_sources": ";".join(sorted(mp_sources)),
                    "per_worker_sources": ";".join(sorted(st["per_worker_sources"] if st else set())),
                    "non_observed_sources": ";".join(sorted(non_obs_sources)),
                    "source_dirs": ";".join(sorted(source_dirs)),
                    "n_distinct_geo_ids": n_distinct,
                    "n_expected_geo_ids": n_expected,
                    "n_missing_geo_ids": n_missing,
                    "coverage_status": coverage_status,
                    "full_coverage_verified": full_cov,
                })

    gap_schema = pa.schema([
        ("entity_key", pa.string()), ("iso3", pa.string()), ("wb_code", pa.string()),
        ("un_code", pa.string()), ("entity_name", pa.string()), ("entity_origin", pa.string()),
        ("in_base_catalog", pa.bool_()), ("in_wb217", pa.int8()), ("in_un_roster", pa.int8()),
        ("year", pa.int16()), ("level", pa.int8()), ("gap_status", pa.string()),
        ("has_usable_amount", pa.bool_()), ("has_model_or_estimate", pa.bool_()),
        ("has_model_prediction", pa.bool_()), ("has_backcast", pa.bool_()),
        ("has_mixed_non_observed", pa.bool_()), ("has_derived_non_observed", pa.bool_()),
        ("has_limited_compilation", pa.bool_()), ("has_source_estimate", pa.bool_()),
        ("has_flagged_non_observed", pa.bool_()), ("has_zero_value_review", pa.bool_()),
        ("has_percapita", pa.bool_()), ("has_per_worker", pa.bool_()), ("has_model_or_percapita", pa.bool_()),
        ("has_non_observed_amount", pa.bool_()),
        ("has_any_record", pa.bool_()), ("has_stat_level_record", pa.bool_()),
        ("has_subnational_record_any_level", pa.bool_()), ("subnational_levels_present", pa.string()),
        ("n_records", pa.int32()), ("n_amount_records", pa.int32()),
        ("n_usable_amount_records", pa.int32()), ("n_model_or_estimate_records", pa.int32()),
        ("n_model_prediction_records", pa.int32()), ("n_backcast_records", pa.int32()),
        ("n_mixed_records", pa.int32()), ("n_derived_non_observed_records", pa.int32()),
        ("n_limited_compilation_records", pa.int32()), ("n_source_estimate_records", pa.int32()),
        ("n_flagged_non_observed_records", pa.int32()), ("n_zero_value_review_records", pa.int32()),
        ("n_non_observed_amount_records", pa.int32()),
        ("n_percapita_records", pa.int32()), ("n_per_worker_records", pa.int32()),
        ("n_stat_level_records", pa.int32()),
        ("n_sources", pa.int16()), ("n_usable_sources", pa.int16()),
        ("n_model_or_percapita_sources", pa.int16()), ("n_non_observed_sources", pa.int16()),
        ("sources", pa.string()),
        ("usable_sources", pa.string()), ("model_or_percapita_sources", pa.string()),
        ("per_worker_sources", pa.string()),
        ("non_observed_sources", pa.string()),
        ("source_dirs", pa.string()), ("n_distinct_geo_ids", pa.int32()),
        ("n_expected_geo_ids", pa.int32()), ("n_missing_geo_ids", pa.int32()),
        ("coverage_status", pa.string()), ("full_coverage_verified", pa.bool_()),
    ])
    gap_table = pa.Table.from_pylist(gap_rows, schema=gap_schema)
    write_parquet(stage / "gaps" / "entity_year_level_gaps.parquet", gap_table)
    write_csv(stage / "gaps" / "entity_year_level_gaps.csv", gap_fields, gap_rows)
    logger.info(f"Wrote entity-year-level gaps: {len(gap_rows)} rows "
                f"({len(all_entities)} entities x {YEAR_MAX - YEAR_MIN + 1} years x 4 levels)")

    # --- Statistical level (-1) separate table ---
    stat_rows: list[dict] = []
    for (ek, yr, lvl) in sorted(gap_state):
        if lvl != -1:
            continue
        e = entity_by_key.get(ek)
        if e is None:
            continue
        st = gap_state[(ek, yr, lvl)]
        has_usable = st["n_usable"] > 0
        has_model = st["n_model"] > 0
        has_mpred = st["n_model_prediction"] > 0
        has_back = st["n_backcast"] > 0
        has_mixed = st["n_mixed"] > 0
        has_derived = st["n_derived"] > 0
        has_limited = st["n_limited"] > 0
        has_srcest = st["n_source_estimate"] > 0
        has_flagged = st["n_flagged"] > 0
        has_zero_review = st["n_zero_review"] > 0
        has_percap = st["n_percapita"] > 0
        mp_sources = st["model_sources"] | st["percap_sources"] | st["per_worker_sources"]
        stat_rows.append({
            "entity_key": ek,
            "iso3": e.get("iso3", ""),
            "entity_name": e.get("name_en", ""),
            "entity_origin": e.get("entity_origin", ""),
            "in_base_catalog": bool(e.get("in_base_catalog", False)),
            "year": yr,
            "level": -1,
            "level_note": "statistical area or undetermined administrative level; separate from 0-3 gap accounting",
            "n_records": st["n_records"],
            "n_amount_records": st["n_amount"],
            "n_usable_amount_records": st["n_usable"],
            "n_model_or_estimate_records": st["n_model"],
            "n_model_prediction_records": st["n_model_prediction"],
            "n_backcast_records": st["n_backcast"],
            "n_mixed_records": st["n_mixed"],
            "n_derived_non_observed_records": st["n_derived"],
            "n_limited_compilation_records": st["n_limited"],
            "n_source_estimate_records": st["n_source_estimate"],
            "n_flagged_non_observed_records": st["n_flagged"],
            "n_zero_value_review_records": st["n_zero_review"],
            "n_non_observed_amount_records": st["n_non_observed"],
            "n_percapita_records": st["n_percapita"],
            "n_per_worker_records": st["n_per_worker"],
            "n_sources": len(st["sources"]),
            "n_usable_sources": len(st["usable_sources"]),
            "n_model_or_percapita_sources": len(mp_sources),
            "sources": ";".join(sorted(st["sources"])),
            "usable_sources": ";".join(sorted(st["usable_sources"])),
            "model_or_percapita_sources": ";".join(sorted(mp_sources)),
            "source_dirs": ";".join(sorted(st["source_dirs"])),
            "n_distinct_geo_ids": len(st["geo_ids"]),
            "has_usable_amount": has_usable,
            "has_model_or_percapita": has_model or has_percap or st["n_per_worker"] > 0,
            "has_model_prediction": has_mpred,
            "has_backcast": has_back,
            "has_mixed_non_observed": has_mixed,
            "has_derived_non_observed": has_derived,
            "has_limited_compilation": has_limited,
            "has_source_estimate": has_srcest,
            "has_flagged_non_observed": has_flagged,
            "has_zero_value_review": has_zero_review,
            "has_per_worker": st["n_per_worker"] > 0,
            "has_non_observed_amount": st["n_non_observed"] > 0,
        })
    stat_fields = [
        "entity_key", "iso3", "entity_name", "entity_origin", "in_base_catalog",
        "year", "level", "level_note", "n_records", "n_amount_records",
        "n_usable_amount_records", "n_model_or_estimate_records",
        "n_model_prediction_records", "n_backcast_records",
        "n_mixed_records", "n_derived_non_observed_records", "n_limited_compilation_records",
        "n_source_estimate_records", "n_flagged_non_observed_records",
        "n_zero_value_review_records",
        "n_non_observed_amount_records", "n_percapita_records", "n_per_worker_records",
        "n_sources", "n_usable_sources", "n_model_or_percapita_sources",
        "sources", "usable_sources", "model_or_percapita_sources", "source_dirs",
        "n_distinct_geo_ids", "has_usable_amount", "has_model_or_percapita",
        "has_model_prediction", "has_backcast", "has_mixed_non_observed",
        "has_derived_non_observed", "has_limited_compilation", "has_source_estimate",
        "has_flagged_non_observed", "has_zero_value_review", "has_per_worker", "has_non_observed_amount",
    ]
    stat_schema = pa.schema([
        ("entity_key", pa.string()), ("iso3", pa.string()), ("entity_name", pa.string()),
        ("entity_origin", pa.string()), ("in_base_catalog", pa.bool_()),
        ("year", pa.int16()), ("level", pa.int8()), ("level_note", pa.string()),
        ("n_records", pa.int32()), ("n_amount_records", pa.int32()),
        ("n_usable_amount_records", pa.int32()), ("n_model_or_estimate_records", pa.int32()),
        ("n_model_prediction_records", pa.int32()), ("n_backcast_records", pa.int32()),
        ("n_mixed_records", pa.int32()), ("n_derived_non_observed_records", pa.int32()),
        ("n_limited_compilation_records", pa.int32()), ("n_source_estimate_records", pa.int32()),
        ("n_flagged_non_observed_records", pa.int32()), ("n_zero_value_review_records", pa.int32()),
        ("n_non_observed_amount_records", pa.int32()),
        ("n_percapita_records", pa.int32()), ("n_per_worker_records", pa.int32()),
        ("n_sources", pa.int16()),
        ("n_usable_sources", pa.int16()), ("n_model_or_percapita_sources", pa.int16()),
        ("sources", pa.string()), ("usable_sources", pa.string()),
        ("model_or_percapita_sources", pa.string()), ("source_dirs", pa.string()),
        ("n_distinct_geo_ids", pa.int32()), ("has_usable_amount", pa.bool_()),
        ("has_model_or_percapita", pa.bool_()),
        ("has_model_prediction", pa.bool_()), ("has_backcast", pa.bool_()),
        ("has_mixed_non_observed", pa.bool_()), ("has_derived_non_observed", pa.bool_()),
        ("has_limited_compilation", pa.bool_()), ("has_source_estimate", pa.bool_()),
        ("has_flagged_non_observed", pa.bool_()), ("has_zero_value_review", pa.bool_()),
        ("has_per_worker", pa.bool_()), ("has_non_observed_amount", pa.bool_()),
    ])
    stat_table = pa.Table.from_pylist(stat_rows, schema=stat_schema)
    write_parquet(stage / "gaps" / "statistical_level_coverage.parquet", stat_table)
    write_csv(stage / "gaps" / "statistical_level_coverage.csv", stat_fields, stat_rows)
    logger.info(f"Wrote statistical level (-1) coverage: {len(stat_rows)} entity-year rows; entities={len(stat_entities)}")

    # --- Gap summary by entity x level (Chinese-readable coverage CSV) ---
    gap_summary: dict[tuple, dict] = {}
    for r in gap_rows:
        k = (r["entity_key"], r["level"])
        s = gap_summary.get(k)
        if s is None:
            s = {
                "entity_key": r["entity_key"], "iso3": r["iso3"], "entity_name": r["entity_name"],
                "level": r["level"], "years_total": 0, "years_available_amount": 0,
                "years_model_or_percapita_only": 0, "years_non_observed_amount_only": 0,
                "years_admin_level_unverified_only": 0,
                "years_other_non_amount_only": 0, "years_no_source": 0,
                "years_with_any_record": 0, "years_with_any_region_record": 0,
                "years_full_coverage_verified": 0, "max_distinct_geo_ids": 0,
            }
            gap_summary[k] = s
        s["years_total"] += 1
        gs = r["gap_status"]
        if gs == "available_amount":
            s["years_available_amount"] += 1
        elif gs == "model_or_percapita_only":
            s["years_model_or_percapita_only"] += 1
        elif gs == "non_observed_amount_only":
            s["years_non_observed_amount_only"] += 1
        elif gs == "admin_level_unverified_only":
            s["years_admin_level_unverified_only"] += 1
        elif gs == "non_amount_only":
            s["years_other_non_amount_only"] += 1
        elif gs == "no_source":
            s["years_no_source"] += 1
        if r["has_any_record"]:
            s["years_with_any_record"] += 1
        if r["level"] in (1, 2, 3) and r["has_any_record"]:
            s["years_with_any_region_record"] += 1
        if r["level"] == 0 and r.get("has_subnational_record_any_level"):
            s["years_with_any_region_record"] += 1
        if r["full_coverage_verified"]:
            s["years_full_coverage_verified"] += 1
        s["max_distinct_geo_ids"] = max(s["max_distinct_geo_ids"], r["n_distinct_geo_ids"])
    gap_summary_rows = [gap_summary[k] for k in sorted(gap_summary)]
    gap_summary_fields = list(gap_summary_rows[0].keys()) if gap_summary_rows else []
    write_csv(stage / "coverage" / "coverage_by_entity_level.csv", gap_summary_fields, gap_summary_rows)

    # --- Coverage CSVs ---
    source_rows = []
    for sd in sorted(source_stats, key=lambda x: (source_stats[x]["priority_rank"], x)):
        ss = source_stats[sd]
        input_hash_combined = sha256_text(";".join(f"{p}:{h}" for p, h in sorted(ss["input_hashes"])))
        output_hash_combined = sha256_text(";".join(f"{p}:{h}" for p, h in sorted(ss["output_hashes"])))
        source_rows.append({
            "source_dir": sd, "priority_rank": ss["priority_rank"],
            "priority_label": ss["priority_label"], "files_found": ss["files_found"],
            "files_used": ss["files_used"], "files_rejected": ss["files_rejected"],
            "rows_raw": ss["rows_raw"], "rows_valid": ss["rows_valid"], "rows_rejected": ss["rows_rejected"],
            "input_bytes": ss["input_bytes"], "input_hash_sha256": input_hash_combined,
            "output_rows": ss["output_rows"], "output_files": ss["output_files"],
            "output_bytes": ss["output_bytes"], "output_hash_sha256": output_hash_combined,
            "distinct_sources": ";".join(sorted(ss["distinct_sources"])),
            "distinct_entities": len(ss["distinct_entities"]),
            "years_min": ss["years_min"], "years_max": ss["years_max"],
            "levels": ";".join(str(x) for x in sorted(ss["levels"])),
            "value_kinds": ";".join(f"{k}:{v}" for k, v in sorted(ss["value_kinds"].items())),
            "units_count": len(ss["units"]), "units": ";".join(sorted(ss["units"])),
            "usable_amount_rows": ss["usable_rows"],
            "model_or_estimate_rows": ss["model_rows"],
            "non_observed_amount_rows": ss["non_observed_rows"],
            "percapita_rows": ss["percapita_rows"],
            "stat_unverified_level_rows": ss["stat_unverified_rows"],
            "unmatched_entity_rows": ss["unmatched_rows"],
            "files_excluded_restricted": ss["files_excluded_restricted"],
            "files_restricted_local_only": ss["license_status_files"].get("restricted_local_only", 0),
            "files_review_required": ss["license_status_files"].get("review_required", 0),
            "license_status_counts": ";".join(f"{k}:{v}" for k, v in sorted(ss["license_status_files"].items())),
            "restricted_files": ";".join(
                sorted(r["relative_path"] for r in file_records
                       if r["source_dir"] == sd and r.get("license_status") == "restricted_local_only")
            ),
            "license_values_observed": ";".join(sorted(ss["license_values"])),
            "license_caution": "PRESERVE SOURCE LICENSE; do not call merged table publicly releasable without per-source license audit" if ss["license_values"] else "License fields not found in clean table extension columns; audit source license before external release.",
            "rationale": ss["rationale"],
        })
    source_fields = list(source_rows[0].keys()) if source_rows else []
    write_csv(stage / "coverage" / "coverage_by_source.csv", source_fields, source_rows)

    sy_rows = []
    for (sd, yr), sy in sorted(source_year_stats.items()):
        sy_rows.append({
            "source_dir": sd, "year": yr, "rows_valid": sy["rows_valid"],
            "rows_rejected": sy["rows_rejected"], "n_entities": len(sy["entities"]),
            "levels": ";".join(str(x) for x in sorted(sy["levels"])),
            "amount_rows": sy["amount_rows"], "percapita_rows": sy["percapita_rows"],
            "model_or_estimate_rows": sy["model_rows"],
            "non_observed_amount_rows": sy["non_observed_amount_rows"],
            "usable_amount_rows": sy["usable_amount_rows"],
            "stat_unverified_level_rows": sy["stat_unverified_rows"],
            "value_kinds": ";".join(sorted(sy["value_kinds"])),
            "units_count": len(sy["units"]), "units": ";".join(sorted(sy["units"])),
            "n_source_values": len(sy["n_sources"]),
        })
    sy_fields = [
        "source_dir", "year", "rows_valid", "rows_rejected", "n_entities", "levels",
        "amount_rows", "percapita_rows", "model_or_estimate_rows",
        "non_observed_amount_rows", "usable_amount_rows",
        "stat_unverified_level_rows", "value_kinds", "units_count", "units", "n_source_values",
    ]
    write_csv(stage / "coverage" / "coverage_by_source_year.csv", sy_fields, sy_rows)

    # Input file hashes / processing status
    hash_rows = []
    for rec in file_records:
        hash_rows.append({
            "relative_path": rec["relative_path"], "source_dir": rec["source_dir"],
            "bytes": rec["bytes"], "sha256": rec["sha256"],
            "modified_utc": rec["modified_utc"], "rows_in_file": rec.get("rows_in_file"),
            "rows_valid": rec.get("rows_valid", 0), "rows_rejected": rec.get("rows_rejected", 0),
            "status": rec["status"], "error": rec["error"],
            "partition_key": rec.get("partition_key", ""),
            "license_status": rec.get("license_status", "review_required"),
            "license_note": rec.get("license_note", ""),
            "license_values_observed": ";".join(rec.get("license_values", [])),
        })
    write_csv(stage / "coverage" / "source_hashes.csv", [
        "relative_path", "source_dir", "bytes", "sha256", "modified_utc", "rows_in_file",
        "rows_valid", "rows_rejected", "status", "error", "partition_key",
        "license_status", "license_note", "license_values_observed",
    ], hash_rows)
    write_csv(stage / "coverage" / "rejected_files.csv", [
        "source_dir", "relative_path", "bytes", "sha256", "error", "license_status",
    ], rejected_files)
    reject_reason_rows = [
        {"source_dir": sd, "reject_reason": reason, "n_rows": n}
        for (sd, reason), n in sorted(reject_reason_counter.items())
    ]
    write_csv(stage / "coverage" / "reject_reasons.csv", ["source_dir", "reject_reason", "n_rows"], reject_reason_rows)

    # Comparison summary
    comp_rows = []
    for ckey in sorted(comparison_summary):
        cs = comparison_summary[ckey]
        comp_rows.append({
            "primary_source_dir": cs["primary_source_dir"],
            "other_source_dir": cs["other_source_dir"],
            "primary_source": cs["primary_source"],
            "other_source": cs["other_source"],
            "same_source": cs["same_source"],
            "n_overlap_rows": cs["n_overlap_rows"],
            "n_diff_rows": cs["n_diff_rows"],
            "mean_abs_diff": (cs["sum_abs_diff"] / cs["n_overlap_rows"]) if cs["n_overlap_rows"] else None,
            "n_rel_defined": cs["n_rel_defined"],
            "mean_abs_rel_diff": (cs["sum_abs_rel_diff"] / cs["n_rel_defined"]) if cs["n_rel_defined"] else None,
            "max_abs_rel_diff": cs["max_abs_rel_diff"],
        })
    write_csv(stage / "comparison" / "comparison_summary.csv", [
        "primary_source_dir", "other_source_dir", "primary_source", "other_source",
        "same_source", "n_overlap_rows", "n_diff_rows", "mean_abs_diff",
        "n_rel_defined", "mean_abs_rel_diff", "max_abs_rel_diff",
    ], comp_rows)

    # Level mapping appendix
    appendix_rows = []
    for akey in sorted(appendix_counter):
        sd, geo_id, geo_name, iso, raw_level, final_level, status, rule_ver, note = akey
        n_rows, ymin, ymax = appendix_counter[akey]
        appendix_rows.append({
            "source_dir": sd, "geo_id": geo_id, "geo_name": geo_name, "iso3": iso,
            "source_level_raw": raw_level, "final_level": final_level,
            "level_map_status": status, "level_map_rule_version": rule_ver,
            "level_map_note": note, "n_rows": n_rows, "year_min": ymin, "year_max": ymax,
        })
    write_csv(stage / "mapping" / "level_mapping_appendix.csv", [
        "source_dir", "geo_id", "geo_name", "iso3", "source_level_raw", "final_level",
        "level_map_status", "level_map_rule_version", "level_map_note",
        "n_rows", "year_min", "year_max",
    ], appendix_rows)
    crosswalk_rules_used = []
    for rule in crosswalk.rules:
        if rule.get("reliable"):
            crosswalk_rules_used.append(rule)
    write_csv(stage / "mapping" / "level_crosswalk_rules_reliable.csv", [
        "source_dir", "geo_id", "raw_level", "year_from", "year_to",
        "verified_level", "reliable", "status", "rule_version", "note",
    ], crosswalk_rules_used)

    # Unmatched source entities
    unmatched_rows = [
        {"source_dir": sd, "iso3": iso, "geo_id": geo_id, "geo_name": geo_name,
         "level": lvl, "n_rows": n}
        for (sd, iso, geo_id, geo_name, lvl), n in sorted(unmatched_counter.items())
    ]
    write_csv(stage / "gaps" / "unmatched_source_entities.csv", [
        "source_dir", "iso3", "geo_id", "geo_name", "level", "n_rows",
    ], unmatched_rows)

    # File index + schema doc
    index_rows = [dict(rec, kind="long") for rec in long_mgr.index_records]
    write_csv(stage / "index" / "file_index.csv", [
        "relative_path", "source_dir", "source_file", "source_file_sha256",
        "partition_key", "license_status", "license_note",
        "rows", "bytes", "sha256", "min_year", "max_year", "kind",
    ], index_rows)
    schema_path = stage / "long" / "_schema.json"
    schema_path.parent.mkdir(parents=True, exist_ok=True)
    schema_path.write_text(json.dumps(schema_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    if long_mgr.total_rows == 0:
        write_parquet(stage / "long" / "empty_schema.parquet", pa.Table.from_arrays(
            [pa.nulls(0, type=f.type) for f in unified_schema], schema=unified_schema
        ))
        logger.warning("No valid long rows were written; wrote schema-only long/empty_schema.parquet for query compatibility.")

    # Coverage summary + manifest
    total_output_files = sum(1 for p in stage.rglob("*") if p.is_file())
    total_output_bytes = sum(p.stat().st_size for p in stage.rglob("*") if p.is_file())
    summary_rows = [
        ("build_id", build_id),
        ("schema_version", SCHEMA_VERSION),
        ("source_dirs_discovered", len(source_info)),
        ("clean_files_found", len(file_records)),
        ("clean_files_valid_schema", len(valid_files)),
        ("clean_files_rejected", len(rejected_files)),
        ("clean_files_excluded_restricted", sum(1 for r in file_records if r["status"] == "excluded_restricted_local_only")),
        ("clean_files_restricted_local_only", sum(1 for r in file_records if r.get("license_status") == "restricted_local_only")),
        ("clean_files_review_required", sum(1 for r in file_records if r.get("license_status") == "review_required")),
        ("rows_raw", total_rows_raw),
        ("rows_valid", total_rows_valid),
        ("rows_rejected", total_rows_rejected),
        ("long_rows", long_mgr.total_rows),
        ("long_bytes", long_mgr.total_bytes),
        ("long_part_files", len(long_mgr.index_records)),
        ("staged_total_files", total_output_files),
        ("staged_total_bytes", total_output_bytes),
        ("denominator_base_entities", len(catalog_rows)),
        ("denominator_observed_extra_entities", len(all_entities) - len(catalog_rows)),
        ("denominator_total_entities", len(all_entities)),
        ("gap_rows", len(gap_rows)),
        ("gap_entities", len(all_entities)),
        ("years", f"{YEAR_MIN}-{YEAR_MAX}"),
        ("levels_in_gap", "0;1;2;3"),
        ("stat_level_entity_year_rows", len(stat_rows)),
        ("stat_level_entities", len(stat_entities)),
        ("overlap_pair_rows", overlap_writer.rows),
        ("comparison_groups_primary_seen", len(primary_seen)),
        ("unmatched_entity_rows", total_unmatched),
        ("level_crosswalk_path", str(crosswalk.path) if crosswalk.path else ""),
        ("level_crosswalk_sha256", crosswalk.sha256 or ""),
        ("level_crosswalk_raw_rules", crosswalk.rule_count_raw),
        ("level_crosswalk_reliable_rules", len(crosswalk_rules_used)),
        ("region_universe_path", str(universe.path) if universe.path else ""),
        ("region_universe_sha256", universe.sha256 or ""),
        ("batch_count", batch_count),
        ("max_batch_bytes", max_batch_bytes),
        ("max_memory_bytes", args.max_memory_bytes),
        ("max_output_bytes", args.max_output_bytes),
        ("public_release_warning", "内部整合版：未完成逐来源许可审计，不得称为可公开发布版本。"),
    ]
    write_csv(stage / "coverage" / "coverage_summary.csv", ["metric", "value"], [
        {"metric": k, "value": v} for k, v in summary_rows
    ])

    # Output hashes for staged files (excluding manifest itself)
    output_hash_rows = []
    for p in sorted(stage.rglob("*")):
        if p.is_file():
            rel = p.relative_to(stage).as_posix()
            output_hash_rows.append({
                "relative_path": rel, "bytes": p.stat().st_size, "sha256": sha256_file(p),
            })
    write_csv(stage / "manifest" / "output_hashes.csv", ["relative_path", "bytes", "sha256"], output_hash_rows)

    warnings = []
    if not file_records:
        warnings.append("No clean/*.parquet files found under source root at build time.")
    if rejected_files:
        warnings.append(f"{len(rejected_files)} file(s) rejected at schema/read level; see coverage/rejected_files.csv.")
    restricted_files = [r for r in file_records if r.get("license_status") == "restricted_local_only"]
    if restricted_files:
        warnings.append(f"{len(restricted_files)} input file(s) classified restricted_local_only (e.g. GEDA 2005); long table is partitioned per input file and index carries license_status; use query --exclude-restricted or rebuild --exclude-restricted for a future public subset. Current delivery remains local working version only.")
    if total_rows_rejected:
        warnings.append(f"{total_rows_rejected} row(s) rejected; see rejects/ and coverage/reject_reasons.csv.")
    if output_rows_unmatched := total_unmatched:
        warnings.append(f"{total_unmatched} row(s) had no resolvable entity key; see gaps/unmatched_source_entities.csv.")
    if universe.path is None:
        warnings.append("No region universe file found: subnational gaps distinguish presence from full coverage conservatively, full_coverage_verified is always false.")
    if crosswalk.path is None:
        warnings.append("No verified level crosswalk found: original levels retained; level -1 kept separate.")
    if level_cautions:
        warnings.append("Known level caveats loaded from rules/level_cautions.csv; no automatic admin-level upgrade.")
    warnings.append("Regional-only/per-capita-only rows are never promoted to national totals; subnational presence is tracked separately from verified full coverage.")
    warnings.append("Do not treat this merged panel as publicly releasable; audit per-source licenses/restrictions (see coverage_by_source.csv license fields).")

    manifest = {
        "build_id": build_id,
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "schema_version": SCHEMA_VERSION,
        "root": str(root),
        "output_dir": str(out),
        "counts": dict(summary_rows),
        "source_dirs": [
            {"source_dir": si["source_dir"], "priority_rank": si["rank"], "priority_label": si["priority_label"],
             "clean_files": len(si["clean_files"])}
            for si in source_info
        ],
        "rejected_files": rejected_files,
        "reference_hashes": {
            "entity_catalog": {"path": str(Path(args.catalog).resolve()), "sha256": sha256_file(Path(args.catalog))},
            "source_priority": {"path": str(Path(args.priority).resolve()), "sha256": sha256_file(Path(args.priority))},
            "level_crosswalk": {"path": str(crosswalk.path) if crosswalk.path else None, "sha256": crosswalk.sha256},
            "region_universe": {"path": str(universe.path) if universe.path else None, "sha256": universe.sha256},
        },
        "level_mapping": {
            "crosswalk_path": str(crosswalk.path) if crosswalk.path else None,
            "crosswalk_sha256": crosswalk.sha256,
            "raw_rules": crosswalk.rule_count_raw,
            "reliable_rules": len(crosswalk_rules_used),
            "allowed_source_dirs": sorted(crosswalk_allowed),
            "policy": "Verified level crosswalk rules are applied ONLY to allowed source dirs (default 04_eurostat/05_oecd/09_ardeco) and only when explicitly verified/confirmed; 02_dose/03_kummu and others retain their source levels (including DBF-marked -1), recorded in extension columns + mapping/level_mapping_appendix.csv. Version year and country_iso3 hints are also checked when present.",
        },
        "coverage_and_gaps": {
            "gap_file": "gaps/entity_year_level_gaps.parquet",
            "gap_csv": "gaps/entity_year_level_gaps.csv",
            "stat_level_file": "gaps/statistical_level_coverage.parquet",
            "gap_status_values": ["available_amount", "model_or_percapita_only", "non_observed_amount_only", "non_amount_only", "admin_level_unverified_only", "no_source"],
            "subnational_coverage_policy": "Presence (some_regions_only_universe_unknown) is never reported as full coverage; full_coverage_verified requires a named expected region universe covering all expected geo_ids for that entity-year-level. has_subnational_record_any_level marks subnational presence without promoting it to a national total.",
            "non_upgrade_policy": "Regional-only, per-capita/per-worker or derived/model/estimate/unknown values are never converted/promoted into a national total or primary amount candidate by this pipeline. usable_amount requires observed_reported status on an amount record; unknown statuses are not auto-usable.",
            "administrative_scope_note": "UN:835 (Mainland Tanzania) and UN:836 (Zanzibar) are separate statistical-scope entities from WB whole-country TZA; administrative coverage denominators are by statistical scope and are not directly additive. Known level caveats are in rules/level_cautions.csv and no automatic level upgrade is performed.",
            "denominator": "entity_catalog.csv (--catalog): configured baseline economies/entities plus any observed source-only entities (in_base_catalog=false); UN:835/UN:836 scope notes should be retained if present in the provided catalog.",
        },
        "budgets": {
            "max_memory_bytes": args.max_memory_bytes, "max_batch_bytes": max_batch_bytes,
            "max_output_bytes": args.max_output_bytes, "long_table_bytes": long_mgr.total_bytes,
        },
        "level_cautions": level_cautions,
        "licenses": {
            "policy_path": str(license_policy_path.resolve()),
            "policy_sha256": sha256_file(license_policy_path) if license_policy_path.exists() else None,
            "registry_reference": {
                "inventory_path": str((root / "92_catalog" / "clean_table_inventory.csv").resolve()),
                "inventory_sha256": sha256_file(root / "92_catalog" / "clean_table_inventory.csv") if (root / "92_catalog" / "clean_table_inventory.csv").exists() else None,
                "license_evidence_path": str((root / "92_catalog" / "license_evidence.json").resolve()),
                "license_evidence_sha256": sha256_file(root / "92_catalog" / "license_evidence.json") if (root / "92_catalog" / "license_evidence.json").exists() else None,
            },
            "delivery_scope": "LOCAL_WORKING_VERSION_ONLY",
            "restricted_files": [
                {"source_dir": r["source_dir"], "relative_path": r["relative_path"],
                 "sha256": r["sha256"], "license_status": r.get("license_status"),
                 "license_note": r.get("license_note"), "partition_key": r.get("partition_key")}
                for r in restricted_files
            ],
            "review_required_files": [
                {"source_dir": r["source_dir"], "relative_path": r["relative_path"],
                 "license_status": r.get("license_status"), "license_note": r.get("license_note")}
                for r in file_records if r.get("license_status") == "review_required"
            ],
            "exclusion_capability": "Long table is sub-partitioned by input file (long/by_source/<source_dir>/<partition_key>/part-*.parquet); index/file_index.csv has license_status per partition/file. Query with --exclude-restricted or rebuild with build_release.py --exclude-restricted. Gaps/coverage reflect the build inputs, so a public-subset gap table requires a separate rebuild with restricted files excluded.",
            "public_release_warning": "Even after excluding restricted files, do not call the merged table publicly releasable without per-source license audit and clearance.",
        },
        "warnings": warnings,
        "public_release_status": "INTERNAL_INTEGRATION_ONLY_NOT_CLEARED_FOR_PUBLIC_RELEASE",
        "public_release_warning": "本合表为内部整合版，未完成逐来源许可与受限数据审计；不得称为可公开发布版本。",
    }
    (stage / "manifest" / "release_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # Human-readable Chinese run note
    run_note = f"""# Integration release run summary

- 构建编号：`{build_id}`
- 构建时间（UTC）：{manifest['built_at_utc']}
- 来源根目录：`{root}`
- 输出目录：`{out}`

## 本次统计

- 发现来源目录：{len(source_info)} 个；发现 `clean/*.parquet`：{len(file_records)} 个（有效结构 {len(valid_files)} 个，结构/读取被拒 {len(rejected_files)} 个）。
- 有效长表行数：{total_rows_valid}；被拒行数：{total_rows_rejected}；长表大小：{long_mgr.total_bytes} 字节；文件数：{len(long_mgr.index_records)}。
- 缺失分母实体：{len(all_entities)} 个（基础 217/UN/补充 {len(catalog_rows)} 个 + 来源实际出现但不在基础目录 {len(all_entities)-len(catalog_rows)} 个）。
- 四层级缺口表行数：{len(gap_rows)}（{len(all_entities)} 实体 × {YEAR_MAX-YEAR_MIN+1} 年 × 4 层）；其中统计区/未定层级 `-1` 单独表行数：{len(stat_rows)}。
- 主表候选重叠比对行数：{overlap_writer.rows}；比对摘要见 `comparison/comparison_summary.csv`。
- 许可分级：restricted_local_only 文件 {sum(1 for r in file_records if r.get('license_status') == 'restricted_local_only')} 个（如 11_asia 的 GEDA 2005，按输入文件独立分区可排除）；review_required 文件 {sum(1 for r in file_records if r.get('license_status') == 'review_required')} 个；本次仅本地工作版。
- Verified level crosswalk：{'未找到 crosswalk，全部保留原始 level（包括 -1）' if crosswalk.path is None else f'已读取 {crosswalk.path}，可靠规则 {len(crosswalk_rules_used)} 条'}。
- 地区覆盖：未提供 region_universe，因此 1-3 级只报告“存在部分地区记录”，不会推断全年全区覆盖。

## 必须保留的警告

1. 这是内部整合版，**不是可公开发布版本**；需逐来源核查许可、受限数据和再分发条款（见 `coverage/coverage_by_source.csv` 的 license 相关列）。
2. 不跨来源相加或求平均；不同 `value_kind / measure_class / price / unit / status_class` 分组隔离，主表候选只在同组可用金额内按来源优先级选取。
2b. 合表按 `source_dir` + 输入文件（`partition_key`）分区；GEDA 2005 等 `restricted_local_only` 文件可被 `query_release.py long --exclude-restricted` 或在重建时 `--exclude-restricted` 单独排除；缺口/覆盖表需排除后另次重建。
3. 统计区/未定行政层级保留在 `level=-1` 独立表和长表扩展列中，未强行归类。
4. 缺口表中的 `has_usable_amount` 只表示存在可用金额，不代表“全年全区覆盖”；后者仅在提供地区全集并核验无缺后才为 true。`has_subnational_record_any_level` 只标记存在下级地区记录，绝不把地区值/人均值升级为国家总额。
5. 行政覆盖分母按统计范围计算不可直接累加：`TZA`（世行整国）、`UN:835`（坦桑尼亚大陆）、`UN:836`（桑给巴尔）在目录中分列；Known level caveats are in `rules/level_cautions.csv`; no automatic administrative-level upgrade was performed.
"""
    (stage / "README_本次运行.md").write_text(run_note, encoding="utf-8")
    logger.info("Staging outputs complete; preparing promotion.")
    return {
        "manifest": manifest,
        "stage": stage,
        "summary": dict(summary_rows),
        "warnings": warnings,
    }


def _replace_dir_with_retry(dst: Path, logger, attempts: int = 30, delay: float = 1.0) -> None:
    if not dst.exists():
        return
    last_err = None
    for i in range(attempts):
        try:
            shutil.rmtree(dst)
            return
        except PermissionError as exc:
            last_err = exc
            if i == 0:
                logger.warning(f"Target directory busy; retrying replacement: {dst}")
            time.sleep(delay)
    # Fallback: move the busy directory aside so the new staging dir can be promoted.
    backup = dst.with_name(dst.name + f".old_{datetime.now().strftime('%Y%m%dT%H%M%S')}")
    try:
        os.replace(str(dst), str(backup))
        logger.warning(f"Moved busy old directory aside to {backup}; cleanup can be retried later.")
        try:
            shutil.rmtree(backup)
        except Exception:
            pass
        return
    except Exception as exc:
        raise PermissionError(f"Cannot replace busy directory {dst}: {last_err}; move-aside failed: {exc}") from exc


def promote_stage(out: Path, stage: Path, logger: BuildLogger) -> None:
    targets = ["long", "gaps", "coverage", "comparison", "manifest", "index", "mapping", "rejects"]
    for name in targets:
        src = stage / name
        dst = out / name
        if dst.exists():
            _replace_dir_with_retry(dst, logger)
        if src.exists():
            shutil.move(str(src), str(dst))
    note_src = stage / "README_本次运行.md"
    if note_src.exists():
        dst_note = out / "README_本次运行.md"
        if dst_note.exists():
            try:
                dst_note.unlink()
            except PermissionError:
                backup = dst_note.with_name(dst_note.stem + f".old_{datetime.now().strftime('%Y%m%dT%H%M%S')}.md")
                try:
                    os.replace(str(dst_note), str(backup))
                except Exception:
                    pass
        shutil.move(str(note_src), str(dst_note))
    logger.info("Promoted staged outputs to release directory.")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        out = ensure_safe_output_dir(args.out, args.root, existing_markers=("manifest/release_manifest.json",))
    except ValueError as exc:
        print(f"OUTPUT SAFETY ERROR: {exc}", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    (out / "logs").mkdir(parents=True, exist_ok=True)
    build_id = args.build_id or (datetime.now().strftime("%Y%m%dT%H%M%S") + f"_{os.getpid()}")
    log_path = out / "logs" / f"build_{build_id}.log"
    logger = BuildLogger(log_path)
    work_dir = out / "_work" / build_id
    stage = work_dir / "stage"
    if stage.exists():
        shutil.rmtree(stage)
    for sub in ["long", "gaps", "coverage", "comparison", "manifest", "index", "mapping", "rejects"]:
        (stage / sub).mkdir(parents=True, exist_ok=True)
    try:
        result = run_build(args, logger, build_id, work_dir, stage)
        promote_stage(out, stage, logger)
        try:
            (out / "logs" / "latest_build.txt").write_text(build_id + "\n", encoding="utf-8")
        except Exception:
            pass
        try:
            shutil.rmtree(work_dir)
        except Exception:
            pass
        logger.info(f"BUILD SUCCESS build_id={build_id} long_rows={result['summary'].get('long_rows')} "
                    f"staged_bytes={result['summary'].get('staged_total_bytes')}")
        logger.info(f"Manifest: {out / 'manifest' / 'release_manifest.json'}")
        logger.info(f"Log: {log_path}")
        return 0
    except Exception as exc:
        logger.error(f"BUILD FAILED: {type(exc).__name__}: {exc}")
        logger.error(traceback.format_exc())
        logger.info(f"Partial work directory retained (if any): {work_dir}")
        return 1
    finally:
        logger.close()


if __name__ == "__main__":
    raise SystemExit(main())
