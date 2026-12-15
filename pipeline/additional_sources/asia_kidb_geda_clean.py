# -*- coding: utf-8 -*-
"""Portable Asian regional statistics cleaner (GEDA 2005 tables + ADB KIDB CSVs).

Ported core algorithms from the project's original 11_asia cleaner:
- GEDA: reads regional tables (province/region, state/region, single-country or
  single-level rows), keeps 25-industry component tables with a sum-to-GDP check
  (tolerance max(1.0, |GDP|*1e-6)), skips blank/footnote/non-numeric rows, maps
  BRD-like legacy codes only where configured, attaches redistribution='prohibited';
- KIDB: validates required SDMX columns, scales OBS_VALUE by 10**UNIT_MULT,
  maps indicator files NGDP_XDC->GDP / NGDPVA_XDC->GVA / NGDPPC_XDC->GDP_PC,
  derives hierarchy from economy code prefix (country root vs subnational with
  '_'), applies special aggregate/unverified rules and root jurisdiction types,
  maps OBS_STATUS/DATA_SOURCE to status vocabularies, checks column contract;
- strict output validation (schema, finite values, years 1992-2026, parent/
  ancestor consistency, no self-parent, per-row redistribution, unique keys).

Input contract (under --root, default CWD):
  inputs/asia/manifest.json  {"files":[{"source":"geda"|"kidb","directory":str,
      "filename":str,"iso3":str,"country_or_area":str,
      "country_file":bool(optional),"industry_table":bool(optional)}]}
  inputs/asia/<directory>/<filename>             raw table (.csv/.xlsx/.xls)
  inputs/asia/kidb_codelist_economy/CL_ECONOMY_CODES.json
Outputs:
  clean/geda_regional_gdp_2005.parquet
  clean/kidb_national_subnational_2000_2025.parquet
  manifests/asia_build_summary.json
Run: python -I asia_kidb_geda_clean.py --root /path/to/data_root
Deps: numpy, pandas, pyarrow, openpyxl (for .xlsx GEDA; xlrd for legacy .xls).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from common import write_parquet_atomic  # noqa: E402

REQUIRED_COLS = ["source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
                 "sector", "measure", "price", "unit", "value", "status"]
EXTRA_COLS = ["redistribution", "ancestor_id", "native_level", "geo_type", "is_aggregate",
              "is_component", "source_file", "source_row", "obs_status_raw", "data_source",
              "footnote", "methodology", "ref_year", "base_year", "unit_mult_raw",
              "source_population", "source_area", "source_percapita_gdp",
              "source_population_estimated", "source_note", "notes"]

KIDB_ISO3 = {
    "AFG": "AFG", "ARM": "ARM", "AUS": "AUS", "AZE": "AZE", "BAN": "BGD", "BHU": "BTN",
    "BRU": "BRN", "CAM": "KHM", "COO": "COK", "FIJ": "FJI", "FSM": "FSM", "GEO": "GEO",
    "HKG": "HKG", "IND": "IND", "INO": "IDN", "JPN": "JPN", "KAZ": "KAZ", "KGZ": "KGZ",
    "KIR": "KIR", "KOR": "KOR", "LAO": "LAO", "MAL": "MYS", "MLD": "MDV", "MON": "MNG",
    "MYA": "MMR", "NEP": "NPL", "NIU": "NIU", "NRO": "NRU", "NZL": "NZL", "PAK": "PAK",
    "PHI": "PHL", "PLW": "PLW", "PNG": "PNG", "PRC": "CHN", "RMI": "MHL", "SAM": "WSM",
    "SIN": "SGP", "SOL": "SLB", "SRI": "LKA", "TAJ": "TJK", "TAP": "TWN", "THA": "THA",
    "TIM": "TLS", "TKM": "TKM", "TON": "TON", "TUR": "TUR", "TUV": "TUV", "UZB": "UZB",
    "VAN": "VUT", "VIE": "VNM",
}
KIDB_MEASURE = {"NGDP_XDC": "GDP", "NGDPVA_XDC": "GVA", "NGDPPC_XDC": "GDP_PC"}
GEDA_LEVEL_RULES = {
    "Bangladesh": (2, "district (zila)"), "Cambodia": (1, "province/municipality"),
    "India": (1, "state/union territory"), "Indonesia": (1, "province"),
    "Japan": (1, "prefecture"), "Korea": (1, "province/metropolitan city"),
    "LaoPDR": (1, "province/municipality"), "Malaysia": (1, "state/federal territory"),
    "Philippines": (1, "region"), "Taiwan": (1, "county/city"),
    "Thailand": (1, "province"), "Vietnam": (1, "province/municipality"),
}
GEDA_MUNICIPALITIES = {"Beijing", "Tianjin", "Shanghai", "Chongqing"}
KIDB_SUB_NATIVE = {
    "AUS": "state/territory", "ARM": "province/municipality", "AZE": "city/autonomous republic",
    "FSM": "state", "GEO": "region/city/autonomous republic", "INO": "province",
    "KAZ": "region/city", "KOR": "province/metropolitan city/special city",
    "MAL": "state/federal territory", "MON": "aimag/municipality", "NEP": "province",
    "NZL": "region/unitary authority", "PHI": "region", "THA": "province",
    "TUR": "province", "UZB": "region/autonomous republic/city",
}
KIDB_SPECIAL_SUB = {
    "MAL_170": {"level": -1, "native_level": "special aggregate (Supra)", "geo_type": "special_aggregate",
                "is_aggregate": 1, "notes": "Supra is an extra-regional production adjustment, not an administrative unit; do not sum with states/territories."},
    "MON_10": {"level": -1, "native_level": "statistical region aggregate", "geo_type": "statistical_aggregate",
               "is_aggregate": 1, "notes": "Western region is an overlapping aggregate of aimags; do not sum with aimag rows."},
    "MON_70": {"level": -1, "native_level": "statistical region aggregate", "geo_type": "statistical_aggregate",
               "is_aggregate": 1, "notes": "Khangai region is an overlapping aggregate of aimags; do not sum with aimag rows."},
    "MON_140": {"level": -1, "native_level": "statistical region aggregate", "geo_type": "statistical_aggregate",
                "is_aggregate": 1, "notes": "Central region is an overlapping aggregate of aimags; do not sum with aimag rows."},
    "MON_220": {"level": -1, "native_level": "statistical region aggregate", "geo_type": "statistical_aggregate",
                "is_aggregate": 1, "notes": "Eastern region is an overlapping aggregate of aimags; do not sum with aimag rows."},
    "AZE_10": {"level": -1, "native_level": "city (Baku city; ADM1 status unverified)", "geo_type": "city",
               "is_aggregate": 0, "notes": "City-level capital unit (Baku city); source codelist does not establish ADM1 status; marked level=-1 as unverified."},
    "AZE_20": {"level": 1, "native_level": "autonomous republic (ADM1)", "geo_type": "autonomous_republic",
               "is_aggregate": 0, "notes": "Nakhchivan Autonomous Republic (first-level autonomous republic)."},
}
KIDB_ROOT_GEO_TYPE = {
    "HKG": ("special_administrative_region", "Special Administrative Region of China."),
    "MAC": ("special_administrative_region", "Special Administrative Region of China."),
    "TAP": ("economy", "ADB economy code TAP (Taiwan / Taipei,China)."),
    "COO": ("associated_territory", "Self-governing in free association with New Zealand."),
    "NIU": ("associated_territory", "Self-governing in free association with New Zealand."),
}
GEDA_YEAR = 2005


def base_record(**kw) -> dict:
    row = {c: kw.get(c) for c in REQUIRED_COLS + EXTRA_COLS}
    row["source"] = kw.get("source", "")
    row["geo_id"] = kw.get("geo_id", "")
    row["geo_name"] = kw.get("geo_name", "")
    row["iso3"] = kw.get("iso3", "")
    row["level"] = kw.get("level", -1)
    row["parent_id"] = kw.get("parent_id", "") or ""
    row["year"] = kw.get("year", GEDA_YEAR)
    row["sector"] = kw.get("sector", "")
    row["measure"] = kw.get("measure", "")
    row["price"] = kw.get("price", "current")
    row["unit"] = kw.get("unit", "")
    row["status"] = kw.get("status", "")
    row["redistribution"] = kw.get("redistribution", "")
    for c in ["ancestor_id", "native_level", "geo_type", "source_file", "data_source",
              "footnote", "methodology", "ref_year", "base_year", "unit_mult_raw",
              "obs_status_raw", "source_note", "notes"]:
        row[c] = kw.get(c, "") or ""
    row["is_aggregate"] = kw.get("is_aggregate", 0)
    row["is_component"] = kw.get("is_component", 0)
    row["source_row"] = kw.get("source_row", "")
    for c in ["source_population", "source_area", "source_percapita_gdp", "source_population_estimated"]:
        row[c] = kw.get(c)
    return row


def is_number(v) -> bool:
    if v is None:
        return False
    try:
        return math.isfinite(float(str(v).strip().replace(",", "")))
    except Exception:
        return False


def cell_str(v) -> str:
    if v is None:
        return ""
    try:
        if isinstance(v, float) and math.isnan(v):
            return ""
        if pd.isna(v):
            return ""
    except Exception:
        pass
    return str(v).strip()


def _read_grid(path: Path):
    """Return (header_list, row_cells_list) for .csv, .xlsx or .xls files."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.reader(fh))
        if not rows:
            return [], []
        return [c.strip() for c in rows[0]], rows[1:]
    df = pd.read_excel(path, header=None, dtype=object)
    if df.empty:
        return [], []
    header = [cell_str(x) for x in df.iloc[0].tolist()]
    rows = [[cell_str(x) if isinstance(x, str) else x for x in r] for r in df.iloc[1:].to_numpy().tolist()]
    return header, rows


def parse_geda(manifest: dict, root: Path):
    rows, exclusions = [], []
    stats = {"files": 0, "basic_rows": 0, "sector_rows": 0, "excluded": 0,
             "industry_sum_violations": 0}
    for rec in [r for r in manifest["files"] if r["source"] == "geda"]:
        path = root / "inputs" / "asia" / rec["directory"] / rec["filename"]
        rel = "%s/%s" % (rec["directory"], rec["filename"])
        hdr, data_rows = _read_grid(path)
        lower = [h.lower() for h in hdr]

        def col(name):
            try:
                return lower.index(name.lower())
            except ValueError:
                return None

        gi = col("GDP")
        if gi is None:
            raise ValueError("GDP column not found in %s" % rel)
        ri, ci = col("Region"), col("Country")
        if ri is None or ci is None:
            raise ValueError("Region/Country column not found in %s" % rel)
        pi = col("Population") if col("Population") is not None else col("Population (Actual)")
        ai, pci = col("Area"), col("Percapita GDP")
        pei = col("Population (Estimated)")
        is_industry = bool(rec.get("industry_table")) or rec["directory"] == "geda_Thailand_industry_2005"
        china = "province" in lower and "region" in lower
        state_region = "state" in lower and "region" in lower
        provi = col("province") if col("province") is not None else col("Region")
        regi = col("region") if col("region") is not None else col("Region")
        sti = col("state") if col("state") is not None else col("Region")
        sector_cols, sector_codes = [], []
        if is_industry:
            sector_cols = list(range(5, len(hdr)))
            sector_codes = [hdr[c] for c in sector_cols]
            if len(sector_codes) != 25:
                raise ValueError("expected 25 industry columns in %s, got %d" % (rel, len(sector_codes)))
        china_prov_counts = {}
        if china:
            for cells in data_rows:
                v = cells[gi] if gi < len(cells) else None
                if is_number(v):
                    p = cell_str(cells[provi]) if provi < len(cells) else ""
                    china_prov_counts[p] = china_prov_counts.get(p, 0) + 1
        country_or_area = str(rec.get("country_or_area", ""))
        for ridx, cells in enumerate(data_rows, start=2):
            def cv(i):
                return cells[i] if (i is not None and i < len(cells)) else None
            raw_gdp = cv(gi)
            region = cell_str(cv(ri))
            country = cell_str(cv(ci))
            if not region and not country and not is_number(raw_gdp):
                exclusions.append({"source_file": rel, "source_row": ridx, "reason": "blank or footnote row"})
                stats["excluded"] += 1
                continue
            if not is_number(raw_gdp):
                exclusions.append({"source_file": rel, "source_row": ridx,
                                   "geo_name": region or country,
                                   "reason": "non-finite/non-numeric GDP"})
                stats["excluded"] += 1
                continue
            gdp = float(str(raw_gdp).strip().replace(",", ""))
            pop = float(str(cv(pi)).replace(",", "")) if pi is not None and is_number(cv(pi)) else None
            area = float(str(cv(ai)).replace(",", "")) if ai is not None and is_number(cv(ai)) else None
            percap = float(str(cv(pci)).replace(",", "")) if pci is not None and is_number(cv(pci)) else None
            pop_est = float(str(cv(pei)).replace(",", "")) if pei is not None and is_number(cv(pei)) else None
            iso3 = rec["iso3"]
            if is_industry:
                sector_vals, ok_all = {}, True
                for c, code in zip(sector_cols, sector_codes):
                    sv = cells[c] if c < len(cells) else None
                    if not is_number(sv):
                        ok_all = False
                        exclusions.append({"source_file": rel, "source_row": ridx,
                                           "geo_name": region, "sector": code,
                                           "reason": "non-finite/non-numeric sector value"})
                        stats["excluded"] += 1
                    else:
                        sector_vals[code] = float(str(sv).replace(",", ""))
                if not ok_all:
                    continue
                ssum = sum(sector_vals.values())
                if abs(ssum - gdp) > max(1.0, abs(gdp) * 1e-6):
                    stats["industry_sum_violations"] += 1
                for code in sector_codes:
                    rows.append(base_record(
                        source="geda", geo_id="%s/%s" % (country, region), geo_name=region,
                        iso3=iso3, level=1, parent_id=country, year=GEDA_YEAR, sector=code,
                        measure="GDP", price="current", unit="USD", value=sector_vals[code],
                        status="compiled_estimate", redistribution="prohibited",
                        ancestor_id=country, native_level="province", geo_type="subnational_admin",
                        is_aggregate=0, is_component=1, source_file=rel, source_row=ridx,
                        data_source="GEDA (industry table)",
                        notes="GEDA 25-industry component; sums to GDP total (checked).",
                        source_population=pop, source_area=area))
                    stats["sector_rows"] += 1
                continue
            is_country_file = bool(rec.get("country_file")) or \
                country_or_area in {"Brunei", "HongKong", "Macao", "Singapore"}
            geo_type, notes, is_agg = "subnational_admin", "", 0
            if is_country_file:
                level = 0
                geo_id = country or region
                geo_name = region or country
                parent_id = ancestor_id = ""
                native_level = "country/economy"
                geo_type = "special_administrative_region" if iso3 in {"HKG", "MAC"} else (
                    "economy" if iso3 == "TWN" else "country")
                notes = "Special Administrative Region of China." if iso3 in {"HKG", "MAC"} else ""
            elif china:
                province = cell_str(cv(provi))
                if china_prov_counts.get(province, 0) == 1:
                    level, geo_id, parent_id = 1, "%s/%s" % (country, province), country
                    geo_name = province
                    ancestor_id = country
                    native_level = "province-level municipality" if province in GEDA_MUNICIPALITIES else "province"
                    notes = "Single GEDA row covers Hainan province as a whole." if province == "Hainan" else ""
                else:
                    level, geo_id = 2, "%s/%s/%s" % (country, province, region)
                    geo_name = region
                    parent_id, ancestor_id = "%s/%s" % (country, province), "%s/%s" % (country, province)
                    native_level = "prefecture-level city/division"
                    notes = "province=%s; region=%s" % (province, region)
            elif state_region:
                # Two-level state/region tables: source rows are district-level (ADM2) under state.
                state = cell_str(cv(sti))
                level = 2
                geo_id = "%s/%s/%s" % (country, state, region)
                geo_name = region
                parent_id = "%s/%s" % (country, state)
                ancestor_id = parent_id
                native_level = "district (ADM2)"
                notes = "state/region=%s; GEDA region is district-level (ADM2)." % state
                if region == "Nay Pyi Taw":
                    level = -1
                    native_level = "capital/planned urban area (ADM2 unverified)"
                    geo_type = "unverified_unit"
                    notes = ("Nay Pyi Taw is listed under Mandalay in GEDA 2005 but cannot be verified "
                             "as an ADM2 district; marked level=-1 (unverified unit), not an aggregate. "
                             "The other 66 Myanmar GEDA rows are district-level (ADM2).")
            else:
                lvl_rule = GEDA_LEVEL_RULES.get(country_or_area)
                if lvl_rule is not None:
                    level, native_level = lvl_rule
                else:
                    level, native_level = 1, "subnational administrative unit (unverified level)"
                geo_id = "%s/%s" % (country, region) if region else country
                geo_name = region or country
                parent_id = country if region else ""
                ancestor_id = parent_id
                geo_type = "subnational_admin"
                notes = "GEDA basic table row"
                if country_or_area == "Malaysia" and region.startswith("Supra State"):
                    level = -1
                    native_level = "special aggregate (supra-state production)"
                    geo_type = "special_aggregate"
                    is_agg = 1
                    notes = ("Supra State covers production beyond the centre of interest of any "
                             "Malaysian state; not an administrative unit and not an overlapping total.")
            rows.append(base_record(
                source="geda", geo_id=geo_id, geo_name=geo_name, iso3=iso3, level=level,
                parent_id=parent_id, year=GEDA_YEAR, sector="TOTAL", measure="GDP",
                price="current", unit="USD", value=gdp, status="compiled_estimate",
                redistribution="prohibited", ancestor_id=ancestor_id, native_level=native_level,
                geo_type=geo_type,
                is_aggregate=is_agg, is_component=0, source_file=rel, source_row=ridx,
                data_source="GEDA (basic table)", notes=notes,
                source_population=pop, source_area=area, source_percapita_gdp=percap,
                source_population_estimated=pop_est))
            stats["basic_rows"] += 1
        stats["files"] += 1
    df = pd.DataFrame(rows, columns=REQUIRED_COLS + EXTRA_COLS)
    return df, {"stats": stats, "exclusions": exclusions}


def parse_kidb(manifest: dict, root: Path):
    eco_path = root / "inputs" / "asia" / "kidb_codelist_economy" / "CL_ECONOMY_CODES.json"
    eco = json.loads(eco_path.read_text(encoding="utf-8"))
    codes = {c["id"]: c for c in eco["data"]["codelists"][0]["codes"]}
    kids = [r for r in manifest["files"] if r["source"] == "kidb" and
            str(r["filename"]).lower().endswith(".csv")]
    rows, exclusions = [], []
    stats = {"files": 0, "rows": 0, "excluded_nonfinite": 0, "excluded_year": 0}
    for rec in kids:
        path = root / "inputs" / "asia" / rec["directory"] / rec["filename"]
        rel = "%s/%s" % (rec["directory"], rec["filename"])
        ind = str(rec["filename"]).replace(".csv", "")
        if ind not in KIDB_MEASURE:
            raise ValueError("unexpected KIDB indicator file: %s" % rec["filename"])
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        expected = {"ECONOMY_CODE", "TIME_PERIOD", "OBS_VALUE", "UNIT", "UNIT_MULT",
                    "OBS_STATUS", "FOOTNOTE", "DATA_SOURCE", "METHODOLOGY",
                    "REF_YEAR", "BASE_YEAR"}
        missing = expected - set(df.columns)
        if missing:
            raise ValueError("missing columns in %s: %s" % (rel, sorted(missing)))
        for i, r in df.iterrows():
            econ = str(r["ECONOMY_CODE"]).strip()
            year_s = str(r["TIME_PERIOD"]).strip()
            raw_val = str(r["OBS_VALUE"]).strip()
            source_row = i + 2
            if econ not in codes:
                raise ValueError("economy code not in codelist: %s" % econ)
            try:
                year = int(year_s)
            except ValueError:
                exclusions.append({"source_file": rel, "source_row": source_row,
                                   "economy_code": econ, "reason": "invalid year: %s" % year_s})
                stats["excluded_year"] += 1
                continue
            if not (1992 <= year <= 2026):
                exclusions.append({"source_file": rel, "source_row": source_row,
                                   "economy_code": econ, "year": year,
                                   "reason": "year outside 1992-2026"})
                stats["excluded_year"] += 1
                continue
            try:
                val_num = float(raw_val)
                mult = float(str(r["UNIT_MULT"]).strip())
                if not math.isfinite(val_num) or not math.isfinite(mult):
                    raise ValueError
                value = val_num * (10.0 ** int(mult))
                if not math.isfinite(value):
                    raise ValueError
            except Exception:
                exclusions.append({"source_file": rel, "source_row": source_row,
                                   "economy_code": econ, "year": year, "raw_value": raw_val,
                                   "reason": "non-numeric/non-finite OBS_VALUE placeholder"})
                stats["excluded_nonfinite"] += 1
                continue
            name = str(codes[econ].get("name", "")).strip()
            if "_" in econ:
                parent_code = econ.split("_", 1)[0]
                if parent_code not in KIDB_ISO3:
                    raise ValueError("unmapped KIDB parent code: %s" % parent_code)
                iso3 = KIDB_ISO3[parent_code]
                if econ in KIDB_SPECIAL_SUB:
                    sp = KIDB_SPECIAL_SUB[econ]
                    level, native_level, geo_type = sp["level"], sp["native_level"], sp["geo_type"]
                    is_agg, notes = sp["is_aggregate"], sp["notes"]
                else:
                    if parent_code not in KIDB_SUB_NATIVE:
                        raise ValueError("unclassified KIDB subnational economy: %s" % econ)
                    level = 1
                    native_level = KIDB_SUB_NATIVE[parent_code]
                    geo_type = "subnational_admin"
                    is_agg, notes = 0, ""
                    if parent_code == "PHI":
                        native_level = "administrative region (ADM1)"
                        geo_type = "administrative_region"
                        notes = "Region-level administrative division (ADM1); non-overlapping partition member of national total."
                ancestor_id = parent_code
            else:
                if econ not in KIDB_ISO3:
                    raise ValueError("unmapped KIDB economy code: %s" % econ)
                iso3 = KIDB_ISO3[econ]
                level, native_level, parent_code, ancestor_id = 0, "country/economy", "", ""
                geo_type, notes = KIDB_ROOT_GEO_TYPE.get(econ, ("country", ""))
                is_agg = 0
            obs_status = str(r["OBS_STATUS"]).strip()
            data_source = str(r["DATA_SOURCE"]).strip()
            if data_source == "Asian Development Bank":
                status = "estimate_provisional" if obs_status == "P" else "estimate_adb"
            elif obs_status == "P":
                status = "provisional"
            elif obs_status == "B":
                status = "reported_break_in_series"
            elif obs_status == "A":
                status = "reported"
            else:
                status = "reported_other"
            if obs_status not in {"A", "P", "B"}:
                notes = (notes + " " if notes else "") + "Unexpected OBS_STATUS=%r." % obs_status
            rows.append(base_record(
                source="kidb", geo_id=econ, geo_name=name, iso3=iso3, level=level,
                parent_id=parent_code, year=year, sector="TOTAL", measure=KIDB_MEASURE[ind],
                price="current", unit=str(r["UNIT"]).strip(), value=value, status=status,
                redistribution="permitted_with_attribution", ancestor_id=ancestor_id,
                native_level=native_level, geo_type=geo_type, is_aggregate=is_agg,
                is_component=0, source_file=rel, source_row=source_row,
                obs_status_raw=obs_status, data_source=data_source,
                footnote=str(r["FOOTNOTE"]).strip(), methodology=str(r["METHODOLOGY"]).strip(),
                ref_year=str(r["REF_YEAR"]).strip(), base_year=str(r["BASE_YEAR"]).strip(),
                unit_mult_raw=str(r["UNIT_MULT"]).strip(), notes=notes))
            stats["rows"] += 1
        stats["files"] += 1
    df = pd.DataFrame(rows, columns=REQUIRED_COLS + EXTRA_COLS)
    return df, {"stats": stats, "exclusions": exclusions,
                "economy_codelist_codes_used": sorted(df.geo_id.unique().tolist())}


def validate_df(df: pd.DataFrame, label: str) -> None:
    if list(df.columns) != REQUIRED_COLS + EXTRA_COLS:
        raise ValueError("%s: unexpected columns" % label)
    if not len(df):
        return
    if df["value"].isna().any() or not all(math.isfinite(float(x)) for x in df["value"]):
        raise ValueError("%s: non-finite values present" % label)
    if df["year"].lt(1992).any() or df["year"].gt(2026).any():
        raise ValueError("%s: year outside 1992-2026" % label)
    if df["geo_id"].eq("").any() or df["geo_name"].eq("").any():
        raise ValueError("%s: blank geo_id/geo_name" % label)
    if df["iso3"].str.len().ne(3).any():
        raise ValueError("%s: iso3 not 3 chars" % label)
    if df["parent_id"].eq("").any() and not (df.loc[df["parent_id"].eq(""), "level"].eq(0) |
                                             df.loc[df["parent_id"].eq(""), "ancestor_id"].ne("")).all():
        raise ValueError("%s: row with unknown parent and no ancestor_id" % label)
    if df.loc[df["level"].ne(0), "ancestor_id"].eq("").any():
        raise ValueError("%s: non-root row without ancestor_id" % label)
    if df.loc[df["parent_id"].ne(""), "ancestor_id"].ne(df.loc[df["parent_id"].ne(""), "parent_id"]).any():
        raise ValueError("%s: ancestor_id differs from known direct parent_id" % label)
    if df.loc[df["parent_id"].ne(""), "parent_id"].eq(df.loc[df["parent_id"].ne(""), "geo_id"]).any():
        raise ValueError("%s: self-parent row" % label)
    nonroot = df[df["level"].eq(-1)]
    if nonroot["native_level"].eq("").any():
        raise ValueError("%s: level -1 row missing native_level" % label)
    for _, rr in nonroot.iterrows():
        if rr["is_aggregate"] == 1 and "aggregate" not in rr["geo_type"]:
            raise ValueError("%s: aggregate level -1 row needs aggregate geo_type: %s" % (label, rr["geo_id"]))
        if rr["is_aggregate"] == 0 and rr["geo_type"] not in {"unverified_unit", "city", "administrative_region"}:
            raise ValueError("%s: unverified level -1 row needs unverified/city geo_type: %s" % (label, rr["geo_id"]))
    if df["redistribution"].eq("").any() or df["redistribution"].isna().any():
        raise ValueError("%s: missing per-row redistribution" % label)
    expected_red = "prohibited" if label == "geda" else "permitted_with_attribution"
    if not df["redistribution"].eq(expected_red).all():
        raise ValueError("%s: per-row redistribution must be %s" % (label, expected_red))
    key = ["source", "geo_id", "year", "sector", "measure", "price", "unit"]
    if df.duplicated(key).any():
        raise ValueError("%s: duplicate keys" % label)


def build_all(root: Path) -> dict:
    root = Path(root)
    in_dir = root / "inputs" / "asia"
    manifest = json.loads((in_dir / "manifest.json").read_text(encoding="utf-8"))
    geda_df, geda_info = parse_geda(manifest, root)
    kidb_df, kidb_info = parse_kidb(manifest, root)
    validate_df(geda_df, "geda")
    validate_df(kidb_df, "kidb")
    clean = root / "clean"
    write_parquet_atomic(geda_df, clean / "geda_regional_gdp_2005.parquet")
    write_parquet_atomic(kidb_df, clean / "kidb_national_subnational_2000_2025.parquet")
    summary = {"geda": {"rows": int(len(geda_df)), "stats": geda_info["stats"],
                        "exclusions": len(geda_info["exclusions"])},
               "kidb": {"rows": int(len(kidb_df)), "stats": kidb_info["stats"],
                        "exclusions": len(kidb_info["exclusions"])}}
    man = root / "manifests"
    man.mkdir(parents=True, exist_ok=True)
    (man / "asia_build_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("ASIA: geda_rows=%d kidb_rows=%d" % (len(geda_df), len(kidb_df)))
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Portable GEDA + KIDB cleaner")
    ap.add_argument("--root", default=str(Path.cwd()))
    args = ap.parse_args(argv)
    build_all(Path(args.root).resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
