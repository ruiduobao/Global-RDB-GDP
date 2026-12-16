#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Portable parser for Kenya KNBS Gross County Product XLSX workbooks.

Reads three source workbooks as untrusted data only:
  1. current-price county GCP 2013-2017 totals;
  2. current-price 2017 activity detail;
  3. constant-2017-price 2017 activity detail.
No third-party code is imported or executed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

import openpyxl
import pandas as pd

MAX_ROUNDING_RESIDUAL_KSH_MILLION = 3.0

TOTAL_COLS = [
    "source", "entity_key", "geo_id", "geo_name", "iso3", "level", "parent_id",
    "year", "sector", "measure", "price", "unit", "value", "status",
    "source_geo_id", "source_table", "measure_note",
]
ACT_COLS = [
    "source", "geo_id", "geo_name", "iso3", "level", "year", "price", "unit",
    "sector", "sector_native", "sector_label_raw", "measure", "value", "status",
    "source_geo_id", "source_county_name", "source_table",
]
MEASURE_NOTE = (
    "Gross County Product (sum of county GVA); excludes taxes less subsidies on products; "
    "not GDP at market prices"
)


def sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _rows(path: Path):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    return list(wb.worksheets[0].iter_rows(values_only=True))


def _norm_activity(s: str) -> str:
    return re.sub(r"-\s+", "", " ".join(str(s).split()))


def parse_kenya_workbooks(current_total: Path, current_detail: Path, constant_detail: Path):
    total_rows = _rows(current_total)
    hdr = total_rows[3]
    if hdr[0] != "Code" or hdr[-1] != 2017:
        raise ValueError("unexpected current-price Table 4 header")
    county: dict[int, str] = {}
    out: list[dict] = []
    for r in total_rows[4:]:
        if isinstance(r[0], int) and 1 <= r[0] <= 47:
            county[r[0]] = str(r[1]).strip()
            vals = r[2:7]
            if not all(isinstance(v, (int, float)) for v in vals):
                raise ValueError(f"non-numeric GCP value in county {r[0]}")
            for y, v in zip(range(2013, 2018), vals):
                out.append({
                    "source": "KEN_KNBS_GCP", "entity_key": "KEN",
                    "geo_id": f"KEN_COUNTY_{r[0]:03d}", "geo_name": county[r[0]].title(),
                    "iso3": "KEN", "level": 1, "parent_id": "", "year": y,
                    "sector": "TOTAL", "measure": "GCP", "price": "current",
                    "unit": "KSh_million_current", "value": float(v),
                    "status": "official_estimate", "source_geo_id": str(r[0]),
                    "source_table": "Table 4", "measure_note": MEASURE_NOTE,
                })
    if len(county) != 47 or len(out) != 235:
        raise ValueError(f"expected 47 counties and 235 current totals, got {len(county)}, {len(out)}")
    activity_rows: list[dict] = []
    residuals: list[float] = []
    name_variants: list[dict] = []
    files = [(current_detail, "current", "Table 1"), (constant_detail, "constant_2017", "Table 2")]
    for path, price, table in files:
        rows = _rows(path)
        hdr = rows[1]
        names_raw = [str(x).strip() for x in hdr[2:] if x is not None]
        if not names_raw or names_raw[-1] != "Total":
            raise ValueError(f"unexpected activity header in {path.name}")
        activities_raw = names_raw[:-1]
        activities = [_norm_activity(x) for x in activities_raw]
        if len(set(activities)) != 18:
            raise ValueError("expected 18 distinct activity categories")
        total_idx = 2 + names_raw.index("Total")
        seen: set[int] = set()
        for r in rows[2:]:
            if not (isinstance(r[0], int) and 1 <= r[0] <= 47):
                continue
            code = int(r[0])
            if code in seen:
                raise ValueError(f"duplicate county row {code}")
            seen.add(code)
            raw_name = str(r[1]).strip()
            if raw_name.replace(" ", "").upper() != county[code].replace(" ", "").upper():
                raise ValueError(f"county name mismatch for code {code}: {raw_name} vs {county[code]}")
            if raw_name.upper() != county[code].upper():
                name_variants.append({"file": path.name, "county_code": code,
                                      "canonical_name": county[code], "source_county_name": raw_name})
            total_val = r[total_idx]
            parts = [r[2 + i] for i in range(len(activities_raw))]
            if not isinstance(total_val, (int, float)) or not all(isinstance(v, (int, float)) for v in parts):
                raise ValueError(f"non-numeric activity value for county {code}")
            residual = float(total_val) - float(sum(parts))
            if abs(residual) > MAX_ROUNDING_RESIDUAL_KSH_MILLION:
                raise ValueError(f"activity sum residual exceeds {MAX_ROUNDING_RESIDUAL_KSH_MILLION} KSh million for county {code}: {residual}")
            residuals.append(abs(residual))
            if price == "constant_2017":
                out.append({
                    "source": "KEN_KNBS_GCP", "entity_key": "KEN",
                    "geo_id": f"KEN_COUNTY_{code:03d}", "geo_name": county[code].title(),
                    "iso3": "KEN", "level": 1, "parent_id": "", "year": 2017,
                    "sector": "TOTAL", "measure": "GCP", "price": price,
                    "unit": "KSh_million_constant_2017", "value": float(total_val),
                    "status": "official_estimate", "source_geo_id": str(code),
                    "source_table": table, "measure_note": MEASURE_NOTE,
                })
            for raw_act, act, val in zip(activities_raw, activities, parts):
                activity_rows.append({
                    "source": "KEN_KNBS_GCP", "geo_id": f"KEN_COUNTY_{code:03d}",
                    "geo_name": county[code].title(), "iso3": "KEN", "level": 1, "year": 2017,
                    "price": price,
                    "unit": "KSh_million_current" if price == "current" else "KSh_million_constant_2017",
                    "sector": "DETAIL", "sector_native": act, "sector_label_raw": raw_act,
                    "measure": "GCP_ACTIVITY", "value": float(val), "status": "official_estimate",
                    "source_geo_id": str(code), "source_county_name": raw_name,
                    "source_table": table,
                })
        if len(seen) != 47:
            raise ValueError(f"expected 47 counties in {path.name}, got {len(seen)}")
    total_df = pd.DataFrame(out, columns=TOTAL_COLS)
    act_df = pd.DataFrame(activity_rows, columns=ACT_COLS)
    if len(total_df) != 282 or len(act_df) != 1692:
        raise ValueError("unexpected total/activity row counts")
    if total_df.duplicated(["geo_id", "year", "price", "sector", "measure"]).any():
        raise ValueError("duplicate total key")
    if act_df.duplicated(["geo_id", "year", "price", "sector_native"]).any():
        raise ValueError("duplicate activity key")
    meta = {
        "source": "KEN_KNBS_GCP", "county_entries": 47, "total_rows": len(total_df),
        "activity_rows": len(act_df), "activity_count": 18,
        "years_total": "2013-2017 current; 2017 constant",
        "unit": "KSh million",
        "measure_note": MEASURE_NOTE,
        "component_sum_residual_max_abs_ksh_million": max(residuals),
        "component_sum_residual_tolerance_ksh_million": MAX_ROUNDING_RESIDUAL_KSH_MILLION,
        "county_name_spelling_variants": name_variants,
        "county_id_note": "cross-table identity uses integer county code 1-47; canonical name uses Table 4; source spellings retained",
        "inputs": {p.name: sha256_file(p) for p in (current_total, current_detail, constant_detail)},
    }
    return total_df, act_df, meta


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--current-total", type=Path, required=True)
    ap.add_argument("--current-detail", type=Path, required=True)
    ap.add_argument("--constant-detail", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    a = ap.parse_args(argv)
    total, activities, meta = parse_kenya_workbooks(a.current_total, a.current_detail, a.constant_detail)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    total.to_parquet(a.out_dir / "kenya_knbs_county_gcp_total.parquet", index=False, compression="zstd")
    total.to_csv(a.out_dir / "kenya_knbs_county_gcp_total.csv", index=False)
    activities.to_parquet(a.out_dir / "kenya_knbs_county_gcp_activities_2017.parquet", index=False, compression="zstd")
    activities.to_csv(a.out_dir / "kenya_knbs_county_gcp_activities_2017.csv", index=False)
    (a.out_dir / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
