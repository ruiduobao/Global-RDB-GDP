# -*- coding: utf-8 -*-
"""Portable UNSD AMA (UN2/UN6) and IMF WEO (DataMapper) cleaning algorithms.

Ported from the project's original national-accounts cleaner (01_national):
- UNSD: melts UN2 (current USD) and UN6 (constant 2020 USD) workbooks into a
  tidy long table; maps indicator rows to GDP/GVA sectors; derives I = ISIC C-E +
  ISIC F and S = G-H + I + J-P only when all components exist; attaches
  year-aware footnotes; flags historical-entity overlap windows; isolates
  UN:835 (Tanzania mainland) and UN:836 (Zanzibar) as level=-1 non-whole-country.
- IMF: reshapes DataMapper indicator JSON into long rows; maps NGDPD/NGDPDPC/
  PPPGDP/PPPPC; assigns per-year status from vintage cutoffs (last compiled
  year, estimate year, later = projection) and marks inferred status.

Input contract (under --root, default CWD):
  inputs/national/REF_UNSD_M49/overview.html   (UN M49 table; OR m49.csv with
      columns M49 Code, ISO-alpha3 Code, ISO-alpha2 Code, Country or Area)
  inputs/national/UNSD_AMA_UN2/data.xlsx       (header row 3, years as columns;
      sheet 2 = footnotes: CountryID, Item, Footnote, year columns)
  inputs/national/UNSD_AMA_UN6/data.xlsx
  inputs/national/IMF_WEO/countries.json       ({"countries": {code: {...}}})
  inputs/national/IMF_WEO/NGDPD.json, NGDPDPC.json, PPPGDP.json, PPPPC.json
Outputs:
  clean/unsd_ama.parquet, clean/imf_weo.parquet, manifests/unsd_imf_build_summary.csv

Run: python -I unsd_imf_clean.py --root /path/to/data_root
Deps: numpy, pandas, pyarrow, openpyxl, lxml (for HTML M49; not needed for CSV).
"""
from __future__ import annotations

import argparse
import io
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

MIN_YEAR, MAX_YEAR = 1992, 2026
# Vintage-dependent cutoff for IMF DataMapper WEO vintages (edit for other vintages).
IMF_LAST_COMPILED_YEAR = 2024
IMF_ESTIMATE_YEAR = 2025

BASE_COLS = ["source", "geo_id", "geo_name", "iso3", "level", "parent_id", "year",
             "sector", "measure", "price", "unit", "value", "status"]
EXTRA_COLS = ["native_level", "source_geo_code", "source_geo_name", "iso3_working",
              "sector_native", "sector_method", "sector_components", "sector_std",
              "is_subset", "subset_of", "native_indicator_code", "native_indicator_name",
              "native_unit", "currency", "scale", "obs_status_native", "source_note",
              "footnote_flag", "is_historical", "overlap_flag", "overlap_group",
              "is_projection", "scope_caution", "source_version", "source_updated",
              "price_ref_year", "additivity_status", "component_proxy_allowed",
              "scope_id", "is_whole_country", "common_parent_id", "common_parent_name",
              "common_iso3", "scope_relation", "status_basis", "status_is_inferred",
              "is_estimate"]
ALL_COLS = BASE_COLS + EXTRA_COLS

UN_ITEMS = [
    ("Gross Domestic Product (GDP)", "GDP", "TOTAL", "GDP", "reported_total", 0, ""),
    ("Total Value Added", "GVA", "TOTAL", "GVA", "reported_total", 0, ""),
    ("Agriculture, hunting, forestry, fishing (ISIC A-B)", "GVA", "A", "GVA", "direct_single_component", 0, ""),
    ("Mining, Manufacturing, Utilities (ISIC C-E)", "GVA", "ISIC_CE", "GVA", "native_component", 0, ""),
    ("Manufacturing (ISIC D)", "GVA", "ISIC_D", "GVA", "native_component_subset", 1, "ISIC_CE"),
    ("Construction (ISIC F)", "GVA", "ISIC_F", "GVA", "native_component", 0, ""),
    ("Wholesale, retail trade, restaurants and hotels (ISIC G-H)", "GVA", "ISIC_GH", "GVA", "native_component", 0, ""),
    ("Transport, storage and communication (ISIC I)", "GVA", "ISIC_IT", "GVA", "native_component", 0, ""),
    ("Other Activities (ISIC J-P)", "GVA", "ISIC_JP", "GVA", "native_component", 0, ""),
]
UN_SHORT = {
    "Gross Domestic Product (GDP)": "GDP",
    "Total Value Added": "VA",
    "Agriculture, hunting, forestry, fishing (ISIC A-B)": "ISIC_A-B",
    "Mining, Manufacturing, Utilities (ISIC C-E)": "ISIC_C-E",
    "Manufacturing (ISIC D)": "ISIC_D",
    "Construction (ISIC F)": "ISIC_F",
    "Wholesale, retail trade, restaurants and hotels (ISIC G-H)": "ISIC_G-H",
    "Transport, storage and communication (ISIC I)": "ISIC_I",
    "Other Activities (ISIC J-P)": "ISIC_J-P",
}
UN_HIST_GROUPS = {
    "FORMER_NETHERLANDS_ANTILLES": ["530", "531", "534"],
    "SUDAN_FORMER_AND_SUCCESSORS": ["736", "728", "729"],
    "ETHIOPIA_FORMER_AND_SUCCESSORS": ["230", "231", "232"],
}
UN_HIST = {"200", "810", "890", "886", "720", "530", "736", "230"}

IMF_SPEC = {
    "NGDPD": ("TOTAL", "GDP", "current", "USD_billion_current", 1e9, "USD", "GDP, current prices (USD billions)"),
    "NGDPDPC": ("TOTAL", "GDP_PC", "current", "USD_current_per_capita", 1, "USD", "GDP per capita, current prices (USD)"),
    "PPPGDP": ("TOTAL", "GDP", "PPP_current", "intl$_billion_current", 1e9, "INTL_PPP", "GDP, current prices (PPP, intl dollars billions)"),
    "PPPPC": ("TOTAL", "GDP_PC", "PPP_current", "intl$_current_per_capita", 1, "INTL_PPP", "GDP per capita, current prices (PPP, intl dollars)"),
}


def load_m49(ref_dir: Path) -> dict:
    """Load UN M49 reference from overview.html (preferred) or m49.csv."""
    html_path = Path(ref_dir) / "overview.html"
    csv_path = Path(ref_dir) / "m49.csv"
    if html_path.exists():
        tables = pd.read_html(io.StringIO(html_path.read_text(encoding="utf-8", errors="ignore")))
        t = tables[0]
        col_m49, col_a2, col_a3, col_name = ("M49 Code", "ISO-alpha2 Code", "ISO-alpha3 Code", "Country or Area")
    elif csv_path.exists():
        t = pd.read_csv(csv_path, dtype=str)
        norm = {c.lower().replace("_", " "): c for c in t.columns}
        def pick(*names):
            for n in names:
                for k, v in norm.items():
                    if k == n:
                        return v
            raise KeyError("m49.csv missing column among %s" % (names,))
        col_m49 = pick("m49 code", "m49", "code")
        col_a2 = pick("iso-alpha2 code", "iso2", "iso alpha2 code")
        col_a3 = pick("iso-alpha3 code", "iso3", "iso alpha3 code")
        col_name = pick("country or area", "name", "country")
    else:
        raise FileNotFoundError("M49 reference missing: provide %s or %s" % (html_path, csv_path))
    t = t.copy()
    t[col_m49] = t[col_m49].astype(str).str.replace(r"\.0$", "", regex=True).str.zfill(3)
    t[col_a3] = t[col_a3].astype(str).str.strip()
    t[col_a2] = t[col_a2].astype(str).str.strip()
    m49_to_iso3, m49_to_name, iso2_to_iso3, iso3_to_name = {}, {}, {}, {}
    for _, r in t.iterrows():
        m49, a2, a3, nm = r[col_m49], r[col_a2], r[col_a3], str(r[col_name]).strip()
        m49_to_name[m49] = nm
        if re.fullmatch(r"[A-Z]{3}", a3):
            m49_to_iso3[m49] = a3
            iso3_to_name[a3] = nm
        if re.fullmatch(r"[A-Z]{2}", a2) and re.fullmatch(r"[A-Z]{3}", a3):
            iso2_to_iso3[a2] = a3
    iso2_to_iso3["EL"] = "GRC"
    official = set(m49_to_iso3.values()) | {"TWN"}
    iso2_to_iso3["XK"] = ""
    return dict(m49_to_iso3=m49_to_iso3, m49_to_name=m49_to_name,
                iso2_to_iso3=iso2_to_iso3, iso3_to_name=iso3_to_name, official_iso3=official)


def map_iso3(code, source, ref):
    """Return (official_iso3, working_code_note)."""
    code = str(code)
    official = ref["official_iso3"]
    if source == "IMF":
        if code == "WBG":
            return "PSE", "%s (IMF source code mapped to official ISO3 PSE)" % code
        if code in ("KOS", "UVK"):
            return "", "%s (IMF source code for Kosovo; XKX is user-assigned, not official ISO3)" % code
        return (code if code in official else ""), ("" if code in official else "%s working code" % code)
    if source == "UNSD":
        if code == "412":
            return "", "412 (Kosovo in UNSD AMA; XKX is user-assigned, not official ISO3)"
        if code == "835":
            return "", "835 is Tanzania mainland only; common national reference 834/TZA; no whole-country ISO3 assigned"
        if code == "836":
            return "", "836 Zanzibar is a separate statistical territory; no ISO3; common national reference 834/TZA only"
        return ref["m49_to_iso3"].get(code.zfill(3), ""), ""
    return "", ""


def empty_extras():
    return {c: "" for c in EXTRA_COLS}


def read_un_footnotes(path: Path, years) -> dict:
    fn = pd.read_excel(path, sheet_name=1, header=0, engine="openpyxl")
    yrs = [c for c in fn.columns if str(c).replace(".0", "").isdigit() and int(float(c)) in years]
    out = {}
    for _, r in fn.iterrows():
        cid = str(int(r["CountryID"]))
        item = str(r["Item"])
        note = "" if pd.isna(r["Footnote"]) else str(r["Footnote"]).strip()
        if not note:
            continue
        for c in yrs:
            if pd.notna(r[c]) and str(r[c]).strip():
                key = (cid, item, int(float(c)))
                out.setdefault(key, [])
                if note not in out[key]:
                    out[key].append(note)
    return {k: " | ".join(v) for k, v in out.items()}


def _un_geo_attrs(geo_id):
    """Scope metadata for UNSD statistical entities (835/836/412/historical)."""
    level, parent_id = 0, ""
    native_level = "UNSD AMA country/statistical entity"
    scope_caution = scope_id = is_whole_country = ""
    common_parent_id = common_parent_name = common_iso3 = scope_relation = ""
    if geo_id == "836":
        level = -1
        native_level = "UNSD separate statistical territory: Zanzibar (not child of 835)"
        scope_caution = ("UNSD 836 covers Zanzibar only; separate statistical territory, NOT child of 835 "
                         "and NOT whole-country TZA; common national reference 834/TZA only.")
        scope_id = "UNSD_AMA:836_zanzibar"
        is_whole_country = "0"
        common_parent_id, common_parent_name, common_iso3 = "834", "United Republic of Tanzania", "TZA"
        scope_relation = "separate_statistical_territory_common_national_reference_834_TZA_no_parent_in_source"
    elif geo_id == "835":
        level = -1
        native_level = "UNSD AMA statistical territory: Tanzania mainland only (not whole country)"
        scope_caution = ("UNSD 835 covers Tanzania mainland only; NOT whole-country TZA; do not treat/sum as "
                         "national total; common national reference 834/TZA not present as source parent.")
        scope_id = "UNSD_AMA:835_mainland"
        is_whole_country = "0"
        common_parent_id, common_parent_name, common_iso3 = "834", "United Republic of Tanzania", "TZA"
        scope_relation = "separate_statistical_territory_common_national_reference_834_TZA_no_parent_in_source"
    if geo_id == "412":
        scope_caution = "Kosovo; XKX is user-assigned working code, not official ISO3."
    if geo_id in UN_HIST:
        native_level = "historical statistical entity (former state/territory)"
    return dict(level=level, parent_id=parent_id, native_level=native_level,
                scope_caution=scope_caution, scope_id=scope_id, is_whole_country=is_whole_country,
                common_parent_id=common_parent_id, common_parent_name=common_parent_name,
                common_iso3=common_iso3, scope_relation=scope_relation)


def build_unsd(dl_dir: Path, ref: dict, min_year: int = MIN_YEAR, max_year: int = MAX_YEAR) -> pd.DataFrame:
    frames = []
    for tab, rel, price, unit, label_price in [
        ("UN2", "UNSD_AMA_UN2/data.xlsx", "current", "USD_current", "current prices (US Dollars)"),
        ("UN6", "UNSD_AMA_UN6/data.xlsx", "constant_2020", "USD_constant_2020", "constant 2020 prices (US Dollars)"),
    ]:
        path = Path(dl_dir) / rel
        d = pd.read_excel(path, header=2, engine="openpyxl")
        d["CountryID"] = d["CountryID"].astype(int).astype(str)
        d["Country"] = d["Country"].astype(str).str.strip()
        d["IndicatorName"] = d["IndicatorName"].astype(str).str.strip()
        year_cols = [c for c in d.columns if str(c).replace(".0", "").isdigit()
                     and min_year <= int(float(c)) <= max_year]
        years = [int(float(c)) for c in year_cols]
        d = d[d["IndicatorName"].isin([x[0] for x in UN_ITEMS])].copy()
        long = d.melt(id_vars=["CountryID", "Country", "IndicatorName"],
                      value_vars=year_cols, var_name="year_raw", value_name="value")
        long["year"] = long["year_raw"].astype(float).astype(int)
        long["value"] = pd.to_numeric(long["value"], errors="coerce")
        long = long[np.isfinite(long["value"])].copy()
        note_map = read_un_footnotes(path, set(years))
        spec = {x[0]: x[1:] for x in UN_ITEMS}
        rows = []
        for r in long.itertuples(index=False):
            measure, sector, _, method, subset, subset_of = spec[r.IndicatorName]
            geo_id = r.CountryID
            iso3, iso_note = map_iso3(geo_id, "UNSD", ref)
            attrs = _un_geo_attrs(geo_id)
            note = note_map.get((geo_id, r.IndicatorName, r.year), "")
            extra = empty_extras()
            extra.update(source_geo_code=geo_id, source_geo_name=r.Country,
                         iso3_working="XKX" if geo_id == "412" else "",
                         sector_native=UN_SHORT[r.IndicatorName],
                         sector_method=method, sector_components="",
                         sector_std=("I" if subset_of == "ISIC_CE" else sector),
                         is_subset=int(subset), subset_of=subset_of,
                         native_indicator_code=UN_SHORT[r.IndicatorName],
                         native_indicator_name=r.IndicatorName,
                         native_unit="US Dollars, %s" % label_price,
                         currency="USD", scale=1, obs_status_native=tab,
                         source_note=note, footnote_flag=int(bool(note)),
                         is_historical=int(geo_id in UN_HIST), overlap_flag=0, overlap_group="",
                         is_projection=0,
                         source_version="UNSD AMA table %s (%s); project archived snapshot; workbook 1970-2024" % (
                             tab, "current USD" if tab == "UN2" else "constant 2020 USD"),
                         source_updated="snapshot",
                         price_ref_year="2020" if tab == "UN6" else "",
                         **attrs)
            rows.append({"source": "UNSD_AMA", "geo_id": geo_id, "geo_name": r.Country,
                         "iso3": iso3, "level": attrs["level"], "parent_id": attrs["parent_id"],
                         "year": int(r.year), "sector": sector, "measure": measure,
                         "price": price, "unit": unit, "value": float(r.value),
                         "status": "compiled", **extra})
        # derived I/S three-sector rows from reported components (complete rows only)
        wide = long.pivot_table(index=["CountryID", "Country", "year"], columns="IndicatorName",
                                values="value", aggfunc="first")
        I_CE = "Mining, Manufacturing, Utilities (ISIC C-E)"
        I_F = "Construction (ISIC F)"
        S_parts = ["Wholesale, retail trade, restaurants and hotels (ISIC G-H)",
                   "Transport, storage and communication (ISIC I)",
                   "Other Activities (ISIC J-P)"]
        for (cid, cname, yr), row in wide.iterrows():
            cid = str(cid)
            iso3, _ = map_iso3(cid, "UNSD", ref)
            attrs = _un_geo_attrs(cid)
            for code, parts, label, comps in [
                ("I", [I_CE, I_F], "sum_reported_components", "ISIC C-E + ISIC F"),
                ("S", S_parts, "sum_reported_components", "ISIC G-H + ISIC I + ISIC J-P"),
            ]:
                vals = row.reindex(parts)
                if not vals.notna().all():
                    continue
                extra = empty_extras()
                extra.update(source_geo_code=cid, source_geo_name=cname,
                             iso3_working="XKX" if cid == "412" else "",
                             sector_native=comps, sector_method=label,
                             sector_components=comps, sector_std=code,
                             is_subset=0, subset_of="",
                             native_indicator_code="derived_" + code,
                             native_indicator_name="Derived from UNSD reported components",
                             native_unit="US Dollars, %s" % label_price,
                             currency="USD", scale=1, obs_status_native="derived",
                             source_note="Derived sum of reported components; component footnotes apply.",
                             footnote_flag=0, is_historical=int(cid in UN_HIST),
                             overlap_flag=0, overlap_group="", is_projection=0,
                             source_version="UNSD AMA table %s (%s); project archived snapshot; workbook 1970-2024" % (
                                 tab, "current USD" if tab == "UN2" else "constant 2020 USD"),
                             source_updated="snapshot",
                             price_ref_year="2020" if tab == "UN6" else "",
                             **attrs)
                rows.append({"source": "UNSD_AMA", "geo_id": cid, "geo_name": cname,
                             "iso3": iso3, "level": attrs["level"], "parent_id": attrs["parent_id"],
                             "year": int(yr), "sector": code, "measure": "GVA",
                             "price": price, "unit": unit, "value": float(vals.sum()),
                             "status": "derived", **extra})
        frames.append(pd.DataFrame(rows))

    df = pd.concat(frames, ignore_index=True)
    df["overlap_group"] = ""
    df["overlap_flag"] = 0
    for gname, members in UN_HIST_GROUPS.items():
        member_set = set(members)
        pred_set = member_set & UN_HIST
        sub = df[df["geo_id"].isin(member_set)]
        years_by_geo = sub.groupby("geo_id")["year"].apply(lambda s: set(s.astype(int))).to_dict()
        pred_years = set().union(*[years_by_geo.get(g, set()) for g in pred_set]) if pred_set else set()
        other = member_set - pred_set
        other_years = set().union(*[years_by_geo.get(g, set()) for g in other]) if other else set()
        ovyears = pred_years & other_years
        m = df["geo_id"].isin(member_set)
        df.loc[m, "overlap_group"] = gname
        df.loc[m & df["year"].isin(ovyears), "overlap_flag"] = 1
    df["source_note"] = df["source_note"].fillna("")
    df["scope_caution"] = df["scope_caution"].fillna("")
    return df


def build_imf(dl_dir: Path, ref: dict, min_year: int = MIN_YEAR, max_year: int = MAX_YEAR,
              last_compiled_year: int = IMF_LAST_COMPILED_YEAR,
              estimate_year: int = IMF_ESTIMATE_YEAR) -> pd.DataFrame:
    dl_dir = Path(dl_dir)
    countries = json.loads((dl_dir / "IMF_WEO" / "countries.json").read_text(encoding="utf-8"))["countries"]
    rows = []
    for ind, (sector, measure, price, unit, scale, currency, native_name) in IMF_SPEC.items():
        j = json.loads((dl_dir / ("IMF_WEO/" + ind + ".json")).read_text(encoding="utf-8"))
        values = j["values"][ind]
        for code, yv in values.items():
            if code not in countries:
                continue
            entry = countries.get(code, code)
            name = entry.get("label", code) if isinstance(entry, dict) else str(entry)
            iso3, iso_note = map_iso3(code, "IMF", ref)
            for ystr, v in yv.items():
                try:
                    y = int(ystr)
                except Exception:
                    continue
                if y < min_year or y > max_year or v is None:
                    continue
                try:
                    v = float(v)
                except Exception:
                    continue
                if not np.isfinite(v):
                    continue
                if y <= last_compiled_year:
                    status, proj, est = "compiled", 0, 0
                elif y == estimate_year:
                    status, proj, est = "inferred_estimate", 0, 1
                else:
                    status, proj, est = "inferred_projection", 1, 0
                extra = empty_extras()
                extra.update(source_geo_code=code, source_geo_name=name,
                             iso3_working="XKX" if code in ("KOS", "UVK") else "",
                             native_level="IMF WEO economy", sector_native="TOTAL",
                             sector_method="reported_total", sector_components="",
                             sector_std="TOTAL", is_subset=0, subset_of="",
                             native_indicator_code=ind, native_indicator_name=native_name,
                             native_unit=native_name, currency=currency, scale=scale,
                             obs_status_native="per-year status inferred from vintage cutoff, not source-stated",
                             source_note=iso_note, footnote_flag=0, is_historical=0,
                             overlap_flag=0, overlap_group="", is_projection=proj,
                             status_basis="inferred_from_vintage_cutoff_not_source_stated",
                             status_is_inferred=1, is_estimate=est,
                             scope_caution=("Kosovo; source code " + code + "; XKX is user-assigned working code, "
                                            "not official ISO3" if code in ("KOS", "UVK") else ""),
                             source_version="IMF WEO (DataMapper API); per-year status inferred from vintage/cutoff, "
                                            "not source-stated",
                             source_updated="vintage")
                rows.append({"source": "IMF_WEO", "geo_id": code, "geo_name": name,
                             "iso3": iso3, "level": 0, "parent_id": "", "year": y,
                             "sector": sector, "measure": measure, "price": price,
                             "unit": unit, "value": v, "status": status, **extra})
    return pd.DataFrame(rows)


def finalize_national(df: pd.DataFrame) -> pd.DataFrame:
    df = df.reindex(columns=ALL_COLS).copy()
    df["geo_id"] = df["geo_id"].astype(str)
    df["parent_id"] = df["parent_id"].fillna("").astype(str)
    df["iso3"] = df["iso3"].fillna("").astype(str)
    df["geo_name"] = df["geo_name"].astype(str)
    df["year"] = df["year"].astype("int32")
    df["level"] = df["level"].astype("int8")
    df["value"] = df["value"].astype("float64")
    df["scale"] = pd.to_numeric(df["scale"], errors="coerce").fillna(1).astype("float64")
    for c in [c for c in ALL_COLS if c not in ("year", "level", "value", "scale")]:
        df[c] = df[c].fillna("").astype(str)
    ref_map = {"constant_2020": "2020", "constant_2015": "2015", "PPP_constant_2021": "2021"}
    blank_ref = df["price_ref_year"] == ""
    df.loc[blank_ref, "price_ref_year"] = df.loc[blank_ref, "price"].map(ref_map).fillna("")
    blank_scope = df["scope_id"] == ""
    df.loc[blank_scope, "scope_id"] = df.loc[blank_scope, "source"] + ":" + df.loc[blank_scope, "geo_id"]
    blank_wc = df["is_whole_country"] == ""
    df.loc[blank_wc, "is_whole_country"] = np.where(df.loc[blank_wc, "level"] == 0, "1", "0")
    blank_add = df["additivity_status"] == ""
    is_const = df["price"].str.startswith("constant")
    is_der = df["status"] == "derived"
    df.loc[blank_add & is_const & is_der, "additivity_status"] = "non_additive_chain_linked_derived_sum"
    df.loc[blank_add & is_const & ~is_der, "additivity_status"] = "chain_linked_native_value_not_additive_to_total"
    df.loc[blank_add & ~is_const & is_der, "additivity_status"] = "additive_current_prices_derived_sum"
    df.loc[blank_add & ~is_const & ~is_der, "additivity_status"] = "source_value"
    blank_cpa = df["component_proxy_allowed"] == ""
    df.loc[blank_cpa, "component_proxy_allowed"] = np.where(is_const & is_der, "0", "1")
    blank_basis = df["status_basis"] == ""
    df.loc[blank_basis & is_der, "status_basis"] = "arithmetic_sum_of_reported_components"
    df.loc[blank_basis & ~is_der, "status_basis"] = "source_compiled_series"
    blank_inf = df["status_is_inferred"] == ""
    df.loc[blank_inf, "status_is_inferred"] = "0"
    blank_est = df["is_estimate"] == ""
    df.loc[blank_est, "is_estimate"] = np.where(
        df.loc[blank_est, "status"].isin(["estimated", "estimate", "inferred_estimate"]), "1", "0")
    for c in ["is_subset", "subset_of", "footnote_flag", "is_historical", "overlap_flag", "is_projection",
              "is_whole_country", "component_proxy_allowed", "status_is_inferred", "is_estimate"]:
        df[c] = df[c].astype(str)
    df = df.sort_values(["source", "geo_id", "year", "sector", "measure", "price", "unit"],
                        kind="mergesort").reset_index(drop=True)
    key = ["source", "geo_id", "year", "sector", "measure", "price", "unit"]
    dup = int(df.duplicated(key).sum())
    if dup:
        raise ValueError("duplicate rows on %s: %d" % (key, dup))
    if not np.isfinite(df["value"]).all():
        raise ValueError("non-finite values present")
    return df


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Portable UNSD AMA + IMF WEO cleaner")
    ap.add_argument("--root", default=str(Path.cwd()), help="data root (inputs/ and clean/ live here)")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    in_dir = root / "inputs" / "national"
    ref = load_m49(in_dir / "REF_UNSD_M49")
    parts = {
        "UNSD_AMA": finalize_national(build_unsd(in_dir, ref)),
        "IMF_WEO": finalize_national(build_imf(in_dir, ref)),
    }
    clean = root / "clean"
    clean.mkdir(parents=True, exist_ok=True)
    summaries = []
    for source, df in parts.items():
        out = clean / (source.lower() + ".parquet")
        write_parquet_atomic(df, out)
        summaries.append(dict(source=source, rows=len(df), geos=df["geo_id"].nunique(),
                              years="%d-%d" % (df.year.min(), df.year.max()),
                              sectors="|".join(sorted(df["sector"].unique())),
                              measures="|".join(sorted(df["measure"].unique())),
                              prices="|".join(sorted(df["price"].unique())),
                              negatives=int((df["value"] < 0).sum()),
                              zeros=int((df["value"] == 0).sum())))
        print("%s: rows=%d geos=%d years=%d-%d" % (source, len(df), df.geo_id.nunique(),
                                                   df.year.min(), df.year.max()))
    man = root / "manifests"
    man.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(summaries).to_csv(man / "unsd_imf_build_summary.csv", index=False, encoding="utf-8-sig")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
