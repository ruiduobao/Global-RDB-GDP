# -*- coding: utf-8 -*-
"""Build standardized national GDP long tables from archived raw inputs.

Run with: python -I -B build_clean.py --base WORK_DIRECTORY
Outputs: clean/wdi.parquet and clean/eurostat_na.parquet in WORK_DIRECTORY.
Both source groups and the M49 reference are required.

Design rules:
- One tidy row per source x geo x year x sector x measure x price x unit.
- Only finite numeric values are written; missing cells are never imputed.
- Negative reported values are preserved.
- source geo IDs and names stay as strings; standard ISO3 is blank where no
  official ISO 3166-1 alpha-3 code exists (working codes kept separately).
- GDP and GVA are distinct measures. Three-sector A/I/S rows derived by summing
  reported components are marked status=derived and carry sector_components.
"""
import argparse
from pathlib import Path
import io, json, re
import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]

MIN_YEAR, MAX_YEAR = 1992, 2026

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


# ----------------------------------------------------------------------------
# Reference mappings (UNSD M49 page + manual documented fixes)
# ----------------------------------------------------------------------------
def load_m49():
    tables = pd.read_html(io.StringIO((DL / "REF_UNSD_M49" / "overview.html").read_text(encoding="utf-8", errors="ignore")))
    t = tables[0]
    t["M49 Code"] = t["M49 Code"].astype(str).str.replace(r"\.0$", "", regex=True).str.zfill(3)
    t["ISO-alpha3 Code"] = t["ISO-alpha3 Code"].astype(str).str.strip()
    t["ISO-alpha2 Code"] = t["ISO-alpha2 Code"].astype(str).str.strip()
    m49_to_iso3 = {}
    m49_to_name = {}
    iso2_to_iso3 = {}
    iso3_to_name = {}
    for _, r in t.iterrows():
        m49, a2, a3, nm = r["M49 Code"], r["ISO-alpha2 Code"], r["ISO-alpha3 Code"], str(r["Country or Area"]).strip()
        m49_to_name[m49] = nm
        if re.fullmatch(r"[A-Z]{3}", a3):
            m49_to_iso3[m49] = a3
            iso3_to_name[a3] = nm
        if re.fullmatch(r"[A-Z]{2}", a2) and re.fullmatch(r"[A-Z]{3}", a3):
            iso2_to_iso3[a2] = a3
    # Eurostat uses EL for Greece; ISO 3166-1 assigns TWN (not in M49 table)
    iso2_to_iso3["EL"] = "GRC"
    official = set(m49_to_iso3.values()) | {"TWN"}
    # M49 835/836 are UNSD AMA statistical entities, not M49 codes; 835 mainland TZA.
    iso2_to_iso3["XK"] = ""
    return dict(m49_to_iso3=m49_to_iso3, m49_to_name=m49_to_name,
                iso2_to_iso3=iso2_to_iso3, iso3_to_name=iso3_to_name, official_iso3=official)


REF = None


def map_iso3(code, source):
    """Return (official_iso3, working_code_note)."""
    code = str(code)
    if source == "WDI":
        if code == "XKX":
            return "", "XKX (World Bank working code; not official ISO 3166-1 alpha-3)"
        return (code if code in REF["official_iso3"] else ""), ("" if code in REF["official_iso3"] else f"{code} working code")
    if source == "IMF":
        special = {"WBG": "PSE"}
        if code in special:
            return special[code], f"{code} (IMF source code mapped to official ISO3 {special[code]})"
        if code in ("KOS", "UVK"):
            return "", f"{code} (IMF source code for Kosovo; XKX is user-assigned, not official ISO3)"
        return (code if code in REF["official_iso3"] else ""), ("" if code in REF["official_iso3"] else f"{code} working code")
    if source == "EUROSTAT":
        if code == "XK":
            return "", "XK (Eurostat code for Kosovo; XKX is user-assigned, not official ISO3)"
        iso3 = REF["iso2_to_iso3"].get(code, "")
        return iso3, ("" if iso3 else f"{code} working code")
    if source == "UNSD":
        if code == "412":
            return "", "412 (Kosovo in UNSD AMA; XKX is user-assigned, not official ISO3)"
        if code == "835":
            return "", "835 is Tanzania mainland only; common national reference 834/TZA; no whole-country ISO3 assigned"
        if code == "836":
            return "", "836 Zanzibar is a separate statistical territory; no ISO3; common national reference 834/TZA only"
        return REF["m49_to_iso3"].get(code.zfill(3), ""), ""
    return "", ""


def empty_extras():
    return {c: "" for c in EXTRA_COLS}


# ----------------------------------------------------------------------------
# WDI (reused six + supplemental ten)
# ----------------------------------------------------------------------------
WDI_SPEC = {
    "NY.GDP.MKTP.CN": ("TOTAL", "GDP", "current", "LCU_current", 1, "LCU", "GDP (current LCU)", 0, ""),
    "NY.GDP.MKTP.KD": ("TOTAL", "GDP", "constant_2015", "USD_constant_2015", 1, "USD", "GDP (constant 2015 US$)", 0, ""),
    "NY.GDP.MKTP.PP.KD": ("TOTAL", "GDP", "PPP_constant_2021", "intl$_constant_2021", 1, "INTL_PPP", "GDP, PPP (constant 2021 international $)", 0, ""),
    "NY.GDP.MKTP.PP.CD": ("TOTAL", "GDP", "PPP_current", "intl$_current", 1, "INTL_PPP", "GDP, PPP (current international $)", 0, ""),
    "NY.GDP.PCAP.CD": ("TOTAL", "GDP_PC", "current", "USD_current_per_capita", 1, "USD", "GDP per capita (current US$)", 0, ""),
    "NY.GDP.PCAP.KD": ("TOTAL", "GDP_PC", "constant_2015", "USD_constant_2015_per_capita", 1, "USD", "GDP per capita (constant 2015 US$)", 0, ""),
    "NY.GDP.PCAP.PP.KD": ("TOTAL", "GDP_PC", "PPP_constant_2021", "intl$_constant_2021_per_capita", 1, "INTL_PPP", "GDP per capita, PPP (constant 2021 international $)", 0, ""),
    "NY.GDP.PCAP.PP.CD": ("TOTAL", "GDP_PC", "PPP_current", "intl$_current_per_capita", 1, "INTL_PPP", "GDP per capita, PPP (current international $)", 0, ""),
    "NV.AGR.TOTL.CN": ("A", "GVA", "current", "LCU_current", 1, "LCU", "Agriculture, forestry, and fishing, value added (current LCU)", 0, ""),
    "NV.IND.TOTL.CN": ("I", "GVA", "current", "LCU_current", 1, "LCU", "Industry (including construction), value added (current LCU)", 0, ""),
    "NV.SRV.TOTL.CN": ("S", "GVA", "current", "LCU_current", 1, "LCU", "Services, value added (current LCU)", 0, ""),
    "NV.AGR.TOTL.KD": ("A", "GVA", "constant_2015", "USD_constant_2015", 1, "USD", "Agriculture, forestry, and fishing, value added (constant 2015 US$)", 0, ""),
    "NV.IND.TOTL.KD": ("I", "GVA", "constant_2015", "USD_constant_2015", 1, "USD", "Industry (including construction), value added (constant 2015 US$)", 0, ""),
    "NV.SRV.TOTL.KD": ("S", "GVA", "constant_2015", "USD_constant_2015", 1, "USD", "Services, value added (constant 2015 US$)", 0, ""),
    "NV.IND.MANF.CN": ("ISIC_D", "GVA", "current", "LCU_current", 1, "LCU", "Manufacturing, value added (current LCU)", 1, "I"),
    "NV.IND.MANF.KD": ("ISIC_D", "GVA", "constant_2015", "USD_constant_2015", 1, "USD", "Manufacturing, value added (constant 2015 US$)", 1, "I"),
}


def build_wdi():
    wbc = json.loads((DL / "WDI_WBC" / "data.json").read_text(encoding="utf-8"))
    directory = {x["id"]: x["name"] for x in wbc[1] if x["region"]["id"] != "NA"}
    rows = []
    for code, (sector, measure, price, unit, scale, currency, native_name, is_subset, subset_of) in WDI_SPEC.items():
        j = json.loads((DL / ("WDI_" + code) / "data.json").read_text(encoding="utf-8"))
        meta, data = j[0], j[1]
        assert meta["pages"] == 1 and meta["sourceid"] == "2"
        seen = set()
        for rec in data:
            c = rec.get("countryiso3code") or ""
            if c not in directory:
                continue
            y = int(rec["date"])
            if y < MIN_YEAR or y > MAX_YEAR:
                continue
            v = rec.get("value")
            if v is None:
                continue
            try:
                v = float(v)
            except Exception:
                continue
            if not np.isfinite(v):
                continue
            key = (c, y)
            if key in seen:
                raise ValueError(f"duplicate WDI row {code} {c} {y}")
            seen.add(key)
            iso3, iso_note = map_iso3(c, "WDI")
            extra = empty_extras()
            extra.update(source_geo_code=c, source_geo_name=directory[c],
                         iso3_working=(c if c not in REF["official_iso3"] else ""),
                         native_level="World Bank WDI economy",
                         sector_native=sector, sector_method="reported",
                         sector_components="",
                         sector_std=("I" if is_subset else sector),
                         is_subset=is_subset, subset_of=subset_of,
                         native_indicator_code=code, native_indicator_name=native_name,
                         native_unit=native_name, currency=currency, scale=scale,
                         obs_status_native="" if not rec.get("obs_status") else str(rec.get("obs_status")),
                         source_note=iso_note, footnote_flag=0,
                         is_historical=0, overlap_flag=0, overlap_group="",
                         is_projection=0, scope_caution="",
                         source_version=f"World Bank WDI indicator {code}; API source=2; lastupdated {meta.get('lastupdated')}",
                         source_updated=str(meta.get("lastupdated")))
            rows.append({
                "source": "WDI", "geo_id": c, "geo_name": directory[c],
                "iso3": iso3, "level": 0, "parent_id": "", "year": y,
                "sector": sector, "measure": measure, "price": price,
                "unit": unit, "value": v, "status": "compiled", **extra})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------
# Eurostat national accounts (nama_10_a10 GVA by NACE, nama_10_gdp GDP)
# ----------------------------------------------------------------------------
EU_UNITS = {
    "CP_MEUR": ("current", "EUR_million_current", "EUR", 1e6),
    "CLV20_MEUR": ("constant_2020", "EUR_million_constant_2020", "EUR", 1e6),
    "CP_MNAC": ("current", "LCU_million_current", "NAC", 1e6),
    "CLV20_MNAC": ("constant_2020", "LCU_million_constant_2020", "NAC", 1e6),
    "CP_MPPS_EU27_2020": ("current", "PPS_million_current", "PPS", 1e6),
}
EU_NACE = ["TOTAL", "A", "B-E", "C", "F", "G-I", "J", "K", "L", "M_N", "O-Q", "R-U"]
EU_S_PARTS = ["G-I", "J", "K", "L", "M_N", "O-Q", "R-U"]


def eu_status(flag):
    flag = "" if flag is None else str(flag)
    if flag.lower() in ("e", "c"):
        return "estimated"
    if flag == "" or flag in ("a", "p", "b", "d", "r", "n", "u"):
        return "reported"
    return "reported"


def decode_eurostat(path, na_item, units, nace_filter=None):
    j = json.loads(path.read_text(encoding="utf-8"))
    dims = j["id"]
    shape = j["size"]
    cats = {d: j["dimension"][d]["category"]["index"] for d in dims}
    labels = {d: {v: k for k, v in cats[d].items()} for d in dims}
    keys = list(j["value"].keys())
    flat = np.fromiter((int(k) for k in keys), dtype=np.int64, count=len(keys))
    vals = np.fromiter((float(j["value"][k]) for k in keys), dtype=float, count=len(keys))
    pos = np.unravel_index(flat, shape)
    # build label arrays for each dim in category-index order
    arrs = {}
    for d in dims:
        n = len(cats[d])
        a = np.empty(n, dtype=object)
        for code, idx in cats[d].items():
            a[idx] = code
        arrs[d] = a
    sel = np.ones(len(keys), dtype=bool)
    if "na_item" in dims:
        sel &= arrs["na_item"][pos[dims.index("na_item")]] == na_item
    if "unit" in dims:
        sel &= np.isin(arrs["unit"][pos[dims.index("unit")]], list(units))
    if "nace_r2" in dims:
        if nace_filter is not None:
            sel &= np.isin(arrs["nace_r2"][pos[dims.index("nace_r2")]], nace_filter)
    if "time" in dims:
        t = arrs["time"][pos[dims.index("time")]]
        ty = np.array([int(x) if str(x).isdigit() else -1 for x in t])
        sel &= (ty >= MIN_YEAR) & (ty <= MAX_YEAR)
    if "geo" in dims:
        g = arrs["geo"][pos[dims.index("geo")]]
        # keep ISO2-like country codes only; drop EU/EA aggregate codes
        gsel = np.array([bool(re.fullmatch(r"[A-Z]{2}", str(x))) and str(x) not in ("EU", "EA") for x in g])
        sel &= gsel
    if not sel.any():
        return pd.DataFrame()
    out = {"geo": arrs["geo"][pos[dims.index("geo")]][sel] if "geo" in dims else "",
           "time": arrs["time"][pos[dims.index("time")]][sel].astype(int)}
    if "nace_r2" in dims:
        out["nace"] = arrs["nace_r2"][pos[dims.index("nace_r2")]][sel]
    out["unit"] = arrs["unit"][pos[dims.index("unit")]][sel]
    out["value"] = vals[sel]
    status_map = j.get("status", {})
    flag = np.array([status_map.get(str(int(k)), "") for k in flat[sel]], dtype=object)
    out["flag"] = flag
    return pd.DataFrame(out)


def build_eurostat():
    rows = []
    # --- GVA by NACE: nama_10_a10, B1G ---
    gva = decode_eurostat(DL / "EUROSTAT_nama_10_a10" / "data.json", "B1G", EU_UNITS.keys(), EU_NACE)
    # geo labels from JSON
    jg = json.loads((DL / "EUROSTAT_nama_10_a10" / "data.json").read_text(encoding="utf-8"))
    geo_labels = jg["dimension"]["geo"]["category"]["label"]
    unit_labels = jg["dimension"]["unit"]["category"]["label"]
    nace_labels = jg["dimension"]["nace_r2"]["category"]["label"]

    # value lookup and flag lookup
    vmap = {(r.geo, int(r.time), r.unit, r.nace): float(r.value) for r in gva.itertuples(index=False)}
    fmap = {(r.geo, int(r.time), r.unit, r.nace): ("" if r.flag is None else str(r.flag)) for r in gva.itertuples(index=False)}
    geos = sorted(gva["geo"].unique())
    years = sorted(int(x) for x in gva["time"].unique())

    def add_row(geo, yr, unit, sector, sector_native, method, comps, val, status, flag_detail, subset=0, subset_of=""):
        iso3, iso_note = map_iso3(geo, "EUROSTAT")
        price, unit_std, currency, scale = EU_UNITS[unit]
        extra = empty_extras()
        extra.update(source_geo_code=geo, source_geo_name=geo_labels.get(geo, geo),
                     iso3_working=("XKX" if geo == "XK" else ""),
                     native_level="Eurostat reporting country",
                     sector_native=sector_native, sector_method=method,
                     sector_components=comps, sector_std=("I" if sector in ("NACE_C", "NACE_B-E", "NACE_F") else "S" if sector.startswith("NACE_") and sector not in ("NACE_C", "NACE_B-E", "NACE_F") else sector),
                     is_subset=subset, subset_of=subset_of,
                     native_indicator_code="B1G", native_indicator_name="Value added, gross (B1G)",
                     native_unit=unit_labels.get(unit, unit), currency=currency, scale=scale,
                     obs_status_native=flag_detail, source_note=iso_note,
                     footnote_flag=0, is_historical=0, overlap_flag=0, overlap_group="",
                     is_projection=0,
                     scope_caution=("Kosovo* (Eurostat label); XKX is user-assigned, not official ISO3" if geo == "XK" else ""),
                     source_version="Eurostat nama_10_a10 (GVA at basic prices by NACE Rev.2), API updated 2026-12-09T23:00:00+0100",
                     source_updated="2026-12-09T23:00:00+0100")
        rows.append({
            "source": "EUROSTAT_NA", "geo_id": geo, "geo_name": geo_labels.get(geo, geo),
            "iso3": iso3, "level": 0, "parent_id": "", "year": int(yr),
            "sector": sector, "measure": "GVA", "price": price, "unit": unit_std,
            "value": float(val), "status": status, **extra})

    for geo in geos:
        for yr in years:
            for unit in EU_UNITS:
                base = (geo, yr, unit)
                if all(base + (n,) in vmap for n in ("B-E", "F")):
                    pass
                # TOTAL
                if base + ("TOTAL",) in vmap:
                    add_row(geo, yr, unit, "TOTAL", "TOTAL", "reported_total", "",
                            vmap[base + ("TOTAL",)], eu_status(fmap[base + ("TOTAL",)]),
                            fmap[base + ("TOTAL",)])
                # A
                if base + ("A",) in vmap:
                    add_row(geo, yr, unit, "A", "A", "direct_single_component", "",
                            vmap[base + ("A",)], eu_status(fmap[base + ("A",)]),
                            fmap[base + ("A",)])
                # I = B-E + F
                if base + ("B-E",) in vmap and base + ("F",) in vmap:
                    val = vmap[base + ("B-E",)] + vmap[base + ("F",)]
                    fl = "derived" + ";components:" + ",".join(sorted(set([fmap[base + ("B-E",)], fmap[base + ("F",)]])))
                    add_row(geo, yr, unit, "I", "B-E+F", "sum_reported_components",
                            "B-E + F", val, "derived", fl)
                # S = G-I + J + K + L + M_N + O-Q + R-U
                if all(base + (n,) in vmap for n in EU_S_PARTS):
                    val = sum(vmap[base + (n,)] for n in EU_S_PARTS)
                    fl = "derived;components:" + ",".join(sorted(set(fmap[base + (n,)] for n in EU_S_PARTS)))
                    add_row(geo, yr, unit, "S", "+".join(EU_S_PARTS), "sum_reported_components",
                            " + ".join(EU_S_PARTS), val, "derived", fl)
                # native detail rows (except A and TOTAL which are standard above)
                for n in ["B-E", "C", "F", "G-I", "J", "K", "L", "M_N", "O-Q", "R-U"]:
                    if base + (n,) in vmap:
                        is_sub = int(n == "C")
                        add_row(geo, yr, unit, "NACE_" + n.replace("_", "-"), n,
                                "native_component_subset" if is_sub else "native_component", "",
                                vmap[base + (n,)], eu_status(fmap[base + (n,)]),
                                fmap[base + (n,)], subset=is_sub,
                                subset_of=("NACE_B-E" if is_sub else ""))

    # --- GDP total: nama_10_gdp, B1GQ ---
    gdp = decode_eurostat(DL / "EUROSTAT_nama_10_gdp" / "data.json", "B1GQ", EU_UNITS.keys(), None)
    jg2 = json.loads((DL / "EUROSTAT_nama_10_gdp" / "data.json").read_text(encoding="utf-8"))
    geo_labels2 = jg2["dimension"]["geo"]["category"]["label"]
    unit_labels2 = jg2["dimension"]["unit"]["category"]["label"]
    for r in gdp.itertuples(index=False):
        geo, yr, unit = r.geo, int(r.time), r.unit
        iso3, iso_note = map_iso3(geo, "EUROSTAT")
        price, unit_std, currency, scale = EU_UNITS[unit]
        fl = "" if r.flag is None else str(r.flag)
        extra = empty_extras()
        extra.update(source_geo_code=geo, source_geo_name=geo_labels2.get(geo, geo),
                     iso3_working=("XKX" if geo == "XK" else ""),
                     native_level="Eurostat reporting country",
                     sector_native="TOTAL", sector_method="reported_total",
                     sector_components="", sector_std="TOTAL",
                     is_subset=0, subset_of="",
                     native_indicator_code="B1GQ", native_indicator_name="Gross domestic product at market prices (B1GQ)",
                     native_unit=unit_labels2.get(unit, unit), currency=currency, scale=scale,
                     obs_status_native=fl, source_note=iso_note,
                     footnote_flag=0, is_historical=0, overlap_flag=0, overlap_group="",
                     is_projection=0,
                     scope_caution=("Kosovo* (Eurostat label); XKX is user-assigned, not official ISO3" if geo == "XK" else ""),
                     source_version="Eurostat nama_10_gdp (GDP at market prices), API updated 2026-12-09T23:00:00+0100",
                     source_updated="2026-12-09T23:00:00+0100")
        rows.append({
            "source": "EUROSTAT_NA", "geo_id": geo, "geo_name": geo_labels2.get(geo, geo),
            "iso3": iso3, "level": 0, "parent_id": "", "year": yr,
            "sector": "TOTAL", "measure": "GDP", "price": price, "unit": unit_std,
            "value": float(r.value), "status": eu_status(fl), **extra})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------
def finalize(df):
    df = df[ALL_COLS].copy()
    df["geo_id"] = df["geo_id"].astype(str)
    df["parent_id"] = df["parent_id"].fillna("").astype(str)
    df["iso3"] = df["iso3"].fillna("").astype(str)
    df["geo_name"] = df["geo_name"].astype(str)
    df["year"] = df["year"].astype("int32")
    df["level"] = df["level"].astype("int8")
    df["value"] = df["value"].astype("float64")
    for c in ["scale"]:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(1).astype("float64")
    for c in [c for c in ALL_COLS if c not in ("year", "level", "value", "scale")]:
        df[c] = df[c].fillna("").astype(str)
    # derived defaults for new machine-readable fields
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
    df.loc[blank_basis & ~is_der & (df["source"] == "EUROSTAT_NA"), "status_basis"] = "source_obs_status_flag"
    df.loc[blank_basis & ~is_der & (df["source"] != "EUROSTAT_NA"), "status_basis"] = "source_compiled_series"
    blank_inf = df["status_is_inferred"] == ""
    df.loc[blank_inf, "status_is_inferred"] = "0"
    blank_est = df["is_estimate"] == ""
    df.loc[blank_est, "is_estimate"] = np.where(df.loc[blank_est, "status"].isin(["estimated", "estimate", "inferred_estimate"]), "1", "0")
    for c in ["is_subset", "subset_of", "footnote_flag", "is_historical", "overlap_flag", "is_projection",
              "is_whole_country", "component_proxy_allowed", "status_is_inferred", "is_estimate"]:
        df[c] = df[c].astype(str)
    # canonical sort
    df = df.sort_values(["source", "geo_id", "year", "sector", "measure", "price", "unit"],
                        kind="mergesort").reset_index(drop=True)
    # uniqueness on core key
    key = ["source", "geo_id", "year", "sector", "measure", "price", "unit"]
    dup = df.duplicated(key).sum()
    if dup:
        raise ValueError(f"duplicate rows on {key}: {dup}")
    if not np.isfinite(df["value"]).all():
        raise ValueError("non-finite values present")
    return df


def main():
    global ROOT, DL, OUT, MAN, REF
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, required=True)
    args = parser.parse_args()
    ROOT = args.base.resolve()
    if ROOT == REPO or REPO in ROOT.parents:
        raise ValueError("Working directory must be outside the code repository")
    DL = ROOT / "downloads"
    OUT = ROOT / "clean"
    MAN = ROOT / "manifests"
    OUT.mkdir(parents=True, exist_ok=True)
    MAN.mkdir(parents=True, exist_ok=True)
    REF = load_m49()
    for name, builder in [("wdi", build_wdi), ("eurostat_na", build_eurostat)]:
        df = finalize(builder())
        df.to_parquet(OUT / (name + ".parquet"), index=False, engine="pyarrow", compression="zstd")
        print(f"{name}: {len(df)} rows")

if __name__ == "__main__":
    main()
