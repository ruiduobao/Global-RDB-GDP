#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Quarantine same-year alias overlaps in the PURR fixed-2000-boundary candidate.

The function never overwrites its input. It produces a new v2 Parquet/CSV, a
separate CSV of quarantined rows and a JSON metadata summary.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


def sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def repair_purr_fixed(candidate: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    required = {"bps_code", "geo_id", "year", "sector", "price", "unit", "value"}
    if not required.issubset(candidate.columns):
        raise ValueError(f"missing required columns: {sorted(required - set(candidate.columns))}")
    if candidate[list(required)].isna().any().any():
        raise ValueError("missing required values in input candidate")
    if candidate.duplicated(["geo_id", "year", "sector", "price", "unit"]).any():
        raise ValueError("duplicate geo_id detail key in input candidate")
    conflict_mask = pd.Series(False, index=candidate.index)
    for bps, grp in candidate.groupby("bps_code", sort=False):
        geos = grp["geo_id"].dropna().unique()
        if len(geos) > 1:
            years = [set(grp.loc[grp["geo_id"] == g, "year"]) for g in geos]
            overlap = set.intersection(*years)
            if overlap:
                conflict_mask.loc[grp.index] = grp["year"].isin(overlap).to_numpy()
    conflict = candidate.loc[conflict_mask].copy()
    keep = candidate.loc[~conflict_mask].copy()
    if keep.duplicated(["bps_code", "year", "sector", "price", "unit"]).any():
        raise ValueError("detail-key duplicates remain after quarantine")
    alias_counts = candidate.groupby("bps_code")["geo_id"].nunique()
    keep["qa_multi_identity_code"] = keep["bps_code"].map(alias_counts).gt(1)
    keep["qa_version"] = "round04_fixed_2000bounds_v2_no_same_year_alias_overlap"
    keep["qa_note"] = np.where(
        keep["qa_multi_identity_code"],
        "bps_code is shared by more than one historical name-id; each same-year bps_code is unique in this version; do not treat bps_code as a time-invariant panel identifier",
        "",
    )
    conflict["qa_quarantine_flag"] = "shared_bps_code_overlap_same_year_requires_official_boundary_concordance"
    conflict["qa_version"] = "round04_fixed_2000bounds_v2_no_same_year_alias_overlap"
    meta = {
        "input_rows": len(candidate), "input_geo_ids": int(candidate.geo_id.nunique()),
        "input_bps_codes": int(candidate.bps_code.nunique()),
        "multi_identity_bps_codes": int((alias_counts > 1).sum()),
        "quarantined_rows": len(conflict),
        "quarantined_district_years": int(conflict.groupby(["bps_code", "year"]).ngroups) if len(conflict) else 0,
        "overlap_bps_codes": sorted(conflict.bps_code.unique().tolist()) if len(conflict) else [],
        "retained_rows": len(keep), "retained_geo_ids": int(keep.geo_id.nunique()),
        "retained_bps_codes": int(keep.bps_code.nunique()),
        "duplicate_bps_year_sector_price_unit_after": int(keep.duplicated(["bps_code", "year", "sector", "price", "unit"]).sum()),
        "duplicate_geo_year_sector_price_unit_after": int(keep.duplicated(["geo_id", "year", "sector", "price", "unit"]).sum()),
        "limitation": "quarantine preserves same-year key uniqueness; it does not assert that different geo_ids sharing a bps_code across years are the same administrative territory",
    }
    return keep, conflict, meta


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--candidate", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    a = ap.parse_args(argv)
    df = pd.read_parquet(a.candidate)
    keep, conflict, meta = repair_purr_fixed(df)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    keep.to_parquet(a.out_dir / "idn_purr_pdrb_total_2000bounds_candidate_v2.parquet", index=False, compression="zstd")
    keep.to_csv(a.out_dir / "idn_purr_pdrb_total_2000bounds_candidate_v2.csv", index=False)
    conflict.to_csv(a.out_dir / "idn_purr_pdrb_total_2000bounds_quarantined_overlap_rows.csv", index=False)
    meta["input_sha256"] = sha256_file(a.candidate)
    (a.out_dir / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
