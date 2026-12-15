#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generic post-build verification for integration release outputs.

Checks input/output hashes when available, long partition integrity, gap matrix
shape, conservative status invariants, restricted-partition metadata and basic
query CLI smoke tests.  Contains no dataset-specific expected counts or paths.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pyarrow.dataset as ds
import pyarrow.parquet as pq

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
from paths import resolve_panel_root, resolve_release_dir


def safe_stdout() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def sha256_file(path: Path, chunk: int = 8 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def main(argv: list[str] | None = None) -> int:
    safe_stdout()
    ap = argparse.ArgumentParser(description="Verify integration release outputs")
    ap.add_argument("--root", default=None, help="Panel root for optional live input hash checks")
    ap.add_argument("--release", default=None, help="Release output directory")
    ap.add_argument("--out", default=None, help="Verification report JSON path")
    ap.add_argument("--skip-heavy", action="store_true", help="Skip dataset-wide invariant scans")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve() if args.root else resolve_panel_root(None)
    rel = Path(args.release).resolve() if args.release else resolve_release_dir(None, root)
    report_path = Path(args.out).resolve() if args.out else (rel / "verification_report.json")
    report: dict = {"release_dir": str(rel), "checks": {}, "errors": [], "warnings": []}
    errors = report["errors"]
    warnings = report["warnings"]

    manifest_path = rel / "manifest" / "release_manifest.json"
    if not manifest_path.exists():
        print(f"Manifest not found: {manifest_path}", file=sys.stderr)
        return 2
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    report["build_id"] = manifest.get("build_id")
    counts = manifest.get("counts", {}) or {}
    report["checks"]["manifest_counts"] = counts

    # 1. Output hashes
    out_hash_path = rel / "manifest" / "output_hashes.csv"
    if out_hash_path.exists():
        out_rows = read_csv(out_hash_path)
        missing, mismatch = [], []
        for r in out_rows:
            p = rel / r["relative_path"]
            if not p.exists():
                missing.append(r["relative_path"])
                continue
            try:
                if p.stat().st_size != int(r.get("bytes", -1)) or sha256_file(p) != r.get("sha256", ""):
                    mismatch.append(r["relative_path"])
            except Exception:
                mismatch.append(r["relative_path"])
        out_paths = [r.get("relative_path") for r in out_rows]
        out_dups = len(out_paths) - len(set(out_paths))
        report["checks"]["output_hashes"] = {
            "listed_files": len(out_rows), "missing": missing, "mismatch": mismatch,
            "duplicate_paths": out_dups,
        }
        if missing or mismatch:
            errors.append(f"Output hash check failed: missing={missing[:5]} mismatch={mismatch[:5]}")
        if out_dups:
            errors.append(f"manifest/output_hashes.csv has {out_dups} duplicate relative_path entries")
    else:
        warnings.append("manifest/output_hashes.csv not present")

    # 2. Source hashes (optional live comparison)
    src_hash_path = rel / "coverage" / "source_hashes.csv"
    if src_hash_path.exists():
        src_rows = read_csv(src_hash_path)
        source_checks = {"listed": len(src_rows), "live_checked": 0, "missing": [], "mismatch": []}
        if args.root:
            for r in src_rows:
                p = root / r.get("relative_path", "")
                if not p.exists():
                    source_checks["missing"].append(r.get("relative_path"))
                    continue
                source_checks["live_checked"] += 1
                if sha256_file(p) != r.get("sha256", ""):
                    source_checks["mismatch"].append(r.get("relative_path"))
        src_paths = [r.get("relative_path") for r in src_rows]
        source_checks["duplicate_paths"] = len(src_paths) - len(set(src_paths))
        report["checks"]["source_hashes"] = source_checks
        if source_checks["duplicate_paths"]:
            errors.append(f"coverage/source_hashes.csv has {source_checks['duplicate_paths']} duplicate relative_path entries")
        if source_checks["missing"]:
            errors.append(f"Input files listed in source_hashes are missing under root: {source_checks['missing'][:5]}")
        if source_checks["mismatch"]:
            warnings.append(f"Live input files changed since build: {len(source_checks['mismatch'])} files")
    else:
        warnings.append("coverage/source_hashes.csv not present")

    # 3. Long table/index checks
    idx_path = rel / "index" / "file_index.csv"
    if not idx_path.exists():
        errors.append("index/file_index.csv is missing")
        idx = []
    else:
        idx = read_csv(idx_path)
    long_parts = [rel / r["relative_path"] for r in idx]
    missing_parts = [r["relative_path"] for r, p in zip(idx, long_parts) if not p.exists()]
    idx_rows = sum(int(float(r.get("rows") or 0)) for r in idx)
    long_rows_manifest = counts.get("long_rows")
    idx_rel_paths = [r.get("relative_path") for r in idx]
    dup_idx_paths = len(idx_rel_paths) - len(set(idx_rel_paths))
    idx_bad_size, idx_bad_sha = [], []
    for r, p in zip(idx, long_parts):
        if not p.exists():
            continue
        try:
            if r.get("bytes") is not None and p.stat().st_size != int(float(r["bytes"])):
                idx_bad_size.append(r["relative_path"])
            if r.get("sha256") and sha256_file(p) != r.get("sha256"):
                idx_bad_sha.append(r["relative_path"])
        except Exception:
            idx_bad_sha.append(r.get("relative_path"))
    on_disk_parts = set()
    long_root = rel / "long" / "by_source"
    if long_root.exists():
        on_disk_parts = {p.relative_to(rel).as_posix() for p in long_root.rglob("*.parquet")}
    indexed_set = set(idx_rel_paths)
    extra_unindexed = sorted(on_disk_parts - indexed_set)
    report["checks"]["long_index"] = {
        "part_files": len(idx), "index_rows": idx_rows,
        "manifest_long_rows": long_rows_manifest, "missing_part_files": missing_parts,
        "duplicate_index_paths": dup_idx_paths,
        "index_bytes_mismatch": idx_bad_size, "index_sha256_mismatch": idx_bad_sha,
        "extra_unindexed_part_files": extra_unindexed,
    }
    if missing_parts:
        errors.append(f"Missing long part files: {missing_parts[:5]}")
    if dup_idx_paths:
        errors.append(f"index/file_index.csv has {dup_idx_paths} duplicate relative_path entries")
    if idx_bad_size:
        errors.append(f"Index bytes mismatch for long parts: {idx_bad_size[:5]}")
    if idx_bad_sha:
        errors.append(f"Index sha256 mismatch for long parts: {idx_bad_sha[:5]}")
    if extra_unindexed:
        errors.append(f"Unindexed parquet part files under long/by_source: {extra_unindexed[:5]}")
    if long_rows_manifest is not None and int(long_rows_manifest) != idx_rows:
        errors.append(f"Index rows {idx_rows} != manifest long_rows {long_rows_manifest}")
    if long_parts:
        dataset = None
        try:
            dataset = ds.dataset([str(p) for p in long_parts], format="parquet")
        except Exception as exc:
            errors.append(f"Could not open long parquet dataset (corrupt/tampered partition?): {type(exc).__name__}: {exc}")
            report["checks"]["long_dataset_error"] = f"{type(exc).__name__}: {exc}"
        if dataset is not None:
            schema_names = dataset.schema.names
            std = ["source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
                   "sector", "measure", "price", "unit", "value", "status"]
            missing_std = [c for c in std if c not in schema_names]
            report["checks"]["long_schema"] = {"columns": len(schema_names), "missing_standard": missing_std}
            if missing_std:
                errors.append(f"Missing standard columns in long table: {missing_std}")
            derived_needed = ["entity_key", "value_kind", "measure_class", "status_class", "usable_amount", "primary_candidate"]
            missing_derived = [c for c in derived_needed if c not in schema_names]
            report["checks"]["long_derived_columns_missing"] = missing_derived
            if missing_derived:
                errors.append(f"Missing derived columns in long table: {missing_derived}")
            if not args.skip_heavy and idx_rows > 0:
                try:
                    usable_zero = dataset.count_rows(
                        filter=(ds.field("usable_amount") == True) & (ds.field("value") == 0)  # noqa: E712
                    )
                    primary_zero = dataset.count_rows(
                        filter=(ds.field("primary_candidate") == True) & (ds.field("value") == 0)  # noqa: E712
                    )
                    report["checks"]["zero_invariants"] = {
                        "usable_amount_zero_rows": usable_zero,
                        "primary_candidate_zero_rows": primary_zero,
                    }
                    if usable_zero or primary_zero:
                        errors.append("Zero-value rows must not be usable_amount or primary_candidate")
                except Exception as exc:
                    errors.append(f"Could not run zero invariant scan: {type(exc).__name__}: {exc}")
                try:
                    dup_cols = [c for c in ["source_dir", "source_file", "source", "geo_id", "level",
                                            "year", "sector", "measure", "price", "unit", "status",
                                            "entity_key"] if c in schema_names]
                    seen = set()
                    dup_count = 0
                    dup_examples = []
                    for batch in dataset.to_batches(columns=dup_cols, batch_size=100000):
                        py = batch.to_pydict()
                        n_b = batch.num_rows
                        for i in range(n_b):
                            k = tuple(py[c][i] for c in dup_cols)
                            if k in seen:
                                dup_count += 1
                                if len(dup_examples) < 5:
                                    dup_examples.append(dict(zip(dup_cols, k)))
                            else:
                                seen.add(k)
                    report["checks"]["long_duplicate_keys"] = {
                        "key_columns": dup_cols, "duplicate_rows": dup_count,
                        "examples": dup_examples,
                    }
                    if dup_count:
                        errors.append(f"Long table has {dup_count} duplicate rows on key columns")
                except Exception as exc:
                    errors.append(f"Could not run duplicate-key scan: {type(exc).__name__}: {exc}")
    else:
        report["checks"]["long_schema"] = {"columns": 0, "missing_standard": []}
        if int(long_rows_manifest or 0) > 0:
            errors.append("Manifest reports long_rows > 0 but index has no part files")

    # 4. Gap matrix checks
    gap_path = rel / "gaps" / "entity_year_level_gaps.parquet"
    if not gap_path.exists():
        errors.append("gaps/entity_year_level_gaps.parquet is missing")
    if gap_path.exists():
        gaps = pq.read_table(gap_path).to_pylist()
        entities = {g.get("entity_key") for g in gaps}
        years = sorted({int(g["year"]) for g in gaps if g.get("year") is not None})
        levels = sorted({int(g["level"]) for g in gaps if g.get("level") is not None})
        keys = [(g.get("entity_key"), int(g["year"]), int(g["level"])) for g in gaps]
        dup = len(keys) - len(set(keys))
        allowed_gap = {
            "available_amount", "model_or_percapita_only", "non_observed_amount_only",
            "non_amount_only", "admin_level_unverified_only", "no_source",
        }
        gap_status_counts = Counter(g.get("gap_status") for g in gaps)
        report["checks"]["gap_matrix"] = {
            "rows": len(gaps), "entities": len(entities),
            "years": [years[0], years[-1], len(years)] if years else [],
            "levels": levels, "duplicate_keys": dup,
            "gap_status_counts": dict(gap_status_counts),
        }
        if len(gaps) != len(entities) * 35 * 4:
            errors.append(f"Gap rows {len(gaps)} != entities*35*4 {len(entities)*35*4}")
        if levels != [0, 1, 2, 3]:
            errors.append(f"Gap levels unexpected: {levels}")
        if years != list(range(1992, 2027)):
            errors.append(f"Gap years unexpected: {years[:3] if years else []}..{years[-1] if years else ''}")
        if dup:
            errors.append(f"Gap matrix has {dup} duplicate (entity,year,level) keys")
        unknown_status = sorted(set(gap_status_counts) - allowed_gap)
        if unknown_status:
            errors.append(f"Unexpected gap_status values: {unknown_status}")
        if gap_status_counts.get("available_amount"):
            # usable amount should be positive; inspect amount counts not values here
            pass

    stat_gap_path = rel / "gaps" / "statistical_level_coverage.parquet"
    if stat_gap_path.exists():
        st = pq.read_table(stat_gap_path)
        report["checks"]["stat_level_rows"] = st.num_rows
        if st.num_rows:
            lv = set(st.column("level").to_pylist())
            if lv != {-1}:
                errors.append(f"statistical_level_coverage contains level != -1: {sorted(lv)}")
    else:
        warnings.append("gaps/statistical_level_coverage.parquet not present")

    # 5. License partition consistency (generic)
    lic_counts = Counter((r.get("source_dir"), r.get("license_status")) for r in idx)
    report["checks"]["index_license_counts"] = {f"{k[0]}|{k[1]}": v for k, v in sorted(lic_counts.items())}
    restricted_idx_files = sorted({r.get("source_file") for r in idx if r.get("license_status") == "restricted_local_only"})
    report["checks"]["restricted_index_files"] = restricted_idx_files
    manifest_restricted = manifest.get("licenses", {}).get("restricted_files", [])
    if manifest_restricted and isinstance(manifest_restricted[0], dict):
        manifest_restricted = [x.get("relative_path", "") for x in manifest_restricted]
    report["checks"]["manifest_restricted_files"] = manifest_restricted
    if len(restricted_idx_files) != len(manifest_restricted):
        warnings.append(
            f"Restricted index files count ({len(restricted_idx_files)}) != manifest count ({len(manifest_restricted)})"
        )

    # 6. Query CLI smoke tests
    qscript = str(HERE.parent / "query_release.py")

    def run_query(args_list):
        p = subprocess.run(
            [sys.executable, "-I", "-B", qscript, "--release-dir", str(rel)] + args_list,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        return p.returncode, p.stdout, p.stderr

    q_checks = {}
    rc, out, err = run_query(["summary"])
    q_checks["summary"] = {"rc": rc, "first_line": out.splitlines()[0] if out else ""}
    rc, out, err = run_query(["gaps", "--limit", "3", "--format", "json"])
    grows = []
    try:
        grows = json.loads(out) if rc == 0 and out.strip().startswith("[") else []
    except Exception:
        pass
    q_checks["gaps_sample"] = {"rc": rc, "rows": len(grows)}
    if idx_rows > 0:
        rc, out, err = run_query(["long", "--limit", "3", "--format", "json"])
        rows = []
        try:
            rows = json.loads(out) if rc == 0 and out.strip().startswith("[") else []
        except Exception:
            pass
        q_checks["long_sample"] = {"rc": rc, "rows": len(rows)}
        rc2, out2, err2 = run_query(["long", "--exclude-restricted", "--limit", "3", "--format", "json"])
        rows2 = []
        try:
            rows2 = json.loads(out2) if rc2 == 0 and out2.strip().startswith("[") else []
        except Exception:
            pass
        q_checks["long_exclude_restricted_sample"] = {"rc": rc2, "rows": len(rows2)}
        if rc2 != 0:
            errors.append(f"exclude-restricted query failed: {err2[:200]}")
    rc, out, err = run_query(["stat-gaps", "--limit", "3", "--format", "json"])
    q_checks["stat_gaps_sample"] = {"rc": rc}
    report["checks"]["query_examples"] = q_checks
    if any(v.get("rc") != 0 for v in q_checks.values()):
        errors.append("One or more query CLI smoke tests failed")

    report["status"] = "PASS" if not errors else "FAIL"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "status": report["status"], "errors": errors, "warnings": warnings,
        "long_parts": len(idx), "long_rows": idx_rows,
        "gap_rows": report.get("checks", {}).get("gap_matrix", {}).get("rows"),
    }, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
