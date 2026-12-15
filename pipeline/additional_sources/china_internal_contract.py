# -*- coding: utf-8 -*-
"""FIELD CONTRACT + PROCESSING ALGORITHM ONLY for an internal China data source.

This module intentionally contains NO file paths, NO internal project names,
NO source-file locations, NO internal metadata and NO sample values. It encodes
only the generic field contract and the portable processing algorithm so that a
user who separately holds a conforming internal table can reproduce the
standardization logic. The original internal data remain internal; nothing here
grants redistribution rights.

INPUT CONTRACT (user-supplied DataFrames, policy per user authorization):
  positions dataframe (one row per administrative unit x year):
    year                  int
    unit_code             str/int  stable unit identifier
    unit_name             str
    parent_code           str/int  direct parent unit identifier ("" for national row)
    level_code            int      0=national, 1=province-level, 2=prefecture-level, 3=county-level
    region_group          str      grouping label (e.g. mainland / special regions)
    gdp_nominal           float    annual GDP, current prices, local currency
    gva_primary           float    primary industry GVA, current prices (optional)
    gva_secondary         float    secondary industry GVA, current prices (optional)
    gva_tertiary          float    tertiary industry GVA, current prices (optional)
    deflator_2020         float    price deflator, 2020=100 (optional; required for constant-price rows)
    quality_flag          str      source-stated quality label (raw/interpolated/backcast/predicted/estimated...)
    source_tag            str      source lineage tag (free text)
  optional base/mask dataframe: year, unit_code, valid_total (0/1), valid_sector (0/1),
    sector_mask (string of 3 bits for primary/secondary/tertiary availability).

STANDARD OUTPUT: standard long columns
  source, geo_id, geo_name, iso3, level, parent_id, year, sector, measure, price,
  unit, value, status + extras (status_detail, region, unit_type, code_type,
  native_level, native_geo_id, native_parent_id, province_id, province_name,
  sector_basis, sector_triplet_complete, native_qflag, native_gdp_source,
  native_valid_total, native_valid_sector, native_sector_mask, province_scale_factor,
  value_origin, source_panel, report_candidate).
STATUS / REPORT-CANDIDATE POLICY (English, internal China source contract):
  - Five provenance statuses are preserved without upgrading:
      reported, interpolated, parent_backcast, predicted_growth, estimated.
  - Only an EXPLICITLY reported observation can be a report candidate:
      report_candidate = True  iff  status == "reported"
                                    AND value > 0
                                    AND native_valid_total != 0 (if supplied)
                                    AND native_valid_sector != 0 (if supplied).
  - interpolated / parent_backcast / predicted_growth / estimated rows keep their
    provenance status and get report_candidate = False (never promoted to reported).
  - unknown and no_data are NOT observations: they never map to a reportable
    status, emit no long rows (placeholder zeros included), and are always
    report_candidate = False.
  - Downstream use must filter on report_candidate == True for reported-value work;
    provenance-specific work may use the other rows but must not relabel them.

ALGORITHM (ported in sanitized form):
1. Keys normalized to strings; years int; numeric fields coerced, missing kept NaN.
2. Hierarchy: level=level_code; parent_id=parent_code (national row -> ""); region
   label passthrough; unit_type derived: national -> "country"; level 1 with a
   municipality code list (config) -> "municipality"; else "province"/"subnational".
3. Quality classification: raw/reported -> "reported"; interpolated -> "interpolated";
   backcast/parent-backcast -> "parent_backcast"; predicted/growth-predicted ->
   "predicted_growth"; estimated -> "estimated"; no_data/missing placeholders ->
   "no_data"; unrecognized or empty labels -> "unknown". Unknown/no_data are NEVER
   mapped to a reportable status (no "reported_other"), and rows carrying them are
   NOT emitted (a source no_data placeholder value, including 0, never becomes data).
4. Three-sector accounting check: when all three sector values are present and
   total>0: completeness flag and deviation = (pri+sec+ter)/total - 1; rows with
   |deviation| above tolerance are flagged (not adjusted).
5. Constant-price derivation: value_constant = nominal / deflator_2020 * 100 for
   deflator>0; rows without a positive deflator are skipped (never imputed).
6. Long-table construction: GDP total current, GDP total constant_2020, and GVA
   component rows for primary/secondary/tertiary (current + constant); status
   inherited from quality classification; per-row masks attached when supplied.
7. Contract validation: unique (geo_id, year, sector, measure, price, unit),
   finite values, valid levels, no self-parent, required fields non-empty.

Run: python -I china_internal_contract.py --demo   (synthetic self-test only)
Deps: numpy, pandas.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

SOURCE_DEFAULT = "CN_INTERNAL"
ISO3_DEFAULT = "CHN"
UNIT_DEFAULT = "CNY_10000"

REQUIRED_STD = ["source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
                "sector", "measure", "price", "unit", "value", "status"]
EXTRA_STD = ["status_detail", "region", "unit_type", "code_type", "native_level",
             "native_geo_id", "native_parent_id", "province_id", "province_name",
             "sector_basis", "sector_triplet_complete", "native_qflag", "native_gdp_source",
             "native_valid_total", "native_valid_sector", "native_sector_mask",
             "province_scale_factor", "value_origin", "source_panel", "report_candidate"]
ALL_STD = REQUIRED_STD + EXTRA_STD


DATA_STATUSES = ("reported", "interpolated", "parent_backcast", "predicted_growth",
                 "estimated")
NON_DATA_STATUSES = ("unknown", "no_data")
NO_DATA_TOKENS = {"no_data", "nodata", "no data", "missing", "not_available",
                  "not available", "na", "n/a", "none", "null", "nan", "-"}


def classify_quality(flag) -> str:
    """Map source labels to statuses; empty/unrecognized -> 'unknown', placeholders -> 'no_data'.
    Never returns a reportable fallback such as 'reported_other'."""
    f = str(flag if flag is not None else "").strip().lower()
    if f == "":
        return "unknown"
    if f in ("raw", "reported", "official", "reported_raw"):
        return "reported"
    if "interp" in f:
        return "interpolated"
    if "backcast" in f or "parent_back" in f:
        return "parent_backcast"
    if "predict" in f or "growth" in f:
        return "predicted_growth"
    if "estimat" in f:
        return "estimated"
    if f in NO_DATA_TOKENS:
        return "no_data"
    return "unknown"


def derive_constant_price(nominal, deflator_2020):
    """nominal / deflator_2020 * 100; NaN when deflator is missing or <= 0."""
    num = pd.to_numeric(pd.Series(nominal), errors="coerce")
    defl = pd.to_numeric(pd.Series(deflator_2020), errors="coerce")
    out = num / defl.where(defl > 0) * 100.0
    return out.to_numpy(dtype="float64")


def sector_triplet_check(gdp_nominal, pri, sec, ter, tolerance: float = 0.01):
    """Return (complete bool array, deviation array). No values are adjusted."""
    g = pd.to_numeric(pd.Series(gdp_nominal), errors="coerce").to_numpy(dtype="float64")
    parts = [pd.to_numeric(pd.Series(x), errors="coerce").to_numpy(dtype="float64") for x in (pri, sec, ter)]
    mat = np.vstack(parts)
    complete = np.isfinite(mat).all(axis=0) & np.isfinite(g) & (g > 0)
    dev = np.full(g.shape, np.nan, dtype="float64")
    s = mat.sum(axis=0)
    ok = complete & np.isfinite(s)
    dev[ok] = s[ok] / g[ok] - 1.0
    return complete, dev


def standardize_positions(pos: pd.DataFrame, source: str = SOURCE_DEFAULT,
                          iso3: str = ISO3_DEFAULT, unit: str = UNIT_DEFAULT,
                          municipality_level1_codes=None, national_codes=None) -> pd.DataFrame:
    """Apply field contract + hierarchy + accounting checks; returns enriched dataframe."""
    df = pos.copy()
    municipality_level1_codes = set(map(str, municipality_level1_codes or []))
    national_codes = set(map(str, national_codes or []))
    df["year"] = pd.to_numeric(df["year"], errors="raise").astype(int)
    df["unit_code"] = df["unit_code"].astype(str)
    df["parent_code"] = df["parent_code"].fillna("").astype(str)
    df["unit_name"] = df["unit_name"].astype(str)
    df["level_code"] = pd.to_numeric(df["level_code"], errors="raise").astype(int)
    for c in ["gdp_nominal", "gva_primary", "gva_secondary", "gva_tertiary", "deflator_2020"]:
        if c not in df.columns:
            df[c] = np.nan
        df[c] = pd.to_numeric(df[c], errors="coerce")

    is_national = (df["level_code"] == 0) | df["unit_code"].isin(national_codes)
    df["geo_id"] = df["unit_code"]
    df["geo_name"] = df["unit_name"]
    df["iso3"] = iso3
    df["level"] = np.where(is_national, 0, df["level_code"]).astype("int64")
    df["parent_id"] = np.where(is_national, "", df["parent_code"])
    df["region"] = df["region_group"].fillna("").astype(str)
    df["unit_type"] = np.select(
        [is_national, df["unit_code"].isin(municipality_level1_codes)],
        ["country", "municipality"], "province")
    df["code_type"] = np.where(is_national, "aggregate_code", "unit_code")
    df["native_level"] = df["level"].map({0: "national_total", 1: "level1_unit", 2: "level2_unit", 3: "level3_unit"}).fillna("other")
    df["status_detail"] = df["quality_flag"].map(classify_quality)
    df["status"] = df["status_detail"]
    dev = sector_triplet_check(df["gdp_nominal"], df["gva_primary"], df["gva_secondary"], df["gva_tertiary"])[0:2]
    df["sector_triplet_complete"], df["sector_deviation"] = dev[0], dev[1]
    df["sector_flag_deviation"] = np.where(
        np.isfinite(df["sector_deviation"]), df["sector_deviation"].abs() > 0.01, False)
    df["gdp_constant_2020"] = derive_constant_price(df["gdp_nominal"], df["deflator_2020"])
    df["source"] = source
    df["source_panel"] = "internal_positions"
    return df


def attach_masks(df: pd.DataFrame, masks: pd.DataFrame | None) -> pd.DataFrame:
    if masks is None or not len(masks):
        df["native_valid_total"] = pd.NA
        df["native_valid_sector"] = pd.NA
        df["native_sector_mask"] = ""
        return df
    m = masks.copy()
    m["year"] = pd.to_numeric(m["year"], errors="raise").astype(int)
    m["unit_code"] = m["unit_code"].astype(str)
    keep = [c for c in ["year", "unit_code", "valid_total", "valid_sector", "sector_mask"] if c in m.columns]
    df = df.merge(m[keep].rename(columns={"valid_total": "native_valid_total",
                                          "valid_sector": "native_valid_sector",
                                          "sector_mask": "native_sector_mask"}),
                  on=["year", "unit_code"], how="left")
    for c in ["native_valid_total", "native_valid_sector"]:
        if c in df.columns:
            df[c] = df[c].astype("object").fillna(pd.NA)
    if "native_sector_mask" in df.columns:
        df["native_sector_mask"] = df["native_sector_mask"].fillna("").astype(str)
    return df


def _mask_zero(v) -> bool:
    """True when a validity mask explicitly equals zero/False; NA/empty/1 are not zero."""
    if v is None:
        return False
    try:
        if pd.isna(v):
            return False
    except Exception:
        pass
    return str(v).strip().lower() in ("0", "0.0", "false", "no")


REPORT_CANDIDATE_STATUSES = ("reported",)


def is_report_candidate(status, value, valid_total=pd.NA, valid_sector=pd.NA) -> bool:
    """Candidate gate: ONLY explicit 'reported' status (never interpolated/backcast/
    predicted/estimated/unknown/no_data), positive value, validity masks not zero."""
    if str(status) not in REPORT_CANDIDATE_STATUSES:
        return False
    try:
        if pd.isna(value) or not np.isfinite(float(value)) or float(value) <= 0:
            return False
    except Exception:
        return False
    if _mask_zero(valid_total) or _mask_zero(valid_sector):
        return False
    return True


def build_long(enriched: pd.DataFrame, iso3: str = ISO3_DEFAULT,
               unit: str = UNIT_DEFAULT, rows_constant: bool = True) -> pd.DataFrame:
    """Build standard long rows: GDP (current + constant_2020) and GVA components.
    Rows with status unknown/no_data are never emitted (no fake zeros from placeholders)."""
    rows = []

    def add_row(r, sector, measure, price, value, sector_basis=""):
        if pd.isna(value) or not np.isfinite(float(value)):
            return
        status = str(r["status"])
        if status in NON_DATA_STATUSES:
            return
        vt = r.get("native_valid_total", pd.NA)
        vs = r.get("native_valid_sector", pd.NA)
        rows.append({
            "source": r["source"], "geo_id": r["geo_id"], "geo_name": r["geo_name"],
            "iso3": iso3, "level": int(r["level"]), "parent_id": r["parent_id"],
            "year": int(r["year"]), "sector": sector, "measure": measure, "price": price,
            "unit": unit, "value": float(value), "status": r["status"],
            "status_detail": r["status_detail"], "region": r["region"],
            "unit_type": r["unit_type"], "code_type": r["code_type"],
            "native_level": r["native_level"], "native_geo_id": r["geo_id"],
            "native_parent_id": r["parent_id"], "province_id": r["geo_id"] if r["level"] >= 1 else "",
            "province_name": r["geo_name"] if r["level"] >= 1 else "",
            "sector_basis": sector_basis, "sector_triplet_complete": bool(r["sector_triplet_complete"]),
            "native_qflag": str(r.get("quality_flag", "")),
            "native_gdp_source": str(r.get("source_tag", "")),
            "native_valid_total": r.get("native_valid_total", pd.NA),
            "native_valid_sector": r.get("native_valid_sector", pd.NA),
            "native_sector_mask": r.get("native_sector_mask", ""),
            "province_scale_factor": np.nan, "value_origin": "source_column",
            "source_panel": r.get("source_panel", "internal_positions"),
            "report_candidate": bool(is_report_candidate(status, value, vt, vs))})

    for _, r in enriched.iterrows():
        if str(r.get("status", "")) in NON_DATA_STATUSES:
            continue  # unknown/no_data: generate nothing (source placeholder zeros stay empty)
        add_row(r, "TOTAL", "GDP", "current", r["gdp_nominal"])
        if rows_constant:
            add_row(r, "TOTAL", "GDP", "constant_2020", r["gdp_constant_2020"])
        for sector, src_col in [("PRI", "gva_primary"), ("SEC", "gva_secondary"), ("TER", "gva_tertiary")]:
            add_row(r, sector, "GVA", "current", r[src_col],
                    sector_basis=("three_sector" if r["sector_triplet_complete"] else "partial"))
        for sector, src_col in [("PRI", "gva_primary"), ("SEC", "gva_secondary"), ("TER", "gva_tertiary")]:
            if rows_constant and pd.notna(r["gdp_constant_2020"]) and pd.notna(r["gdp_nominal"]) and r["gdp_nominal"] != 0:
                ratio = r["gdp_constant_2020"] / r["gdp_nominal"]
                add_row(r, sector, "GVA", "constant_2020", r[src_col] * ratio,
                        sector_basis=("three_sector" if r["sector_triplet_complete"] else "partial"))
    out = pd.DataFrame(rows)
    if len(out):
        for c in ALL_STD:
            if c not in out.columns:
                out[c] = ""
        out = out[ALL_STD]
    return out


def validate_contract(long_df: pd.DataFrame) -> list:
    errors = []
    if not len(long_df):
        return ["empty output"]
    for c in REQUIRED_STD:
        if c not in long_df.columns:
            errors.append("missing column %s" % c)
    if errors:
        return errors
    for c in REQUIRED_STD:
        if long_df[c].isna().any():
            errors.append("null in required column %s" % c)
    if not long_df["value"].map(lambda x: isinstance(x, (int, float)) and np.isfinite(float(x))).all():
        errors.append("non-finite values")
    key = ["source", "geo_id", "year", "sector", "measure", "price", "unit"]
    if long_df.duplicated(key).any():
        errors.append("duplicate keys: %d" % int(long_df.duplicated(key).sum()))
    bad_parent = long_df[(long_df["parent_id"] != "") & (long_df["parent_id"] == long_df["geo_id"])]
    if len(bad_parent):
        errors.append("self-parent rows")
    statuses = set(long_df["status"].astype(str))
    bad_status = statuses & {"unknown", "no_data", "reported_other"}
    if bad_status:
        errors.append("non-reportable status leaked into output rows: %s" % sorted(bad_status))
    if "report_candidate" not in long_df.columns:
        errors.append("missing report_candidate column")
    else:
        rc = long_df["report_candidate"].astype(str).str.lower().isin(["true", "1"])
        val = pd.to_numeric(long_df["value"], errors="coerce")
        if (rc & (val <= 0)).any():
            errors.append("report_candidate True with non-positive value")
        non_reported = ~long_df["status"].astype(str).isin(list(REPORT_CANDIDATE_STATUSES))
        if (rc & non_reported).any():
            errors.append("report_candidate True with non-reported status (only explicit reported allowed)")
        for col in ["native_valid_total", "native_valid_sector"]:
            if col in long_df.columns:
                mz = long_df[col].map(lambda v: _mask_zero(v)).astype(bool)
                if (rc & mz).any():
                    errors.append("report_candidate True with %s == 0" % col)
    return errors


def demo() -> int:
    """Synthetic smoke run; no external data."""
    syn = pd.DataFrame({
        "year": [2020, 2020, 2020, 2020],
        "unit_code": ["0", "11", "1101", "12"],
        "unit_name": ["National", "Province A", "City A1", "Province B"],
        "parent_code": ["", "0", "11", "0"],
        "level_code": [0, 1, 2, 1],
        "region_group": ["mainland"] * 4,
        "gdp_nominal": [10000.0, 4000.0, 1500.0, 3000.0],
        "gva_primary": [800.0, 300.0, 50.0, 200.0],
        "gva_secondary": [4200.0, 1700.0, 700.0, 1200.0],
        "gva_tertiary": [5000.0, 2000.0, 750.0, 1600.0],
        "deflator_2020": [100.0, 100.0, 100.0, 0.0],
        "quality_flag": ["raw", "interpolated", "backcast", "raw"],
        "source_tag": ["synthetic"] * 4,
    })
    extra = pd.DataFrame([
        {"year": 2020, "unit_code": "99", "unit_name": "NoDataUnit", "parent_code": "0",
         "level_code": 1, "region_group": "mainland", "gdp_nominal": 0.0, "gva_primary": 0.0,
         "gva_secondary": 0.0, "gva_tertiary": 0.0, "deflator_2020": 100.0,
         "quality_flag": "no_data", "source_tag": "synthetic"},
        {"year": 2020, "unit_code": "98", "unit_name": "UnknownUnit", "parent_code": "0",
         "level_code": 1, "region_group": "mainland", "gdp_nominal": 50.0, "gva_primary": 5.0,
         "gva_secondary": 20.0, "gva_tertiary": 25.0, "deflator_2020": 100.0,
         "quality_flag": "unknown_xyz", "source_tag": "synthetic"},
    ])
    syn = pd.concat([syn, extra], ignore_index=True)
    enr = standardize_positions(syn, municipality_level1_codes=["11"])
    enr = attach_masks(enr, None)
    long = build_long(enr)
    errs = validate_contract(long)
    if errs:
        print("FAIL:", errs)
        return 1
    assert enr.loc[enr.unit_code == "1101", "status_detail"].iloc[0] == "parent_backcast"
    assert np.isclose(long[(long.geo_id == "11") & (long.sector == "TOTAL") &
                           (long.measure == "GDP") & (long.price == "constant_2020")]["value"].iloc[0], 4000.0)
    assert long[(long.geo_id == "12") & (long.price == "constant_2020")].empty  # no deflator -> skipped
    assert not long["geo_id"].isin(["99", "98"]).any()  # no_data & unknown emit nothing
    assert str(long["status"].iloc[0]) != "reported_other"
    assert long["report_candidate"].astype(bool).any()
    # non-reported provenance rows stay emitted but are never report candidates
    assert bool(long.loc[long["status"] == "reported", "report_candidate"].all())
    for st in ("interpolated", "parent_backcast", "predicted_growth", "estimated"):
        sub = long[long["status"] == st]
        if len(sub):
            assert not bool(sub["report_candidate"].any()), st
    print("china_internal_contract demo OK: rows=%d" % len(long))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Field contract + algorithm module (sanitized; no data/paths)")
    ap.add_argument("--demo", action="store_true")
    args = ap.parse_args(argv)
    if args.demo:
        return demo()
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
