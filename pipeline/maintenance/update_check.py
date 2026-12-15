#!/usr/bin/env python3
"""Local, offline update checker for the global GDP panel release.

Design goals
------------
* Read only the formal release outputs (manifest, long schema, index, hashes and
  the files those index/manifest tables explicitly reference), the 16 clean
  tables listed in 92_catalog/clean_table_inventory.csv, and that inventory.
  Never recurse into _work, _tmp, downloads, or any stale staging directory.
* Store metadata, counts, hashes and digests only. Raw values (especially
  restricted values) are never copied into a snapshot or comparison report.
* Never treat an unknown/missing licence as public. Public release is never
  auto-cleared by this tool.
* Support comparing any two snapshots: schema, sources/files added or removed,
  row/key changes, silent numeric revisions, missing reporting, unit/currency
  substitution, model/amount classification changes, and licence tightening.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

TOOL_VERSION = "1.1.0"
SNAPSHOT_SCHEMA_VERSION = "1.1"
REPORT_SCHEMA_VERSION = "1.0"

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
DEFAULT_ROOT = Path(".")
INVENTORY_REL = "92_catalog/clean_table_inventory.csv"
RELEASE_REL = "90_release/release"
INTERNAL_ONLY_STATUS = "INTERNAL_INTEGRATION_ONLY_NOT_CLEARED_FOR_PUBLIC_RELEASE"

KEY_COLS = ["source", "geo_id", "year", "sector", "measure", "price", "unit"]
CHUNK_ROWS = 131072
SKIP_TOP_DIRS = {"90_release", "91_", "92_catalog", "93_", "94_extensions", "logs", "downloads"}

# Strictness tiers. Unknown / unrecognised strings are deliberately the
# strictest tier and are never interpreted as open or public.
INVENTORY_LICENSE_RANK = {
    "allowed_with_attribution": 1,
    "conditional": 2,
    "needs_review_conservative": 3,
    "restricted_no_redistribution": 4,
    "internal_do_not_publish": 4,
}
RELEASE_LICENSE_RANK = {
    "review_required": 3,
    "restricted_local_only": 4,
}
LICENSE_TIER = {
    1: "attribution_allowed_but_not_public_cleared",
    2: "conditional_not_public_cleared",
    3: "review_required",
    4: "restricted_local_only",
    5: "unknown_not_public",
}
LICENSE_PRECEDENCE = [
    "allowed_with_attribution",
    "conditional",
    "needs_review_conservative",
    "review_required",
    "restricted_local_only",
    "restricted_no_redistribution",
    "internal_do_not_publish",
    "unknown_not_public",
]

SENSITIVE_RELEASE_COUNTS = {
    "long_rows", "rows_valid", "rows_raw", "clean_files_found",
    "clean_files_valid_schema", "clean_files_rejected",
    "denominator_total_entities", "gap_rows",
}
INCREASE_IS_BAD_COUNTS = {
    "clean_files_rejected", "rows_rejected", "unmatched_entity_rows",
    "overlap_pair_rows",
}


# ---------------------------------------------------------------------------
# Basic helpers
# ---------------------------------------------------------------------------

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: Path, chunk_size: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            block = f.read(chunk_size)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def canonical_json(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sha256_obj(obj) -> str:
    return hashlib.sha256(canonical_json(obj)).hexdigest()


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def read_csv_rows(path: Path):
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def norm_rel(value) -> str:
    return str(value or "").strip().replace("\\", "/")


_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def safe_join(root: Path, rel: str) -> Path:
    rel = norm_rel(rel)
    if not rel:
        raise ValueError("empty relative path")
    if "\x00" in rel:
        raise ValueError("NUL byte in relative path")
    p = PurePosixPath(rel)
    if not p.parts:
        raise ValueError("empty relative path")
    if p.is_absolute() or rel.startswith("//") or _WINDOWS_DRIVE_RE.match(rel):
        raise ValueError(f"absolute path is not allowed: {rel!r}")
    if any(part == ".." for part in p.parts):
        raise ValueError(f"path traversal is not allowed: {rel!r}")
    return root.joinpath(*p.parts)


def is_internal_only_status(value) -> bool:
    s = str(value or "").strip().upper()
    return s == INTERNAL_ONLY_STATUS or (
        "INTERNAL" in s and ("NOT_CLEARED" in s or "NOT CLEARED" in s)
        and "PUBLIC_RELEASE_CLEARED" not in s
    )


def _license_rank_inventory(code: str) -> int:
    return INVENTORY_LICENSE_RANK.get(code, 5)


def _license_rank_release(status: str) -> int:
    return RELEASE_LICENSE_RANK.get(status, 5)


def _license_effective_code(inv_code: str, rel_status: str, inv_rank: int, rel_rank: int) -> str:
    if inv_rank >= 5 or rel_rank >= 5:
        return "unknown_not_public"
    if inv_rank > rel_rank:
        return inv_code
    if rel_rank > inv_rank:
        return rel_status
    # tie: use fixed precedence to remain deterministic
    return max((inv_code, rel_status), key=lambda x: LICENSE_PRECEDENCE.index(x))


def make_license_record(inv_row: dict, release_entry: dict | None, manifest_status: str) -> dict:
    inv_code = str((inv_row or {}).get("redistribution_code") or "").strip() or "unknown"
    rel_entry = release_entry or {}
    rel_status = str(rel_entry.get("license_status") or "").strip() or "unknown"
    inv_rank = _license_rank_inventory(inv_code)
    rel_rank = _license_rank_release(rel_status)
    unknown = inv_rank >= 5 or rel_rank >= 5
    rank = max(inv_rank, rel_rank)
    effective = _license_effective_code(inv_code, rel_status, inv_rank, rel_rank)
    return {
        "inventory_redistribution_code": inv_code,
        "inventory_redistribution": str((inv_row or {}).get("redistribution") or ""),
        "inventory_license_evidence_url": str((inv_row or {}).get("license_evidence_url") or ""),
        "release_license_status": rel_status,
        "release_license_note": str(rel_entry.get("license_note") or ""),
        "manifest_public_release_status": str(manifest_status or ""),
        "inventory_rank": inv_rank,
        "release_rank": rel_rank,
        "policy_rank": rank,
        "effective_code": effective,
        "effective_tier": LICENSE_TIER.get(rank, "unknown_not_public"),
        "unknown": bool(unknown),
        # This tool is intentionally conservative: absence of an explicit
        # audited public-release grant is never treated as public clearance.
        "public_release_cleared": False,
        "public_release_cleared_reason": "never auto-cleared; manifest is internal-only and unknown licences are never public",
    }


# ---------------------------------------------------------------------------
# Table profiling: counts + order-independent fingerprints, no raw values
# ---------------------------------------------------------------------------

def _opt_text(table: pa.Table, name: str) -> pa.Array:
    n = table.num_rows
    if name not in table.column_names:
        return pa.nulls(n, type=pa.string())
    arr = table[name]
    if pa.types.is_dictionary(arr.type):
        arr = arr.dictionary_decode()
    if not (pa.types.is_string(arr.type) or pa.types.is_large_string(arr.type)):
        arr = pc.cast(arr, pa.string())
    return arr


def _fill_text(arr: pa.Array, fill: str = "") -> pa.Array:
    return pc.fill_null(pc.cast(arr, pa.string()), fill)


def _key_text(arr: pa.Array) -> pa.Array:
    return _fill_text(arr, "<NULL>")


def _truthy_flag(arr: pa.Array) -> pa.Array:
    if pa.types.is_boolean(arr.type):
        return pc.fill_null(arr, False)
    if pa.types.is_integer(arr.type) or pa.types.is_floating(arr.type):
        return pc.fill_null(pc.not_equal(arr, 0), False)
    s = pc.utf8_upper(_fill_text(arr, ""))
    return pc.fill_null(pc.is_in(s, value_set=pa.array(["1", "TRUE", "T", "YES", "Y"])), False)


def _has_any(text_upper: pa.Array, patterns: list[str]) -> pa.Array:
    mask = None
    for pat in patterns:
        m = pc.match_substring(text_upper, pat)
        mask = m if mask is None else pc.or_(mask, m)
    if mask is None:
        return pa.array([False] * len(text_upper), type=pa.bool_())
    return pc.fill_null(mask, False)


def _combined_status_upper(table: pa.Table) -> pa.Array:
    parts = []
    for col in ("status", "status_detail", "status_label"):
        if col in table.column_names:
            parts.append(_fill_text(_opt_text(table, col), ""))
    if not parts:
        return pa.array([""] * table.num_rows, type=pa.string())
    joined = pc.binary_join_element_wise(*parts, pa.scalar("|"), null_handling="replace", null_replacement="")
    return pc.utf8_upper(joined)


def compute_value_kind(table: pa.Table) -> pa.Array:
    measure = pc.utf8_upper(_fill_text(_opt_text(table, "measure"), ""))
    unit = pc.utf8_upper(_fill_text(_opt_text(table, "unit"), ""))
    m_index = _has_any(measure, ["PCT", "INDEX", "REL_", "_REL"])
    u_index = _has_any(unit, ["PCT", "INDEX", "REL_", "_REL"])
    m_pc = _has_any(measure, ["PER_CAPITA", "PER PERSON", "_PC", "PC_"])
    u_pc = _has_any(unit, ["PER_CAPITA", "PER PERSON", "_PC", "PC_"])
    m_pw = _has_any(measure, ["PER_WORKER", "PER WORKER", "PERWORKER", "_PW"])
    u_pw = _has_any(unit, ["PER_WORKER", "PER WORKER", "PERWORKER", "_PW"])

    result = pa.array(["amount"] * table.num_rows, type=pa.string())
    result = pc.if_else(pc.or_(m_pc, u_pc), pa.scalar("per_capita"), result)
    result = pc.if_else(pc.or_(m_pw, u_pw), pa.scalar("per_worker"), result)
    result = pc.if_else(pc.or_(m_index, u_index), pa.scalar("index_or_rate"), result)
    return result


def compute_model_class(table: pa.Table) -> pa.Array:
    status = _combined_status_upper(table)
    proj = _has_any(status, ["PROJECTION", "FORECAST"])
    est = _has_any(status, [
        "ESTIMAT", "INFERRED", "DOWNSCAL", "PREDICT", "FILL",
        "INTERPOLAT", "EXTRAPOLAT", "BACKCAST", "PROXY", "MODEL",
        "MIXED", "SOURCE_ESTIMATE",
    ])
    der = _has_any(status, ["DERIVED", "EQUAL_SPLIT", "PARENT_BACKCAST", "COUNTY_AGGREGATE_DERIVED"])

    for col in ("is_projection", "is_forecast"):
        if col in table.column_names:
            proj = pc.or_(proj, _truthy_flag(table[col]))
    for col in (
        "is_estimate", "is_estimated", "is_downscaled",
        "model_prediction_used", "value_predicted", "value_filled",
    ):
        if col in table.column_names:
            est = pc.or_(est, _truthy_flag(table[col]))
    if "is_derived" in table.column_names:
        der = pc.or_(der, _truthy_flag(table["is_derived"]))

    raw_status = _fill_text(_opt_text(table, "status"), "")
    status_present = pc.greater(pc.utf8_length(raw_status), 0)
    has_flag = pc.or_(pc.or_(proj, est), der)
    unknown = pc.and_(pc.invert(status_present), pc.invert(has_flag))

    result = pa.array(["observed_or_compiled"] * table.num_rows, type=pa.string())
    result = pc.if_else(der, pa.scalar("derived"), result)
    result = pc.if_else(est, pa.scalar("model_or_estimate"), result)
    result = pc.if_else(proj, pa.scalar("projection"), result)
    result = pc.if_else(unknown, pa.scalar("unknown"), result)
    return result


def _counts_dict(arr: pa.Array) -> dict:
    if len(arr) == 0:
        return {}
    vc = pc.value_counts(arr)
    out = {}
    for item in vc.to_pylist():
        key = item["values"]
        key = "<NULL>" if key is None else str(key)
        out[key] = int(item["counts"])
    return dict(sorted(out.items()))


def _unit_profiles(table: pa.Table, value_kind: pa.Array, model_class: pa.Array) -> list[dict]:
    if table.num_rows == 0:
        return []
    cols = {
        "unit": _opt_text(table, "unit"),
        "price": _opt_text(table, "price"),
        "measure": _opt_text(table, "measure"),
        "currency": _opt_text(table, "currency"),
        "value_kind": value_kind,
        "model_class": model_class,
    }
    t = pa.table(cols)
    grouped = t.group_by(list(cols.keys())).aggregate([("value_kind", "count")])
    rows = []
    for r in grouped.to_pylist():
        rows.append({
            "unit": r["unit"],
            "price": r["price"],
            "measure": r["measure"],
            "currency": r["currency"],
            "value_kind": r["value_kind"],
            "model_class": r["model_class"],
            "rows": int(r["value_kind_count"]),
        })
    rows.sort(key=lambda x: tuple("" if x[k] is None else str(x[k]) for k in ("unit", "price", "measure", "currency", "value_kind", "model_class")))
    return rows


def _update_text_hash(h, values: list[str]) -> None:
    text = "\n".join(values) + "\n"
    h.update(text.encode("utf-8"))


def _update_paired_value_hash(h, keys_slice: list[str], null_slice, value_slice) -> None:
    """Hash key-paired values, so a same-total value swap cannot cancel out."""
    text = "\n".join(keys_slice) + "\n"
    h.update(text.encode("utf-8"))
    h.update(np.ascontiguousarray(null_slice, dtype=np.uint8).tobytes())
    h.update(np.ascontiguousarray(value_slice, dtype="<f8").tobytes())


def _duplicate_key_count(keys: list[str], start: int, end: int) -> int:
    if end - start < 2:
        return 0
    part = np.asarray(keys[start:end], dtype=object)
    return int(np.count_nonzero(part[1:] == part[:-1]))


def profile_clean_table(path: Path) -> dict:
    """Read one clean parquet and return schema/profile/fingerprints.

    Only key columns, value, status and a few model/currency columns are read.
    Values are hashed in canonical (year,key) order together with their key, so
    same-total swaps and duplicate-key cancellations are detectable. Raw values
    are never returned.
    """
    pf = pq.ParquetFile(path)
    names = pf.schema_arrow.names
    columns = [{"name": f.name, "type": str(f.type)} for f in pf.schema_arrow]
    base = {
        "rows": int(pf.metadata.num_rows),
        "columns": columns,
        "schema_signature": sha256_obj(columns),
        "column_names": names,
    }
    missing = [c for c in KEY_COLS + ["value"] if c not in names]
    if missing:
        return {
            **base,
            "profile_ok": False,
            "profile_error": "missing required columns: " + ",".join(missing),
            "data_profile": {},
        }

    read_cols = list(KEY_COLS) + ["value"]
    for c in (
        "status", "status_detail", "status_label", "currency",
        "is_projection", "is_forecast", "is_estimate", "is_estimated",
        "is_downscaled", "model_prediction_used", "value_predicted",
        "value_filled", "is_derived",
    ):
        if c in names and c not in read_cols:
            read_cols.append(c)

    table = pf.read(columns=read_cols).combine_chunks()
    n = table.num_rows

    # Categorical profiles are computed from the unsorted table.
    value_kind = compute_value_kind(table)
    model_class = compute_model_class(table)
    year_arr = table["year"]
    year_counts = _counts_dict(year_arr)
    data_profile = {
        "year_min": int(pc.min(year_arr).as_py()) if n else None,
        "year_max": int(pc.max(year_arr).as_py()) if n else None,
        "n_years": len([k for k in year_counts if k != "<NULL>"]),
        "year_counts": year_counts,
        "measure_counts": _counts_dict(_opt_text(table, "measure")),
        "price_counts": _counts_dict(_opt_text(table, "price")),
        "unit_counts": _counts_dict(_opt_text(table, "unit")),
        "currency_counts": _counts_dict(_opt_text(table, "currency")),
        "status_counts": _counts_dict(_opt_text(table, "status")),
        "source_counts": _counts_dict(_opt_text(table, "source")),
        "value_kind_counts": _counts_dict(value_kind),
        "model_class_counts": _counts_dict(model_class),
        "units": sorted({str(x) for x in _opt_text(table, "unit").to_pylist() if x is not None}),
        "currencies": sorted({str(x) for x in _opt_text(table, "currency").to_pylist() if x is not None}),
        "prices": sorted({str(x) for x in _opt_text(table, "price").to_pylist() if x is not None}),
        "measures": sorted({str(x) for x in _opt_text(table, "measure").to_pylist() if x is not None}),
        "unit_profiles": _unit_profiles(table, value_kind, model_class),
    }

    # Canonical ordering: year, then composite key. This groups years and makes
    # fingerprints independent of physical row/partition order.
    key_arrays = [_key_text(_opt_text(table, c)) for c in KEY_COLS]
    key_arr = pc.binary_join_element_wise(
        *key_arrays, pa.scalar("\x1f"), null_handling="replace", null_replacement="<NULL>"
    )
    currency_s = _key_text(_opt_text(table, "currency"))
    status_s = _key_text(_opt_text(table, "status"))
    sem_arr = pc.binary_join_element_wise(
        key_arr, currency_s, model_class, value_kind, status_s,
        pa.scalar("\x1f"), null_handling="replace", null_replacement="<NULL>",
    )
    value_arr = pc.cast(table["value"], pa.float64())
    work = pa.table({
        "year": year_arr,
        "__key": key_arr,
        "value": value_arr,
        "__sem": sem_arr,
    })
    idx = pc.sort_indices(work, sort_keys=[("year", "ascending"), ("__key", "ascending")])
    sorted_t = work.take(idx)

    years = sorted_t["year"].to_numpy(zero_copy_only=False)
    keys = sorted_t["__key"].to_pylist()
    sems = sorted_t["__sem"].to_pylist()
    sorted_values = sorted_t["value"]
    null_mask = pc.is_null(sorted_values).to_numpy(zero_copy_only=False)
    value_np = sorted_values.to_numpy(zero_copy_only=False).astype(np.float64, copy=True)
    # Canonicalise null/NaN to a zero payload + a 1-byte null marker.
    null_mask = np.asarray(null_mask | np.isnan(value_np), dtype=np.bool_)
    value_np = np.where(null_mask, 0.0, value_np).astype("<f8", copy=False)

    h_key = hashlib.sha256()
    # value_digest is deliberately key-paired: two equal-valued rows exchanged
    # between keys in the same year must change this digest.
    h_value = hashlib.sha256()
    h_sem = hashlib.sha256()
    year_value_digests = {}
    year_key_stats = {}
    duplicate_key_rows = 0

    if n:
        change = np.flatnonzero(years[1:] != years[:-1]) + 1
        starts = np.concatenate(([0], change))
        ends = np.concatenate((change, [n]))
        for start, end in zip(starts.tolist(), ends.tolist()):
            y = years[start]
            y_key = str(int(y)) if isinstance(y, (np.integer, int)) else str(y)
            year_dup = _duplicate_key_count(keys, start, end)
            duplicate_key_rows += year_dup
            year_key_stats[y_key] = {
                "rows": int(end - start),
                "distinct_keys": int(end - start - year_dup),
                "duplicate_key_rows": int(year_dup),
            }
            h_year = hashlib.sha256()
            for cs in range(start, end, CHUNK_ROWS):
                ce = min(cs + CHUNK_ROWS, end)
                self_key = keys[cs:ce]
                _update_text_hash(h_key, self_key)
                mask_bytes = np.ascontiguousarray(null_mask[cs:ce], dtype=np.uint8).tobytes()
                value_bytes = np.ascontiguousarray(value_np[cs:ce], dtype="<f8").tobytes()
                # Key-paired, canonical-order digest. Physical row order is not
                # used; exchanging values between keys is detectable.
                _update_paired_value_hash(h_value, self_key, null_mask[cs:ce], value_np[cs:ce])
                h_year.update(("\n".join(self_key) + "\n").encode("utf-8"))
                h_year.update(mask_bytes)
                h_year.update(value_bytes)
                _update_text_hash(h_sem, sems[cs:ce])
            year_value_digests[y_key] = h_year.hexdigest()

    distinct_key_rows = int(n - duplicate_key_rows)
    data_profile.update({
        "distinct_key_rows": distinct_key_rows,
        "duplicate_key_rows": int(duplicate_key_rows),
        "year_key_stats": year_key_stats,
        "key_digest": h_key.hexdigest(),
        "value_digest": h_value.hexdigest(),
        "semantic_digest": h_sem.hexdigest(),
        "year_value_digests": year_value_digests,
    })
    return {
        **base,
        "profile_ok": True,
        "profile_error": "",
        "data_profile": data_profile,
    }


def lightweight_file_profile(path: Path) -> dict:
    """Metadata-only profile for unregistered clean files (never reads rows)."""
    pf = pq.ParquetFile(path)
    columns = [{"name": f.name, "type": str(f.type)} for f in pf.schema_arrow]
    return {
        "rows": int(pf.metadata.num_rows),
        "columns": columns,
        "schema_signature": sha256_obj(columns),
    }


# ---------------------------------------------------------------------------
# Inputs: inventory and formal release
# ---------------------------------------------------------------------------

def load_inventory(root: Path) -> tuple[dict, dict, list]:
    issues = []
    path = root / INVENTORY_REL
    meta = {
        "relative_path": INVENTORY_REL,
        "exists": path.is_file(),
        "bytes": None,
        "sha256": None,
        "rows": 0,
    }
    entries: dict[str, dict] = {}
    if not path.is_file():
        issues.append({
            "code": "inventory_missing",
            "severity": "critical",
            "path": INVENTORY_REL,
            "message": "clean_table_inventory.csv is missing",
        })
        return entries, meta, issues

    meta["bytes"] = path.stat().st_size
    meta["sha256"] = sha256_file(path)
    rows = read_csv_rows(path)
    meta["rows"] = len(rows)
    for i, row in enumerate(rows, start=2):
        rel = norm_rel(row.get("clean_table"))
        if not rel:
            issues.append({
                "code": "inventory_row_missing_clean_table",
                "severity": "critical",
                "path": f"{INVENTORY_REL}:line {i}",
                "message": "inventory row has empty clean_table path",
            })
            continue
        if rel in entries:
            issues.append({
                "code": "inventory_duplicate_clean_table",
                "severity": "warning",
                "path": rel,
                "message": "duplicate clean_table row in inventory; first row is used",
            })
            continue
        entries[rel] = row
    return entries, meta, issues


def _release_license_entries(manifest: dict) -> tuple[dict, dict]:
    lic = manifest.get("licenses") or {}
    restricted = {}
    review = {}
    for item in lic.get("restricted_files") or []:
        if isinstance(item, dict) and item.get("relative_path"):
            restricted[norm_rel(item["relative_path"])] = item
    for item in lic.get("review_required_files") or []:
        if isinstance(item, dict) and item.get("relative_path"):
            review[norm_rel(item["relative_path"])] = item
    return restricted, review


def _is_under(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _release_file_record(rdir: Path, row: dict, hash_cache: dict, issues: list) -> dict:
    rel = norm_rel(row.get("relative_path"))
    rec = {
        "relative_path": rel,
        "bytes_expected": _int_or_none(row.get("bytes")),
        "sha256_expected": str(row.get("sha256") or "").lower() or None,
        "exists": False,
        "bytes_actual": None,
        "sha256_actual": None,
        "size_ok": False,
        "hash_ok": False,
        "is_symlink": False,
        "physical_path": None,
        "physical_key": None,
        "inode_key": None,
    }
    try:
        p = safe_join(rdir, rel)
    except ValueError as exc:
        issues.append({
            "code": "release_unsafe_path",
            "severity": "critical",
            "path": rel,
            "message": f"formal release registry contains an unsafe/empty path: {exc}",
        })
        return rec
    if not p.is_file():
        issues.append({
            "code": "release_file_missing",
            "severity": "critical",
            "path": rel,
            "message": "file listed in formal release manifest/index is missing",
        })
        return rec

    resolved = Path(os.path.realpath(p))
    resolved_key = os.path.normcase(str(resolved))
    root_key = os.path.normcase(str(rdir.resolve()))
    if not _is_under(resolved, rdir.resolve()):
        issues.append({
            "code": "release_path_escapes_release",
            "severity": "critical",
            "path": rel,
            "message": "registered release path resolves outside the formal release directory",
            "details": {"resolved_path": resolved_key},
        })
        rec.update({
            "exists": True,
            "is_symlink": bool(p.is_symlink()),
            "physical_path": resolved_key,
            "physical_key": resolved_key,
            "inode_key": None,
        })
        return rec
    st = p.stat()
    inode_key = None
    if int(getattr(st, "st_dev", 0) or 0) and int(getattr(st, "st_ino", 0) or 0):
        inode_key = f"{st.st_dev}:{st.st_ino}"
    rec.update({
        "exists": True,
        "is_symlink": bool(p.is_symlink()),
        "physical_path": resolved_key,
        "physical_key": resolved_key,
        "inode_key": inode_key,
    })
    actual_hash = hash_cache.get(str(p))
    if actual_hash is None:
        actual_hash = sha256_file(p)
        hash_cache[str(p)] = actual_hash
    rec.update({
        "bytes_actual": st.st_size,
        "sha256_actual": actual_hash,
        "size_ok": rec["bytes_expected"] is None or rec["bytes_expected"] == st.st_size,
        "hash_ok": rec["sha256_expected"] is None or rec["sha256_expected"] == actual_hash,
    })
    if not rec["size_ok"] or not rec["hash_ok"]:
        issues.append({
            "code": "release_file_hash_mismatch",
            "severity": "critical",
            "path": rel,
            "message": "formal release file does not match manifest size/hash",
            "details": {
                "bytes_expected": rec["bytes_expected"],
                "bytes_actual": rec["bytes_actual"],
                "sha256_expected": rec["sha256_expected"],
                "sha256_actual": rec["sha256_actual"],
            },
        })
    return rec


def _int_or_none(value):
    if value is None or str(value).strip() == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def load_release(root: Path) -> tuple[dict, dict, dict, list]:
    issues = []
    rdir = root / RELEASE_REL
    manifest_rel = f"{RELEASE_REL}/manifest/release_manifest.json"
    manifest_path = rdir / "manifest/release_manifest.json"
    schema_rel = f"{RELEASE_REL}/long/_schema.json"
    schema_path = rdir / "long/_schema.json"
    hashes_path = rdir / "manifest/output_hashes.csv"
    index_path = rdir / "index/file_index.csv"

    release = {
        "release_dir_relative": RELEASE_REL,
        "manifest_relative": manifest_rel,
        "manifest_exists": manifest_path.is_file(),
        "build_id": None,
        "built_at_utc": None,
        "schema_version": None,
        "public_release_status": None,
        "public_release_warning": None,
        "counts": {},
        "manifest_sha256": None,
        "long_schema": {},
        "files": [],
        "partitions": [],
        "source_links": [],
        "partition_license_counts": {},
        "long_by_source_scan_relative": f"{RELEASE_REL}/long/by_source",
        "long_by_source_scan": [],
        "long_by_source_registered_count": 0,
        "long_by_source_physical_count": 0,
        "long_by_source_unregistered_count": 0,
        "long_by_source_duplicate_physical_entries": 0,
        "output_hashes_relative": f"{RELEASE_REL}/manifest/output_hashes.csv",
        "file_index_relative": f"{RELEASE_REL}/index/file_index.csv",
        "output_hashes_sha256": None,
        "file_index_sha256": None,
        "sum_partition_rows": 0,
        "long_rows_match_manifest": None,
    }
    manifest = {}
    if not manifest_path.is_file():
        issues.append({
            "code": "release_manifest_missing",
            "severity": "critical",
            "path": manifest_rel,
            "message": "formal release manifest is missing",
        })
    else:
        try:
            manifest = read_json(manifest_path)
        except Exception as exc:  # pragma: no cover - malformed input path
            issues.append({
                "code": "release_manifest_unreadable",
                "severity": "critical",
                "path": manifest_rel,
                "message": f"cannot parse release manifest: {exc}",
            })
            manifest = {}
        release.update({
            "manifest_sha256": sha256_file(manifest_path),
            "build_id": manifest.get("build_id"),
            "built_at_utc": manifest.get("built_at_utc"),
            "schema_version": manifest.get("schema_version"),
            "public_release_status": manifest.get("public_release_status"),
            "public_release_warning": manifest.get("public_release_warning"),
            "counts": manifest.get("counts") or {},
        })

    if schema_path.is_file():
        try:
            raw_schema = read_json(schema_path)
        except Exception as exc:  # pragma: no cover
            raw_schema = {}
            issues.append({
                "code": "release_schema_unreadable",
                "severity": "critical",
                "path": schema_rel,
                "message": f"cannot parse long/_schema.json: {exc}",
            })
        fields = []
        for group in ("standard_fields", "derived_fields", "extension_fields"):
            for f in raw_schema.get(group) or []:
                if isinstance(f, dict):
                    fields.append({"group": group, "name": f.get("name"), "type": f.get("type")})
        release["long_schema"] = {
            "relative_path": schema_rel,
            "exists": True,
            "schema_version": raw_schema.get("schema_version"),
            "field_count": len(fields),
            "fields": fields,
            "fields_digest": sha256_obj(fields),
        }
    else:
        release["long_schema"] = {
            "relative_path": schema_rel,
            "exists": False,
            "schema_version": None,
            "field_count": 0,
            "fields": [],
            "fields_digest": None,
        }
        issues.append({
            "code": "release_schema_missing",
            "severity": "critical",
            "path": schema_rel,
            "message": "formal release long/_schema.json is missing",
        })

    hash_cache: dict[str, str] = {}
    output_rows = []
    registered_relative_paths: set[str] = set()
    registered_physical_keys: set[str] = set()
    if hashes_path.is_file():
        release["output_hashes_sha256"] = sha256_file(hashes_path)
        output_rows = read_csv_rows(hashes_path)
        seen_output_paths = set()
        for row in output_rows:
            rec = _release_file_record(rdir, row, hash_cache, issues)
            rel = rec.get("relative_path") or ""
            if rel:
                if rel in seen_output_paths:
                    issues.append({
                        "code": "release_output_hash_duplicate_path",
                        "severity": "critical",
                        "path": rel,
                        "message": "output_hashes.csv lists the same relative_path more than once",
                    })
                seen_output_paths.add(rel)
                registered_relative_paths.add(rel)
            if rec.get("physical_key"):
                registered_physical_keys.add(rec["physical_key"])
            release["files"].append(rec)
    else:
        issues.append({
            "code": "release_output_hashes_missing",
            "severity": "critical",
            "path": release["output_hashes_relative"],
            "message": "formal release manifest/output_hashes.csv is missing",
        })

    index_rows = []
    if index_path.is_file():
        release["file_index_sha256"] = sha256_file(index_path)
        index_rows = read_csv_rows(index_path)
        partition_license = Counter()
        source_links = {}
        seen_index_paths = set()
        seen_index_physical = {}
        for row in index_rows:
            rec = _release_file_record(rdir, row, hash_cache, issues)
            rel = rec.get("relative_path") or ""
            if rel:
                if rel in seen_index_paths:
                    issues.append({
                        "code": "release_index_duplicate_path",
                        "severity": "critical",
                        "path": rel,
                        "message": "file_index.csv lists the same relative_path more than once",
                    })
                seen_index_paths.add(rel)
                registered_relative_paths.add(rel)
            if rec.get("physical_key"):
                pk = rec["physical_key"]
                first = seen_index_physical.get(pk)
                if first and first != rel:
                    issues.append({
                        "code": "release_index_duplicate_physical_file",
                        "severity": "critical",
                        "path": rel,
                        "message": "multiple file_index.csv rows point to the same physical parquet file",
                        "details": {"paths": sorted({first, rel}), "physical_key": pk},
                    })
                    rec["physical_duplicate_with"] = first
                elif first != rel:
                    seen_index_physical[pk] = rel
            rec.update({
                "source_dir": row.get("source_dir"),
                "source_file": norm_rel(row.get("source_file")),
                "source_file_sha256": str(row.get("source_file_sha256") or "").lower() or None,
                "partition_key": row.get("partition_key"),
                "license_status": row.get("license_status"),
                "license_note": row.get("license_note"),
                "rows": _int_or_none(row.get("rows")),
                "min_year": _int_or_none(row.get("min_year")),
                "max_year": _int_or_none(row.get("max_year")),
                "kind": row.get("kind"),
            })
            release["partitions"].append(rec)
            partition_license[str(row.get("license_status") or "unknown")] += 1
            if rec["source_file"]:
                source_links[rec["source_file"]] = {
                    "source_file": rec["source_file"],
                    "source_file_sha256": rec["source_file_sha256"],
                }
        release["partition_license_counts"] = dict(sorted(partition_license.items()))
        release["source_links"] = [source_links[k] for k in sorted(source_links)]
    else:
        issues.append({
            "code": "release_file_index_missing",
            "severity": "critical",
            "path": release["file_index_relative"],
            "message": "formal release index/file_index.csv is missing",
        })

    # Deliberately scan ONLY the formal long/by_source subtree. _tmp/_work and
    # all other release/staging trees are never scanned.
    long_dir = rdir / "long/by_source"
    if long_dir.is_dir():
        for dirpath, dirnames, filenames in os.walk(long_dir, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not (Path(dirpath) / d).is_symlink())
            for filename in sorted(filenames):
                if not filename.lower().endswith(".parquet"):
                    continue
                p = Path(dirpath) / filename
                rel = p.relative_to(rdir).as_posix()
                resolved = Path(os.path.realpath(p))
                resolved_key = os.path.normcase(str(resolved))
                registered_by_path = rel in registered_relative_paths
                registered_by_physical = resolved_key in registered_physical_keys
                registered = bool(registered_by_path or registered_by_physical)
                is_symlink = bool(p.is_symlink())
                sha = None
                rows = None
                if is_symlink and not _is_under(resolved, rdir.resolve()):
                    issues.append({
                        "code": "release_long_symlink_escapes_release",
                        "severity": "critical",
                        "path": rel,
                        "message": "physical long/by_source scan found a symlink resolving outside the formal release",
                        "details": {"resolved_path": resolved_key},
                    })
                else:
                    sha = hash_cache.get(str(p))
                    if sha is None:
                        sha = sha256_file(p)
                        hash_cache[str(p)] = sha
                    try:
                        rows = int(pq.ParquetFile(p).metadata.num_rows)
                    except Exception as exc:
                        issues.append({
                            "code": "release_long_partition_unreadable",
                            "severity": "critical",
                            "path": rel,
                            "message": f"physical long/by_source parquet cannot be opened: {exc}",
                        })
                if not registered:
                    issues.append({
                        "code": "release_long_unregistered_partition",
                        "severity": "critical",
                        "path": rel,
                        "message": "physical parquet exists under formal long/by_source but is absent from index/output_hashes",
                    })
                release["long_by_source_scan"].append({
                    "relative_path": rel,
                    "registered": registered,
                    "registered_by_path": registered_by_path,
                    "registered_by_physical": registered_by_physical,
                    "bytes": p.stat().st_size,
                    "sha256": sha,
                    "rows": rows,
                    "is_symlink": is_symlink,
                    "physical_key": resolved_key,
                })
    else:
        issues.append({
            "code": "release_long_by_source_missing",
            "severity": "critical",
            "path": f"{RELEASE_REL}/long/by_source",
            "message": "formal long/by_source directory is missing",
        })

    release["long_by_source_registered_count"] = sum(1 for x in release["long_by_source_scan"] if x.get("registered"))
    release["long_by_source_physical_count"] = len(release["long_by_source_scan"])
    release["long_by_source_unregistered_count"] = sum(1 for x in release["long_by_source_scan"] if not x.get("registered"))
    release["long_by_source_duplicate_physical_entries"] = sum(
        1 for x in release["partitions"] if x.get("physical_duplicate_with")
    )

    sum_rows = sum(p.get("rows") or 0 for p in release["partitions"] if p.get("kind") == "long")
    release["sum_partition_rows"] = int(sum_rows)
    long_rows = _int_or_none((release.get("counts") or {}).get("long_rows"))
    if long_rows is not None:
        release["long_rows_match_manifest"] = (int(sum_rows) == int(long_rows))
        if int(sum_rows) != int(long_rows):
            issues.append({
                "code": "release_partition_rows_mismatch",
                "severity": "critical",
                "path": "index/file_index.csv",
                "message": "sum of long partition rows does not equal manifest long_rows",
                "details": {"sum_partition_rows": int(sum_rows), "manifest_long_rows": int(long_rows)},
            })

    restricted, review = _release_license_entries(manifest)
    return release, restricted, review, issues


def discover_unregistered_clean_files(root: Path, inventory_paths: set[str]) -> list[dict]:
    """Find */clean/*.parquet not listed in the inventory without recursion."""
    found = []
    if not root.is_dir():
        return found
    try:
        top_entries = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        return found
    for top in top_entries:
        if top.is_symlink():
            continue
        if not top.is_dir() or top.name in SKIP_TOP_DIRS or top.name.startswith("_") or top.name.startswith("."):
            continue
        clean_dir = top / "clean"
        if clean_dir.is_symlink() or not clean_dir.is_dir():
            continue
        for p in sorted(clean_dir.glob("*.parquet")):
            rel = p.relative_to(root).as_posix()
            if rel in inventory_paths:
                continue
            try:
                st = p.stat()
                meta = lightweight_file_profile(p)
                found.append({
                    "clean_table": rel,
                    "source_dir": top.name,
                    "exists": True,
                    "bytes": st.st_size,
                    "sha256": sha256_file(p),
                    "rows": meta["rows"],
                    "columns": meta["columns"],
                    "schema_signature": meta["schema_signature"],
                    "license": {
                        "inventory_redistribution_code": "unknown",
                        "release_license_status": "unknown",
                        "policy_rank": 5,
                        "effective_code": "unknown_not_public",
                        "effective_tier": "unknown_not_public",
                        "unknown": True,
                        "public_release_cleared": False,
                    },
                })
            except Exception as exc:
                found.append({
                    "clean_table": rel,
                    "source_dir": top.name,
                    "exists": True,
                    "error": str(exc),
                    "license": {
                        "inventory_redistribution_code": "unknown",
                        "release_license_status": "unknown",
                        "policy_rank": 5,
                        "effective_code": "unknown_not_public",
                        "effective_tier": "unknown_not_public",
                        "unknown": True,
                        "public_release_cleared": False,
                    },
                })
    return found


# ---------------------------------------------------------------------------
# Snapshot construction
# ---------------------------------------------------------------------------

def build_snapshot(root: Path, label: str | None = None) -> dict:
    root = Path(root).resolve()
    issues: list[dict] = []
    inventory, inv_meta, inv_issues = load_inventory(root)
    issues.extend(inv_issues)
    release, restricted, review, release_issues = load_release(root)
    issues.extend(release_issues)
    manifest_status = release.get("public_release_status") or ""
    if release.get("manifest_exists") and not is_internal_only_status(manifest_status):
        issues.append({
            "code": "public_release_status_not_internal_only",
            "severity": "critical",
            "path": release.get("manifest_relative"),
            "message": "formal release public_release_status is not the expected internal-only value",
            "details": {"public_release_status": manifest_status},
        })

    sources = []
    source_sha_map = {}
    for rel, inv_row in inventory.items():
        p = None
        parse_error = ""
        try:
            p = safe_join(root, rel)
        except ValueError as exc:
            parse_error = str(exc)
            issues.append({
                "code": "inventory_unsafe_path",
                "severity": "critical",
                "path": rel,
                "message": f"inventory contains an unsafe/empty clean_table path and will not be read: {exc}",
            })
        release_entry = restricted.get(rel) or review.get(rel)
        license_rec = make_license_record(inv_row, release_entry, manifest_status)
        source_dir = rel.split("/", 1)[0] if "/" in rel else ""
        inv_hash = sha256_obj({k: str(v) for k, v in inv_row.items()})
        exists = bool(p is not None and p.is_file())
        rec = {
            "clean_table": rel,
            "source_dir": source_dir,
            "file_name": rel.rsplit("/", 1)[-1],
            "exists": exists,
            "parse_error": parse_error,
            "bytes": None,
            "sha256": None,
            "rows": 0,
            "columns": [],
            "schema_signature": None,
            "profile_ok": False,
            "profile_error": "",
            "inventory": {
                "dataset_name": inv_row.get("dataset_name"),
                "years": inv_row.get("years"),
                "source_ids": inv_row.get("source_ids"),
                "provider": inv_row.get("provider"),
                "license_evidence_url": inv_row.get("license_evidence_url"),
                "redistribution": inv_row.get("redistribution"),
                "redistribution_code": inv_row.get("redistribution_code"),
                "notes": inv_row.get("notes"),
                "row_sha256": inv_hash,
            },
            "license": license_rec,
            "data_profile": {},
        }
        if exists:
            st = p.stat()
            rec["bytes"] = st.st_size
            rec["sha256"] = sha256_file(p)
            try:
                prof = profile_clean_table(p)
                rec.update({
                    "rows": prof["rows"],
                    "columns": prof["columns"],
                    "schema_signature": prof["schema_signature"],
                    "profile_ok": prof["profile_ok"],
                    "profile_error": prof["profile_error"],
                    "data_profile": prof["data_profile"],
                })
            except Exception as exc:
                rec["profile_ok"] = False
                rec["profile_error"] = str(exc)
                issues.append({
                    "code": "clean_profile_failed",
                    "severity": "critical",
                    "path": rel,
                    "message": f"cannot profile clean table: {exc}",
                })
            source_sha_map[rel] = rec["sha256"]
        elif p is not None:
            issues.append({
                "code": "source_file_missing",
                "severity": "critical",
                "path": rel,
                "message": "clean table listed in inventory is missing",
            })
        sources.append(rec)

    unregistered = discover_unregistered_clean_files(root, set(inventory.keys()))

    # Cross-check formal release partition source hashes against actual clean files.
    source_link_checks = []
    for link in release.get("source_links") or []:
        sf = link.get("source_file")
        expected = link.get("source_file_sha256")
        actual = source_sha_map.get(sf)
        matches = bool(actual and expected and actual == expected)
        source_link_checks.append({
            "source_file": sf,
            "expected_sha256": expected,
            "actual_clean_sha256": actual,
            "matches": matches,
        })
        if actual is not None and not matches:
            issues.append({
                "code": "release_source_hash_mismatch",
                "severity": "critical",
                "path": sf,
                "message": "formal release index source_file_sha256 does not match current clean table hash",
                "details": {"expected": expected, "actual": actual},
            })
    release["source_link_checks"] = source_link_checks

    summary = {
        "inventory_rows": len(inventory),
        "source_count": len(sources),
        "sources_present": sum(1 for s in sources if s.get("exists")),
        "sources_missing": sum(1 for s in sources if not s.get("exists")),
        "sources_profile_ok": sum(1 for s in sources if s.get("profile_ok")),
        "unregistered_clean_files": len(unregistered),
        "total_clean_rows": sum(int(s.get("rows") or 0) for s in sources),
        "release_hash_listed_files": len(release.get("files") or []),
        "registered_long_partition_count": int(release.get("long_by_source_registered_count") or 0),
        "physical_long_partition_count": int(release.get("long_by_source_physical_count") or 0),
        "unregistered_long_partition_count": int(release.get("long_by_source_unregistered_count") or 0),
        "duplicate_physical_long_index_entries": int(release.get("long_by_source_duplicate_physical_entries") or 0),
        "license_tier_counts": dict(sorted(Counter(s["license"]["effective_tier"] for s in sources).items())),
        "unknown_license_sources": [s["clean_table"] for s in sources if s["license"].get("unknown")],
        "input_issue_count": len(issues),
    }

    return {
        "snapshot_schema_version": SNAPSHOT_SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "generated_at_utc": utc_now(),
        "label": label or release.get("build_id") or "unnamed",
        "root": str(root),
        "privacy": {
            "raw_values_stored": False,
            "raw_amounts_exported": False,
            "note": "Only schema, counts, units, licences and hashes/digests are stored; raw cell values are never copied into snapshots or reports.",
        },
        "inputs": {
            "inventory": inv_meta,
            "release_manifest": {
                "relative_path": release.get("manifest_relative"),
                "exists": release.get("manifest_exists"),
                "build_id": release.get("build_id"),
                "built_at_utc": release.get("built_at_utc"),
                "schema_version": release.get("schema_version"),
                "public_release_status": release.get("public_release_status"),
                "sha256": release.get("manifest_sha256"),
            },
        },
        "release": release,
        "sources": sources,
        "unregistered_clean_files": unregistered,
        "input_issues": issues,
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------

def _add_finding(findings: list, code: str, severity: str, message: str,
                 source: str | None = None, details: dict | None = None) -> None:
    f = {"code": code, "severity": severity, "message": message}
    if source is not None:
        f["source"] = source
    if details is not None:
        f["details"] = details
    findings.append(f)


def _changed_keys(old: dict | None, new: dict | None) -> dict:
    old = old or {}
    new = new or {}
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = {}
    for k in sorted(set(old) & set(new)):
        if old[k] != new[k]:
            changed[k] = {"old": old[k], "new": new[k]}
    return {"added": added, "removed": removed, "changed": changed}


def _dict_diff(old: dict | None, new: dict | None) -> dict:
    return _changed_keys(old, new)


def _schema_diff(old_cols: list | None, new_cols: list | None) -> dict:
    old_map = {c["name"]: c["type"] for c in old_cols or []}
    new_map = {c["name"]: c["type"] for c in new_cols or []}
    added = sorted(set(new_map) - set(old_map))
    removed = sorted(set(old_map) - set(new_map))
    type_changed = {
        k: {"old": old_map[k], "new": new_map[k]}
        for k in sorted(set(old_map) & set(new_map)) if old_map[k] != new_map[k]
    }
    return {"added": added, "removed": removed, "type_changed": type_changed}


def _compare_license(old_src: dict, new_src: dict, findings: list, source: str) -> None:
    old_lic = old_src.get("license") or {}
    new_lic = new_src.get("license") or {}
    old_rank = int(old_lic.get("policy_rank") or 5)
    new_rank = int(new_lic.get("policy_rank") or 5)
    if new_lic.get("unknown"):
        _add_finding(findings, "license_unknown_not_public", "critical",
                     "licence is unknown/unrecognised; it is not public and must not be released",
                     source, {
                         "old_effective_code": old_lic.get("effective_code"),
                         "new_effective_code": new_lic.get("effective_code"),
                         "new_inventory_code": new_lic.get("inventory_redistribution_code"),
                         "new_release_status": new_lic.get("release_license_status"),
                     })
    if new_rank > old_rank:
        _add_finding(findings, "license_tightened", "critical",
                     "licence/restriction became stricter",
                     source, {
                         "old_policy_rank": old_rank, "new_policy_rank": new_rank,
                         "old_effective_code": old_lic.get("effective_code"),
                         "new_effective_code": new_lic.get("effective_code"),
                         "old_inventory_code": old_lic.get("inventory_redistribution_code"),
                         "new_inventory_code": new_lic.get("inventory_redistribution_code"),
                         "old_release_status": old_lic.get("release_license_status"),
                         "new_release_status": new_lic.get("release_license_status"),
                     })
    elif new_rank < old_rank:
        _add_finding(findings, "license_loosened_review_required", "warning",
                     "licence became less restrictive; this is not public clearance and requires review",
                     source, {
                         "old_policy_rank": old_rank, "new_policy_rank": new_rank,
                         "old_effective_code": old_lic.get("effective_code"),
                         "new_effective_code": new_lic.get("effective_code"),
                     })
    else:
        changed_fields = {}
        for k in ("inventory_redistribution_code", "release_license_status", "effective_code"):
            if old_lic.get(k) != new_lic.get(k):
                changed_fields[k] = {"old": old_lic.get(k), "new": new_lic.get(k)}
        if changed_fields:
            _add_finding(findings, "license_fields_changed", "warning",
                         "licence fields changed without a tier change; verify manually",
                         source, changed_fields)
        elif old_lic.get("release_license_note") != new_lic.get("release_license_note"):
            _add_finding(findings, "license_note_changed", "info",
                         "licence note changed without a tier change", source, None)
    if new_lic.get("public_release_cleared"):
        _add_finding(findings, "public_release_cleared_unverified", "critical",
                     "snapshot claims public clearance; this tool never certifies public release",
                     source, None)


def _compare_source(old: dict, new: dict, findings: list, source: str) -> None:
    old_exists = bool(old.get("exists"))
    new_exists = bool(new.get("exists"))
    if old_exists and not new_exists:
        _add_finding(findings, "source_file_missing", "critical",
                     "clean source file existed in baseline and is now missing", source,
                     {"old_rows": old.get("rows"), "old_sha256": old.get("sha256")})
        _compare_license(old, new, findings, source)
        return
    if not old_exists and new_exists:
        _add_finding(findings, "source_file_restored", "warning",
                     "clean source file was missing in baseline and is now present", source,
                     {"new_rows": new.get("rows"), "new_sha256": new.get("sha256")})
    if not old_exists and not new_exists:
        _compare_license(old, new, findings, source)
        return

    # Schema
    schema_diff = _schema_diff(old.get("columns"), new.get("columns"))
    if any(schema_diff.values()) or old.get("schema_signature") != new.get("schema_signature"):
        _add_finding(findings, "schema_changed", "critical",
                     "clean table schema changed", source, schema_diff)

    if old.get("sha256") != new.get("sha256"):
        _add_finding(findings, "file_hash_changed", "info",
                     "clean file sha256 changed (semantic checks below determine whether content changed)",
                     source, {"old_sha256": old.get("sha256"), "new_sha256": new.get("sha256")})

    old_prof = old.get("data_profile") or {}
    new_prof = new.get("data_profile") or {}
    if not old.get("profile_ok") and new.get("profile_ok"):
        _add_finding(findings, "profile_restored", "info", "clean table profiling succeeded again", source, None)
    if old.get("profile_ok") and not new.get("profile_ok"):
        _add_finding(findings, "profile_failed", "critical", "clean table can no longer be profiled", source,
                     {"error": new.get("profile_error")})
        _compare_license(old, new, findings, source)
        return

    old_rows = int(old.get("rows") or 0)
    new_rows = int(new.get("rows") or 0)
    rows_changed = old_rows != new_rows
    if new_rows < old_rows:
        _add_finding(findings, "rows_decreased", "critical",
                     "clean table row count decreased", source,
                     {"old": old_rows, "new": new_rows, "delta": new_rows - old_rows})
    elif new_rows > old_rows:
        _add_finding(findings, "rows_increased", "warning",
                     "clean table row count increased", source,
                     {"old": old_rows, "new": new_rows, "delta": new_rows - old_rows})

    # Year coverage and per-year row counts / missing reporting
    old_years = old_prof.get("year_counts") or {}
    new_years = new_prof.get("year_counts") or {}
    removed_years = sorted(set(old_years) - set(new_years))
    added_years = sorted(set(new_years) - set(old_years))
    if removed_years:
        _add_finding(findings, "year_missing", "critical",
                     "year(s) disappeared from the clean table", source,
                     {"years": removed_years})
    if added_years:
        _add_finding(findings, "year_added", "warning",
                     "year(s) newly added to the clean table", source,
                     {"years": added_years})
    decreased_years = {}
    increased_years = {}
    for y in sorted(set(old_years) & set(new_years)):
        if new_years[y] < old_years[y]:
            decreased_years[y] = {"old": old_years[y], "new": new_years[y]}
        elif new_years[y] > old_years[y]:
            increased_years[y] = {"old": old_years[y], "new": new_years[y]}
    if decreased_years:
        _add_finding(findings, "year_rows_decreased", "critical",
                     "row count decreased in one or more existing years (missing reporting / removed rows)",
                     source, {"years": decreased_years})
    if increased_years:
        _add_finding(findings, "year_rows_increased", "warning",
                     "row count increased in one or more existing years", source,
                     {"years": increased_years})

    # Duplicate-key cancellation: rows stay constant while distinct identities
    # collapse (for example, one true row is lost and an existing key is duplicated).
    old_dup = int(old_prof.get("duplicate_key_rows") or 0)
    new_dup = int(new_prof.get("duplicate_key_rows") or 0)
    old_distinct = int(old_prof.get("distinct_key_rows") or 0)
    new_distinct = int(new_prof.get("distinct_key_rows") or 0)
    if new_dup > 0 and old_dup == 0:
        _add_finding(findings, "duplicate_key_rows_detected", "critical",
                     "duplicate composite keys appeared where the baseline had none",
                     source, {"old_duplicate_key_rows": old_dup, "new_duplicate_key_rows": new_dup,
                              "old_distinct_keys": old_distinct, "new_distinct_keys": new_distinct})
    elif new_dup > old_dup:
        _add_finding(findings, "duplicate_key_rows_increased", "critical",
                     "duplicate composite-key row count increased", source,
                     {"old_duplicate_key_rows": old_dup, "new_duplicate_key_rows": new_dup,
                      "old_distinct_keys": old_distinct, "new_distinct_keys": new_distinct})
    elif new_dup < old_dup:
        _add_finding(findings, "duplicate_key_rows_decreased", "warning",
                     "duplicate composite-key row count decreased", source,
                     {"old_duplicate_key_rows": old_dup, "new_duplicate_key_rows": new_dup})

    if (not rows_changed) and new_distinct < old_distinct and new_dup > 0:
        _add_finding(findings, "duplicate_key_cancellation_suspected", "critical",
                     "row count is unchanged but distinct keys collapsed and duplicates appeared; "
                     "possible missing row cancelled by duplicate insertion",
                     source, {"old_rows": old_rows, "new_rows": new_rows,
                              "old_distinct_keys": old_distinct, "new_distinct_keys": new_distinct,
                              "old_duplicate_key_rows": old_dup, "new_duplicate_key_rows": new_dup})

    old_yks = old_prof.get("year_key_stats") or {}
    new_yks = new_prof.get("year_key_stats") or {}
    year_duplicate_cancellations = {}
    for y in sorted(set(old_yks) & set(new_yks), key=lambda x: (len(x), x)):
        o, nn = old_yks[y], new_yks[y]
        if int(o.get("rows") or 0) == int(nn.get("rows") or 0) and (
            int(nn.get("distinct_keys") or 0) < int(o.get("distinct_keys") or 0)
            or int(nn.get("duplicate_key_rows") or 0) > int(o.get("duplicate_key_rows") or 0)
        ):
            year_duplicate_cancellations[y] = {
                "old": {"rows": o.get("rows"), "distinct_keys": o.get("distinct_keys"),
                        "duplicate_key_rows": o.get("duplicate_key_rows")},
                "new": {"rows": nn.get("rows"), "distinct_keys": nn.get("distinct_keys"),
                        "duplicate_key_rows": nn.get("duplicate_key_rows")},
            }
    if year_duplicate_cancellations:
        _add_finding(findings, "year_duplicate_key_cancellation_suspected", "critical",
                     "within-year row count stayed constant while distinct keys collapsed/duplicates increased",
                     source, {"years": year_duplicate_cancellations})

    old_min, old_max = old_prof.get("year_min"), old_prof.get("year_max")
    new_min, new_max = new_prof.get("year_min"), new_prof.get("year_max")
    if (old_min is not None and new_min is not None and new_min > old_min) or (
        old_max is not None and new_max is not None and new_max < old_max
    ):
        _add_finding(findings, "year_range_shrunk", "critical",
                     "observed year range shrank", source,
                     {"old": [old_min, old_max], "new": [new_min, new_max]})
    elif (old_min is not None and new_min is not None and new_min < old_min) or (
        old_max is not None and new_max is not None and new_max > old_max
    ):
        _add_finding(findings, "year_range_expanded", "warning",
                     "observed year range expanded", source,
                     {"old": [old_min, old_max], "new": [new_min, new_max]})

    # Units / currency / price / measure distributions
    unit_changed = _dict_diff(old_prof.get("unit_counts"), new_prof.get("unit_counts"))
    currency_changed = _dict_diff(old_prof.get("currency_counts"), new_prof.get("currency_counts"))
    price_changed = _dict_diff(old_prof.get("price_counts"), new_prof.get("price_counts"))
    profile_changed = old_prof.get("unit_profiles") != new_prof.get("unit_profiles")
    if any(unit_changed.values()) or any(currency_changed.values()) or any(price_changed.values()) or profile_changed:
        _add_finding(findings, "unit_or_currency_changed", "critical",
                     "unit/currency/price distribution changed; possible unit or currency substitution",
                     source, {
                         "unit_counts": unit_changed if any(unit_changed.values()) else None,
                         "currency_counts": currency_changed if any(currency_changed.values()) else None,
                         "price_counts": price_changed if any(price_changed.values()) else None,
                         "unit_profile_changed": bool(profile_changed),
                     })

    measure_changed = _dict_diff(old_prof.get("measure_counts"), new_prof.get("measure_counts"))
    if any(measure_changed.values()):
        _add_finding(findings, "measure_counts_changed", "warning",
                     "measure distribution changed", source, measure_changed)
    kind_changed = _dict_diff(old_prof.get("value_kind_counts"), new_prof.get("value_kind_counts"))
    if any(kind_changed.values()):
        _add_finding(findings, "value_kind_changed", "critical",
                     "amount/per-capita/per-worker/index classification distribution changed",
                     source, kind_changed)
    model_changed = _dict_diff(old_prof.get("model_class_counts"), new_prof.get("model_class_counts"))
    if any(model_changed.values()):
        _add_finding(findings, "model_class_changed", "critical",
                     "observed/derived/model/estimate/projection classification distribution changed",
                     source, model_changed)
    status_changed = _dict_diff(old_prof.get("status_counts"), new_prof.get("status_counts"))
    if any(status_changed.values()):
        _add_finding(findings, "status_counts_changed", "warning",
                     "status distribution changed", source, {"changed": len(status_changed["changed"]),
                                                              "added": status_changed["added"],
                                                              "removed": status_changed["removed"]})

    # Keys and values
    old_key, new_key = old_prof.get("key_digest"), new_prof.get("key_digest")
    old_val, new_val = old_prof.get("value_digest"), new_prof.get("value_digest")
    old_sem, new_sem = old_prof.get("semantic_digest"), new_prof.get("semantic_digest")
    key_changed = old_key != new_key
    value_changed = old_val != new_val
    sem_changed = old_sem != new_sem

    if key_changed:
        sev = "critical" if not rows_changed else "warning"
        _add_finding(findings, "key_set_changed", sev,
                     "row identity set changed (keys added/removed/replaced)" if not rows_changed
                     else "row identity set changed along with row-count change",
                     source, {"old_key_digest": old_key, "new_key_digest": new_key})

    year_value_diffs = []
    old_yvd = old_prof.get("year_value_digests") or {}
    new_yvd = new_prof.get("year_value_digests") or {}
    for y in sorted(set(old_yvd) | set(new_yvd), key=lambda x: (len(x), x)):
        if old_yvd.get(y) != new_yvd.get(y):
            year_value_diffs.append(y)

    if key_changed and not rows_changed:
        _add_finding(findings, "identity_substitution_suspected", "critical",
                     "row count is unchanged but identities changed; possible entity replacement",
                     source, {
                         "old_key_digest": old_key, "new_key_digest": new_key,
                         "changed_years": year_value_diffs,
                     })

    unit_or_currency_issue = bool(
        any(unit_changed.values()) or any(currency_changed.values())
        or any(price_changed.values()) or profile_changed
    )
    if value_changed:
        if (not rows_changed) and (not key_changed) and (not unit_or_currency_issue):
            _add_finding(findings, "silent_value_revision", "critical",
                         "numeric values changed without row/key/unit/currency changes",
                         source, {
                             "old_value_digest": old_val, "new_value_digest": new_val,
                             "changed_years": year_value_diffs,
                         })
        elif not rows_changed:
            _add_finding(findings, "numeric_content_changed", "critical",
                         "numeric content changed alongside key/unit/classification changes",
                         source, {
                             "old_value_digest": old_val, "new_value_digest": new_val,
                             "changed_years": year_value_diffs,
                             "key_changed": key_changed,
                             "unit_or_currency_changed": unit_or_currency_issue,
                         })
        else:
            _add_finding(findings, "value_digest_changed_with_row_count", "warning",
                         "value digest changed together with row count (expected for appends/removals; verify)",
                         source, {
                             "old_value_digest": old_val, "new_value_digest": new_val,
                             "changed_years": year_value_diffs,
                         })

    if sem_changed and not value_changed:
        _add_finding(findings, "classification_or_status_revision", "warning",
                     "semantic digest changed while values/keys stayed identical (status/model/currency metadata revision)",
                     source, {"old_semantic_digest": old_sem, "new_semantic_digest": new_sem})

    # File bytes changed but semantic digests unchanged.
    content_same = (not schema_diff_any(schema_diff)) and (not rows_changed) and (not key_changed) \
        and (not value_changed) and (not sem_changed) and not unit_or_currency_issue \
        and not any(kind_changed.values()) and not any(model_changed.values()) \
        and not any(measure_changed.values()) and not any(status_changed.values())
    if old.get("sha256") != new.get("sha256") and content_same:
        _add_finding(findings, "file_bytes_changed_semantics_same", "warning",
                     "physical file sha256 changed, but every logical fingerprint is identical "
                     "(e.g. row reorder/recompression); not treated as a value revision", source,
                     {"old_sha256": old.get("sha256"), "new_sha256": new.get("sha256")})

    # Inventory descriptive metadata
    old_inv = old.get("inventory") or {}
    new_inv = new.get("inventory") or {}
    meta_fields = ("dataset_name", "years", "source_ids", "provider", "notes", "license_evidence_url")
    meta_changes = {}
    for k in meta_fields:
        if old_inv.get(k) != new_inv.get(k):
            meta_changes[k] = {"old": old_inv.get(k), "new": new_inv.get(k)}
    if old_inv.get("redistribution") != new_inv.get("redistribution"):
        _add_finding(findings, "license_note_changed", "info",
                     "inventory redistribution text changed", source,
                     {"old": old_inv.get("redistribution"), "new": new_inv.get("redistribution")})
    if meta_changes:
        _add_finding(findings, "inventory_metadata_changed", "warning",
                     "inventory descriptive metadata changed", source, meta_changes)

    _compare_license(old, new, findings, source)


def schema_diff_any(schema_diff: dict) -> bool:
    return bool(schema_diff.get("added") or schema_diff.get("removed") or schema_diff.get("type_changed"))


def _compare_release(old_rel: dict, new_rel: dict, findings: list) -> None:
    if old_rel.get("build_id") != new_rel.get("build_id"):
        _add_finding(findings, "release_build_changed", "warning",
                     "formal release build_id changed", None,
                     {"old": old_rel.get("build_id"), "new": new_rel.get("build_id")})

    old_status = old_rel.get("public_release_status")
    new_status = new_rel.get("public_release_status")
    if old_status != new_status:
        sev = "critical"
        _add_finding(findings, "public_release_status_changed", sev,
                     "formal release public_release_status changed", None,
                     {"old": old_status, "new": new_status})
    if new_status is not None and not is_internal_only_status(new_status):
        _add_finding(findings, "public_release_claim_unverified", "critical",
                     "formal release is no longer explicitly internal-only; public clearance is not verified",
                     None, {"public_release_status": new_status})

    # Manifest counts
    old_counts = old_rel.get("counts") or {}
    new_counts = new_rel.get("counts") or {}
    changed_counts = {}
    critical_count_change = False
    for k in sorted(set(old_counts) | set(new_counts)):
        if old_counts.get(k) == new_counts.get(k):
            continue
        ov, nv = old_counts.get(k), new_counts.get(k)
        changed_counts[k] = {"old": ov, "new": nv}
        if k in SENSITIVE_RELEASE_COUNTS and isinstance(ov, (int, float)) and isinstance(nv, (int, float)) and nv < ov:
            critical_count_change = True
        if k in INCREASE_IS_BAD_COUNTS and isinstance(ov, (int, float)) and isinstance(nv, (int, float)) and nv > ov:
            critical_count_change = True
    if changed_counts:
        _add_finding(findings, "release_counts_changed", "critical" if critical_count_change else "warning",
                     "formal release manifest counts changed", None, changed_counts)

    # Long schema
    old_ls = old_rel.get("long_schema") or {}
    new_ls = new_rel.get("long_schema") or {}
    old_fields = {f["name"]: f for f in old_ls.get("fields") or [] if f.get("name")}
    new_fields = {f["name"]: f for f in new_ls.get("fields") or [] if f.get("name")}
    added = sorted(set(new_fields) - set(old_fields))
    removed = sorted(set(old_fields) - set(new_fields))
    type_or_group_changed = {}
    for k in sorted(set(old_fields) & set(new_fields)):
        if old_fields[k].get("type") != new_fields[k].get("type") or old_fields[k].get("group") != new_fields[k].get("group"):
            type_or_group_changed[k] = {"old": old_fields[k], "new": new_fields[k]}
    if added or removed or type_or_group_changed or old_ls.get("fields_digest") != new_ls.get("fields_digest"):
        _add_finding(findings, "release_schema_changed", "critical",
                     "formal release long schema changed", None, {
                         "added": added, "removed": removed, "type_or_group_changed": type_or_group_changed,
                         "old_fields_digest": old_ls.get("fields_digest"),
                         "new_fields_digest": new_ls.get("fields_digest"),
                     })

    # Release output files (explicit manifest list only)
    old_files = {f["relative_path"]: f for f in old_rel.get("files") or [] if f.get("relative_path")}
    new_files = {f["relative_path"]: f for f in new_rel.get("files") or [] if f.get("relative_path")}
    for p in sorted(set(new_files) - set(old_files)):
        _add_finding(findings, "release_file_added", "warning", "formal release output file added", p, None)
    for p in sorted(set(old_files) - set(new_files)):
        _add_finding(findings, "release_file_removed", "critical", "formal release output file removed", p, None)
    for p in sorted(set(old_files) & set(new_files)):
        o, n = old_files[p], new_files[p]
        if o.get("hash_ok") and not n.get("hash_ok"):
            _add_finding(findings, "release_file_integrity_failed", "critical",
                         "formal release file no longer matches manifest hash", p,
                         {"old_sha256_actual": o.get("sha256_actual"), "new_sha256_actual": n.get("sha256_actual"),
                          "expected": n.get("sha256_expected")})
        elif (o.get("sha256_actual") != n.get("sha256_actual")) or (o.get("bytes_actual") != n.get("bytes_actual")) \
                or (o.get("exists") != n.get("exists")):
            _add_finding(findings, "release_file_changed", "warning",
                         "formal release output file changed", p,
                         {"old_sha256": o.get("sha256_actual"), "new_sha256": n.get("sha256_actual"),
                          "old_bytes": o.get("bytes_actual"), "new_bytes": n.get("bytes_actual")})

    # Long/by_source partitions referenced by index
    old_parts = {p["relative_path"]: p for p in old_rel.get("partitions") or [] if p.get("relative_path")}
    new_parts = {p["relative_path"]: p for p in new_rel.get("partitions") or [] if p.get("relative_path")}
    for p in sorted(set(new_parts) - set(old_parts)):
        _add_finding(findings, "release_partition_added", "warning", "long/by_source partition added", p,
                     {"source_file": new_parts[p].get("source_file"), "rows": new_parts[p].get("rows")})
    for p, n in sorted(new_parts.items()):
        if n.get("physical_duplicate_with"):
            _add_finding(findings, "release_index_duplicate_physical_file", "critical",
                         "index rows duplicate the same physical parquet file", p,
                         {"duplicate_with": n.get("physical_duplicate_with")})
    for p in sorted(set(old_parts) - set(new_parts)):
        _add_finding(findings, "release_partition_removed", "critical", "long/by_source partition removed", p,
                     {"source_file": old_parts[p].get("source_file"), "rows": old_parts[p].get("rows")})
    for p in sorted(set(old_parts) & set(new_parts)):
        o, n = old_parts[p], new_parts[p]
        if o.get("hash_ok") and not n.get("hash_ok"):
            _add_finding(findings, "release_partition_integrity_failed", "critical",
                         "long/by_source partition no longer matches index hash", p, None)
        changed = any(o.get(k) != n.get(k) for k in (
            "sha256_actual", "bytes_actual", "rows", "source_file", "source_file_sha256", "kind"
        ))
        if changed:
            _add_finding(findings, "release_partition_changed", "warning",
                         "long/by_source partition metadata/hash changed", p,
                         {k: {"old": o.get(k), "new": n.get(k)} for k in (
                             "sha256_actual", "bytes_actual", "rows", "source_file", "source_file_sha256", "kind"
                         ) if o.get(k) != n.get(k)})
        if o.get("license_status") != n.get("license_status"):
            old_r = _license_rank_release(str(o.get("license_status") or "unknown"))
            new_r = _license_rank_release(str(n.get("license_status") or "unknown"))
            sev = "critical" if new_r >= old_r else "warning"
            _add_finding(findings, "release_partition_license_changed", sev,
                         "formal release partition license_status changed", p,
                         {"old": o.get("license_status"), "new": n.get("license_status"),
                          "old_rank": old_r, "new_rank": new_r})

    # Physical long/by_source files versus registered partitions. This is a
    # fixed scan of the formal subtree only; it never scans _tmp/_work.
    old_scan = {p["relative_path"]: p for p in old_rel.get("long_by_source_scan") or [] if p.get("relative_path")}
    new_scan = {p["relative_path"]: p for p in new_rel.get("long_by_source_scan") or [] if p.get("relative_path")}
    for p in sorted(set(new_scan) - set(old_scan)):
        n = new_scan[p]
        sev = "critical" if not n.get("registered") else "warning"
        code = "release_long_unregistered_partition_added" if not n.get("registered") else "release_long_physical_partition_added"
        _add_finding(findings, code, sev,
                     "physical long/by_source parquet added but not registered" if not n.get("registered")
                     else "registered physical long/by_source parquet added", p,
                     {"sha256": n.get("sha256"), "bytes": n.get("bytes"), "rows": n.get("rows")})
    for p in sorted(set(old_scan) - set(new_scan)):
        _add_finding(findings, "release_long_physical_partition_removed", "critical",
                     "physical long/by_source parquet disappeared", p, None)
    for p in sorted(set(old_scan) & set(new_scan)):
        o, n = old_scan[p], new_scan[p]
        if not n.get("registered"):
            _add_finding(findings, "release_long_unregistered_partition", "critical",
                         "physical long/by_source parquet remains unregistered", p, None)
        if n.get("physical_duplicate_with"):
            _add_finding(findings, "release_index_duplicate_physical_file", "critical",
                         "index rows duplicate the same physical parquet file", p,
                         {"duplicate_with": n.get("physical_duplicate_with")})
        if (o.get("sha256") != n.get("sha256")) or (o.get("bytes") != n.get("bytes")) or (o.get("rows") != n.get("rows")):
            _add_finding(findings, "release_long_physical_partition_changed", "warning",
                         "physical long/by_source parquet hash/size/rows changed", p,
                         {k: {"old": o.get(k), "new": n.get(k)} for k in ("sha256", "bytes", "rows")
                          if o.get(k) != n.get(k)})

    if old_rel.get("output_hashes_sha256") != new_rel.get("output_hashes_sha256"):
        _add_finding(findings, "release_output_hashes_registry_changed", "warning",
                     "output_hashes.csv registry bytes changed", new_rel.get("output_hashes_relative"), None)
    if old_rel.get("file_index_sha256") != new_rel.get("file_index_sha256"):
        _add_finding(findings, "release_file_index_registry_changed", "warning",
                     "file_index.csv registry bytes changed", new_rel.get("file_index_relative"), None)

    if (old_rel.get("source_links") or []) != (new_rel.get("source_links") or []):
        _add_finding(findings, "release_source_links_changed", "warning",
                     "formal release index source_file/source hash links changed", None,
                     {"old_count": len(old_rel.get("source_links") or []),
                      "new_count": len(new_rel.get("source_links") or [])})


def compare_snapshots(baseline: dict, current: dict) -> dict:
    findings: list[dict] = []
    if baseline.get("snapshot_schema_version") != current.get("snapshot_schema_version"):
        _add_finding(findings, "snapshot_schema_mismatch", "critical",
                     "snapshot_schema_version differs between baseline and current", None,
                     {"old": baseline.get("snapshot_schema_version"), "new": current.get("snapshot_schema_version")})
    if baseline.get("tool_version") != current.get("tool_version"):
        _add_finding(findings, "tool_version_changed", "info",
                     "snapshot tool_version differs", None,
                     {"old": baseline.get("tool_version"), "new": current.get("tool_version")})

    old_inv = (baseline.get("inputs") or {}).get("inventory") or {}
    new_inv = (current.get("inputs") or {}).get("inventory") or {}
    if old_inv.get("sha256") != new_inv.get("sha256"):
        _add_finding(findings, "inventory_file_changed", "warning",
                     "inventory CSV sha256 changed", INVENTORY_REL,
                     {"old_sha256": old_inv.get("sha256"), "new_sha256": new_inv.get("sha256")})

    _compare_release(baseline.get("release") or {}, current.get("release") or {}, findings)

    old_sources = {s["clean_table"]: s for s in baseline.get("sources") or [] if s.get("clean_table")}
    new_sources = {s["clean_table"]: s for s in current.get("sources") or [] if s.get("clean_table")}
    for src in sorted(set(new_sources) - set(old_sources)):
        s = new_sources[src]
        _add_finding(findings, "source_added", "warning", "clean source added to inventory/snapshot", src,
                     {"rows": s.get("rows"), "sha256": s.get("sha256"),
                      "license_tier": (s.get("license") or {}).get("effective_tier")})
    for src in sorted(set(old_sources) - set(new_sources)):
        _add_finding(findings, "source_removed", "critical", "clean source removed from inventory/snapshot", src,
                     {"old_rows": old_sources[src].get("rows"), "old_sha256": old_sources[src].get("sha256")})
    for src in sorted(set(old_sources) & set(new_sources)):
        _compare_source(old_sources[src], new_sources[src], findings, src)

    old_unreg = {s["clean_table"]: s for s in baseline.get("unregistered_clean_files") or [] if s.get("clean_table")}
    new_unreg = {s["clean_table"]: s for s in current.get("unregistered_clean_files") or [] if s.get("clean_table")}
    for src in sorted(set(new_unreg) - set(old_unreg)):
        _add_finding(findings, "unregistered_clean_file_added", "critical",
                     "clean parquet exists but is absent from inventory; licence is unknown, not public", src,
                     {"rows": new_unreg[src].get("rows"), "sha256": new_unreg[src].get("sha256")})
    for src in sorted(set(old_unreg) - set(new_unreg)):
        _add_finding(findings, "unregistered_clean_file_removed", "warning",
                     "previously unregistered clean parquet is gone", src, None)
    for src in sorted(set(old_unreg) & set(new_unreg)):
        o, n = old_unreg[src], new_unreg[src]
        if o.get("sha256") != n.get("sha256") or o.get("rows") != n.get("rows"):
            _add_finding(findings, "unregistered_clean_file_changed", "critical",
                         "unregistered clean parquet changed; licence remains unknown, not public", src,
                         {"old_sha256": o.get("sha256"), "new_sha256": n.get("sha256"),
                          "old_rows": o.get("rows"), "new_rows": n.get("rows")})

    # Input integrity issues new in current snapshot
    def issue_key(it):
        return (it.get("code"), it.get("path"), it.get("message"))
    old_issues = {issue_key(i): i for i in baseline.get("input_issues") or []}
    new_issues = {issue_key(i): i for i in current.get("input_issues") or []}
    for k in sorted(set(new_issues) - set(old_issues)):
        it = new_issues[k]
        _add_finding(findings, "snapshot_input_issue", it.get("severity") or "critical",
                     it.get("message") or "new input integrity issue", it.get("path"),
                     {"input_code": it.get("code"), "details": it.get("details")})
    for k in sorted(set(old_issues) - set(new_issues)):
        it = old_issues[k]
        _add_finding(findings, "input_issue_resolved", "info",
                     it.get("message") or "input integrity issue resolved", it.get("path"),
                     {"input_code": it.get("code")})

    sev_order = {"critical": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: (sev_order.get(f.get("severity"), 9), f.get("code") or "", f.get("source") or ""))
    counts = Counter(f.get("severity") for f in findings)
    report_counts = {
        "critical": int(counts.get("critical", 0)),
        "warning": int(counts.get("warning", 0)),
        "info": int(counts.get("info", 0)),
        "total": len(findings),
    }
    return {
        "report_schema_version": REPORT_SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "generated_at_utc": utc_now(),
        "baseline": {
            "label": baseline.get("label"),
            "generated_at_utc": baseline.get("generated_at_utc"),
            "build_id": ((baseline.get("release") or {}).get("build_id")),
        },
        "current": {
            "label": current.get("label"),
            "generated_at_utc": current.get("generated_at_utc"),
            "build_id": ((current.get("release") or {}).get("build_id")),
        },
        "identical": len(findings) == 0,
        "counts": report_counts,
        "findings": findings,
    }


def report_exit_code(report: dict, fail_on: str = "warning") -> int:
    counts = report.get("counts") or {}
    if int(counts.get("critical") or 0) > 0:
        return 2
    if fail_on == "warning" and int(counts.get("warning") or 0) > 0:
        return 2
    return 0


def print_report_summary(report: dict, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    c = report.get("counts") or {}
    status = "NO DRIFT" if report.get("identical") else "DRIFT DETECTED"
    print(f"{status}: critical={c.get('critical', 0)} warning={c.get('warning', 0)} info={c.get('info', 0)}")
    for f in report.get("findings") or []:
        src = f.get("source")
        loc = f" [{src}]" if src else ""
        print(f"- {f.get('severity', '').upper()} {f.get('code')}{loc}: {f.get('message')}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _load_snapshot_file(path: Path) -> dict:
    obj = read_json(path)
    if not isinstance(obj, dict) or "sources" not in obj or "release" not in obj:
        raise ValueError(f"not a valid update-check snapshot: {path}")
    return obj


def cmd_snapshot(args) -> int:
    snap = build_snapshot(Path(args.root), label=args.label)
    out = Path(args.out)
    write_json(out, snap)
    s = snap["summary"]
    print(f"snapshot written: {out}")
    print(f"build_id={((snap.get('release') or {}).get('build_id'))} label={snap.get('label')}")
    print(f"sources={s['sources_present']}/{s['inventory_rows']} rows={s['total_clean_rows']} "
          f"unregistered={s['unregistered_clean_files']} issues={s['input_issue_count']}")
    print(f"license_tiers={s['license_tier_counts']} unknown_license_sources={len(s['unknown_license_sources'])}")
    return 0


def cmd_compare(args) -> int:
    baseline = _load_snapshot_file(Path(args.baseline))
    current = _load_snapshot_file(Path(args.current))
    report = compare_snapshots(baseline, current)
    if args.report:
        write_json(Path(args.report), report)
    print_report_summary(report, as_json=args.json)
    return report_exit_code(report, args.fail_on)


def cmd_verify(args) -> int:
    baseline = _load_snapshot_file(Path(args.baseline))
    current = build_snapshot(Path(args.root), label=args.label)
    report = compare_snapshots(baseline, current)
    if args.report:
        write_json(Path(args.report), report)
    print_report_summary(report, as_json=args.json)
    return report_exit_code(report, args.fail_on)


def cmd_selftest(args) -> int:
    test_file = REPO_ROOT / "tests" / "maintenance" / "test_update_check.py"
    if not test_file.is_file():
        print(f"selftest file missing: {test_file}", file=sys.stderr)
        return 1
    cmd = [sys.executable, "-I", "-B", str(test_file), "-v"]
    return subprocess.call(cmd, cwd=str(REPO_ROOT))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Offline update checker for the global GDP panel release")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("snapshot", help="build a metadata/fingerprint snapshot")
    sp.add_argument("--root", default=str(DEFAULT_ROOT), help="panel root (contains 90_release/release, */clean, 92_catalog)")
    sp.add_argument("--out", required=True, help="output snapshot JSON path")
    sp.add_argument("--label", default=None, help="optional snapshot label")
    sp.set_defaults(func=cmd_snapshot)

    cp = sub.add_parser("compare", help="compare two snapshot JSON files")
    cp.add_argument("--baseline", required=True)
    cp.add_argument("--current", required=True)
    cp.add_argument("--report", default=None, help="optional full report JSON path")
    cp.add_argument("--fail-on", choices=["warning", "critical"], default="warning",
                    help="exit 2 on this severity or higher (default: warning)")
    cp.add_argument("--json", action="store_true", help="print full JSON report")
    cp.set_defaults(func=cmd_compare)

    vp = sub.add_parser("verify", help="re-snapshot a root and compare with a baseline without writing the snapshot")
    vp.add_argument("--root", default=str(DEFAULT_ROOT))
    vp.add_argument("--baseline", required=True)
    vp.add_argument("--label", default=None)
    vp.add_argument("--report", default=None, help="optional full report JSON path")
    vp.add_argument("--fail-on", choices=["warning", "critical"], default="warning")
    vp.add_argument("--json", action="store_true")
    vp.set_defaults(func=cmd_verify)

    tp = sub.add_parser("selftest", help="run the independent temporary-directory regression suite")
    tp.set_defaults(func=cmd_selftest)
    return ap


def main(argv=None) -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, ValueError, OSError, KeyError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
