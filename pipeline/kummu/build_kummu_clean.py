#!/usr/bin/env python3
"""Build standardized long-table Parquet files for the Kummu 2026 GDPpc release.

Inputs (already downloaded/extracted under 03_kummu):
  downloads/z18429133_tabulated_adm{0,1,2}_gdp_perCapita/tabulated_adm*_gdp_perCapita.csv
  downloads/z18429133_adm1_metaData/adm1_metaData.csv
  metadata/adm2_parent_crosswalk.csv (built first by scripts/build_parent_crosswalk.py)
  extracted/code_input_data/data_in/data_update_nov2025/DOSE_V2.11.csv

Outputs:
  clean/kummu_2026_admin_gdp_pc.parquet
  clean/kummu_2026_dose_input.parquet
  validation/*.csv, validation/*.json, metadata/coverage*.csv

Run with `python -I`. The script only reads CSV/XLSX-exported tables and writes
parquet/JSON/CSV; it does not import or execute any downloaded code.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import pycountry

SOURCE_MAIN = "kummu2026"
SOURCE_DOSE = "kummu2026_dose"
VERSION = "v4_2026-03-13"
DOI = "10.5281/zenodo.18429133"
DOSE_UPSTREAM_DOI = "10.5281/zenodo.7573249"

COMMON_COLS = [
    "source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
    "sector", "measure", "price", "unit", "value", "status",
    "status_group", "native_level", "source_table", "source_version", "source_doi",
    "iso3_source", "country_name", "geo_code_type", "geo_id_namespace", "parent_id_method",
    "parent_id_raw", "parent_id_reason", "parent_id_source",
    "derivation", "unit_multiplier", "currency", "is_estimate", "is_downscaled",
    "quality_flag", "upstream_source", "upstream_doi",
]


def standard_iso3(code: str) -> str:
    if not isinstance(code, str):
        return ""
    c = code.strip().upper()
    if len(c) != 3:
        return ""
    try:
        rec = pycountry.countries.get(alpha_3=c)
    except Exception:
        rec = None
    return c if rec is not None else ""


def parse_ranges(s) -> set[int]:
    out: set[int] = set()
    if pd.isna(s):
        return out
    txt = str(s).replace("–", "-").replace("—", "-")
    for part in txt.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            try:
                lo, hi = int(a), int(b)
            except ValueError:
                continue
            out.update(range(min(lo, hi), max(lo, hi) + 1))
        else:
            try:
                out.add(int(part))
            except ValueError:
                continue
    return out


def year_statuses(observed: set[int], years: list[int]) -> dict[int, str]:
    if not observed:
        return {y: "extrapolated" for y in years}
    lo, hi = min(observed), max(observed)
    out = {}
    for y in years:
        if y in observed:
            out[y] = "reported"
        elif y < lo or y > hi:
            out[y] = "extrapolated"
        else:
            out[y] = "interpolated"
    return out


def gid_level_info(gid: str) -> tuple[int, str, str]:
    """Return (native_level_int, native_level_label, geo_code_type) for a GID_2 value.

    Handles both GADM 4.1 and older/irregular GID syntaxes:
      - ABW            -> ADM0 placeholder (not ADM2)
      - AIA.1_1        -> GADM 4.1 ADM1
      - AFG.1.1_1      -> GADM 4.1 ADM2
      - BRA.20.49_2    -> older/GADM-style ADM2 (suffix _2)
      - GHA1.1_2       -> GADM 3.x ADM2 (country+ADM1 prefix, suffix _2)
      - IMN.1_2        -> suffix _2 ADM2
      - IDN.35.4       -> irregular two-dot ADM2 without suffix
    """
    if not isinstance(gid, str) or not gid.strip():
        return -1, "UNKNOWN", "MISSING"
    g = gid.strip()
    if g == "?":
        return -1, "UNKNOWN", "UNKNOWN_QUESTION_MARK"
    if "." not in g:
        if re.fullmatch(r"[A-Z]{3}", g):
            return 0, "ADM0", "ISO3_PLACEHOLDER"
        return -1, "UNKNOWN", "OTHER"
    if g.count(".") >= 2:
        if g.endswith("_1"):
            return 2, "ADM2", "GADM41_GID2"
        if g.endswith("_2"):
            return 2, "ADM2", "GADM3X_GID2_SUFFIX2"
        if re.fullmatch(r"[A-Z]{3}\.\d+\.\d+", g):
            return 2, "ADM2", "TWO_DOT_NO_SUFFIX"
        return -1, "UNKNOWN", "IRREGULAR_MULTI_DOT"
    # exactly one dot
    if g.endswith("_2"):
        # e.g. GHA1.1_2 (GADM 3.x ADM2), IMN.1_2
        return 2, "ADM2", "GADM3X_GID2_SUFFIX2"
    if g.endswith("_1") and re.fullmatch(r"[A-Z]{3}\.\d+_1", g):
        return 1, "ADM1", "GADM41_GID1"
    return -1, "UNKNOWN", "IRREGULAR_ONE_DOT"


def derive_parent_gid2(gid: str, code_type: str) -> str:
    if not isinstance(gid, str) or "." not in gid:
        return ""
    if code_type == "GADM41_GID2":
        # AFG.1.1_1 -> AFG.1_1
        return gid.rsplit(".", 1)[0]
    if code_type in ("GADM3X_GID2_SUFFIX2",):
        # BRA.20.49_2 -> BRA.20_1 ; GHA1.1_2 -> GHA1_1 ; IMN.1_2 -> IMN_1
        base = gid[:-2]
        if "." in base:
            parent = base.rsplit(".", 1)[0]
            if "." in parent or re.search(r"[A-Z]{3}\d+$", parent):
                return parent + "_1"
            return parent + "_1"
        return base + "_1"
    # TWO_DOT_NO_SUFFIX / other
    return gid.rsplit(".", 1)[0]


def build_main(base: Path, no_parent: bool = False) -> tuple[pd.DataFrame, dict]:
    dl = base / "downloads"
    p0 = dl / "z18429133_tabulated_adm0_gdp_perCapita" / "tabulated_adm0_gdp_perCapita.csv"
    p1 = dl / "z18429133_tabulated_adm1_gdp_perCapita" / "tabulated_adm1_gdp_perCapita.csv"
    p2 = dl / "z18429133_tabulated_adm2_gdp_perCapita" / "tabulated_adm2_gdp_perCapita.csv"
    pm = dl / "z18429133_adm1_metaData" / "adm1_metaData.csv"
    if no_parent:
        xw_map = {}
    else:
        xw_path = base / "metadata" / "adm2_parent_crosswalk.csv"
        if not xw_path.exists():
            raise SystemExit("Missing metadata/adm2_parent_crosswalk.csv; run build_parent_crosswalk.py first")
        xw = pd.read_csv(xw_path, dtype=str, keep_default_na=False)
        xw_map = xw.set_index("adm2_geo_id").to_dict("index")
    a0 = pd.read_csv(p0, low_memory=False)
    a1 = pd.read_csv(p1, low_memory=False)
    a2 = pd.read_csv(p2, low_memory=False)
    meta = pd.read_csv(pm, low_memory=False)
    years = list(range(1992, 2025))
    ycols = [str(y) for y in years]

    meta_by_iso = {}
    for _, r in meta.iterrows():
        meta_by_iso[str(r["iso3"]).strip()] = r

    a0_by_gid = {int(r.GID_nmbr): r for _, r in a0.iterrows()}
    a0_by_iso = {str(r.iso3): r for _, r in a0.iterrows()}
    gid_to_iso = {str(int(r.GID_nmbr)): str(r.iso3) for _, r in a0.iterrows()}
    iso_to_gid = {str(r.iso3): str(int(r.GID_nmbr)) for _, r in a0.iterrows()}

    # year status by country for national and subnational observed coverage
    nat_status: dict[str, dict[int, str]] = {}
    sub_status: dict[str, dict[int, str]] = {}
    for iso, r in meta_by_iso.items():
        nat_status[iso] = year_statuses(parse_ranges(r.get("YearRanges0")), years)
        sub_status[iso] = year_statuses(parse_ranges(r.get("YearRanges")), years)

    frames: list[pd.DataFrame] = []
    audit = {
        "adm0_rows_input": int(len(a0)),
        "adm1_rows_input": int(len(a1)),
        "adm2_rows_input": int(len(a2)),
        "excluded_adm1_country_held_rows": int(a1["Subnat"].isna().sum()),
        "excluded_adm2_country_placeholders": 0,
        "excluded_adm2_adm1_held_rows": 0,
        "excluded_adm2_empty_rows": 0,
        "excluded_adm2_unknown_or_invalid_gid": 0,
        "excluded_adm2_nonfinite_values": 0,
        "adm2_native_level_counts": {},
        "adm2_geocode_type_counts": {},
        "duplicate_geo_ids": 0,
        "unmapped_meta_countries": [],
    }

    # ---- ADM0 ----
    recs = []
    for _, r in a0.iterrows():
        iso = str(r["iso3"]).strip()
        st = nat_status.get(iso)
        if st is None:
            audit["unmapped_meta_countries"].append(iso)
            st = year_statuses(set(), years)
        gid = str(int(r["GID_nmbr"]))
        recs.append({
            "source": SOURCE_MAIN,
            "geo_id": gid,
            "geo_name": str(r["Country"]),
            "iso3": standard_iso3(iso),
            "level": 0,
            "parent_id": "",
            "parent_id_raw": "",
            "parent_id_reason": "adm0_no_parent",
            "parent_id_source": "",
            "year": years,
            "sector": "TOTAL",
            "measure": "GDP_PC",
            "price": "PPP_constant_2021",
            "unit": "USD_PPP_2021",
            "value": [float(r[c]) if pd.notna(r[c]) else np.nan for c in ycols],
            "status": [("reported_national" if st[y] == "reported" else
                        ("estimated_interpolated" if st[y] == "interpolated" else "estimated_extrapolated")) for y in years],
            "status_group": [("reported" if st[y] == "reported" else "estimated") for y in years],
            "native_level": "ADM0",
            "source_table": p0.name,
            "source_version": VERSION,
            "source_doi": DOI,
            "iso3_source": iso,
            "country_name": str(r["Country"]),
            "geo_code_type": "NUMERIC_ADM0_GID",
            "geo_id_namespace": "kummu2026_adm0_numeric_gid",
            "parent_id_method": "none_adm0",
            "derivation": [("author_compiled_national_series" if st[y] == "reported" else
                            ("author_linear_interpolation" if st[y] == "interpolated" else "author_extrapolation")) for y in years],
            "unit_multiplier": 1.0,
            "currency": "USD",
            "is_estimate": [st[y] != "reported" for y in years],
            "is_downscaled": False,
            "quality_flag": [("" if (pd.notna(r[c]) and math.isfinite(float(r[c])) and float(r[c]) >= 0) else "nonfinite_or_negative") for c in ycols],
            "upstream_source": "World Bank / IMF WEO / CIA World Factbook (author compilation)",
            "upstream_doi": "",
        })
    d0 = expand_records(recs)
    frames.append(d0)

    # ---- ADM1 (reported subnational rows only; country-held rows duplicate ADM0) ----
    a1_sub = a1[a1["Subnat"].notna()].copy()
    recs = []
    for _, r in a1_sub.iterrows():
        iso = str(r["iso3"]).strip()
        st = sub_status.get(iso)
        if st is None:
            audit["unmapped_meta_countries"].append(iso)
            st = year_statuses(set(), years)
        nst = nat_status.get(iso, year_statuses(set(), years))
        gid_int = int(r["GID_nmbr"])
        # Source GID_nmbr formula for reported ADM1: (1000 + adm0_nmbr)*1000 + row
        cand_parent = str(gid_int // 1000 - 1000)
        raw_parent = cand_parent if cand_parent in gid_to_iso else (iso_to_gid.get(iso) or iso)
        if raw_parent in gid_to_iso:
            parent = raw_parent
            parent_reason = "confirmed_adm0_parent"
            parent_source = "adm0_table_numeric_gid"
            parent_method = "direct_adm0_geo_id_from_numeric_adm1_gid"
        elif raw_parent in gid_to_iso.values():
            parent = raw_parent
            parent_reason = "confirmed_adm0_parent"
            parent_source = "adm0_table_iso_lookup"
            parent_method = "direct_adm0_geo_id_from_iso_lookup"
        else:
            parent = ""
            parent_reason = "raw_parent_not_present_in_main_adm0_table"
            parent_source = ""
            parent_method = "raw_parent_only_adm0_missing"
        statuses = []
        groups = []
        deriv = []
        is_est = []
        for y in years:
            s = st[y]
            if s == "reported":
                if nst.get(y, "extrapolated") == "reported":
                    statuses.append("reported_subnational_derived")
                    groups.append("reported")
                    deriv.append("reported_subnational_ratio_applied_to_reported_national_PPP_2021")
                    is_est.append(False)
                else:
                    statuses.append("estimated_subnational_ratio_with_estimated_national")
                    groups.append("estimated")
                    deriv.append("reported_subnational_ratio_applied_to_estimated_national_PPP_2021")
                    is_est.append(True)
            elif s == "interpolated":
                statuses.append("estimated_interpolated")
                groups.append("estimated")
                deriv.append("interpolated_subnational_ratio_times_national_PPP_2021")
                is_est.append(True)
            else:
                statuses.append("estimated_extrapolated")
                groups.append("estimated")
                deriv.append("extrapolated_subnational_ratio_times_national_PPP_2021")
                is_est.append(True)
        recs.append({
            "source": SOURCE_MAIN,
            "geo_id": str(gid_int),
            "geo_name": str(r["Subnat"]),
            "iso3": standard_iso3(iso),
            "level": 1,
            "parent_id": parent,
            "year": years,
            "sector": "TOTAL",
            "measure": "GDP_PC",
            "price": "PPP_constant_2021",
            "unit": "USD_PPP_2021",
            "value": [float(r[c]) if pd.notna(r[c]) else np.nan for c in ycols],
            "status": statuses,
            "status_group": groups,
            "native_level": "ADM1",
            "source_table": p1.name,
            "source_version": VERSION,
            "source_doi": DOI,
            "iso3_source": iso,
            "country_name": str(r["Country"]),
            "geo_code_type": "NUMERIC_ADM1_GID",
            "geo_id_namespace": "kummu2026_adm1_numeric_gid",
            "parent_id_method": parent_method,
            "parent_id_raw": raw_parent,
            "parent_id_reason": parent_reason,
            "parent_id_source": parent_source,
            "derivation": deriv,
            "unit_multiplier": 1.0,
            "currency": "USD",
            "is_estimate": is_est,
            "is_downscaled": False,
            "quality_flag": [("" if (pd.notna(r[c]) and math.isfinite(float(r[c])) and float(r[c]) >= 0) else "nonfinite_or_negative") for c in ycols],
            "upstream_source": "DOSE v2.11 / OECD TL2-TL3 / Eurostat NUTS2 / national statistical sources (author compilation)",
            "upstream_doi": DOSE_UPSTREAM_DOI,
        })
    d1 = expand_records(recs)
    frames.append(d1)

    # ---- ADM2 table: classify every row before deciding whether it is ADM2 ----
    recs_one_dot = []   # ADM1 placeholders from the adm2 table -> keep as level 1 downscaled
    recs_adm2 = []      # true ADM2 -> keep
    type_counts = defaultdict(int)
    lvl_counts = defaultdict(int)
    for _, r in a2.iterrows():
        gid = r["GID_2"]
        gid_s = gid.strip() if isinstance(gid, str) else ""
        lvl, native_level, ctype = gid_level_info(gid_s)
        type_counts[ctype] += 1
        lvl_counts[f"{lvl}:{native_level}"] += 1

        if pd.isna(r["adm2ID"]) and (not gid_s or gid_s == "?"):
            audit["excluded_adm2_empty_rows"] += 1
            continue
        if pd.isna(gid):
            # 931 rows are ADM1 units held in the ADM2 table, with adm1-style numeric adm2ID
            audit["excluded_adm2_adm1_held_rows"] += 1
            continue
        if lvl == 0:
            # ABW, VAT, etc. country placeholders: never count as ADM2
            audit["excluded_adm2_country_placeholders"] += 1
            continue
        if lvl == -1:
            audit["excluded_adm2_unknown_or_invalid_gid"] += 1
            continue

        vals = [float(r[c]) if pd.notna(r[c]) else np.nan for c in ycols]
        if all(not (math.isfinite(v)) for v in vals):
            audit["excluded_adm2_nonfinite_values"] += 1
            continue

        iso_src = str(r["iso3"]).strip() if pd.notna(r["iso3"]) else ""
        prefix = gid_s.split(".", 1)[0]
        iso_candidate = standard_iso3(prefix[:3]) if len(prefix) >= 3 else ""
        # HKG.1_1 / MAC.1_1 are stored with iso3=CHN in the source adm2 CSV.
        if iso_candidate and iso_candidate != standard_iso3(iso_src) and gid_s[:3] in ("HKG", "MAC"):
            iso_geo = iso_candidate
        else:
            iso_geo = standard_iso3(iso_src) or iso_candidate
        country_name = ""
        if iso_geo in a0_by_iso:
            country_name = str(a0_by_iso[iso_geo]["Country"])
        elif iso_src in a0_by_iso:
            country_name = str(a0_by_iso[iso_src]["Country"])

        if lvl == 1:
            # one-dot ADM1 placeholder in the adm2 table: parent is the ADM0 unit
            parent_iso = iso_geo or iso_src
            raw_parent = iso_to_gid.get(parent_iso, parent_iso)
            if raw_parent in gid_to_iso:
                parent = raw_parent
                parent_reason = "confirmed_adm0_parent"
                parent_source = "adm0_table_iso_or_gid_prefix"
                parent_method = "direct_adm0_geo_id"
            else:
                parent = ""
                parent_reason = "raw_parent_not_present_in_main_adm0_table"
                parent_source = ""
                parent_method = "raw_parent_only_adm0_missing"
        else:
            xr = xw_map.get(gid_s, {})
            raw_parent = xr.get("parent_id_raw", "")
            parent = xr.get("parent_id", "")
            parent_reason = xr.get("match_status", "not_in_parent_crosswalk")
            parent_source = xr.get("evidence_source", "") if parent else ""
            parent_method = xr.get("parent_id_raw_method", "missing_from_crosswalk")
        if lvl == 1:
            statuses = ["downscaled_estimate"] * len(years)
            groups = ["downscaled"] * len(years)
            deriv = ["downscaled_ADM1_placeholder_in_adm2_output"] * len(years)
            is_est = [True] * len(years)
            is_ds = [True] * len(years)
            target = recs_one_dot
            table_name = p2.name
            upstream = "ADM2 downscaling model output (ADM1 placeholder geography)"
        else:
            statuses = ["downscaled_estimate"] * len(years)
            groups = ["downscaled"] * len(years)
            deriv = ["downscaled_from_ADM1_with_author_model"] * len(years)
            is_est = [True] * len(years)
            is_ds = [True] * len(years)
            target = recs_adm2
            table_name = p2.name
            upstream = "ADM2 downscaling model output"
        target.append({
            "source": SOURCE_MAIN,
            "geo_id": gid_s,
            "geo_name": str(r["NAME_2"]) if pd.notna(r["NAME_2"]) else "",
            "iso3": iso_geo,
            "level": lvl,
            "parent_id": parent,
            "year": years,
            "sector": "TOTAL",
            "measure": "GDP_PC",
            "price": "PPP_constant_2021",
            "unit": "USD_PPP_2021",
            "value": vals,
            "status": statuses,
            "status_group": groups,
            "native_level": native_level,
            "source_table": table_name,
            "source_version": VERSION,
            "source_doi": DOI,
            "iso3_source": iso_src,
            "country_name": country_name,
            "geo_code_type": ctype,
            "geo_id_namespace": ("kummu2026_adm1_gadm_gid1" if lvl == 1 else "kummu2026_adm2_gadm_gid2"),
            "parent_id_method": parent_method,
            "parent_id_raw": raw_parent,
            "parent_id_reason": parent_reason,
            "parent_id_source": parent_source,
            "derivation": deriv,
            "unit_multiplier": 1.0,
            "currency": "USD",
            "is_estimate": is_est,
            "is_downscaled": is_ds,
            "quality_flag": [("" if (math.isfinite(v) and v >= 0) else "nonfinite_or_negative") for v in vals],
            "upstream_source": upstream,
            "upstream_doi": "",
        })

    d1b = expand_records(recs_one_dot)
    d2 = expand_records(recs_adm2)
    frames.extend([d1b, d2])
    audit["adm2_native_level_counts"] = dict(lvl_counts)
    audit["adm2_geocode_type_counts"] = dict(type_counts)

    out = pd.concat(frames, ignore_index=True)
    out = out[out["year"].between(1992, 2024)].copy()
    out = out[np.isfinite(out["value"])].copy()
    # enforce dtypes
    out["year"] = out["year"].astype("int16")
    out["level"] = out["level"].astype("int8")
    out["unit_multiplier"] = out["unit_multiplier"].astype("float64")
    out["is_estimate"] = out["is_estimate"].astype(bool)
    out["is_downscaled"] = out["is_downscaled"].astype(bool)
    out["value"] = out["value"].astype("float64")
    out = out[COMMON_COLS].sort_values(
        ["source", "level", "geo_id", "year", "sector", "measure", "price"], kind="mergesort"
    ).reset_index(drop=True)
    audit["main_rows"] = int(len(out))
    audit["main_unique_units"] = int(out["geo_id"].nunique())
    audit["main_duplicate_geo_id_within_unit_dimension"] = int(out[["geo_id", "level"]].drop_duplicates()["geo_id"].duplicated().sum())
    audit["main_countries_total"] = int(out.loc[out["level"] == 0, "geo_id"].nunique())
    audit["main_countries_iso3_standard"] = int(out.loc[out["level"] == 0, "iso3"].replace("", np.nan).nunique())
    audit["main_countries_iso3_blank"] = sorted(out.loc[(out["level"] == 0) & (out["iso3"] == ""), "iso3_source"].unique().tolist())
    audit["main_level_counts"] = out["level"].value_counts().sort_index().to_dict()
    audit["main_status_counts"] = out["status"].value_counts().to_dict()
    return out, audit


def expand_records(records: list[dict]) -> pd.DataFrame:
    """Expand per-geography records with one value per year into long rows."""
    if not records:
        return pd.DataFrame(columns=COMMON_COLS)
    rows: list[dict] = []
    for rec in records:
        n = len(rec["year"])
        base = {k: v for k, v in rec.items() if not isinstance(v, list)}
        for i in range(n):
            row = dict(base)
            row["year"] = rec["year"][i]
            row["value"] = rec["value"][i]
            row["status"] = rec["status"][i]
            row["status_group"] = rec["status_group"][i]
            row["derivation"] = rec["derivation"][i]
            row["is_estimate"] = rec["is_estimate"][i]
            row["is_downscaled"] = rec["is_downscaled"][i] if isinstance(rec["is_downscaled"], list) else rec["is_downscaled"]
            row["quality_flag"] = rec["quality_flag"][i]
            rows.append(row)
    df = pd.DataFrame(rows)
    for c in COMMON_COLS:
        if c not in df.columns:
            df[c] = ""
    return df


def add_dose_records(rows: list[dict], d: pd.DataFrame, base_meta: dict, value_col: str,
                     sector: str, measure: str, price: str, unit: str, currency: str,
                     status: str, status_group: str, derivation: str, upstream: str,
                     quality: str = "") -> None:
    for _, r in d.iterrows():
        v = r[value_col]
        if pd.isna(v) or not math.isfinite(float(v)):
            continue
        row = dict(base_meta)
        row.update({
            "year": int(r["year"]),
            "sector": sector,
            "measure": measure,
            "price": price,
            "unit": unit,
            "value": float(v),
            "status": status,
            "status_group": status_group,
            "derivation": derivation,
            "unit_multiplier": 1.0,
            "currency": currency,
            "is_estimate": False,
            "is_downscaled": False,
            "quality_flag": quality,
            "upstream_source": upstream,
            "upstream_doi": DOSE_UPSTREAM_DOI,
        })
        rows.append(row)


def build_dose(base: Path) -> tuple[pd.DataFrame, dict]:
    p = base / "extracted" / "code_input_data" / "data_in" / "data_update_nov2025" / "DOSE_V2.11.csv"
    d_all = pd.read_csv(p, low_memory=False)
    years = list(range(1992, 2021))
    d = d_all[d_all["year"].isin(years)].copy()
    audit = {
        "dose_rows_input_all_years": int(len(d_all)),
        "dose_rows_1992_2020": int(len(d)),
        "dose_excluded_missing_GID_1": int(d["GID_1"].isna().sum()),
        "dose_countries": int(d["GID_0"].nunique()),
        "dose_regions": int(d["GID_1"].nunique()),
    }
    d = d[d["GID_1"].notna()].copy().reset_index(drop=True)
    iso_src = d["GID_0"].astype(str).str.strip()
    iso = iso_src.map(standard_iso3)
    base_df = pd.DataFrame({
        "source": SOURCE_DOSE,
        "geo_id": d["GID_1"].astype(str).str.strip(),
        "geo_name": d["region"].fillna("").astype(str).str.strip(),
        "iso3": iso,
        "level": 1,
        "parent_id": iso.where(iso != "", iso_src),
        "native_level": "ADM1",
        "source_table": p.name,
        "source_version": "v2.11 (bundled with Kummu v4)",
        "source_doi": DOI,
        "iso3_source": iso_src,
        "country_name": d["country"].fillna("").astype(str).str.strip(),
        "geo_code_type": "DOSE_GID1",
        "geo_id_namespace": "kummu2026_dose_adm1_gid1",
        "parent_id_method": "country_iso3",
    })
    chunks: list[pd.DataFrame] = []

    def emit(values: pd.Series, sector: str, measure: str, price: str, unit: str,
             currency: str, status: str, status_group: str, derivation: str,
             quality: str = "", mask: pd.Series | None = None) -> None:
        vals = pd.to_numeric(values, errors="coerce")
        m = vals.notna() & np.isfinite(vals)
        if mask is not None:
            m &= mask
        if not m.any():
            return
        tmp = base_df.loc[m].copy()
        tmp["year"] = d.loc[m, "year"].astype(int).to_numpy()
        tmp["sector"] = sector
        tmp["measure"] = measure
        tmp["price"] = price
        tmp["unit"] = unit
        tmp["value"] = vals.loc[m].astype(float).to_numpy()
        tmp["status"] = status
        tmp["status_group"] = status_group
        tmp["derivation"] = derivation
        tmp["unit_multiplier"] = 1.0
        tmp["currency"] = currency
        tmp["is_estimate"] = False
        tmp["is_downscaled"] = False
        tmp["quality_flag"] = quality
        tmp["upstream_source"] = "DOSE v2.11"
        tmp["upstream_doi"] = DOSE_UPSTREAM_DOI
        chunks.append(tmp)

    alltrue = pd.Series(True, index=d.index)
    emit(d["pop"], "TOTAL", "POP", "not_applicable", "PERSONS", "", "reported_source_compilation",
         "reported", "DOSE_reported_population")
    emit(d["grp_lcu"], "TOTAL", "GRP", "current", "LCU", "LCU", "reported_source_compilation",
         "reported", "DOSE_reported_gross_regional_product_current_LCU")
    for col, price, unit, currency, deriv in [
        ("grp_pc_lcu", "current", "LCU", "LCU", "current_LCU"),
        ("grp_pc_usd", "current_USD_market_FX", "USD", "USD", "current_USD_market_FX"),
        ("grp_pc_lcu_2015", "constant_2015", "LCU", "LCU", "constant_2015_LCU"),
        ("grp_pc_usd_2015", "constant_2015_USD_market_FX", "USD", "USD", "constant_2015_USD_market_FX"),
    ]:
        emit(d[col], "TOTAL", "GRP_PC", price, unit, currency, "reported_source_compilation",
             "reported", f"DOSE_reported_GRP_per_capita_{deriv}")
    for col, sec in [("ag_grp_pc_lcu", "AGRICULTURE"), ("man_grp_pc_lcu", "MANUFACTURING"), ("serv_grp_pc_lcu", "SERVICES")]:
        emit(d[col], sec, "GVA_PC", "current", "LCU", "LCU", "reported_source_compilation",
             "reported", f"DOSE_reported_{sec}_GVA_per_capita_current_LCU")
    for col, sec in [("ag_grp_pc_lcu_2015", "AGRICULTURE"), ("man_grp_pc_lcu_2015", "MANUFACTURING"), ("serv_grp_pc_lcu_2015", "SERVICES")]:
        emit(d[col], sec, "GVA_PC", "constant_2015", "LCU", "LCU", "reported_source_compilation",
             "reported", f"DOSE_reported_{sec}_GVA_per_capita_constant_2015_LCU")
    # Derived totals = DOSE's own per-capita value * DOSE's own population from the same row.
    pop_ok = d["pop"].notna() & np.isfinite(pd.to_numeric(d["pop"], errors="coerce")) & (d["pop"] > 0)
    for col, sec in [("ag_grp_pc_lcu", "AGRICULTURE"), ("man_grp_pc_lcu", "MANUFACTURING"), ("serv_grp_pc_lcu", "SERVICES")]:
        emit(pd.to_numeric(d[col], errors="coerce") * pd.to_numeric(d["pop"], errors="coerce"),
             sec, "GVA", "current", "LCU", "LCU", "derived", "derived",
             f"derived_{sec}_GVA_total_current_LCU_DOSE_pop_x_per_capita",
             quality="derived_DOSE_pop_x_per_capita", mask=pop_ok)
    for col, sec in [("ag_grp_pc_lcu_2015", "AGRICULTURE"), ("man_grp_pc_lcu_2015", "MANUFACTURING"), ("serv_grp_pc_lcu_2015", "SERVICES")]:
        emit(pd.to_numeric(d[col], errors="coerce") * pd.to_numeric(d["pop"], errors="coerce"),
             sec, "GVA", "constant_2015", "LCU", "LCU", "derived", "derived",
             f"derived_{sec}_GVA_total_constant_2015_LCU_DOSE_pop_x_per_capita",
             quality="derived_DOSE_pop_x_per_capita", mask=pop_ok)
    emit(pd.to_numeric(d["grp_pc_lcu_2015"], errors="coerce") * pd.to_numeric(d["pop"], errors="coerce"),
         "TOTAL", "GRP", "constant_2015", "LCU", "LCU", "derived", "derived",
         "derived_TOTAL_GRP_total_constant_2015_LCU_DOSE_pop_x_per_capita",
         quality="derived_DOSE_pop_x_per_capita", mask=pop_ok)

    out = pd.concat(chunks, ignore_index=True)
    for c in COMMON_COLS:
        if c not in out.columns:
            out[c] = ""
    out["year"] = out["year"].astype("int16")
    out["level"] = out["level"].astype("int8")
    out["unit_multiplier"] = out["unit_multiplier"].astype("float64")
    out["is_estimate"] = out["is_estimate"].astype(bool)
    out["is_downscaled"] = out["is_downscaled"].astype(bool)
    out["value"] = out["value"].astype("float64")
    out = out[COMMON_COLS].sort_values(
        ["source", "geo_id", "year", "sector", "measure", "price"], kind="mergesort"
    ).reset_index(drop=True)
    audit["dose_rows_clean"] = int(len(out))
    audit["dose_year_range"] = [int(out["year"].min()), int(out["year"].max())]
    audit["dose_measure_counts"] = out["measure"].value_counts().to_dict()
    audit["dose_status_counts"] = out["status"].value_counts().to_dict()
    return out, audit


def validate(main: pd.DataFrame, dose: pd.DataFrame, base: Path, audit: dict) -> dict:
    checks = {}

    def add(name, passed, detail=""):
        checks[name] = {"passed": bool(passed), "detail": detail}

    req = ["source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year", "sector",
           "measure", "price", "unit", "value", "status"]
    for nm, df in [("main", main), ("dose", dose)]:
        add(f"{nm}_required_columns_present", all(c in df.columns for c in req), ",".join(req))
        add(f"{nm}_year_range_1992_latest", df["year"].min() >= 1992 and df["year"].max() <= 2024,
            f"{df['year'].min()}-{df['year'].max()}")
        add(f"{nm}_value_finite", bool(np.isfinite(df["value"]).all()), f"n={len(df)}")
        add(f"{nm}_geo_id_string", df["geo_id"].map(lambda x: isinstance(x, str) and x != "").all(), "")
        add(f"{nm}_no_duplicate_key",
            not df.duplicated(["source", "geo_id", "year", "sector", "measure", "price"]).any(),
            f"dups={int(df.duplicated(['source','geo_id','year','sector','measure','price']).sum())}")
        add(f"{nm}_source_unique", df["source"].nunique() == 1, df["source"].unique().tolist())
        sg = df["status_group"]
        ok = pd.Series(True, index=df.index)
        ok &= ~(sg == "reported") | ((df["is_estimate"] == False) & (df["is_downscaled"] == False))
        ok &= ~(sg == "estimated") | ((df["is_estimate"] == True) & (df["is_downscaled"] == False))
        ok &= ~(sg == "downscaled") | ((df["is_estimate"] == True) & (df["is_downscaled"] == True))
        ok &= ~(sg == "derived") | ((df["is_estimate"] == False) & (df["is_downscaled"] == False))
        add(f"{nm}_status_group_consistent", bool(ok.all()),
            f"bad_rows={int((~ok).sum())}; status_group={sorted(sg.unique().tolist())}")
    add("main_levels_only_0_1_2", set(main["level"].unique()).issubset({0, 1, 2}), str(main["level"].value_counts().to_dict()))
    add("main_no_adm2_without_two_level_gid",
        bool((main.loc[main["level"] == 2, "geo_code_type"].isin(["GADM41_GID2", "GADM3X_GID2_SUFFIX2", "TWO_DOT_NO_SUFFIX"])).all()),
        str(main.loc[main["level"] == 2, "geo_code_type"].value_counts().to_dict()))
    add("main_no_country_placeholder_as_adm2",
        bool((main.loc[main["level"] == 2, "native_level"] == "ADM2").all()
             and not main.loc[main["level"] == 2, "geo_id"].isin(["ABW", "VAT", "ATA"]).any()),
        "")
    add("main_adm2_geo_ids_not_iso_placeholders",
        bool((main.loc[main["level"] == 2, "geo_id"].str.contains(r"\.", regex=True)).all()), "")
    add("main_iso3_standard_or_blank",
        main["iso3"].dropna().map(lambda x: x == "" or standard_iso3(x) == x).all(),
        f"blank={int((main['iso3']=='').sum())}")
    add("main_adm1_one_dot_not_counted_as_adm2",
        not main.duplicated(["source", "geo_id", "year"]).any(), "")
    l1_ids = set(main.loc[main["level"] == 1, "geo_id"])
    l2_ids = set(main.loc[main["level"] == 2, "geo_id"])
    add("main_adm1_adm2_geo_id_namespaces_disjoint", len(l1_ids & l2_ids) == 0,
        f"overlap={len(l1_ids & l2_ids)}; adm1_ns={sorted(main.loc[main['level']==1,'geo_id_namespace'].unique().tolist())}; "
        f"adm2_ns={sorted(main.loc[main['level']==2,'geo_id_namespace'].unique().tolist())}")
    # DOSE identity checks for derived totals
    derived = dose[dose["status"] == "derived"].copy()
    add("dose_derived_table_nonempty", len(derived) > 0, f"n={len(derived)}")
    add("dose_derived_all_positive_pop_denominator", bool((dose.loc[dose["measure"] == "POP", "value"] > 0).all()), "")
    # ---- parent-key integrity checks ----
    ids = set(main["geo_id"].unique())
    l0_ids = set(main.loc[main["level"] == 0, "geo_id"])
    l1_ids = set(main.loc[main["level"] == 1, "geo_id"])
    adm1 = main[main["level"] == 1]
    adm2 = main[main["level"] == 2]
    adm1_nonblank = adm1.loc[adm1["parent_id"] != ""]
    adm2_nonblank = adm2.loc[adm2["parent_id"] != ""]
    adm2_blank = adm2.loc[adm2["parent_id"] == ""]

    add("main_all_nonblank_parent_ids_exist_in_main_table",
        set(main.loc[main["parent_id"] != "", "parent_id"]).issubset(ids),
        f"missing={sorted(set(main.loc[main['parent_id'] != '', 'parent_id']) - ids)[:20]}")
    add("main_adm1_parent_is_level0_adm0",
        bool(adm1_nonblank["parent_id"].isin(l0_ids).all()),
        f"n={int(adm1_nonblank['geo_id'].nunique())} units; blank_units={int(adm1.loc[adm1['parent_id']=='', 'geo_id'].nunique())}")
    adm1_blank = adm1.loc[adm1["parent_id"] == ""]
    adm1_blank_ok = (
        (adm1_blank["parent_id_raw"] != "").all()
        and (adm1_blank["parent_id_reason"] != "").all()
        and set(adm1_blank["parent_id_raw"]).issubset({"MAC", "XAD"})
        and set(adm1_blank["parent_id_reason"]) == {"raw_parent_not_present_in_main_adm0_table"}
    )
    add("main_adm1_blank_parent_has_raw_and_reason_MAC_XAD", bool(adm1_blank_ok),
        f"blank_units={int(adm1_blank['geo_id'].nunique())}; raw={sorted(set(adm1_blank['parent_id_raw']))}; "
        f"reasons={sorted(set(adm1_blank['parent_id_reason']))}")
    add("main_adm2_parent_ids_exist_in_adm1_when_present",
        bool(adm2_nonblank["parent_id"].isin(l1_ids).all()),
        f"linked_units={int(adm2_nonblank['geo_id'].nunique())}; blank_units={int(adm2_blank['geo_id'].nunique())}; "
        f"bad_ids={sorted(set(adm2_nonblank['parent_id']) - l1_ids)[:20]}")
    add("main_adm2_blank_parent_has_reason",
        bool((adm2_blank["parent_id_reason"] != "").all()),
        f"rows={int(len(adm2_blank))}; units={int(adm2_blank['geo_id'].nunique())}")
    raw_blank = adm2_blank.loc[adm2_blank["parent_id_raw"] == ""]
    add("main_adm2_blank_raw_only_for_non_derivable_gid2",
        bool((raw_blank["parent_id_reason"] == "raw_parent_not_derivable_from_gid2").all()),
        f"blank_raw_units={int(raw_blank['geo_id'].nunique())}; reasons={sorted(set(raw_blank['parent_id_reason']))}")
    add("main_adm2_parent_id_is_not_raw_gid1_when_linked",
        bool((adm2_nonblank["parent_id"] != adm2_nonblank["parent_id_raw"]).all()),
        f"linked_units={int(adm2_nonblank['geo_id'].nunique())}")
    # main vs crosswalk exact agreement for all clean ADM2 keys
    xw = pd.read_csv(base / "metadata" / "adm2_parent_crosswalk.csv", dtype=str, keep_default_na=False)
    xw = xw[xw["in_clean"].astype(str).str.lower().isin(["true", "1"])].set_index("adm2_geo_id")
    cm = adm2[["geo_id", "parent_id", "parent_id_raw", "parent_id_reason"]].drop_duplicates("geo_id").set_index("geo_id")
    common = cm.index.intersection(xw.index)
    xw_bad = 0
    for gid in common:
        xr = xw.loc[gid]
        mr = cm.loc[gid]
        if (str(mr["parent_id"]), str(mr["parent_id_raw"]), str(mr["parent_id_reason"])) != (
            str(xr["parent_id"]), str(xr["parent_id_raw"]), str(xr["match_status"])
        ):
            xw_bad += 1
    add("main_adm2_parent_agrees_with_crosswalk",
        bool(xw_bad == 0 and set(cm.index) == set(xw.index)),
        f"clean_adm2_units={len(cm)}; crosswalk_clean_units={len(xw)}; mismatches={xw_bad}; "
        f"only_main={len(set(cm.index)-set(xw.index))}; only_crosswalk={len(set(xw.index)-set(cm.index))}")
    # ---- 2023/24 extrapolation and BRA negative value checks ----
    late = main[main["year"].isin([2023, 2024])]
    late_non_down = late[~late["is_downscaled"]]
    late_ok = bool((late_non_down["status"] == "estimated_extrapolated").all()
                   and (late_non_down["status_group"] == "estimated").all()
                   and (late_non_down["is_estimate"] == True).all())
    add("main_2023_2024_non_downscaled_all_extrapolated", late_ok,
        f"rows_2023_2024={len(late)}; non_downscaled_rows={len(late_non_down)}; "
        f"status_counts={late_non_down['status'].value_counts().to_dict()}")
    reported_late = main[main["year"].isin([2023, 2024]) & main["status_group"].eq("reported")]
    add("main_2023_2024_no_reported_rows", len(reported_late) == 0, f"reported_rows={len(reported_late)}")
    return checks


def write_outputs(main: pd.DataFrame, dose: pd.DataFrame, base: Path, audit: dict) -> None:
    clean = base / "clean"
    clean.mkdir(parents=True, exist_ok=True)
    auxiliary = base / "auxiliary"
    auxiliary.mkdir(parents=True, exist_ok=True)
    out_main = clean / "kummu_2026_admin_gdp_pc.parquet"
    out_dose = auxiliary / "kummu_2026_dose_input_v2.11.parquet"
    main.to_parquet(out_main, index=False, compression="zstd")
    dose.to_parquet(out_dose, index=False, compression="zstd")

    val = base / "validation"
    val.mkdir(parents=True, exist_ok=True)
    checks = validate(main, dose, base, audit)
    (val / "validation_checks.json").write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding="utf-8")
    (val / "build_audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")

    # coverage tables
    cov = main.groupby(["level", "source_table"], as_index=False).agg(
        rows=("value", "size"), geo_units=("geo_id", "nunique"), countries=("iso3", "nunique"),
        year_min=("year", "min"), year_max=("year", "max"),
    )
    cov.to_csv(base / "metadata" / "coverage_main_by_level.csv", index=False, encoding="utf-8")
    cov2 = main.groupby(["level", "status", "status_group"], as_index=False).agg(
        rows=("value", "size"), geo_units=("geo_id", "nunique"), countries=("iso3", "nunique"),
    )
    cov2.to_csv(base / "metadata" / "coverage_main_by_status.csv", index=False, encoding="utf-8")
    cov3 = dose.groupby(["measure", "sector", "price", "status"], as_index=False).agg(
        rows=("value", "size"), geo_units=("geo_id", "nunique"), countries=("iso3", "nunique"),
        year_min=("year", "min"), year_max=("year", "max"),
    )
    cov3.to_csv(base / "metadata" / "coverage_dose.csv", index=False, encoding="utf-8")
    # country-level coverage compact
    cov4 = main.groupby(["level", "iso3", "country_name"], as_index=False).agg(
        geo_units=("geo_id", "nunique"), year_min=("year", "min"), year_max=("year", "max"),
        rows=("value", "size"),
    )
    cov4.to_csv(base / "metadata" / "coverage_main_by_country.csv", index=False, encoding="utf-8")

    # checksums
    def sha256(p: Path) -> str:
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()

    manifest = []
    for p in [out_main, out_dose]:
        manifest.append({"file": str(p.relative_to(base)).replace("\\", "/"), "bytes": p.stat().st_size, "sha256": sha256(p),
                         "rows": int(len(main if p == out_main else dose)),
                         "role": ("main_standard_clean_table" if p == out_main else "auxiliary_upstream_evidence_not_in_clean")})
    (base / "metadata" / "clean_manifest.json").write_text(
        json.dumps({"files": manifest, "validated_at_utc": pd.Timestamp.utcnow().isoformat()}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(json.dumps({"main_rows": len(main), "dose_rows": len(dose), "main_cols": list(main.columns),
                      "checks_failed": [k for k, v in checks.items() if not v["passed"]]}, ensure_ascii=False, indent=2))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    args = ap.parse_args()
    base = Path(args.base).resolve()
    repo = Path(__file__).resolve().parents[2]
    if base == repo or repo in base.parents:
        raise ValueError("Working directory must be outside the code repository")
    main_df, audit_main = build_main(base)
    dose_df, audit_dose = build_dose(base)
    audit = {"main": audit_main, "dose": audit_dose}
    write_outputs(main_df, dose_df, base, audit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
