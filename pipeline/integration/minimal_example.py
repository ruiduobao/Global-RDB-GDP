#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Data-free minimal complete example runnable without restricted inputs.

Creates synthetic clean data in an external work directory, then runs the real
CLI steps (build_release -> verify_release -> query_release -> build_coverage)
using subprocess commands and records the exact commands executed.

The script refuses to write inside the code repository, inside a panel root, or
over a non-empty work directory.
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

HERE = Path(__file__).resolve()
INTEG = HERE.parent
RULES = INTEG / "rules"
sys.path.insert(0, str(INTEG))
from paths import ensure_safe_output_dir  # noqa: E402


def row(**kw):
    r = {
        "source": "EXAMPLE", "geo_id": "SYN", "geo_name": "Synthetic economy",
        "iso3": "SYN", "level": 0, "parent_id": "", "year": 2020,
        "sector": "TOTAL", "measure": "GDP", "price": "current",
        "unit": "USD_million", "value": 100.0, "status": "reported",
    }
    r.update(kw)
    return r


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Run minimal complete integration example")
    ap.add_argument("--work", required=True, help="New/empty external work directory outside the repository")
    args = ap.parse_args(argv)

    work = Path(args.work).expanduser().resolve()
    try:
        ensure_safe_output_dir(work, None, existing_markers=("example_summary.json",))
    except ValueError as exc:
        print(f"WORK DIR SAFETY ERROR: {exc}", file=sys.stderr)
        return 2
    if work.exists() and any(work.iterdir()):
        print(f"WORK DIR SAFETY ERROR: refusing non-empty work directory {work}", file=sys.stderr)
        return 2
    work.mkdir(parents=True, exist_ok=True)

    panel = work / "panel"
    clean = panel / "01_national" / "clean"
    clean.mkdir(parents=True, exist_ok=True)
    rows = [
        row(measure="GDP", value=100.0),
        row(measure="GVA", sector="A", value=10.0),
        row(measure="GVA", sector="I", value=30.0),
        row(measure="GVA", sector="S", value=60.0),
        row(measure="GDP_PC", unit="USD_per_capita", value=500.0),
        row(year=2026, status="projection", value=150.0),
        row(year=2021, value=0.0, status="compiled"),
    ]
    pq.write_table(pa.Table.from_pandas(pd.DataFrame(rows), preserve_index=False),
                   clean / "example.parquet")
    catalog = work / "entity_catalog.csv"
    with catalog.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["entity_key", "iso3", "wb_code", "un_code", "name_en",
                    "in_wb217", "in_un_roster", "entity_origin", "note"])
        w.writerow(["SYN", "SYN", "", "", "Synthetic economy", 0, 0, "example", "synthetic test entity"])
        w.writerow(["EMPTY", "EMPTY", "", "", "Empty example entity", 0, 0, "example", "no data"])
    release = work / "release"
    coverage = work / "coverage"
    ver_report = work / "verification_report.json"

    steps = [
        ("build_release", [
            INTEG / "build_release.py", "--root", panel, "--out", release,
            "--catalog", catalog, "--priority", RULES / "source_priority.csv",
            "--license-policy", RULES / "license_policy.csv",
            "--build-id", "minimal_example",
        ]),
        ("verify_release", [
            INTEG / "verify_release.py", "--root", panel, "--release", release,
            "--out", ver_report,
        ]),
        ("query_summary", [
            INTEG / "query_release.py", "--release-dir", release, "summary",
        ]),
        ("query_long", [
            INTEG / "query_release.py", "--release-dir", release,
            "long", "--iso3", "SYN", "--year", "2020", "--limit", "20", "--format", "json",
        ]),
        ("query_gaps", [
            INTEG / "query_release.py", "--release-dir", release,
            "gaps", "--iso3", "EMPTY", "--year", "2020", "--level", "0", "--format", "json",
        ]),
        ("build_coverage", [
            INTEG / "build_coverage.py", "--root", panel, "--release-dir", release,
            "--catalog", catalog, "--out-dir", coverage,
        ]),
    ]
    executed = []
    for name, cmd in steps:
        shown = " ".join(str(x) for x in cmd)
        print(f"\n$ {shown}", flush=True)
        p = subprocess.run([sys.executable, "-I", "-B"] + [str(x) for x in cmd],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        executed.append({
            "step": name, "cmd": [str(x) for x in cmd],
            "rc": p.returncode, "stdout_tail": p.stdout[-1500:], "stderr_tail": p.stderr[-1500:],
        })
        if p.returncode != 0:
            print(p.stdout, p.stderr, file=sys.stderr)
            (work / "example_commands.json").write_text(
                json.dumps(executed, ensure_ascii=False, indent=2), encoding="utf-8")
            return p.returncode
    summary = {
        "status": "PASS",
        "note": "Synthetic example without restricted inputs; work directory is outside the repository.",
        "work": str(work),
        "clean_input": str(clean / "example.parquet"),
        "catalog": str(catalog),
        "commands": executed,
    }
    if ver_report.exists():
        summary["verification_report"] = json.loads(ver_report.read_text(encoding="utf-8"))
    if (coverage / "00_总览统计.csv").exists():
        with (coverage / "00_总览统计.csv").open(encoding="utf-8-sig") as f:
            summary["coverage_overview"] = {r["指标"]: r["数值"] for r in csv.DictReader(f)}
    (work / "example_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (work / "example_commands.json").write_text(
        json.dumps(executed, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nExample completed successfully. Outputs: {work}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
