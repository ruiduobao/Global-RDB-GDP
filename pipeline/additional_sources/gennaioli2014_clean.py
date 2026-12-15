# -*- coding: utf-8 -*-
"""Portable cleaner for the Gennaioli et al. (2014) regional GDP-per-capita panel.

Ported from the project's original 06_github cleaner. Preserved data-quality logic:
- source workbook header inversion is corrected empirically: the column labelled
  'GDP pc Region' is the national series (constant within country-year) and
  'GDP pc Country' is the regional series; the regional column is used;
- only actual source-year rows from 'Data Regional Level' are admitted (Data
  Table 9 is interpolated); endpoint equality is checked against Data Table 9
  and the national series against 'Data Country Level' where they overlap;
- price label is conservatively 'PPP_base_unspecified' (no base year stated);
- BRD/DDR codes map to DEU; output level=-1, parent_id=iso3, GDP_PC regional rows.

Input contract (under --root, default CWD):
  inputs/github/gennaioli2014/gennaioli2014.xlsx   with sheets
    'Data Regional Level' (Country, Code, Region, year, GDP pc Region, GDP pc Country)
    'Data Table 9'        (Code, Region, year, Regional GDPpc)
    'Data Country Level'  (Code, year, GDP pc Country)
Output: clean/gennaioli2014.parquet
Run: python -I gennaioli2014_clean.py --root /path/to/data_root [--expected-rows 5258]
Deps: numpy, pandas, pyarrow, pycountry, openpyxl.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from common import (REQUIRED_COLUMNS, STANDARD_EXTRA_COLUMNS,
                    validate_standard_frame, write_parquet_atomic)  # noqa: E402

try:
    import pycountry
    VALID_ISO3 = {c.alpha_3 for c in pycountry.countries}
except Exception:  # pragma: no cover
    VALID_ISO3 = None

SOURCE = "gennaioli2014"
TARGET_MIN_YEAR = 1992
TARGET_MAX_YEAR = 2010
PRICE_LABEL = "PPP_base_unspecified"
UNIT_LABEL = "PPP intl $ (base unspecified)"
EXTRA_COLS = ["native_level", "source_geo_code", "source_table", "qa_repair_flag",
              "qa_price_label_flag", "qa_table9_endpoint_ok", "qa_country_level_ok",
              "qa_table9_mismatch_n", "qa_country_level_mismatch_n",
              "qa_small_sample_flag", "qa_validation_sample"]


def _clean_keys(df: pd.DataFrame) -> pd.DataFrame:
    df["Code"] = df["Code"].astype(str).str.strip()
    df["year"] = pd.to_numeric(df["year"], errors="raise").astype(int)
    if "Region" in df.columns:
        df["Region"] = df["Region"].astype(str).str.strip()
    return df


def build(raw_path: Path, expected_rows: int | None = None) -> pd.DataFrame:
    raw = _clean_keys(pd.read_excel(
        raw_path, sheet_name="Data Regional Level",
        usecols=["Country", "Code", "Region", "year", "GDP pc Region", "GDP pc Country"]))
    raw["value_raw"] = pd.to_numeric(raw["GDP pc Country"], errors="raise")
    raw["national_raw"] = pd.to_numeric(raw["GDP pc Region"], errors="raise")
    if raw[["value_raw", "national_raw"]].isna().any().any():
        raise ValueError("unexpected null GDP values in Data Regional Level")
    nun = raw.groupby(["Code", "year"])[["national_raw", "value_raw"]].nunique()
    if (nun["national_raw"] > 1).any():
        raise ValueError("expected the column labelled 'GDP pc Region' to be constant by country-year")
    df = raw[(raw["year"] >= TARGET_MIN_YEAR) & (raw["year"] <= TARGET_MAX_YEAR)].copy()
    df = df[df["value_raw"].notna()].copy()
    iso3 = df["Code"].replace({"BRD": "DEU", "DDR": "DEU"})
    if VALID_ISO3 is not None:
        invalid = sorted(set(iso3) - VALID_ISO3)
        if invalid:
            raise ValueError("unexpected non-ISO3 source codes: %s" % invalid)
    # Empirical check A: Data Table 9 non-interpolated endpoints
    t9 = _clean_keys(pd.read_excel(
        raw_path, sheet_name="Data Table 9",
        usecols=["Code", "Region", "year", "Regional GDPpc"],
        dtype={"Regional GDPpc": "float64"}))
    t9_end = t9[t9["Regional GDPpc"].notna()][["Code", "Region", "year", "Regional GDPpc"]].copy()
    key_cols = ["Code", "Region", "year"]
    m9 = df.merge(t9_end, on=key_cols, how="left", validate="one_to_one")
    if m9["Regional GDPpc"].isna().any():
        raise ValueError("some target source-year rows are missing from Data Table 9")
    m9["t9_ok"] = np.isclose(m9["value_raw"], m9["Regional GDPpc"], rtol=0, atol=1e-9)
    t9_mismatch = int((~m9["t9_ok"]).sum())
    if t9_mismatch:
        raise ValueError("Data Table 9 endpoint mismatches: %d" % t9_mismatch)
    # Empirical check B: Data Country Level national-series overlap
    cl = _clean_keys(pd.read_excel(
        raw_path, sheet_name="Data Country Level",
        usecols=["Code", "year", "GDP pc Country"],
        dtype={"GDP pc Country": "float64"}).rename(columns={"GDP pc Country": "cl_national"}))
    nat = df.groupby(["Code", "year"], as_index=False)["national_raw"].first()
    mcl = nat.merge(cl[["Code", "year", "cl_national"]], on=["Code", "year"],
                    how="inner", validate="one_to_one")
    mcl["cl_ok"] = np.isclose(mcl["national_raw"], mcl["cl_national"], rtol=0, atol=1e-9)
    cl_mismatch = int((~mcl["cl_ok"]).sum())
    if cl_mismatch:
        raise ValueError("Data Country Level national-series mismatches: %d" % cl_mismatch)
    cl_flag = mcl[["Code", "year", "cl_ok"]].copy()
    cl_flag["qa_country_level_ok"] = np.where(cl_flag["cl_ok"], 1, 0)
    df = df.merge(cl_flag[["Code", "year", "qa_country_level_ok"]], on=["Code", "year"], how="left")
    df["qa_country_level_ok"] = df["qa_country_level_ok"].fillna(-1).astype(int)
    df = df.merge(m9[["Code", "Region", "year", "t9_ok"]], on=key_cols, how="left", validate="one_to_one")
    df["qa_table9_endpoint_ok"] = df["t9_ok"].astype(int)
    df = df.reset_index(drop=True)
    iso3 = df["Code"].replace({"BRD": "DEU", "DDR": "DEU"})
    n_target_cy, n_iso3, n_years = len(nat), iso3.nunique(), df["year"].nunique()
    n_cl_cy, n_cl_iso3, n_cl_years = len(mcl), mcl["Code"].nunique(), mcl["year"].nunique()
    overlap_rows = int(df["qa_country_level_ok"].isin([0, 1]).sum())
    overlap_match = int((df["qa_country_level_ok"] == 1).sum())
    overlap_mismatch = int((df["qa_country_level_ok"] == 0).sum())
    small = int((n_cl_cy < n_target_cy / 2) or (n_cl_years < n_years / 2) or (n_cl_iso3 < n_iso3 / 2))
    validation_sample = (
        "table9_endpoints=%d(mismatch=%d);country_level_country_years=%d/%d;"
        "iso3=%d/%d;years=%d/%d;country_rows_overlap=%d(match=%d,mismatch=%d);small_sample=%d" % (
            len(df), t9_mismatch, n_cl_cy, n_target_cy, n_cl_iso3, n_iso3, n_cl_years, n_years,
            overlap_rows, overlap_match, overlap_mismatch, small))
    out = pd.DataFrame({
        "source": SOURCE,
        "geo_id": df["Code"] + ":" + df["Region"],
        "geo_name": df["Region"],
        "iso3": iso3,
        "level": -1,
        "parent_id": iso3,
        "year": df["year"].astype(int),
        "sector": "TOTAL",
        "measure": "GDP_PC",
        "price": PRICE_LABEL,
        "unit": UNIT_LABEL,
        "value": df["value_raw"].astype(float),
        "status": "reported_harmonised",
        "native_level": "regional_unit_mixed",
        "source_geo_code": df["Code"],
        "source_table": "Data Regional Level",
        "qa_repair_flag": "source_header_swap_corrected",
        "qa_price_label_flag": "base_year_not_stated_relabelled_from_current_PPP",
        "qa_table9_endpoint_ok": df["qa_table9_endpoint_ok"].astype(int),
        "qa_country_level_ok": df["qa_country_level_ok"].astype(int),
        "qa_table9_mismatch_n": int(t9_mismatch),
        "qa_country_level_mismatch_n": int(cl_mismatch),
        "qa_small_sample_flag": int(small),
        "qa_validation_sample": validation_sample,
    })
    if expected_rows is not None and len(out) != expected_rows:
        raise ValueError("expected %d rows, got %d" % (expected_rows, len(out)))
    if out.duplicated(["geo_id", "year"]).any():
        raise ValueError("duplicate geo_id-year rows in clean output")
    if not (out["value"] > 0).all():
        raise ValueError("non-positive GDP per capita values")
    out = out[REQUIRED_COLUMNS + EXTRA_COLS]
    errors = validate_standard_frame(out, source=SOURCE)
    if errors:
        raise ValueError("schema validation failed: %s" % errors)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Portable Gennaioli 2014 regional GDP per capita cleaner")
    ap.add_argument("--root", default=str(Path.cwd()))
    ap.add_argument("--expected-rows", type=int, default=None,
                    help="optional exact row-count check (original verified run used 5258)")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    raw_path = root / "inputs" / "github" / "gennaioli2014" / "gennaioli2014.xlsx"
    out = build(raw_path, expected_rows=args.expected_rows)
    path = root / "clean" / "gennaioli2014.parquet"
    write_parquet_atomic(out, path)
    print("gennaioli2014: rows=%d regions=%d iso3=%d years=%d-%d" % (
        len(out), out["geo_id"].nunique(), out["iso3"].nunique(), out.year.min(), out.year.max()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
