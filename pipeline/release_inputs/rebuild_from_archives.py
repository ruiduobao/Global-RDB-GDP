#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline portable reproduction entry point for four distribution Parquet tables.

Inputs can be either:
  1. --assets-dir DIR containing the three registered raw ZIP archives (and
     optionally the four attached reference Parquet files), or
  2. --restored-wdi DIR --restored-eurostat-na DIR
     --restored-eurostat-regional DIR where each directory is an independent
     restored raw snapshot (e.g. produced by tools/restore.py).

All archive members are verified path-by-path, size-by-size and SHA-by-SHA
against metadata/members.csv; outer ZIPs are verified against
metadata/distribution.csv. Builds happen in a new external work directory using
only the trusted repository builders invoked with `python -I -B`. Network access
is not used. Extracted/restored data is never imported or executed.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import repro_lib as rl  # noqa: E402

BUILDERS = {
    "national": rl.REPO / "pipeline" / "national" / "build_clean.py",
    "regional": rl.REPO / "pipeline" / "eurostat_regional" / "build_clean.py",
}
REBUILT_RELATIVE = {
    "wdi.parquet": ("national", "clean/wdi.parquet"),
    "eurostat_na.parquet": ("national", "clean/eurostat_na.parquet"),
    "eurostat_regional_gdp.parquet": ("regional", "clean/eurostat_gdp_long.parquet"),
    "eurostat_regional_gva.parquet": ("regional", "clean/eurostat_gva_long.parquet"),
}


def _verify_inputs(args: argparse.Namespace, work: Path):
    dist, members = rl.load_metadata(Path(args.distribution), Path(args.members))
    role_assets = rl.select_required_archives(dist, members)
    sources: dict[str, dict[str, Any]] = {}
    provenance: list[dict[str, Any]] = []

    if args.assets_dir:
        assets_dir = Path(args.assets_dir).expanduser().resolve()
        if not assets_dir.is_dir():
            raise rl.ReproError(f"assets directory not found: {assets_dir}")
        raw_assets = {a for a, i in dist.items() if i["kind"] == "raw"}
        for p in sorted(assets_dir.glob("*.zip")):
            if p.name not in raw_assets:
                raise rl.ReproError(f"unregistered archive in assets directory: {p.name}")
        for role in ("wdi", "eurostat_na", "eurostat_regional"):
            asset = role_assets[role]
            archive = assets_dir / asset
            if not archive.is_file():
                raise rl.ReproError(f"required archive missing from assets dir: {asset}")
            dest = work / "extracted" / Path(asset).stem
            prov = rl.verify_archive_and_extract(archive, dest, asset, dist, members)
            prov["role"] = role
            provenance.append(prov)
            sources[role] = {
                "mode": "archive",
                "asset": asset,
                "root": dest,
                "provenance": prov,
            }
    else:
        roots = {
            "wdi": Path(args.restored_wdi).expanduser().resolve(),
            "eurostat_na": Path(args.restored_eurostat_na).expanduser().resolve(),
            "eurostat_regional": Path(args.restored_eurostat_regional).expanduser().resolve(),
        }
        for role in ("wdi", "eurostat_na", "eurostat_regional"):
            asset = role_assets[role]
            prov = rl.verify_restored_dir(roots[role], asset, dist, members)
            prov["role"] = role
            provenance.append(prov)
            sources[role] = {
                "mode": "restored_dir",
                "asset": asset,
                "root": roots[role],
                "provenance": prov,
            }
    return dist, members, role_assets, sources, provenance


def _stage_national(work: Path, sources: dict[str, dict[str, Any]],
                    members: dict[str, list[dict[str, str]]]) -> dict[str, Any]:
    base = work / "national"
    dl = base / "downloads"
    dl.mkdir(parents=True, exist_ok=False)
    staged: list[dict[str, Any]] = []
    for role in ("wdi", "eurostat_na"):
        src_root = Path(sources[role]["root"])
        asset = sources[role]["asset"]
        for row in members[asset]:
            rel = row["member_path"]
            prefix = "01_national/downloads/"
            if not rel.startswith(prefix):
                raise rl.ReproError(f"unexpected national member path for {asset}: {rel}")
            suffix = rel[len(prefix):]
            target = rl._inside(dl, suffix)
            info = rl.copy_verified_member(src_root, rel, target, row["member_sha256"])
            info.update({"role": role, "asset": asset})
            staged.append(info)
    m49 = rl.generate_m49_html(dl / "REF_UNSD_M49" / "overview.html")
    return {"base": str(base), "staged_members": staged, "m49": m49}


def _stage_regional(work: Path, sources: dict[str, dict[str, Any]],
                    members: dict[str, list[dict[str, str]]]) -> dict[str, Any]:
    base = work / "regional"
    raw = base / "data" / "raw"
    raw.mkdir(parents=True, exist_ok=False)
    role = "eurostat_regional"
    src_root = Path(sources[role]["root"])
    asset = sources[role]["asset"]
    staged: list[dict[str, Any]] = []
    prefix = "04_eurostat/data/raw/"
    for row in members[asset]:
        rel = row["member_path"]
        if not rel.startswith(prefix):
            raise rl.ReproError(f"unexpected regional member path for {asset}: {rel}")
        suffix = rel[len(prefix):]
        target = rl._inside(raw, suffix)
        info = rl.copy_verified_member(src_root, rel, target, row["member_sha256"])
        info.update({"role": role, "asset": asset})
        staged.append(info)
    manifest = rl.generate_regional_manifest(
        base / "metadata" / "source_manifest.json", asset, members[asset]
    )
    return {"base": str(base), "staged_members": staged, "source_manifest": manifest}


def _run_builder(name: str, base: Path, work: Path) -> dict[str, Any]:
    builder = BUILDERS[name]
    if not builder.is_file():
        raise rl.ReproError(f"trusted builder missing: {builder}")
    cmd = [sys.executable, "-I", "-B", str(builder), "--base", str(base)]
    proc = subprocess.run(
        cmd, cwd=str(work), capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )
    rec = {
        "name": name,
        "builder": str(builder),
        "builder_sha256": rl.sha256_file(builder),
        "cmd": cmd,
        "rc": proc.returncode,
        "stdout_tail": proc.stdout[-1500:],
        "stderr_tail": proc.stderr[-1500:],
    }
    if proc.returncode != 0:
        raise rl.ReproError(
            f"trusted builder {name} failed rc={proc.returncode}\n"
            f"stdout:\n{proc.stdout[-1500:]}\nstderr:\n{proc.stderr[-1500:]}"
        )
    return rec


def _collect_outputs(work: Path, bases: dict[str, Path],
                     dist: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rebuilt_dir = work / "rebuilt"
    rebuilt_dir.mkdir(parents=True, exist_ok=False)
    outputs = []
    for asset in rl.TARGET_ASSETS:
        sid = next(s for s, a in rl.TARGET_SOURCE_IDS.items() if a == asset)
        dist_row = next(r for r in dist[asset]["rows"] if r["source_id"].strip() == sid)
        expected_sha = dist[asset]["sha256"]
        expected_bytes = dist[asset]["bytes"]
        group, rel_tail = REBUILT_RELATIVE[asset]
        src = bases[group] / rel_tail
        if not src.is_file():
            raise rl.ReproError(f"builder output missing: {src}")
        actual_sha = rl.sha256_file(src)
        actual_bytes = src.stat().st_size
        if actual_sha != expected_sha:
            raise rl.ReproError(
                f"rebuilt output SHA differs from distribution.csv for {asset}: "
                f"expected {expected_sha} got {actual_sha}"
            )
        if actual_bytes != expected_bytes:
            raise rl.ReproError(
                f"rebuilt output size differs from distribution.csv for {asset}: "
                f"expected {expected_bytes} got {actual_bytes}"
            )
        dst = rebuilt_dir / asset
        shutil.copyfile(src, dst)
        dst_sha = rl.sha256_file(dst)
        if dst_sha != expected_sha:
            raise rl.ReproError(f"copied rebuilt output SHA mismatch for {asset}")
        outputs.append({
            "asset": asset,
            "source_id": sid,
            "builder_output": str(src),
            "copied_output": str(dst),
            "rows": None,
            "bytes": actual_bytes,
            "sha256": actual_sha,
            "matches_distribution": True,
            "distribution_relative_path": dist_row.get("relative_path", ""),
        })
    return outputs


def run(args: argparse.Namespace) -> dict[str, Any]:
    # Work/output must not be located inside any provided input directory. Check
    # this before creating the directory so an in-input path is never created.
    input_dirs: list[Path] = []
    if args.assets_dir:
        input_dirs.append(Path(args.assets_dir))
    if args.reference_assets_dir:
        input_dirs.append(Path(args.reference_assets_dir))
    for attr in ("restored_wdi", "restored_eurostat_na", "restored_eurostat_regional"):
        if getattr(args, attr, None):
            input_dirs.append(Path(getattr(args, attr)))
    work_candidate = Path(args.work).expanduser().resolve()
    rl.validate_work_not_inside_inputs(work_candidate, input_dirs)
    work = rl.ensure_new_external_work_dir(work_candidate)
    report: dict[str, Any] = {
        "entry_point": str(Path(__file__).resolve()),
        "status": "FAIL",
        "network_used": False,
        "work_dir": str(work),
        "inputs_mode": "archives" if args.assets_dir else "restored_dirs",
        "tool_versions": {},
        "metadata": {},
        "inputs": {},
        "staged": {},
        "builders": [],
        "outputs": [],
        "special_iso_mapping_checks": None,
        "reference_check": {"status": "skipped", "files": []},
        "errors": [],
    }
    try:
        import pandas as pd
        import pyarrow as pa
        report["tool_versions"] = {
            "python": sys.version.split()[0],
            "pandas": getattr(pd, "__version__", ""),
            "pyarrow": getattr(pa, "__version__", ""),
        }
    except Exception:
        pass
    try:
        dist, members, role_assets, sources, provenance = _verify_inputs(args, work)
        dist_path = Path(args.distribution).expanduser().resolve()
        members_path = Path(args.members).expanduser().resolve()
        report["metadata"] = {
            "distribution_path": str(dist_path),
            "distribution_sha256": rl.sha256_file(dist_path),
            "members_path": str(members_path),
            "members_sha256": rl.sha256_file(members_path),
            "registered_assets": len(dist),
            "registered_raw_archives": sum(1 for i in dist.values() if i["kind"] == "raw"),
            "registered_clean_assets": sum(1 for i in dist.values() if i["kind"] == "clean"),
            "registered_member_rows": sum(len(v) for v in members.values()),
        }
        report["inputs"] = {
            "assets_dir": str(Path(args.assets_dir).expanduser().resolve()) if args.assets_dir else None,
            "restored_dirs": None if args.assets_dir else {
                "wdi": str(Path(args.restored_wdi).expanduser().resolve()),
                "eurostat_na": str(Path(args.restored_eurostat_na).expanduser().resolve()),
                "eurostat_regional": str(Path(args.restored_eurostat_regional).expanduser().resolve()),
            },
            "role_assets": role_assets,
            "member_verification": [
                {
                    "role": p["role"],
                    "asset": p["asset"],
                    "members_verified": p["members_verified"],
                    "outer_sha256": p.get("outer_sha256"),
                    "members": p["members"],
                }
                for p in provenance
            ],
        }
        report["generated_from_pycountry"] = True
        nat = _stage_national(work, sources, members)
        reg = _stage_regional(work, sources, members)
        report["staged"] = {"national": nat, "regional": reg}
        report["tool_versions"]["pycountry"] = nat["m49"]["pycountry_version"]

        bases = {"national": Path(nat["base"]), "regional": Path(reg["base"])}
        builders = []
        for name in ("national", "regional"):
            builders.append(_run_builder(name, bases[name], work))
            report["builders"] = builders

        outputs = _collect_outputs(work, bases, dist)
        for o in outputs:
            try:
                import pyarrow.parquet as pq
                o["rows"] = int(pq.ParquetFile(o["copied_output"]).metadata.num_rows)
            except Exception:
                o["rows"] = None
        report["outputs"] = outputs

        # Focused checks: EL->GRC, XK->blank, WDI XKX/CHI working codes, TWN lookup.
        mapping = rl.special_iso_mapping_checks(
            Path(nat["base"]), Path(nat["m49"]["path"])
        )
        report["special_iso_mapping_checks"] = mapping
        if mapping["status"] != "PASS":
            failed = [c["check"] for c in mapping["checks"] if c["status"] != "PASS"]
            report["errors"].append(f"special ISO mapping checks failed: {failed}")

        # Reference selection: explicit dir must contain all four; otherwise use
        # assets-dir automatically when all four attachments are present.
        ref_dir: Path | None = None
        if args.reference_assets_dir:
            ref_dir = Path(args.reference_assets_dir).expanduser().resolve()
            if not ref_dir.is_dir():
                raise rl.ReproError(f"reference assets directory not found: {ref_dir}")
            missing = [a for a in rl.TARGET_ASSETS if not (ref_dir / a).is_file()]
            if missing:
                raise rl.ReproError(f"reference dir missing target attachments: {missing}")
        elif args.assets_dir:
            cand = Path(args.assets_dir).expanduser().resolve()
            if all((cand / a).is_file() for a in rl.TARGET_ASSETS):
                ref_dir = cand
            else:
                report["reference_check"]["reason"] = "no reference attachments in assets dir; pass --reference-assets-dir to compare"
        else:
            report["reference_check"]["reason"] = "restored-dir mode without --reference-assets-dir"

        if ref_dir is not None:
            cmp_files = []
            for o in outputs:
                asset = o["asset"]
                sid = o["source_id"]
                # expected distribution SHA for this target asset
                expected_sha = dist[asset]["sha256"]
                cmp = rl.compare_parquet_to_reference(
                    Path(o["copied_output"]), ref_dir / asset, asset, expected_sha
                )
                cmp_files.append(cmp)
            all_pass = all(c["status"] == "PASS" for c in cmp_files)
            report["reference_check"] = {
                "status": "PASS" if all_pass else "FAIL",
                "reference_dir": str(ref_dir),
                "files": cmp_files,
            }
            if not all_pass:
                report["errors"].append("one or more rebuilt tables differ from attached reference Parquet")
        report["status"] = "PASS" if not report["errors"] and (
            report["reference_check"]["status"] in ("PASS", "skipped")
        ) else "FAIL"
    except Exception as exc:
        report["errors"].append(f"{type(exc).__name__}: {exc}")
        report["status"] = "FAIL"
    finally:
        try:
            (work / "reproduction_report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
                encoding="utf-8",
            )
        except Exception:
            pass
    return report


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(
        description="Offline verified rebuild of four distribution Parquet tables from three raw snapshots"
    )
    ap.add_argument("--work", required=True,
                    help="New/empty external work directory (must be outside the repository)")
    ap.add_argument("--assets-dir",
                    help="Directory with registered raw ZIPs and optionally the 4 reference Parquet files")
    ap.add_argument("--restored-wdi", help="Verified restored raw_WDI archive directory")
    ap.add_argument("--restored-eurostat-na", help="Verified restored raw_EUROSTAT_NA archive directory")
    ap.add_argument("--restored-eurostat-regional", help="Verified restored raw_EUROSTAT_REGIONAL archive directory")
    ap.add_argument("--reference-assets-dir", help="Directory containing the 4 attached Parquet files to compare")
    ap.add_argument("--distribution", "--manifest", dest="distribution",
                    default=str(rl.DEFAULT_DISTRIBUTION),
                    help="Path to metadata/distribution.csv (default: repository metadata)")
    ap.add_argument("--members", default=str(rl.DEFAULT_MEMBERS),
                    help="Path to metadata/members.csv (default: repository metadata)")
    args = ap.parse_args(argv)

    restored_flags = [args.restored_wdi, args.restored_eurostat_na, args.restored_eurostat_regional]
    if bool(args.assets_dir) == any(restored_flags):
        print("INPUT ERROR: use exactly one mode: --assets-dir OR all three --restored-* directories",
              file=sys.stderr)
        return 2
    if not args.assets_dir and not all(restored_flags):
        print("INPUT ERROR: all three --restored-* directories are required in restored-dir mode",
              file=sys.stderr)
        return 2

    try:
        report = run(args)
    except Exception as exc:
        print(f"WORK/INPUT SAFETY ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if report["status"] != "PASS":
        print(f"REPRODUCTION FAILED: {report['errors']}", file=sys.stderr)
        if report.get("reference_check", {}).get("files"):
            print("Reference comparison details are in the work report.", file=sys.stderr)
        print(f"Report: {Path(report['work_dir']) / 'reproduction_report.json'}", file=sys.stderr)
        return 1
    summary = {
        "status": report["status"],
        "work_dir": report["work_dir"],
        "inputs_mode": report["inputs_mode"],
        "metadata": report.get("metadata"),
        "role_assets": report["inputs"].get("role_assets"),
        "tool_versions": report["tool_versions"],
        "special_iso_mapping_checks": {
            "status": (report.get("special_iso_mapping_checks") or {}).get("status"),
            "pycountry_version": (report.get("special_iso_mapping_checks") or {}).get("pycountry_version"),
            "checks": [
                {k: c.get(k) for k in ("check", "status", "rows", "observed", "expected", "note")}
                for c in (report.get("special_iso_mapping_checks") or {}).get("checks", [])
            ],
        },
        "outputs": [
            {k: o.get(k) for k in ("asset", "rows", "bytes", "sha256", "matches_distribution")}
            for o in report["outputs"]
        ],
        "reference_check": report["reference_check"]["status"],
        "reference_files": [
            {k: c.get(k) for k in (
                "asset", "status", "sha_match", "columns_match", "schema_match",
                "seven_keys_match", "all_columns_values_match", "all_values_match",
                "rebuilt_rows", "reference_rows", "rebuilt_sha256", "reference_sha256"
            )}
            for c in report["reference_check"].get("files", [])
        ],
        "report": str(Path(report["work_dir"]) / "reproduction_report.json"),
        "rebuilt_dir": str(Path(report["work_dir"]) / "rebuilt"),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
