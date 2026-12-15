#!/usr/bin/env python
"""Normalize DOSE v2.18 and GSM-GDP v1.0 into one standard long panel.

Rules enforced here:
* DOSE v2.18 is the only DOSE version entering clean data; v2.10 is retained only
  for provenance/version comparison in manifests.
* Years are restricted to 1992+ (DOSE ends in 2020; GSM-GDP covers 2001-2025).
* DOSE total `grp_lcu` is the only reported aggregate amount. Per-capita values
  are never relabelled as reported totals.
* DOSE sector amounts in current LCU are explicitly derived as same-year
  `sector_grp_pc_lcu * pop`; the original population is retained. The reported
  total is never balanced to the per-capita total or sector sum.
* GSM-GDP only supplies per-capita values. Its `filled` series is used once per
  region-year-indicator: observed where available, model-predicted otherwise.
  Raw observed/predicted/filled columns are kept without double-counting rows.
* `level` is 1 only when the unit can be tied to a GADM level-1 code or a
  standard DOSE GADM-style code in a non-exception country. Custom IDs (>=100),
  DOSE Table 4 exceptions, and otherwise unverified units get level -1 plus a
  native_level/evidence string.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pycountry

REPO = Path(__file__).resolve().parents[2]
DOWNLOADS = CLEAN = MANIFESTS = EXTRACTED = None


def configure(base: Path) -> None:
    global DOWNLOADS, CLEAN, MANIFESTS, EXTRACTED
    base = base.resolve()
    if base == REPO or REPO in base.parents:
        raise ValueError("working directory must be outside the repository")
    DOWNLOADS = base / "downloads"
    CLEAN = base / "clean"
    MANIFESTS = base / "manifests"
    EXTRACTED = base / "extracted"

DOSE_DOI = "10.5281/zenodo.24525752"
DOSE_URL = "https://doi.org/10.5281/zenodo.24525752"
GSM_DOI = "10.5281/zenodo.25039427"
GSM_URL = "https://doi.org/10.5281/zenodo.25039427"
LICENSE = "CC-BY-4.0"

# Two DOSE constant-2015 USD conversion paths must be distinct in the standard
# (source, geo_id, year, sector, measure, price, unit) key, not only in series_id.
PRICE_CONST_2015 = "constant_2015"
PRICE_EQ1_USD_2015 = "constant_2015_USD_USdeflator"
PRICE_EQ2_USD_2015 = "constant_2015_USD_nationaldeflator_fx2015"

# Review thresholds used for the per-geo-year exception register.
TOTAL_GAP_PCT_THRESHOLD = 10.0          # flagged if |grp_lcu - grp_pc_lcu*pop| / grp_lcu * 100 > 10
SECTOR_SUM_GAP_PCT_THRESHOLD = 10.0     # flagged if |A+I+S / total_pc - 1| * 100 > 10
SECTOR_SUM_EXTREME_LOW = 0.5            # extreme if sum/total < 0.5
SECTOR_SUM_EXTREME_HIGH = 2.0           # extreme if sum/total > 2.0

DOSE_EXCEPTIONS = {"BHS", "KAZ", "MKD", "MAR", "NPL", "PHL", "PRT", "LKA", "KEN", "TZA", "VNM"}

# GADM 3.6 TYPE_1 values that are statistical, non-administrative, or grouped units.
NON_ADMIN_TYPE_KEYWORDS = (
    "statistic", "water body", "national park", "group of islands", "island group",
    "outer islands", "reef", "sovereign base area", "dependency",
)

SECTOR_LABELS = {
    "TOTAL": "Total economy",
    "A": "Agriculture (ISIC A: 01-03)",
    "I": "Manufacturing/industry (ISIC B-F: 05-43)",
    "S": "Services (ISIC G-U: 45-99)",
}
SECTOR_DEFS = {
    "TOTAL": "Aggregate gross regional product/output.",
    "A": "DOSE Table 2: ISIC A 01-03, agriculture/forestry/fishing.",
    "I": "DOSE Table 2: ISIC B-F 05-43 (mining, manufacturing, electricity/gas/water, construction), aggregated and labelled Manufacturing/industry in DOSE. Not manufacturing-only.",
    "S": "DOSE Table 2: ISIC G-U 45-99, services.",
}

COLS = [
    # Required standard fields first, in the requested order.
    "source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
    "sector", "measure", "price", "unit", "value", "status",
    # Provenance and QA extras.
    "source_version", "source_url", "license",
    "geo_name_source", "gadm_name", "native_iso3", "iso3_status",
    "native_level", "geo_level_evidence", "parent_name",
    "sector_label", "sector_definition", "measure_note",
    "price_method", "unit_note",
    "raw_value", "raw_unit", "raw_to_value_multiplier",
    "status_detail", "series_id", "native_variable",
    "review_status", "direct_report_ok", "issue_codes", "issue_class",
    "value_error_confirmed", "geo_year_exception_codes", "source_lineage",
    "is_derived", "derivation", "amount_basis",
    "population", "population_denominator_used", "per_capita_source_value",
    "total_from_pc_times_pop", "total_reported_minus_pc_times_pop", "total_reported_to_pc_times_pop",
    "struct_change", "fx_dec", "deflator_2015",
    "gsm_source_flag", "value_observed", "value_predicted", "value_filled",
    "prediction_interval_low_90", "prediction_interval_high_90", "backtransform_scheme",
    "model_prediction_used",
]


def log(*args):
    print(*args, flush=True)


def load_iso3():
    valid = {c.alpha_3 for c in pycountry.countries}
    return valid


def load_gid_lookup():
    """Optional authoritative GADM 3.6 level-1 registry extracted from the GSM archive."""
    p = EXTRACTED / "gid_lookup.csv"
    if not p.exists():
        return None
    d = pd.read_csv(p, dtype=str, keep_default_na=False)
    need = {"GID_0", "GID_1", "NAME_1", "TYPE_1"}
    if not need.issubset(d.columns):
        raise ValueError(f"gid_lookup.csv missing columns: {need - set(d.columns)}")
    if "HASC_1" not in d.columns:
        d["HASC_1"] = ""
    if "NAME_0" not in d.columns:
        d["NAME_0"] = ""
    d["GID_1"] = d["GID_1"].str.strip()
    d["GID_0"] = d["GID_0"].str.strip()
    d = d[d["GID_1"] != ""].drop_duplicates("GID_1", keep="first")
    return d.set_index("GID_1", drop=False)


def registry_classification(gid1, lookup):
    """Classify a GADM 3.6 GID_1 match using TYPE_1/HASC_1 evidence."""
    row = lookup.loc[gid1]
    typ = str(row.get("TYPE_1") or "").strip()
    hasc = str(row.get("HASC_1") or "").strip()
    low = typ.lower()
    if not typ:
        return (-1, "type_missing",
                "GID_1 matched GADM 3.6 but TYPE_1 is empty; administrative level not confirmed.")
    if any(k in low for k in NON_ADMIN_TYPE_KEYWORDS):
        return (-1, typ,
                f"GID_1 matched GADM 3.6 but TYPE_1='{typ}' denotes a statistical, non-administrative, or grouped unit; not confirmed as official ADM1.")
    if hasc:
        return (1, typ, f"GID_1 matched GADM 3.6 level-1 registry; TYPE_1={typ}; HASC_1={hasc}.")
    return (1, typ, f"GID_1 matched GADM 3.6 level-1 registry; TYPE_1={typ}; HASC_1 absent, but the GADM registry assigns this unit to level 1.")


def classify_geo_dose(gid0, gid1, lookup):
    suffix = None
    m = re.match(r"^[A-Z]{3}\.(\d+)_1$", str(gid1))
    if m:
        suffix = int(m.group(1))
    custom = suffix is not None and suffix >= 100
    prefix_ok = str(gid1).startswith(str(gid0) + ".")
    in_reg = bool(lookup is not None and gid1 in lookup.index)

    if custom:
        return (-1, "custom_DOSE_GID_1_100plus",
                "Custom non-GADM GID_1 (>=100); DOSE Table 4/change notes identify merged, statistical, historical, or boundary-adjusted units. Level not confirmed as official ADM1.")
    if not prefix_ok:
        return (-1, "legacy_aggregate_nonmatching_prefix",
                "GID_1 does not use the GID_0 prefix (legacy ANT/BES aggregate); level not confirmed.")
    if gid0 == "PRT":
        return (-1, "DOSE_Table4_PRT_NUTS3_statistical",
                "DOSE Table 4 identifies Portugal as an exception. Source units are NUTS3-style statistical regions; numeric GID_1 values collide with GADM district IDs while names/boundaries differ (e.g. Regiao de Aveiro vs Aveiro district). Not confirmed as official ADM1.")
    if lookup is not None:
        if in_reg:
            return registry_classification(gid1, lookup)
        return (-1, "not_in_GADM36_level1_registry",
                "Not found in the GADM 3.6 level-1 registry; DOSE Table 4 or custom source identity prevents formal ADM1 confirmation.")
    # Fallback only if the optional GADM registry was not available.
    if gid0 in DOSE_EXCEPTIONS:
        return (-1, "DOSE_Table4_exception_unverified",
                "Country is a DOSE Table 4 exception (merged/statistical/alternative spatial units); ADM1 not confirmed without registry.")
    return (1, "GADM_ADM1_style",
            "Standard numeric DOSE GID_1 (<100), GID_0 prefix matches, and country is not a DOSE Table 4 exception.")


def classify_geo_gsm(gid0, gid1, lookup):
    suffix = None
    m = re.match(r"^[A-Z]{3}\.(\d+)_1$", str(gid1))
    if m:
        suffix = int(m.group(1))
    custom = suffix is not None and suffix >= 100
    in_reg = bool(lookup is not None and gid1 in lookup.index)
    if custom:
        return (-1, "custom_GID_1_100plus",
                "Custom GID_1 (>=100) carried in GSM-GDP; not a standard GADM level-1 identifier. Level not confirmed.")
    if lookup is not None:
        if in_reg:
            return registry_classification(gid1, lookup)
        return (-1, "not_in_GADM36_level1_registry",
                "GID_1 not found in GADM 3.6 level-1 registry; administrative level unverified.")
    return (-1, "GADM_style_level_unverified",
            "GADM-style GID_1, but the GADM 3.6 registry lookup was unavailable at build time; level not confirmed.")


def gsm_lookup_name(lookup, gid1, gid0, fallback_dose_names, fallback_dose_country):
    if lookup is not None and gid1 in lookup.index:
        r = lookup.loc[gid1]
        return (str(r.get("NAME_1") or gid1), str(r.get("NAME_0") or fallback_dose_country.get(gid0, gid0)))
    if gid1 in fallback_dose_names:
        return (fallback_dose_names[gid1], fallback_dose_country.get(gid0, gid0))
    return (gid1, fallback_dose_country.get(gid0, gid0))


def prepare_dose():
    path = DOWNLOADS / "dose_v2.18_csv" / "DOSE_V2.18.csv"
    d = pd.read_csv(path, dtype={"GID_0": str, "GID_1": str}, low_memory=False)
    d = d[d["year"] >= 1992].copy()
    return d


def build_dose(d, lookup, valid_iso3):
    # Normalise the isolated Kyrgyzstan million-LCU anomaly before building rows.
    has_total = d["grp_lcu"].notna() & d["grp_pc_lcu"].notna() & d["pop"].notna()
    ratio = pd.Series(np.nan, index=d.index, dtype="float64")
    ratio.loc[has_total] = (d.loc[has_total, "grp_pc_lcu"] * d.loc[has_total, "pop"]) / d.loc[has_total, "grp_lcu"]
    million_anomaly = has_total & (ratio > 1e5) & (ratio < 1e7) & (
        ((d["grp_lcu"] * 1e6) - d["grp_pc_lcu"] * d["pop"]).abs() / (d["grp_pc_lcu"] * d["pop"]) < 0.02
    )

    geo_info = {}
    for gid0, gid1, region, country in d[["GID_0", "GID_1", "region", "country"]].drop_duplicates("GID_1").itertuples(index=False):
        level, native_level, evidence = classify_geo_dose(gid0, gid1, lookup)
        name = region
        name_source = region
        gadm_name = ""
        if lookup is not None and gid1 in lookup.index:
            gadm_name = str(lookup.loc[gid1].get("NAME_1") or "")
        iso = gid0 if gid0 in valid_iso3 else ""
        geo_info[gid1] = dict(
            geo_name=name, geo_name_source=name_source, gadm_name=gadm_name, iso3=iso, native_iso3=gid0,
            iso3_status="current_ISO3" if iso else "noncurrent_or_nonISO_GID0",
            level=level, native_level=native_level, geo_level_evidence=evidence,
            parent_id=gid0, parent_name=country,
        )
    gi = pd.DataFrame.from_dict(geo_info, orient="index")
    base = d.merge(gi, left_on="GID_1", right_index=True, how="left", validate="many_to_one")

    base["dose_population"] = base["pop"]
    base["dose_fx_dec"] = base["fx_dec"]
    base["dose_deflator_2015"] = base["deflator_2015"]
    base["value_multiplier_for_grp_lcu"] = np.where(million_anomaly, 1e6, 1.0)

    # total current-LCU diagnostic, on the normalised amount scale
    base["grp_lcu_value"] = np.where(million_anomaly, base["grp_lcu"] * 1e6, base["grp_lcu"])
    base["grp_lcu_raw_unit"] = np.where(million_anomaly, "million_LCU", "LCU")
    base["total_from_pc_times_pop"] = np.where(
        base["grp_pc_lcu"].notna() & base["pop"].notna(),
        base["grp_pc_lcu"] * base["pop"], np.nan)
    base["total_reported_minus_pc_times_pop"] = base["grp_lcu_value"] - base["total_from_pc_times_pop"]
    base["total_reported_to_pc_times_pop"] = base["grp_lcu_value"] / base["total_from_pc_times_pop"]

    out = []
    def add_series(var, sector, measure, price, unit, series_id, price_method, measure_note, sector_def=None, sector_label=None):
        v = base.loc[base[var].notna()].copy()
        n = len(v)
        frame = pd.DataFrame(index=v.index)
        frame["source"] = "DOSE"
        frame["source_version"] = "2.18"
        frame["source_url"] = DOSE_URL
        frame["license"] = LICENSE
        frame["geo_id"] = v["GID_1"].astype(str)
        frame["geo_name"] = v["geo_name"]
        frame["geo_name_source"] = v["geo_name_source"]
        frame["gadm_name"] = v["gadm_name"]
        frame["iso3"] = v["iso3"].fillna("")
        frame["native_iso3"] = v["native_iso3"]
        frame["iso3_status"] = v["iso3_status"]
        frame["level"] = v["level"].astype("int8")
        frame["native_level"] = v["native_level"]
        frame["geo_level_evidence"] = v["geo_level_evidence"]
        frame["parent_id"] = v["parent_id"]
        frame["parent_name"] = v["parent_name"]
        frame["year"] = v["year"].astype("int16")
        frame["sector"] = sector
        frame["sector_label"] = sector_label or SECTOR_LABELS[sector]
        frame["sector_definition"] = sector_def or SECTOR_DEFS[sector]
        frame["measure"] = measure
        frame["measure_note"] = measure_note
        frame["price"] = price
        frame["price_method"] = price_method
        frame["unit"] = unit
        frame["unit_note"] = "Values are in currency units (not millions). Local-currency series use national LCU in the observation year; USD series use USD."
        frame["value"] = v[var].astype("float64")
        frame["raw_value"] = v[var].astype("float64")
        frame["raw_unit"] = unit
        frame["raw_to_value_multiplier"] = 1.0
        frame["status"] = "compiled"
        frame["status_detail"] = "DOSE v2.18 harmonised reported subnational output; compiled from statistical sources by DOSE, not raw country crawl by this project."
        frame["series_id"] = f"DOSE:{series_id}"
        frame["native_variable"] = var
        frame["is_derived"] = False
        frame["derivation"] = ""
        frame["amount_basis"] = "reported_per_capita"
        frame["population"] = v["dose_population"]
        frame["population_denominator_used"] = np.nan
        frame["per_capita_source_value"] = np.nan
        frame["total_from_pc_times_pop"] = np.nan
        frame["total_reported_minus_pc_times_pop"] = np.nan
        frame["total_reported_to_pc_times_pop"] = np.nan
        frame["struct_change"] = v["StructChange"].astype("Int16")
        frame["fx_dec"] = v["dose_fx_dec"]
        frame["deflator_2015"] = v["dose_deflator_2015"]
        frame["gsm_source_flag"] = ""
        frame["value_observed"] = np.nan
        frame["value_predicted"] = np.nan
        frame["value_filled"] = np.nan
        frame["prediction_interval_low_90"] = np.nan
        frame["prediction_interval_high_90"] = np.nan
        frame["backtransform_scheme"] = ""
        frame["model_prediction_used"] = False
        out.append(frame)
        log(f"  DOSE {series_id}: {n} rows")

    # Total reported amount: the sole reported total series.
    v = base.loc[base["grp_lcu"].notna()].copy()
    frame = pd.DataFrame(index=v.index)
    frame["source"] = "DOSE"; frame["source_version"] = "2.18"; frame["source_url"] = DOSE_URL; frame["license"] = LICENSE
    frame["geo_id"] = v["GID_1"].astype(str); frame["geo_name"] = v["geo_name"]; frame["geo_name_source"] = v["geo_name_source"]; frame["gadm_name"] = v["gadm_name"]
    frame["iso3"] = v["iso3"].fillna(""); frame["native_iso3"] = v["native_iso3"]; frame["iso3_status"] = v["iso3_status"]
    frame["level"] = v["level"].astype("int8"); frame["native_level"] = v["native_level"]; frame["geo_level_evidence"] = v["geo_level_evidence"]
    frame["parent_id"] = v["parent_id"]; frame["parent_name"] = v["parent_name"]
    frame["year"] = v["year"].astype("int16"); frame["sector"] = "TOTAL"; frame["sector_label"] = SECTOR_LABELS["TOTAL"]; frame["sector_definition"] = SECTOR_DEFS["TOTAL"]
    frame["measure"] = "GDP"
    frame["measure_note"] = "Gross regional product (GRP); DOSE uses total GVA instead where GRP is unavailable in the raw source."
    frame["price"] = "current"
    frame["price_method"] = "Current market prices in national LCU; no deflation or FX conversion."
    frame["unit"] = "LCU"
    frame["unit_note"] = "Gross regional product in national LCU at current prices, currency units (not millions). Two KGZ regions (2006-2015 rows) are stored in million LCU in DOSE; they are multiplied by 1e6 here and raw_unit records million_LCU."
    frame["value"] = v["grp_lcu_value"].astype("float64")
    frame["raw_value"] = v["grp_lcu"].astype("float64")
    frame["raw_unit"] = v["grp_lcu_raw_unit"]
    frame["raw_to_value_multiplier"] = v["value_multiplier_for_grp_lcu"].astype("float64")
    frame["status"] = "compiled"
    frame["status_detail"] = "DOSE v2.18 reported aggregate GRP; isolated KGZ million-LCU scale anomaly normalised by 1e6 and retained in raw_value/raw_unit."
    frame["series_id"] = "DOSE:grp_lcu"
    frame["native_variable"] = "grp_lcu"
    frame["is_derived"] = False
    frame["derivation"] = ""
    frame["amount_basis"] = "reported_total_current_lcu"
    frame["population"] = v["dose_population"]
    frame["population_denominator_used"] = np.nan
    frame["per_capita_source_value"] = v["grp_pc_lcu"]
    frame["total_from_pc_times_pop"] = v["total_from_pc_times_pop"]
    frame["total_reported_minus_pc_times_pop"] = v["total_reported_minus_pc_times_pop"]
    frame["total_reported_to_pc_times_pop"] = v["total_reported_to_pc_times_pop"]
    frame["struct_change"] = v["StructChange"].astype("Int16")
    frame["fx_dec"] = v["dose_fx_dec"]; frame["deflator_2015"] = v["dose_deflator_2015"]
    frame["gsm_source_flag"] = ""; frame["value_observed"] = np.nan; frame["value_predicted"] = np.nan; frame["value_filled"] = np.nan
    frame["prediction_interval_low_90"] = np.nan; frame["prediction_interval_high_90"] = np.nan; frame["backtransform_scheme"] = ""
    frame["model_prediction_used"] = False
    out.append(frame)
    log(f"  DOSE grp_lcu: {len(frame)} rows")

    # Per-capita total and sector series.
    for var, sector, measure, price, unit, method in [
        ("grp_pc_lcu", "TOTAL", "GDP_PC", "current", "LCU_per_person", "Current market prices in national LCU per person."),
        ("grp_pc_usd", "TOTAL", "GDP_PC", "current", "USD_per_person", "Current market prices; current-year USD using World Bank DEC adjusted conversion factor (fx_dec in v2.18)."),
        ("grp_pc_lcu_2015", "TOTAL", "GDP_PC", PRICE_CONST_2015, "LCU_per_person", "Constant 2015 national LCU per person using World Bank national GDP deflator (2015=100)."),
        ("grp_pc_usd_2015", "TOTAL", "GDP_PC", PRICE_EQ1_USD_2015, "USD_per_person", "Eq.1: current LCU -> current USD using fx_dec, then US GDP deflator (2015=100)."),
        ("grp_pc_lcu2015_usd", "TOTAL", "GDP_PC", PRICE_EQ2_USD_2015, "USD_per_person", "Eq.2: national GDP deflator (2015=100) first, then convert with 2015 fx_dec."),
    ]:
        add_series(var, sector, measure, price, unit, var, method, "Aggregate gross regional product per capita.")

    for prefix, sector in [("ag", "A"), ("man", "I"), ("serv", "S")]:
        sec_def = SECTOR_DEFS[sector]
        sec_label = SECTOR_LABELS[sector]
        if prefix == "man":
            sec_label = "Manufacturing/industry (ISIC B-F whole group; DOSE label 'Manufacturing')"
        for var, price, unit, method in [
            (f"{prefix}_grp_pc_lcu", "current", "LCU_per_person", "Current market prices in national LCU per person."),
            (f"{prefix}_grp_pc_usd", "current", "USD_per_person", "Current market prices; current-year USD using fx_dec."),
            (f"{prefix}_grp_pc_lcu_2015", PRICE_CONST_2015, "LCU_per_person", "Constant 2015 national LCU per person using national GDP deflator (2015=100)."),
            (f"{prefix}_grp_pc_usd_2015", PRICE_EQ1_USD_2015, "USD_per_person", "Eq.1: current LCU -> current USD using fx_dec, then US GDP deflator (2015=100)."),
            (f"{prefix}_grp_pc_lcu2015_usd", PRICE_EQ2_USD_2015, "USD_per_person", "Eq.2: national GDP deflator (2015=100) first, then convert with 2015 fx_dec."),
        ]:
            add_series(var, sector, "GVA_PC", price, unit, var, method,
                       "Sectoral gross value added or gross regional product per capita (source: DOSE sectoral output; GVA used where GRP unavailable).",
                       sector_def=sec_def, sector_label=sec_label)

        # Explicitly derived sector amount in current LCU using same-year original population.
        pcvar = f"{prefix}_grp_pc_lcu"
        v = base.loc[base[pcvar].notna() & base["pop"].notna()].copy()
        frame = pd.DataFrame(index=v.index)
        frame["source"] = "DOSE"; frame["source_version"] = "2.18"; frame["source_url"] = DOSE_URL; frame["license"] = LICENSE
        frame["geo_id"] = v["GID_1"].astype(str); frame["geo_name"] = v["geo_name"]; frame["geo_name_source"] = v["geo_name_source"]; frame["gadm_name"] = v["gadm_name"]
        frame["iso3"] = v["iso3"].fillna(""); frame["native_iso3"] = v["native_iso3"]; frame["iso3_status"] = v["iso3_status"]
        frame["level"] = v["level"].astype("int8"); frame["native_level"] = v["native_level"]; frame["geo_level_evidence"] = v["geo_level_evidence"]
        frame["parent_id"] = v["parent_id"]; frame["parent_name"] = v["parent_name"]
        frame["year"] = v["year"].astype("int16"); frame["sector"] = sector; frame["sector_label"] = sec_label; frame["sector_definition"] = sec_def
        frame["measure"] = "GVA"
        frame["measure_note"] = "Derived sectoral amount = same-year sector per-capita current LCU * same-year DOSE population. Not a separately reported sector total."
        frame["price"] = "current"
        frame["price_method"] = "Current market prices in national LCU; arithmetic product of current-LCU sector per-capita and population."
        frame["unit"] = "LCU"
        frame["unit_note"] = "National LCU at current prices, currency units. Derived amount; not a reported total."
        frame["value"] = (v[pcvar] * v["pop"]).astype("float64")
        frame["raw_value"] = frame["value"]
        frame["raw_unit"] = "LCU"
        frame["raw_to_value_multiplier"] = 1.0
        frame["status"] = "derived_sector_amount"
        frame["status_detail"] = "Derived by this pipeline from DOSE compiled per-capita sector output and DOSE same-year population; not reported as a total by DOSE. Status is derived_sector_amount, not compiled/reported total."
        frame["series_id"] = f"DOSE:derived_{prefix}_total_lcu"
        frame["native_variable"] = f"{pcvar}*pop"
        frame["is_derived"] = True
        frame["derivation"] = f"value = {pcvar} * pop (same GID_1 and year)"
        frame["amount_basis"] = "derived_sector_amount_current_lcu"
        frame["population"] = v["pop"]
        frame["population_denominator_used"] = v["pop"]
        frame["per_capita_source_value"] = v[pcvar]
        frame["total_from_pc_times_pop"] = np.nan
        frame["total_reported_minus_pc_times_pop"] = np.nan
        frame["total_reported_to_pc_times_pop"] = np.nan
        frame["struct_change"] = v["StructChange"].astype("Int16")
        frame["fx_dec"] = v["dose_fx_dec"]; frame["deflator_2015"] = v["dose_deflator_2015"]
        frame["gsm_source_flag"] = ""; frame["value_observed"] = np.nan; frame["value_predicted"] = np.nan; frame["value_filled"] = np.nan
        frame["prediction_interval_low_90"] = np.nan; frame["prediction_interval_high_90"] = np.nan; frame["backtransform_scheme"] = ""
        frame["model_prediction_used"] = False
        out.append(frame)
        log(f"  DOSE derived_{prefix}_total_lcu: {len(frame)} rows")

    panel = pd.concat(out, ignore_index=True)
    return panel


def load_gsm_economy_csv(path: Path) -> pd.DataFrame:
    return pd.read_csv(
        path,
        dtype={"GID_0": str, "GID_1": str},
        keep_default_na=False,
        na_values=[""],
        float_precision="round_trip",
        low_memory=False,
    )


def build_gsm(lookup, valid_iso3, dose_names, dose_countries):
    path = DOWNLOADS / "gsm_v1.0_xlsx" / "GSM_GDP_2001_2025.xlsx"
    csv_path = DOWNLOADS / "gsm_economy_csv" / "gsm_gdp_data_output.csv"
    if csv_path.exists():
        d = load_gsm_economy_csv(csv_path)
    else:
        d = pd.read_excel(path, sheet_name="data_output")
    log(f"  GSM data_output: {d.shape}")
    d = d[d["year"].between(2001, 2025)].copy()
    # harmonise column names that may carry an encoding artefact
    d.columns = [str(c).replace("û", "-") for c in d.columns]

    geo = {}
    for gid0, gid1 in d[["GID_0", "GID_1"]].drop_duplicates("GID_1").itertuples(index=False):
        name, country = gsm_lookup_name(lookup, gid1, gid0, dose_names, dose_countries)
        level, native_level, evidence = classify_geo_gsm(gid0, gid1, lookup)
        iso = gid0 if gid0 in valid_iso3 else ""
        geo[gid1] = dict(
            geo_name=name, geo_name_source=name, gadm_name=name, iso3=iso, native_iso3=gid0,
            iso3_status="current_ISO3" if iso else "noncurrent_or_nonISO_GID0",
            level=level, native_level=native_level, geo_level_evidence=evidence,
            parent_id=gid0, parent_name=country,
        )
    gi = pd.DataFrame.from_dict(geo, orient="index")
    b = d.merge(gi, left_on="GID_1", right_index=True, how="left", validate="many_to_one")

    indicators = [
        ("total", "TOTAL", "GDP_PC", "GSM:total_filled", "total", "Aggregate GDP per capita (source label: GDPpc)."),
        ("agriculture", "A", "GDP_PC", "GSM:agriculture_filled", "agriculture", "Agriculture sectoral GDP per capita (source label: agriculture GDPpc)."),
        ("industry", "I", "GDP_PC", "GSM:industry_filled", "industry", "Industry sectoral GDP per capita (source label: industry GDPpc); GSM's model target is DOSE man_ = ISIC B-F whole group."),
        ("services", "S", "GDP_PC", "GSM:services_filled", "services", "Services sectoral GDP per capita (source label: services GDPpc)."),
    ]
    out = []
    for key, sector, measure, series_id, native_base, mnote in indicators:
        flag_col = f"{key}_source_flag"
        obs_col = f"{key}_observed_usd_2015"
        pred_col = f"{key}_predicted_usd_2015"
        filled_col = f"{key}_filled_usd_2015"
        lo_col = f"{key}_pred_usd_lo"
        hi_col = f"{key}_pred_usd_hi"
        scheme_col = f"{key}_backtransform_scheme"
        req = {flag_col, obs_col, pred_col, filled_col, lo_col, hi_col}
        if not req.issubset(set(b.columns)):
            missing = req - set(b.columns)
            raise ValueError(f"GSM missing expected columns for {key}: {missing}")
        v = b.loc[b[filled_col].notna()].copy()
        observed = v[flag_col].astype(str).str.lower().eq("observed")
        frame = pd.DataFrame(index=v.index)
        frame["source"] = "GSM_GDP"; frame["source_version"] = "V1.0"; frame["source_url"] = GSM_URL; frame["license"] = LICENSE
        frame["geo_id"] = v["GID_1"].astype(str); frame["geo_name"] = v["geo_name"]; frame["geo_name_source"] = v["geo_name_source"]; frame["gadm_name"] = v["gadm_name"]
        frame["iso3"] = v["iso3"].fillna(""); frame["native_iso3"] = v["native_iso3"]; frame["iso3_status"] = v["iso3_status"]
        frame["level"] = v["level"].astype("int8"); frame["native_level"] = v["native_level"]; frame["geo_level_evidence"] = v["geo_level_evidence"]
        frame["parent_id"] = v["parent_id"]; frame["parent_name"] = v["parent_name"]
        frame["year"] = v["year"].astype("int16")
        frame["sector"] = sector
        frame["sector_label"] = SECTOR_LABELS[sector]
        if sector == "I":
            frame["sector_label"] = "Industry (GSM-GDP; model target DOSE man_ = ISIC B-F whole group)"
        frame["sector_definition"] = SECTOR_DEFS[sector]
        frame["measure"] = measure
        frame["measure_note"] = mnote
        frame["price"] = "constant_2015"
        frame["price_method"] = "Constant 2015 USD per capita; GSM-GDP uses the DOSE V2.14/2015-deflator per-capita target as observed data and extends it with GW-XGBoost predictions."
        frame["unit"] = "USD_per_person"
        frame["unit_note"] = "Constant 2015 US dollars per person; per-capita only, not a total amount."
        frame["value"] = v[filled_col].astype("float64")
        frame["raw_value"] = v[filled_col].astype("float64")
        frame["raw_unit"] = "USD_per_person"
        frame["raw_to_value_multiplier"] = 1.0
        frame["status"] = np.where(observed, "compiled", "filled")
        frame["status_detail"] = np.where(
            observed,
            "GSM-GDP observed series (source flag=observed); compiled reported observation, used once in the filled series.",
            "GSM-GDP gap-filled value (source flag=predicted); model prediction used because no observed value exists. Raw prediction is in value_predicted, not an independent observation.")
        frame["series_id"] = series_id
        frame["native_variable"] = filled_col
        frame["is_derived"] = False
        frame["derivation"] = ""
        frame["amount_basis"] = np.where(observed, "observed_per_capita", "model_filled_per_capita")
        frame["population"] = np.nan
        frame["population_denominator_used"] = np.nan
        frame["per_capita_source_value"] = v[obs_col].astype("float64")
        frame["total_from_pc_times_pop"] = np.nan
        frame["total_reported_minus_pc_times_pop"] = np.nan
        frame["total_reported_to_pc_times_pop"] = np.nan
        frame["struct_change"] = pd.Series(pd.NA, index=v.index, dtype="Int16")
        frame["fx_dec"] = np.nan; frame["deflator_2015"] = np.nan
        frame["gsm_source_flag"] = v[flag_col].astype(str).str.lower()
        frame["value_observed"] = v[obs_col].astype("float64")
        frame["value_predicted"] = v[pred_col].astype("float64")
        frame["value_filled"] = v[filled_col].astype("float64")
        frame["prediction_interval_low_90"] = v[lo_col].astype("float64")
        frame["prediction_interval_high_90"] = v[hi_col].astype("float64")
        if scheme_col in b.columns:
            frame["backtransform_scheme"] = v[scheme_col].fillna("").astype(str)
        else:
            frame["backtransform_scheme"] = ""
        frame["model_prediction_used"] = ~observed
        out.append(frame)
        log(f"  GSM {series_id}: {len(frame)} rows (observed={int(observed.sum())}, filled={int((~observed).sum())})")
    return pd.concat(out, ignore_index=True)


def apply_exception_flags(panel):
    """Attach row-level review flags and build the per-geo-year exception register.

    Distinction:
    * inferred_correction: KGZ 20 total rows corrected by an inferred x1e6 scale;
      source does not independently document the unit, so pending review and not
      for direct reporting. raw_value preserves the original.
    * accounting_residual: total vs per-capita*population gap >10%, or sector
      sum vs total gap >10% / extreme (<0.5x or >2x). These are accounting
      residuals, NOT confirmed value errors; no balancing is applied.
    * value_error_confirmed is false for every row because no independent source
      confirms any numeric value as erroneous. No row is silently rebalanced.
    """
    panel = panel.copy()
    panel["review_status"] = "not_required"
    panel["direct_report_ok"] = True
    panel["issue_codes"] = ""
    panel["issue_class"] = "none"
    panel["value_error_confirmed"] = False
    panel["geo_year_exception_codes"] = ""
    panel["source_lineage"] = np.select(
        [
            panel["source"] == "DOSE",
            (panel["source"] == "GSM_GDP") & (panel["status"] == "compiled"),
            panel["source"] == "GSM_GDP",
        ],
        [
            "DOSE v2.18 harmonised reported statistics",
            "DOSE V2.14 observed input processed by GSM-GDP; not independent of DOSE",
            "GSM-GDP GW-XGBoost prediction with DOSE V2.14 target; not independent reported data",
        ],
        default="",
    )

    # --- total reported current-LCU vs per-capita*population ---
    t_mask = panel["series_id"] == "DOSE:grp_lcu"
    t = panel.loc[t_mask, ["geo_id", "geo_name", "native_iso3", "year", "value",
                           "total_from_pc_times_pop", "total_reported_minus_pc_times_pop",
                           "raw_to_value_multiplier"]].copy()
    t["kgz_inferred"] = t["raw_to_value_multiplier"] == 1e6
    t["total_gap_abs"] = t["total_reported_minus_pc_times_pop"].abs()
    t["total_gap_pct"] = t["total_gap_abs"] / t["value"].abs() * 100.0
    t["total_gap_gt10pct"] = t["total_gap_pct"] > TOTAL_GAP_PCT_THRESHOLD

    # --- sector sum vs total per capita, current LCU series only ---
    sec_ids = ["DOSE:ag_grp_pc_lcu", "DOSE:man_grp_pc_lcu", "DOSE:serv_grp_pc_lcu"]
    sec = panel[panel["series_id"].isin(sec_ids) & (panel["price"] == "current") & (panel["unit"] == "LCU_per_person")]
    p = sec.pivot_table(index=["geo_id", "year"], columns="sector", values="value", aggfunc="first")
    tot = panel[panel["series_id"] == "DOSE:grp_pc_lcu"].set_index(["geo_id", "year"])["value"]
    j = p.join(tot.rename("TOTAL"), how="inner").dropna(subset=["A", "I", "S", "TOTAL"])
    j["sector_sum_ratio"] = j[["A", "I", "S"]].sum(axis=1) / j["TOTAL"]
    j["sector_sum_gap_pct"] = (j["sector_sum_ratio"] - 1.0).abs() * 100.0
    j["sector_sum_gap_gt10pct"] = j["sector_sum_gap_pct"] > SECTOR_SUM_GAP_PCT_THRESHOLD
    j["sector_sum_extreme"] = (j["sector_sum_ratio"] < SECTOR_SUM_EXTREME_LOW) | (j["sector_sum_ratio"] > SECTOR_SUM_EXTREME_HIGH)

    recs = {}

    def get_rec(gid, year, geo_name, iso):
        key = ("DOSE", str(gid), int(year))
        if key not in recs:
            recs[key] = {
                "source": "DOSE", "geo_id": str(gid), "geo_name": str(geo_name), "native_iso3": str(iso),
                "year": int(year), "codes": set(),
                "kgz_inferred_scale": False, "total_gap_gt10pct": False,
                "sector_sum_gap_gt10pct": False, "sector_sum_extreme": False,
                "total_reported": np.nan, "total_from_pc_times_pop": np.nan,
                "total_gap_abs": np.nan, "total_gap_pct": np.nan,
                "sector_sum_ratio": np.nan, "sector_sum_gap_pct": np.nan,
            }
        return recs[key]

    for r in t.itertuples(index=False):
        if not (r.kgz_inferred or r.total_gap_gt10pct):
            continue
        rec = get_rec(r.geo_id, r.year, r.geo_name, r.native_iso3)
        rec["total_reported"] = float(r.value)
        rec["total_from_pc_times_pop"] = float(r.total_from_pc_times_pop) if pd.notna(r.total_from_pc_times_pop) else np.nan
        rec["total_gap_abs"] = float(r.total_gap_abs) if pd.notna(r.total_gap_abs) else np.nan
        rec["total_gap_pct"] = float(r.total_gap_pct) if pd.notna(r.total_gap_pct) else np.nan
        if r.kgz_inferred:
            rec["kgz_inferred_scale"] = True
            rec["codes"].add("INFERRED_UNIT_SCALE_KGZ")
        if r.total_gap_gt10pct:
            rec["total_gap_gt10pct"] = True
            rec["codes"].add("ACCOUNTING_RESIDUAL_TOTAL_GT10PCT")

    meta = panel[panel["source"] == "DOSE"].drop_duplicates("geo_id").set_index("geo_id")[["geo_name", "native_iso3"]]
    for (gid, year), r in j.iterrows():
        if not (r["sector_sum_gap_gt10pct"] or r["sector_sum_extreme"]):
            continue
        geo_name = str(meta.loc[gid, "geo_name"]) if gid in meta.index else str(gid)
        iso = str(meta.loc[gid, "native_iso3"]) if gid in meta.index else ""
        rec = get_rec(gid, year, geo_name, iso)
        rec["sector_sum_ratio"] = float(r["sector_sum_ratio"])
        rec["sector_sum_gap_pct"] = float(r["sector_sum_gap_pct"])
        if r["sector_sum_gap_gt10pct"]:
            rec["sector_sum_gap_gt10pct"] = True
            rec["codes"].add("ACCOUNTING_RESIDUAL_SECTOR_SUM_GT10PCT")
        if r["sector_sum_extreme"]:
            rec["sector_sum_extreme"] = True
            rec["codes"].add("ACCOUNTING_RESIDUAL_SECTOR_SUM_EXTREME")

    rows = []
    for rec in recs.values():
        codes = sorted(rec.pop("codes"))
        has_inferred = rec["kgz_inferred_scale"]
        has_accounting = rec["total_gap_gt10pct"] or rec["sector_sum_gap_gt10pct"] or rec["sector_sum_extreme"]
        if has_inferred and has_accounting:
            error_class = "inferred_unit_scale_plus_accounting_residual"
        elif has_inferred:
            error_class = "inferred_unit_scale_correction_pending_review"
        else:
            error_class = "accounting_residual_not_confirmed_value_error"
        note = (
            "Inferred unit-scale correction (x1e6) from cross-series ratio; source does not independently prove the unit. Original raw_value retained; pending review and not for direct reporting."
            if has_inferred else
            "Accounting residual/definitional mismatch between source aggregates; not a confirmed value error. No balancing or overwrite applied."
        )
        rows.append({
            **rec,
            "exception_codes": ";".join(codes),
            "issue_count": len(codes),
            "primary_issue_class": "inferred_correction" if has_inferred else "accounting_residual",
            "error_classification": error_class,
            "value_error_confirmed": False,
            "review_status": "pending_review" if has_inferred else "flagged_accounting_residual",
            "direct_report_ok": False,
            "note": note,
        })
    ex = pd.DataFrame(rows)
    ex_cols = [
        "source", "geo_id", "geo_name", "native_iso3", "year", "exception_codes", "issue_count",
        "primary_issue_class", "error_classification", "value_error_confirmed", "review_status",
        "direct_report_ok", "kgz_inferred_scale", "total_gap_gt10pct",
        "sector_sum_gap_gt10pct", "sector_sum_extreme",
        "total_reported", "total_from_pc_times_pop", "total_gap_abs", "total_gap_pct",
        "sector_sum_ratio", "sector_sum_gap_pct", "note",
    ]
    ex = ex[ex_cols].sort_values(["native_iso3", "geo_id", "year"]).reset_index(drop=True) if len(ex) else pd.DataFrame(columns=ex_cols)

    # Attach per-geo-year codes to every row (so any downstream row can join/filter).
    code_map = {(r["source"], r["geo_id"], int(r["year"])): r["exception_codes"] for _, r in ex.iterrows()}
    panel["geo_year_exception_codes"] = [
        code_map.get((s, g, int(y)), "") for s, g, y in zip(panel["source"], panel["geo_id"], panel["year"])
    ]

    # --- row-level flags ---
    for idx in t.index[t["kgz_inferred"]]:
        panel.at[idx, "status"] = "compiled_inferred_scale_correction"
        panel.at[idx, "status_detail"] = (
            "DOSE reported grp_lcu multiplied by 1e6 by an INFERRED scale correction based on the grp_lcu vs grp_pc_lcu*pop ratio. "
            "Source does not independently document the unit; raw_value/raw_unit preserve the original. Pending review; not for direct reporting."
        )
        panel.at[idx, "review_status"] = "pending_review"
        panel.at[idx, "direct_report_ok"] = False
        panel.at[idx, "issue_codes"] = "INFERRED_UNIT_SCALE_KGZ"
        panel.at[idx, "issue_class"] = "inferred_correction"
        panel.at[idx, "value_error_confirmed"] = False

    for idx in t.index[t["total_gap_gt10pct"] & ~t["kgz_inferred"]]:
        panel.at[idx, "review_status"] = "flagged_accounting_residual"
        panel.at[idx, "direct_report_ok"] = False
        panel.at[idx, "issue_codes"] = "ACCOUNTING_RESIDUAL_TOTAL_GT10PCT"
        panel.at[idx, "issue_class"] = "accounting_residual"
        panel.at[idx, "value_error_confirmed"] = False

    # derived sector amount rows: flag whole geo-year if sector-sum residual is flagged
    derived = panel.index[panel["is_derived"]]
    for idx in derived:
        gid = panel.at[idx, "geo_id"]
        yr = int(panel.at[idx, "year"])
        if (gid, yr) not in j.index:
            continue
        r = j.loc[(gid, yr)]
        if bool(r["sector_sum_extreme"]):
            codes = ["ACCOUNTING_RESIDUAL_SECTOR_SUM_GT10PCT", "ACCOUNTING_RESIDUAL_SECTOR_SUM_EXTREME"]
            panel.at[idx, "review_status"] = "flagged_sector_sum_extreme"
            panel.at[idx, "direct_report_ok"] = False
            panel.at[idx, "issue_codes"] = ";".join(codes)
            panel.at[idx, "issue_class"] = "accounting_residual"
        elif bool(r["sector_sum_gap_gt10pct"]):
            panel.at[idx, "review_status"] = "flagged_accounting_residual"
            panel.at[idx, "direct_report_ok"] = False
            panel.at[idx, "issue_codes"] = "ACCOUNTING_RESIDUAL_SECTOR_SUM_GT10PCT"
            panel.at[idx, "issue_class"] = "accounting_residual"
    return panel, ex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    configure(parser.parse_args().base)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    CLEAN.mkdir(exist_ok=True)
    MANIFESTS.mkdir(exist_ok=True)
    valid_iso3 = load_iso3()
    lookup = load_gid_lookup()
    log(f"GADM registry lookup: {'loaded ' + str(len(lookup)) + ' GIDs' if lookup is not None else 'NOT AVAILABLE (fallback classification)'}")

    dose_raw = prepare_dose()
    log(f"DOSE v2.18 rows 1992+ before unpivot: {len(dose_raw)}")
    dose_panel = build_dose(dose_raw, lookup, valid_iso3)

    # Name/parent fallbacks for GSM from DOSE, keyed by GID_1/GID_0.
    dose_names = dose_raw.drop_duplicates("GID_1").set_index("GID_1")["region"].astype(str).to_dict()
    dose_countries = dose_raw.drop_duplicates("GID_0").set_index("GID_0")["country"].astype(str).to_dict()
    gsm_panel = build_gsm(lookup, valid_iso3, dose_names, dose_countries)

    panel = pd.concat([dose_panel, gsm_panel], ignore_index=True)
    # Stable order and dtypes.
    panel["level"] = panel["level"].astype("int8")
    panel["year"] = panel["year"].astype("int16")
    panel["struct_change"] = panel["struct_change"].astype("Int16")
    panel["raw_to_value_multiplier"] = panel["raw_to_value_multiplier"].astype("float64")

    # Row flags + per-geo-year exception register (inferred KGZ correction,
    # accounting residuals, sector-sum extremes). No balancing is performed.
    panel, exceptions = apply_exception_flags(panel)
    exceptions.to_csv(MANIFESTS / "qa_exceptions_by_geo_year.csv", index=False, encoding="utf-8-sig")
    panel = panel[COLS].sort_values(["source", "geo_id", "year", "sector", "series_id"]).reset_index(drop=True)

    # Guarantee finite numeric values in the standard value column.
    bad = ~np.isfinite(panel["value"].to_numpy(dtype="float64"))
    if bad.any():
        raise ValueError(f"Non-finite standard values: {int(bad.sum())}")

    out_path = CLEAN / "dose_gsm_gdp_panel.parquet"
    panel.to_parquet(out_path, index=False, compression="zstd")
    log(f"Wrote {out_path} rows={len(panel)} cols={len(panel.columns)} size={out_path.stat().st_size}")
    log(f"Wrote exception register: {MANIFESTS / 'qa_exceptions_by_geo_year.csv'} rows={len(exceptions)}")

    # Coverage summary (manifest, not a substitute for the clean table).
    cov = (panel.groupby(["source", "source_version", "year", "sector", "measure", "price", "unit", "status"], dropna=False)
           .agg(rows=("value", "size"), geos=("geo_id", "nunique"),
                value_min=("value", "min"), value_max=("value", "max"),
                value_sum=("value", "sum")).reset_index())
    cov.to_csv(MANIFESTS / "coverage_by_year_series.csv", index=False, encoding="utf-8-sig")

    geo_cov = (panel.groupby(["source", "geo_id", "geo_name", "iso3", "native_iso3", "level", "parent_id", "year"], dropna=False)
               .agg(rows=("value", "size"), sectors=("sector", "nunique"), series=("series_id", "nunique"),
                    has_reported_total=("amount_basis", lambda s: bool((s == "reported_total_current_lcu").any())),
                    has_derived_sector_total=("is_derived", "any"), has_filled=("model_prediction_used", "any"))
               .reset_index())
    geo_cov.to_csv(MANIFESTS / "coverage_by_geo_year.csv", index=False, encoding="utf-8-sig")

    summary = {
        "built_utc": pd.Timestamp.utcnow().isoformat() + "Z",
        "rows": int(len(panel)),
        "columns": list(panel.columns),
        "parquet": str(out_path),
        "parquet_bytes": int(out_path.stat().st_size),
        "years_by_source": {s: [int(g["year"].min()), int(g["year"].max())] for s, g in panel.groupby("source")},
        "rows_by_source": {s: int(len(g)) for s, g in panel.groupby("source")},
        "geos_by_source": {s: int(g["geo_id"].nunique()) for s, g in panel.groupby("source")},
        "countries_by_source": {s: int(g["native_iso3"].nunique()) for s, g in panel.groupby("source")},
        "status_counts": {k: int(v) for k, v in panel["status"].value_counts().items()},
        "level_counts": {str(k): int(v) for k, v in panel["level"].value_counts().sort_index().items()},
        "review_status_counts": {k: int(v) for k, v in panel["review_status"].value_counts().items()},
        "direct_report_ok_counts": {str(k): int(v) for k, v in panel["direct_report_ok"].value_counts().items()},
        "exception_geo_years": int(len(exceptions)),
        "exception_counts": {
            "kgz_inferred_scale": int(exceptions["kgz_inferred_scale"].sum()) if len(exceptions) else 0,
            "total_gap_gt10pct": int(exceptions["total_gap_gt10pct"].sum()) if len(exceptions) else 0,
            "sector_sum_gap_gt10pct": int(exceptions["sector_sum_gap_gt10pct"].sum()) if len(exceptions) else 0,
            "sector_sum_extreme": int(exceptions["sector_sum_extreme"].sum()) if len(exceptions) else 0,
            "confirmed_value_error": int(exceptions["value_error_confirmed"].sum()) if len(exceptions) else 0,
        },
        "thresholds": {
            "total_gap_pct": TOTAL_GAP_PCT_THRESHOLD,
            "sector_sum_gap_pct": SECTOR_SUM_GAP_PCT_THRESHOLD,
            "sector_sum_extreme_low": SECTOR_SUM_EXTREME_LOW,
            "sector_sum_extreme_high": SECTOR_SUM_EXTREME_HIGH,
        },
        "lookup_loaded": lookup is not None,
    }
    (MANIFESTS / "build_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    log(json.dumps({k: summary[k] for k in ["rows", "parquet_bytes", "years_by_source", "rows_by_source", "geos_by_source", "countries_by_source", "status_counts", "level_counts"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
