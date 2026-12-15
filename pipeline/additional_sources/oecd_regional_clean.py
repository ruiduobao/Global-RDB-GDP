# -*- coding: utf-8 -*-
"""Portable OECD regional GDP/GVA cleaning + derived-group algorithm.

Ported from the project's original OECD regional cleaner (05_oecd):
- selects GDP (current/constant 2020, USD PPP million, per-capita, per-worker;
  EUR-27/28 supranational aggregates dropped) and GVA by activity;
- builds geo metadata from the region codelist (COMPLEMENT level, parent
  classification: geographic vs organisation/statistical grouping);
- attaches sector roles and upstream-source labels;
- derives current-price broad groups I = BTE + F (C excluded) and
  S = GTI + J + K + L + M_N + OTQ + RTU only when components are complete AND
  A + I + S reconciles to TOTAL within tolerance; constant-price volumes are
  never treated as additive; an audit table records every decision/reason.

Input contract (under --root, default CWD):
  inputs/oecd/gdp_v24/data.csv                  (SDMX-CSV; columns listed in USECOLS)
  inputs/oecd/gva_v24/data.csv
  inputs/oecd/meta_codelist_regional/codelist.json
  inputs/oecd/meta_codelist_activity/codelist.json
  inputs/oecd/oecd_regional_metadata.xlsx       (sheet regional_data_source;
      optional - missing falls back to "not itemized" upstream labels)
Outputs:
  clean/oecd_regional_gdp_gva_1992_2025.parquet
  manifests/oecd_derived_group_decisions.csv, manifests/oecd_derived_group_summary.csv,
  manifests/oecd_build_summary.json

Run: python -I oecd_regional_clean.py --root /path/to/data_root
Deps: numpy, pandas, pyarrow, openpyxl.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from common import write_parquet_atomic  # noqa: E402

SOURCE_NAME = "OECD_REG_ECO"
DATAFLOW_VERSION = "2.4"

EU27 = {"AUT", "BEL", "BGR", "HRV", "CYP", "CZE", "DNK", "EST", "FIN", "FRA", "DEU", "GRC",
        "HUN", "IRL", "ITA", "LVA", "LTU", "LUX", "MLT", "NLD", "POL", "PRT", "ROU", "SVK",
        "SVN", "ESP", "SWE"}
EUROSTAT_COUNTRIES = EU27 | {"NOR", "CHE", "TUR"}
FALLBACK_UPSTREAM = "OECD WPTI / national statistical office (not itemized)"
ORG_PARENTS = {"WXOECD"}

STATUS_LABELS = {"A": "Normal value", "B": "Break in series", "D": "Definition differs",
                 "E": "Estimated value", "P": "Provisional"}
STATUS_CAUTION = {"A": 1, "B": 2, "D": 3, "P": 4, "E": 5}

GROUP_SPECS = {
    "I": {"components": ["BTE", "F"], "name": "Industry (BTE + F; C not added)",
          "formula": "I = BTE + F (C excluded)"},
    "S": {"components": ["GTI", "J", "K", "L", "M_N", "OTQ", "RTU"],
          "name": "Services (GTI + J + K + L + M_N + OTQ + RTU)",
          "formula": "S = GTI + J + K + L + M_N + OTQ + RTU"},
}
GVA_TOTAL_COMPONENTS = ["A"] + GROUP_SPECS["I"]["components"] + GROUP_SPECS["S"]["components"]
DERIVED_ABS_TOL = 0.05
DERIVED_REL_TOL = 1e-6

SECTOR_INFO = {
    "TOTAL": ("Total - all activities", "TOTAL", "total", False, False),
    "A": ("Agriculture, forestry and fishing", "A", "primary", True, False),
    "BTE": ("Industry (except construction)", "I", "industry_excl_construction", True, False),
    "C": ("Manufacturing", "I", "manufacturing_detail", False, True),
    "F": ("Construction", "I", "construction", True, False),
    "GTI": ("Wholesale and retail trade; repair; transportation and storage; accommodation and food", "S", "services_trade_transport_accommodation", True, False),
    "J": ("Information and communication", "S", "services_information", True, False),
    "K": ("Financial and insurance activities", "S", "services_finance", True, False),
    "L": ("Real estate activities", "S", "services_real_estate", True, False),
    "M_N": ("Professional, scientific and technical activities; administrative and support service activities", "S", "services_professional_admin", True, False),
    "OTQ": ("Public administration, defence, education, human health and social work activities", "S", "services_public_education_health", True, False),
    "RTU": ("Arts, entertainment and recreation; other service activities; households; extraterritorial", "S", "services_other", True, False),
}

REQUIRED = ["source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
            "sector", "measure", "price", "unit", "value", "status"]
FINAL_COLUMNS = REQUIRED + [
    "status_label", "source_status", "is_derived", "derivation",
    "native_level", "codelist_level", "level_mismatch", "hierarchy_note",
    "parent_raw", "parent_type", "parent_in_data", "grid_family",
    "sector_name", "sector_group", "sector_role", "sector_additive_standard",
    "sector_is_detail", "upstream_source", "source_measure", "source_activity",
    "source_prices", "source_unit", "unit_mult", "currency", "price_ref_year",
    "dataflow_id", "dataflow_version", "freq", "territorial_type", "codelist_version",
    "is_normal_report", "is_total_measure", "status_inherited", "status_inherited_label",
    "derived_check_total_value", "derived_check_group_sum_value", "derived_abs_diff",
    "derived_rel_diff", "derived_tolerance", "derived_check_passed",
]

USECOLS = ["FREQ", "TERRITORIAL_LEVEL", "REF_AREA", "TERRITORIAL_TYPE", "MEASURE",
           "ACTIVITY", "PRICES", "UNIT_MEASURE", "TIME_PERIOD", "OBS_VALUE",
           "COUNTRY", "OBS_STATUS", "REF_YEAR_PRICE", "UNIT_MULT", "CURRENCY"]


def load_codelist_json(path: Path) -> list:
    obj = json.loads(Path(path).read_text(encoding="utf-8"))
    return obj["data"]["codelists"][0]["codes"]


def annotation_map(code: dict) -> dict:
    out = {}
    for ann in code.get("annotations", []):
        typ = ann.get("type")
        if not typ or typ == "ORDER":
            continue
        val = ann.get("title")
        if val is None or val == "":
            val = ann.get("text")
        if val is not None:
            out[typ] = str(val)
    return out


def build_geo_lookup(path: Path) -> pd.DataFrame:
    rows = []
    for code in load_codelist_json(path):
        ann = annotation_map(code)
        rows.append({"geo_id": code["id"], "geo_name": code.get("name") or "",
                     "parent_raw": code.get("parent"),
                     "codelist_level": ann.get("COMPLEMENT"),
                     "grid_family": ann.get("FAMILY_LABEL")})
    out = pd.DataFrame(rows)
    level_by_id = dict(zip(out["geo_id"], out["codelist_level"]))
    out["parent_codelist_level"] = out["parent_raw"].map(level_by_id)
    return out


def build_activity_lookup(path: Path) -> dict:
    return {c["id"]: c.get("name") or c["id"] for c in load_codelist_json(path)}


def norm_upstream_source(value) -> str:
    s = str(value).strip()
    if s.lower().startswith("eurostat"):
        return "Eurostat"
    if "IBGE" in s:
        return "Instituto Brasileiro de Geografia e Estatística (IBGE)"
    return s


def build_upstream_maps(path: Path | None) -> dict:
    maps = {"GDP": {}, "GVA": {}}
    if path is None or not Path(path).exists():
        return maps
    df = pd.read_excel(path, sheet_name="regional_data_source")
    for key, flow_name in [("GDP", "Gross domestic product - Regions"),
                           ("GVA", "Gross value added by main economic activity - Regions")]:
        sub = df[df["Dataflow"] == flow_name].copy()
        for _, row in sub.iterrows():
            iso = str(row.get("ISO", "")).strip()
            country = str(row.get("Country", "")).strip()
            if iso.startswith("EU27"):
                continue
            if country == "Brazil":
                iso = "BRA"
            if re.fullmatch(r"[A-Z]{3}", iso):
                maps[key][iso] = norm_upstream_source(row.get("Source", ""))
    return maps


def upstream_for(flow_key: str, iso3: str, maps: dict) -> str:
    if iso3 in maps[flow_key]:
        return maps[flow_key][iso3]
    if iso3 in EUROSTAT_COUNTRIES:
        return "Eurostat"
    return FALLBACK_UPSTREAM


def common_geo_fields(df: pd.DataFrame, geo: pd.DataFrame) -> pd.DataFrame:
    df = df.merge(geo, on="geo_id", how="left", validate="many_to_one")
    if df["geo_name"].isna().any():
        raise ValueError("Unmatched geo_ids in codelist: %s" % sorted(df.loc[df["geo_name"].isna(), "geo_id"].unique())[:20])
    if df["codelist_level"].isna().any():
        raise ValueError("Missing COMPLEMENT level for geos: %s" % sorted(df.loc[df["codelist_level"].isna(), "geo_id"].unique())[:20])
    df["native_level"] = df["territorial_level_raw"].astype("string")
    df["level"] = np.where(df["native_level"].eq("CTRY"), 0, -1).astype("int8")
    df["level_mismatch"] = df["native_level"].astype("string") != df["codelist_level"].astype("string")
    parent_raw = df["parent_raw"].astype("string")
    parent_type = pd.Series("none", index=df.index, dtype="string")
    is_org = parent_raw.notna() & parent_raw.isin(ORG_PARENTS)
    is_stat_group = parent_raw.notna() & ~is_org & df["parent_codelist_level"].isna()
    parent_type.loc[is_org] = "organisation_group"
    parent_type.loc[is_stat_group] = "statistical_group"
    parent_type.loc[parent_raw.notna() & ~is_org & ~is_stat_group] = "geographic"
    df["parent_type"] = parent_type
    df["parent_id"] = parent_raw.where(parent_type.eq("geographic"), pd.NA)
    note = pd.Series(pd.NA, index=df.index, dtype="string")
    mismatch = df["level_mismatch"]
    note.loc[mismatch] = ("source TERRITORIAL_LEVEL=" + df.loc[mismatch, "native_level"].astype(str)
                          + " but codelist COMPLEMENT=" + df.loc[mismatch, "codelist_level"].astype(str))
    org = df["parent_type"].eq("organisation_group")
    note.loc[org & ~mismatch] = "codelist parent is organisation group WXOECD; kept in parent_raw, not used as parent_id"
    stat_group = df["parent_type"].eq("statistical_group")
    note.loc[stat_group & ~mismatch] = ("codelist parent is a statistical grouping without COMPLEMENT; "
                                        "kept in parent_raw, not used as parent_id")
    df["hierarchy_note"] = note
    df["iso3"] = df["iso3"].astype("string")
    return df


def add_sector_fields(df: pd.DataFrame, is_gva: bool, activity_names: dict) -> pd.DataFrame:
    if is_gva:
        sector = df["source_activity"].astype("string").replace({"_T": "TOTAL"})
    else:
        sector = pd.Series("TOTAL", index=df.index, dtype="string")
    df["sector"] = sector.astype("string")
    names, groups, roles, additive, detail = [], [], [], [], []
    for sec in df["sector"]:
        info = SECTOR_INFO.get(str(sec))
        if info is None:
            names.append(activity_names.get(str(sec), str(sec)))
            groups.append("OTHER")
            roles.append("other")
            additive.append(False)
            detail.append(False)
        else:
            names.append(info[0]); groups.append(info[1]); roles.append(info[2])
            additive.append(info[3]); detail.append(info[4])
    df["sector_name"] = names
    df["sector_group"] = groups
    df["sector_role"] = roles
    df["sector_additive_standard"] = additive
    df["sector_is_detail"] = detail
    return df


def select_common(d: pd.DataFrame) -> pd.DataFrame:
    d = d.copy()
    d["year"] = pd.to_numeric(d["TIME_PERIOD"], errors="coerce").astype("Int16")
    d["value"] = pd.to_numeric(d["OBS_VALUE"], errors="coerce")
    d["geo_id"] = d["REF_AREA"].astype("string")
    d["iso3"] = d["COUNTRY"].astype("string")
    d["iso3"] = d["iso3"].where(d["iso3"].str.fullmatch(r"[A-Z]{3}"), pd.NA)
    d["unit_mult"] = pd.to_numeric(d["UNIT_MULT"], errors="coerce").astype("Int8")
    d["currency"] = d["CURRENCY"].astype("string")
    d["price_ref_year"] = pd.to_numeric(d["REF_YEAR_PRICE"], errors="coerce").astype("Int16")
    d["source_measure"] = d["MEASURE"].astype("string")
    d["source_activity"] = d["ACTIVITY"].astype("string")
    d["source_prices"] = d["PRICES"].astype("string")
    d["source_unit"] = d["UNIT_MEASURE"].astype("string")
    d["source_status"] = d["OBS_STATUS"].astype("string")
    d["status"] = d["OBS_STATUS"].astype("string")
    d["status_label"] = d["status"].map(STATUS_LABELS).fillna(d["status"])
    d["upstream_source"] = d["iso3"].astype("string")
    d["freq"] = d["FREQ"].astype("string")
    d["territorial_level_raw"] = d["TERRITORIAL_LEVEL"].astype("string")
    d["territorial_type"] = d["TERRITORIAL_TYPE"].astype("string")
    d["is_derived"] = False
    d["derivation"] = pd.NA
    d["is_normal_report"] = d["status"].eq("A")
    d["is_total_measure"] = d["measure"].isin(["GDP", "GVA"])
    d["status_inherited"] = pd.NA
    d["status_inherited_label"] = pd.NA
    d["derived_check_total_value"] = np.nan
    d["derived_check_group_sum_value"] = np.nan
    d["derived_abs_diff"] = np.nan
    d["derived_rel_diff"] = np.nan
    d["derived_tolerance"] = np.nan
    d["derived_check_passed"] = pd.NA
    d["dataflow_version"] = DATAFLOW_VERSION
    d["codelist_version"] = "2.4"
    d["source"] = SOURCE_NAME
    return d


def _read_flow(path: Path) -> pd.DataFrame:
    d = pd.read_csv(path, usecols=USECOLS, low_memory=False)
    return d


def build_gdp(root: Path, geo: pd.DataFrame, activity_names: dict, upstream_maps: dict, min_year: int = 1992):
    d = _read_flow(root / "inputs" / "oecd" / "gdp_v24" / "data.csv")
    n_raw = int((pd.to_numeric(d["TIME_PERIOD"], errors="coerce") >= min_year).sum())
    d = d[(pd.to_numeric(d["TIME_PERIOD"], errors="coerce") >= min_year)
          & (d["MEASURE"] == "GDP") & (d["PRICES"].isin(["V", "Q"]))
          & (d["UNIT_MEASURE"].isin(["USD_PPP", "USD_PPP_PS", "USD_PPP_WR"]))].copy()
    measure_map = {"USD_PPP": "GDP", "USD_PPP_PS": "GDP_PC", "USD_PPP_WR": "GDP_PW"}
    unit_map = {"USD_PPP": "USD PPP million", "USD_PPP_PS": "USD PPP per capita",
                "USD_PPP_WR": "USD PPP per worker"}
    d["measure"] = d["UNIT_MEASURE"].map(measure_map)
    d["unit"] = d["UNIT_MEASURE"].map(unit_map)
    d = select_common(d)
    d = d[d["iso3"].notna()].copy()  # drop EU27/EU28 supranational aggregates
    d["price"] = d["PRICES"].map({"V": "current", "Q": "constant_2020"})
    d["price_ref_year"] = np.where(d["price"].eq("constant_2020"), 2020, pd.NA)
    d["price_ref_year"] = pd.Series(d["price_ref_year"], index=d.index).astype("Int16")
    d["dataflow_id"] = "DSD_REG_ECO@DF_GDP"
    d = common_geo_fields(d, geo)
    d = add_sector_fields(d, is_gva=False, activity_names=activity_names)
    d["upstream_source"] = [upstream_for("GDP", iso, upstream_maps) if pd.notna(iso) else pd.NA
                            for iso in d["iso3"]]
    expected_mult = d["source_unit"].map({"USD_PPP": 6, "USD_PPP_PS": 0, "USD_PPP_WR": 0})
    bad_mult = d["unit_mult"].astype("Int8") != expected_mult.astype("Int8")
    if bad_mult.any():
        raise ValueError("Unexpected UNIT_MULT in GDP selection: %d rows" % int(bad_mult.sum()))
    bad_const = d["price"].eq("constant_2020") & d["price_ref_year"].ne(2020)
    if bad_const.any():
        raise ValueError("Unexpected constant-price reference year: %d rows" % int(bad_const.sum()))
    counts = {"raw_rows_since_min_year": n_raw, "selected_rows": int(len(d)),
              "selected_geos": int(d["geo_id"].nunique()),
              "selected_countries": int(d["iso3"].nunique()),
              "years": [int(d["year"].min()), int(d["year"].max())] if len(d) else []}
    return d, counts


def build_gva(root: Path, geo: pd.DataFrame, activity_names: dict, upstream_maps: dict, min_year: int = 1992):
    d = _read_flow(root / "inputs" / "oecd" / "gva_v24" / "data.csv")
    n_raw = int((pd.to_numeric(d["TIME_PERIOD"], errors="coerce") >= min_year).sum())
    d = d[(pd.to_numeric(d["TIME_PERIOD"], errors="coerce") >= min_year)
          & (d["MEASURE"] == "GVA") & (d["PRICES"].isin(["V", "Q"]))
          & (d["UNIT_MEASURE"] == "USD_PPP")].copy()
    d["measure"] = "GVA"
    d["unit"] = "USD PPP million"
    d = select_common(d)
    d = d[d["iso3"].notna()].copy()
    d["price"] = d["PRICES"].map({"V": "current", "Q": "constant_2020"})
    d["price_ref_year"] = np.where(d["price"].eq("constant_2020"), 2020, pd.NA)
    d["price_ref_year"] = pd.Series(d["price_ref_year"], index=d.index).astype("Int16")
    d["dataflow_id"] = "DSD_REG_ECO@DF_GVA"
    d = common_geo_fields(d, geo)
    d = add_sector_fields(d, is_gva=True, activity_names=activity_names)
    d["upstream_source"] = [upstream_for("GVA", iso, upstream_maps) if pd.notna(iso) else pd.NA
                            for iso in d["iso3"]]
    bad_mult = d["unit_mult"].astype("Int8") != 6
    if bad_mult.any():
        raise ValueError("Unexpected UNIT_MULT in GVA selection: %d rows" % int(bad_mult.sum()))
    bad_const = d["price"].eq("constant_2020") & d["price_ref_year"].ne(2020)
    if bad_const.any():
        raise ValueError("Unexpected constant-price reference year: %d rows" % int(bad_const.sum()))
    counts = {"raw_rows_since_min_year": n_raw, "selected_rows": int(len(d)),
              "selected_geos": int(d["geo_id"].nunique()),
              "selected_countries": int(d["iso3"].nunique()),
              "years": [int(d["year"].min()), int(d["year"].max())] if len(d) else [],
              "activities": sorted(d["sector"].unique().tolist())}
    return d, counts


def _worst_status(values, status_caution):
    clean = [str(v) for v in values if pd.notna(v) and str(v) != ""]
    if not clean:
        return "UNKNOWN"
    return max(clean, key=lambda x: status_caution.get(x, 99))


def derive_current_gva_groups(gva, *, source_name=SOURCE_NAME, dataflow_version=DATAFLOW_VERSION,
                              status_labels=None, status_caution=None, group_specs=None,
                              total_components=None, abs_tol=DERIVED_ABS_TOL, rel_tol=DERIVED_REL_TOL):
    """Derive I and S only when components are complete and A+I+S reconciles to TOTAL."""
    status_labels = status_labels or STATUS_LABELS
    status_caution = status_caution or STATUS_CAUTION
    group_specs = group_specs or GROUP_SPECS
    total_components = total_components or GVA_TOTAL_COMPONENTS
    base = gva[gva["measure"].eq("GVA") & gva["unit"].eq("USD PPP million")].copy()
    if base.duplicated(["geo_id", "year", "price", "sector"]).any():
        raise ValueError("Duplicate GVA geo/year/price/sector rows before derivation")
    meta = base.drop_duplicates(["geo_id", "year", "price"]).set_index(["geo_id", "year", "price"])
    decisions, derived_rows = [], []
    for price in ["current", "constant_2020"]:
        sub = base[base["price"].eq(price)]
        if sub.empty:
            continue
        val = sub.pivot(index=["geo_id", "year"], columns="sector", values="value")
        st = sub.pivot(index=["geo_id", "year"], columns="sector", values="status")
        for (geo_id, year), row in val.iterrows():
            meta_row = meta.loc[(geo_id, year, price)]
            iso3, native_level = meta_row["iso3"], meta_row["native_level"]
            total_present = "TOTAL" in row.index and pd.notna(row.get("TOTAL"))
            total_val = float(row["TOTAL"]) if total_present else np.nan
            missing_all = [c for c in total_components if c not in row.index or pd.isna(row.get(c))]
            group_vals, group_missing = {}, {}
            for group, spec in group_specs.items():
                comps = spec["components"]
                miss = [c for c in comps if c not in row.index or pd.isna(row.get(c))]
                group_missing[group] = miss
                group_vals[group] = float(row[comps].sum()) if not miss else np.nan
            available_statuses = [st.loc[(geo_id, year), c] for c in st.columns
                                  if pd.notna(st.loc[(geo_id, year), c])]
            inherited_available = _worst_status(available_statuses, status_caution)
            if price == "constant_2020":
                for group in group_specs:
                    decisions.append({"geo_id": geo_id, "iso3": iso3, "native_level": native_level,
                                      "year": int(year), "price": price, "unit": "USD PPP million",
                                      "group": group, "decision": "not_attempted",
                                      "reason": "constant_price_non_additive_not_derived",
                                      "missing_components": pd.NA, "group_value": np.nan,
                                      "total_value": total_val, "check_sum_value": np.nan,
                                      "abs_diff": np.nan, "rel_diff": np.nan, "tolerance": np.nan,
                                      "inherited_status": pd.NA})
                continue
            all_complete = (len(missing_all) == 0) and total_present
            check_sum = abs_diff = rel_diff = tolerance = np.nan
            passed = False
            if all_complete:
                i_val, s_val = group_vals["I"], group_vals["S"]
                check_sum = float(row["A"] + i_val + s_val)
                abs_diff = abs(check_sum - total_val)
                rel_diff = abs_diff / abs(total_val) if total_val != 0 else np.nan
                tolerance = max(abs_tol, rel_tol * abs(total_val))
                passed = bool(abs_diff <= tolerance)
            all_statuses = [st.loc[(geo_id, year), c] for c in total_components + ["TOTAL"]
                            if c in st.columns and pd.notna(st.loc[(geo_id, year), c])]
            inherited_full = _worst_status(all_statuses, status_caution)
            for group, spec in group_specs.items():
                miss_group = group_missing[group]
                if miss_group:
                    decision, reason, missing = "not_usable", "incomplete_group_components", miss_group
                elif not total_present:
                    decision, reason, missing = "not_usable", "missing_total", ["TOTAL"]
                elif len(missing_all) > 0:
                    decision, reason, missing = "not_usable", "incomplete_other_components_for_total_check", missing_all
                elif passed:
                    decision, reason, missing = "usable", "total_check_passed", []
                else:
                    decision, reason, missing = "not_usable", "total_reconciliation_failed", []
                decisions.append({"geo_id": geo_id, "iso3": iso3, "native_level": native_level,
                                  "year": int(year), "price": price, "unit": "USD PPP million",
                                  "group": group, "decision": decision, "reason": reason,
                                  "missing_components": ";".join(missing) if missing else pd.NA,
                                  "group_value": group_vals[group] if not miss_group else np.nan,
                                  "total_value": total_val,
                                  "check_sum_value": check_sum if all_complete else np.nan,
                                  "abs_diff": abs_diff if all_complete else np.nan,
                                  "rel_diff": rel_diff if all_complete else np.nan,
                                  "tolerance": tolerance if all_complete else np.nan,
                                  "inherited_status": inherited_full if all_complete else inherited_available})
                if decision != "usable":
                    continue
                rec = meta_row.to_dict()
                rec.update({"geo_id": geo_id, "year": int(year), "price": "current", "sector": group,
                            "sector_name": spec["name"], "sector_group": group,
                            "sector_role": "derived_group_%s" % group,
                            "sector_additive_standard": False, "sector_is_detail": False,
                            "measure": "GVA", "unit": "USD PPP million",
                            "value": float(group_vals[group]), "status": "DERIVED",
                            "status_label": "Derived current-price GVA group; total check passed; inherited status %s" % inherited_full,
                            "source_status": pd.NA, "is_derived": True,
                            "derivation": "%s; checked A + I + S = TOTAL within tolerance max(%s, %s*abs(TOTAL))" % (
                                spec["formula"], abs_tol, rel_tol),
                            "is_normal_report": False, "is_total_measure": True,
                            "status_inherited": inherited_full,
                            "status_inherited_label": status_labels.get(inherited_full, inherited_full),
                            "derived_check_total_value": float(total_val),
                            "derived_check_group_sum_value": float(check_sum),
                            "derived_abs_diff": float(abs_diff), "derived_rel_diff": float(rel_diff),
                            "derived_tolerance": float(tolerance), "derived_check_passed": True,
                            "source_measure": "GVA", "source_activity": "+".join(spec["components"]),
                            "source_prices": "V", "source_unit": "USD_PPP", "unit_mult": 6,
                            "currency": "USD", "price_ref_year": pd.NA,
                            "dataflow_id": "DSD_REG_ECO@DF_GVA", "dataflow_version": dataflow_version,
                            "freq": "A", "territorial_type": "_Z", "codelist_version": "2.4",
                            "source": source_name})
                derived_rows.append(rec)
    decisions_df = pd.DataFrame(decisions)
    summary = (decisions_df.groupby(["price", "group", "decision", "reason"], dropna=False)
               .size().reset_index(name="n_groups").sort_values(["price", "group", "decision", "reason"]))
    derived_df = pd.DataFrame(derived_rows)
    return derived_df, decisions_df, summary


def finalize(df: pd.DataFrame) -> pd.DataFrame:
    for col in FINAL_COLUMNS:
        if col not in df.columns:
            df[col] = pd.NA
    df = df[FINAL_COLUMNS].copy()
    geo_set = set(df["geo_id"].astype(str))
    pid = df["parent_id"].astype("string")
    df["parent_in_data"] = (pid.notna() & pid.isin(geo_set)).astype(bool)
    for col in ["source", "geo_id", "geo_name", "iso3", "parent_id", "sector", "measure",
                "price", "unit", "status", "status_label", "source_status", "native_level",
                "codelist_level", "hierarchy_note", "parent_raw", "parent_type", "grid_family",
                "sector_name", "sector_group", "sector_role", "upstream_source", "source_measure",
                "source_activity", "source_prices", "source_unit", "currency", "dataflow_id",
                "dataflow_version", "freq", "territorial_type", "codelist_version",
                "status_inherited", "status_inherited_label"]:
        df[col] = df[col].astype("string")
    df["level"] = df["level"].astype("int8")
    df["year"] = df["year"].astype("int16")
    df["value"] = pd.to_numeric(df["value"], errors="raise").astype("float64")
    df["unit_mult"] = df["unit_mult"].astype("int8")
    df["price_ref_year"] = df["price_ref_year"].astype("Int16")
    for col in ["level_mismatch", "parent_in_data", "sector_additive_standard",
                "sector_is_detail", "is_derived", "is_normal_report", "is_total_measure"]:
        df[col] = df[col].astype(bool)
    for col in ["derived_check_total_value", "derived_check_group_sum_value", "derived_abs_diff",
                "derived_rel_diff", "derived_tolerance"]:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
    df["derived_check_passed"] = df["derived_check_passed"].astype("boolean")
    return df.sort_values(["geo_id", "year", "measure", "price", "sector"], kind="mergesort").reset_index(drop=True)


def build_all(root: Path) -> dict:
    root = Path(root)
    in_dir = root / "inputs" / "oecd"
    geo = build_geo_lookup(in_dir / "meta_codelist_regional" / "codelist.json")
    activity_names = build_activity_lookup(in_dir / "meta_codelist_activity" / "codelist.json")
    upstream_maps = build_upstream_maps(in_dir / "oecd_regional_metadata.xlsx")
    gdp, gdp_counts = build_gdp(root, geo, activity_names, upstream_maps)
    gva, gva_counts = build_gva(root, geo, activity_names, upstream_maps)
    derived, decisions, group_summary = derive_current_gva_groups(gva)
    # Drop all-NA columns per part before concat (explicitly mirrors pandas future behavior);
    # finalize() re-adds missing FINAL_COLUMNS and casts every dtype deterministically.
    parts = [x.dropna(axis=1, how="all") for x in (gdp, gva, derived) if len(x)]
    df = finalize(pd.concat(parts, ignore_index=True, sort=False) if len(parts) > 1 else parts[0])
    required_nulls = {c: int(df[c].isna().sum()) for c in REQUIRED if c not in {"iso3", "parent_id"}}
    bad_nulls = {k: v for k, v in required_nulls.items() if v}
    if bad_nulls:
        raise ValueError("Nulls in required fields: %s" % bad_nulls)
    if not np.isfinite(df["value"]).all():
        raise ValueError("Non-finite values in clean output")
    if df.duplicated(["source", "geo_id", "year", "sector", "measure", "price"], keep=False).any():
        raise ValueError("Duplicate keys in clean output")
    man = root / "manifests"
    man.mkdir(parents=True, exist_ok=True)
    decisions.to_csv(man / "oecd_derived_group_decisions.csv", index=False, encoding="utf-8")
    group_summary.to_csv(man / "oecd_derived_group_summary.csv", index=False, encoding="utf-8")
    out = root / "clean" / "oecd_regional_gdp_gva_1992_2025.parquet"
    write_parquet_atomic(df, out)
    summary = {"rows": int(len(df)), "gdp": gdp_counts, "gva": gva_counts,
               "derived_rows": int(len(derived)),
               "derived_groups": derived["sector"].value_counts().to_dict() if len(derived) else {},
               "years": [int(df["year"].min()), int(df["year"].max())],
               "levels": df["level"].value_counts().to_dict()}
    (man / "oecd_build_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                                 encoding="utf-8")
    print("OECD_REG_ECO: rows=%d derived=%d years=%d-%d" % (
        len(df), len(derived), df.year.min(), df.year.max()))
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Portable OECD regional GDP/GVA cleaner")
    ap.add_argument("--root", default=str(Path.cwd()))
    args = ap.parse_args(argv)
    build_all(Path(args.root).resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
