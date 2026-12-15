#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only row-count verification for municipal candidate and Brazil view outputs.

The defaults record the frozen state reviewed for this portable code:
  candidate=974,544 rows, Brazil A/I/S view=333,843 rows, Colombia isolation=1,178 rows.
If those outputs change later, re-run this check with fresh --expect-* values
and re-audit the transformation rules before treating the new state as accepted.
No files are written and no values are printed.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq

CURRENT_CANDIDATE_ROWS = 974544
CURRENT_VIEW_ROWS = 333843
CURRENT_ISOLATION_ROWS = 1178
REQUIRED_13 = [
    "source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
    "sector", "measure", "price", "unit", "value", "status",
]


def _resolve(root: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else Path(root) / p


def _inspect(path: Path, required_first13: bool = False, display_path: str | None = None) -> dict:
    label = display_path if display_path is not None else path.name
    if not path.is_file():
        return {"path": label, "exists": False}
    pf = pq.ParquetFile(path)
    names = pf.schema_arrow.names
    info = {
        "path": label,
        "exists": True,
        "rows": int(pf.metadata.num_rows),
        "columns": names,
        "required13_first": names[:13] == REQUIRED_13 if required_first13 else None,
    }
    if "source" in names:
        table = pf.read(columns=["source"])
        info["by_source"] = dict(sorted(Counter(table["source"].to_pylist()).items()))
    if "sector" in names and "measure" in names:
        table = pf.read(columns=["sector", "measure"])
        pairs = Counter(zip(table["sector"].to_pylist(), table["measure"].to_pylist()))
        info["by_sector_measure"] = {f"{k[0]}|{k[1]}": int(v) for k, v in sorted(pairs.items(), key=lambda kv: str(kv[0]))}
    return info


def check_counts(
    root: Path,
    candidate: str = "candidate/local_latam_level2_candidate.parquet",
    isolation: str = "candidate/colombia_isolation_review.parquet",
    view: str = "views/brazil_current_gva_ais.parquet",
    expect_candidate_rows: int = CURRENT_CANDIDATE_ROWS,
    expect_isolation_rows: int = CURRENT_ISOLATION_ROWS,
    expect_view_rows: int = CURRENT_VIEW_ROWS,
) -> dict:
    root = Path(root)
    cand = _inspect(_resolve(root, candidate), required_first13=True, display_path=candidate)
    iso = _inspect(_resolve(root, isolation), display_path=isolation)
    view = _inspect(_resolve(root, view), required_first13=True, display_path=view)

    checks = {
        "candidate_exists": bool(cand.get("exists")),
        "candidate_rows": cand.get("rows") == expect_candidate_rows,
        "candidate_required13_first": cand.get("required13_first") is True,
        "isolation_exists": bool(iso.get("exists")),
        "isolation_rows": iso.get("rows") == expect_isolation_rows,
        "view_exists": bool(view.get("exists")),
        "view_rows": view.get("rows") == expect_view_rows,
        "view_required13_first": view.get("required13_first") is True,
    }
    expected = {
        "candidate_rows": expect_candidate_rows,
        "isolation_rows": expect_isolation_rows,
        "view_rows": expect_view_rows,
    }
    actual = {
        "candidate_rows": cand.get("rows"),
        "isolation_rows": iso.get("rows"),
        "view_rows": view.get("rows"),
    }
    return {
        "all_ok": all(checks.values()),
        "checks": checks,
        "expected": expected,
        "actual": actual,
        "candidate": cand,
        "isolation": iso,
        "view": view,
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Read-only row-count check for municipal candidate and Brazil view")
    ap.add_argument("--root", default=".", help="base directory for relative paths")
    ap.add_argument("--candidate", default="candidate/local_latam_level2_candidate.parquet")
    ap.add_argument("--isolation", default="candidate/colombia_isolation_review.parquet")
    ap.add_argument("--view", default="views/brazil_current_gva_ais.parquet")
    ap.add_argument("--expect-candidate-rows", type=int, default=CURRENT_CANDIDATE_ROWS)
    ap.add_argument("--expect-isolation-rows", type=int, default=CURRENT_ISOLATION_ROWS)
    ap.add_argument("--expect-view-rows", type=int, default=CURRENT_VIEW_ROWS)
    return ap


def main(argv=None) -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    args = build_parser().parse_args(argv)
    result = check_counts(
        Path(args.root),
        candidate=args.candidate,
        isolation=args.isolation,
        view=args.view,
        expect_candidate_rows=args.expect_candidate_rows,
        expect_isolation_rows=args.expect_isolation_rows,
        expect_view_rows=args.expect_view_rows,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["all_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
